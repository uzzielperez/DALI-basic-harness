# Harnesses — reusable, gate-checked scaffolds

> Website-ready page for dali-agent.web.cern.ch (`harnesses.html`). The
> `harness.html` page explains the *idea* (the gated loop); this one is the
> **library**: generic harnesses you can copy and repurpose, plus the runnable
> code in `harnesses/`.

A **harness** is the boring part of an agent setup that makes its output
trustworthy: a fixed layout, a config file, deterministic checks (*gates*) with
pre-declared remedies, and a run directory that journals every attempt. The
model is the interchangeable part; the harness is what you keep.

## What a harness is — and is not

| A harness IS | A harness is NOT |
|---|---|
| the loop: PLAN → EXECUTE → VALIDATE → CORRECT | the model or the prompt |
| deterministic gates with exit codes | a model grading its own output |
| a config of remedies the loop may apply | free improvisation on failure |
| a journal (`runs/<id>/`) proving reproducibility | a chat transcript |

You never grade the answer. You write the **golden set** (the exam) and the
**gates** (the rules); the loop does the rest.

## Anatomy (identical in every harness here)

```
<your-harness>/
├── harness.yaml          # the ONLY file you edit: task, gates, remedies
├── run.py                # the loop: PLAN → EXECUTE → VALIDATE → CORRECT
├── corpus/               # inputs the task reads
├── evals/golden.yaml     # the exam: checks with expected outcomes
├── evals/negative.yaml   # checks that MUST fail when the pipeline is broken
└── runs/<run-id>/        # one dir per attempt: config hash, log, verdict
```

| Piece | Why it exists |
|---|---|
| `harness.yaml` | the loop may only apply remedies listed here — no improvising |
| `evals/golden.yaml` | defines "done" before any code runs |
| gates | an agent never grades itself; exit codes do |
| `runs/<run-id>/` | reproducibility is verified, not assumed |

## The three iron rules

1. **Never edit an output to satisfy a gate.** Change the input or the config.
2. **Always keep at least one negative control** — a check that must fail.
3. **Every run must be reproducible from its run directory alone.**

## The library (in `harnesses/`, all runnable, stdlib-only)

| Harness | Task it wraps | The gate | Start here if |
|---|---|---|---|
| `golden-set-runner/` | run any list of checks, tiered, with remedies | tier-1 pass rate ≥ threshold; ≥1 negative fails | your task already has tests; you want the loop + journaling |
| `gated-qa/` | answer from a corpus, with citations | every claim resolves; ≥1 `expect: unresolved` stays unresolved | retrieval / citation work |
| `doc-diff-gate/` | keep a doc in sync with a code/config source | every quoted number/flag appears in the source inventory | docs drift from code |
| `report-loop/` | generate an artifact, gate its shape | required sections present, no `TODO`/`TBD`, no invented refs | you generate reports/notes |

Pick: unsure → `golden-set-runner`; retrieval → `gated-qa`; docs-vs-code →
`doc-diff-gate`; generated prose → `report-loop`.

## Run one

```bash
cp -r harnesses/golden-set-runner ~/my-task && cd ~/my-task
# edit harness.yaml, then evals/golden.yaml + evals/negative.yaml
python3 run.py --plan      # print plan + gates, run nothing
python3 run.py             # the loop, max_attempts from harness.yaml
python3 run.py --report    # re-render runs/<latest>/report.md
```

Exit codes: `0` all gates passed · `1` a gate failed (remedy + next attempt are
in the run dir) · `2` harness misconfigured.

The shipped `run.py` is one shared engine with two check kinds (`file_contains`,
`command_zero`); add a kind for your task in ~5 lines. It enforces rule 2
mechanically: if every negative *passes*, the `negative_control` gate fails — a
harness that fails nothing is grading nothing.

## What is deliberately *not* here

No model calls, no network, no API keys. Every gate is stdlib Python over local
files, so a verdict reproduces on a laptop and on lxplus alike. Where a task
genuinely needs a model (drafting prose), keep the model on the **EXECUTE** side
and keep every gate deterministic — the harness must never ask a model whether
the harness worked.

## Related

- `harness.html` — the gated-loop idea (PLAN/EXECUTE/VALIDATE/CORRECT).
- `docs/AGENTS.md` — when to wrap a harness run in a sub-agent.
- `docs/LANGGRAPH.md` — the same discipline as an explicit graph in your own app.
- `skills/harness-tutorial/` — the `ras` CLI walkthrough of these ideas.
