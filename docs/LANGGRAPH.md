# LangChain / LangGraph — explicit, controlled workflows in your own app

> Website-ready page for dali-agent.web.cern.ch (`langgraph.html`). Runnable
> template: `tools/langchain/controlled_workflow.py`.

## Where it sits in the toolbox

Four ways to give an agent capability; pick by how much *control flow* you need
to own:

| Reach for | When |
|---|---|
| **Script / Snakemake** | fixed procedure; an LLM only at the fuzzy steps |
| **Skill** | repeatable know-how an agent loads in-session |
| **Harness** (Claude Code / OpenCode / Cursor) | open-ended task on files/code; you want the ready-made loop, shell, permissions, MCP |
| **LangGraph** | you need an explicit, controlled workflow *in your own application* |

**LangChain** alone is mostly a convenience layer (RAG components, model/vector
integrations). **LangGraph** is the part worth reaching for when *control flow*
matters.

## When to reach for LangGraph specifically

- Multi-step graphs with **branching, loops, retries**.
- **Persistent state and checkpointing** across long runs (resume, time-travel).
- **Human-in-the-loop** approval points (interrupt, wait, resume).
- **Multiple models/agents** with defined handoffs.
- **Production deployment** where you need observability and determinism.

If none of those apply, you do not need LangGraph — a script or a harness is
lighter.

## The discipline it shares with the DALI harness

LangGraph is just the mechanism. What makes it trustworthy is the same rule the
harness enforces: **the model fills a node; the graph decides what runs next, and
the gate is deterministic.** Never let a model grade the graph's own output.

```
retrieve -> draft -> gate ----pass----> finalize -> END
                        |
                        fail -> retry (apply a pre-declared remedy) -> retrieve
                        |
                        retries exhausted -> escalate (human) -> END
```

## The controlled workflow, as code

`tools/langchain/controlled_workflow.py` is a complete, runnable `StateGraph`:

```python
g.add_edge(START, "retrieve")
g.add_edge("retrieve", "draft")
g.add_edge("draft", "gate")
g.add_conditional_edges("gate", route_after_gate,
                        {"finalize": "finalize", "retry": "retry",
                         "escalate": "escalate"})
g.add_edge("retry", "retrieve")     # the loop, with the remedy noted in state
g.add_edge("finalize", END)
g.add_edge("escalate", END)
```

`route_after_gate` is plain Python — pass → finalize, fail-and-budget-left →
retry, budget exhausted → escalate. The retry budget and the ordered remedies
live in the script, exactly like `remedies:` in a `harness.yaml`. A
`MemorySaver` checkpointer keyed by `thread_id` makes every run resumable and
auditable — the LangGraph win you cannot get from a bare chain.

Run it (no API key — the LLM node is a stub):

```bash
pip install langgraph langchain-core
python3 tools/langchain/controlled_workflow.py            # happy path
python3 tools/langchain/controlled_workflow.py --fail-gate # retry -> escalate
```

Verified output of the `--fail-gate` path:

```
status : escalated
path   : retrieve -> draft -> gate -> remedy: raise retrieval top_k
         -> retrieve -> draft -> gate -> remedy: loosen the gate keyword list
         -> retrieve -> draft -> gate -> ESCALATE to human
```

## Template — what to change for your task

1. `retrieve` → your vector store / MCP call (e.g. the rag-memory brain).
2. `draft` → your `llm.invoke(...)`; it may only use `context`.
3. `gate` → your **deterministic** check (the same one you would put in a
   harness). Keep it model-free.
4. `MAX_ATTEMPTS` / `REMEDIES` → your retry budget and allowed remedies.
5. Add an `interrupt` before `finalize` if a human must approve before output.

Swap `MemorySaver` for a durable checkpointer (SQLite/Postgres) to persist across
processes.

## When NOT to use it

- A fixed pipeline with no model-driven branching → Snakemake.
- A one-shot RAG question → a LangChain chain, or just the RAG MCP.
- Interactive dev on files → a harness; LangGraph adds graph plumbing you do not
  need until the workflow is the product.

## Related

- `harnesses.html` — the same gates as copy-paste scaffolds.
- `docs/AGENTS.md` — skills vs agents vs harnesses vs LangGraph, the full rule of thumb.
- `tools-mcp.html` — the RAG brain a `retrieve` node would call.
