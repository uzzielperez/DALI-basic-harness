#!/usr/bin/env python3
"""controlled_workflow.py — an explicit, gated LangGraph pipeline template.

This is the *template script* the LangGraph tab points at. It is a real, runnable
LangGraph StateGraph that encodes the same discipline the DALI harness enforces:

    retrieve -> draft -> gate ----pass----> finalize -> END
                          |
                          fail -> (retry, with a pre-declared remedy)
                          |
                          retries exhausted -> escalate (human) -> END

Why LangGraph and not a bare chain: the control flow is *explicit*. Every edge,
the retry loop, the human checkpoint and the persisted state are declared in the
graph, so a run is auditable and resumable. The model only ever fills a node;
the graph decides what runs next.

Run it:
    pip install langgraph langchain-core
    python3 controlled_workflow.py                 # runs end to end (no API key:
                                                   # the LLM node is a stub)
    python3 controlled_workflow.py --fail-gate     # watch the retry + escalate path

To use for real: replace `retrieve` and `draft` with your model calls, and
`gate` with your deterministic check (the same one you would put in a harness).
Keep `gate` deterministic — never let a model grade the graph's own output.
"""
from __future__ import annotations

import argparse
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from langgraph.checkpoint.memory import MemorySaver


# --------------------------------------------------------------------- state
class State(TypedDict, total=False):
    question: str
    context: str
    draft: str
    gate_pass: bool
    gate_detail: str
    attempts: int
    status: str          # ok | escalated
    history: list[str]


MAX_ATTEMPTS = 3
REMEDIES = [
    "raise retrieval top_k",
    "loosen the gate keyword list (only if the fact is genuinely present)",
    "escalate: a gate surviving two remedies is a spec problem",
]


# --------------------------------------------------------------------- nodes
def retrieve(state: State) -> State:
    """Stub for a retriever. Swap for a vector-store call (e.g. the rag-memory
    MCP / a Chroma index). Returns the context the drafter may cite."""
    corpus = {"luminosity": "The recorded luminosity was 9 fb^-1."}
    ctx = corpus.get(state["question"].split()[0], "")
    return {"context": ctx, "history": state.get("history", []) + ["retrieve"]}


def draft(state: State) -> State:
    """Stub for an LLM. Swap for `llm.invoke(...)`. It may ONLY use `context`;
    if the fact is not there it must say so (the negative control depends on it)."""
    ctx = state.get("context", "")
    answer = ctx if ctx else "unresolved: not in the retrieved context"
    return {"draft": answer, "attempts": state.get("attempts", 0) + 1,
            "history": state.get("history", []) + ["draft"]}


def gate(state: State) -> State:
    """DETERMINISTIC gate. No model. The answer must be supported by context."""
    ok = bool(state.get("context")) and state["draft"].lower() != "unresolved"
    return {"gate_pass": ok,
            "gate_detail": "supported by retrieved context" if ok else "no support",
            "history": state.get("history", []) + ["gate"]}


def apply_remedy(state: State) -> State:
    r = REMEDIES[min(state.get("attempts", 1) - 1, len(REMEDIES) - 1)]
    return {"history": state.get("history", []) + [f"remedy: {r}"]}


def finalize(state: State) -> State:
    return {"status": "ok", "history": state.get("history", []) + ["finalize"]}


def escalate(state: State) -> State:
    return {"status": "escalated",
            "history": state.get("history", []) + ["ESCALATE to human"]}


# ----------------------------------------------------------------- routing
def route_after_gate(state: State) -> str:
    if state["gate_pass"]:
        return "finalize"
    if state.get("attempts", 0) < MAX_ATTEMPTS:
        return "retry"
    return "escalate"


# -------------------------------------------------------------------- graph
def build_graph(checkpointer=None):
    g = StateGraph(State)
    g.add_node("retrieve", retrieve)
    g.add_node("draft", draft)
    g.add_node("gate", gate)
    g.add_node("retry", apply_remedy)
    g.add_node("finalize", finalize)
    g.add_node("escalate", escalate)

    g.add_edge(START, "retrieve")
    g.add_edge("retrieve", "draft")
    g.add_edge("draft", "gate")
    g.add_conditional_edges("gate", route_after_gate,
                            {"finalize": "finalize", "retry": "retry",
                             "escalate": "escalate"})
    g.add_edge("retry", "retrieve")     # the loop: re-enter with the remedy noted
    g.add_edge("finalize", END)
    g.add_edge("escalate", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--question", default="luminosity recorded?")
    ap.add_argument("--fail-gate", action="store_true",
                    help="ask something absent so the gate fails and escalates")
    args = ap.parse_args()

    q = "solenoid field?" if args.fail_gate else args.question
    graph = build_graph()
    # thread_id => checkpointed, resumable, auditable state (the LangGraph win)
    cfg = {"configurable": {"thread_id": "demo-1"}}
    out = graph.invoke({"question": q, "attempts": 0, "history": []}, cfg)

    print(f"question : {q}")
    print(f"status   : {out.get('status')}")
    print(f"draft    : {out.get('draft')}")
    print(f"attempts : {out.get('attempts')}")
    print("path     : " + " -> ".join(out.get("history", [])))


if __name__ == "__main__":
    main()
