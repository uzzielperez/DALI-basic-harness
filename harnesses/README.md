# Harnesses — reusable, gate-checked scaffolds

A **harness** is the boring part of an agent setup that makes its output
trustworthy: a fixed directory layout, a config file, deterministic checks
(*gates*) with pre-declared remedies, and a run directory that journals every
attempt. The model is the interchangeable part; the harness is what you keep.

Each directory here is a **generic** scaffold: no LHCb, no CERN, no domain
vocabulary. Copy one, rename it, edit `harness.yaml`, and you have a working
execute → validate → correct loop for your own task.

## Layout of every harness

```
<your-harness>/
├── harness.yaml          # the ONLY file you must edit: task, gates, remedies
├── run.py                # the loop: PLAN → EXECUTE → VALIDATE → CORRECT
├── corpus/               # inputs (documents, data, code — whatever the task reads)
├── evals/golden.yaml     # the exam: checks with expected outcomes
├── evals/negative.yaml   # checks that MUST fail when the pipeline is broken
└── runs/<run-id>/        # one directory per attempt: config hash, log, verdict
```

## The four pieces, in one line each

| Piece | What it is | Why it exists |
|---|---|---|
| `harness.yaml` | task, thresholds, ordered remedies | the loop may only apply remedies listed here — no improvising |
| `evals/golden.yaml` | checks with expected outcomes | defines "done" before any code runs |
| gates | deterministic pass/fail per check | an agent never grades itself; exit codes do |
| `runs/<run-id>/` | config hash, commands, gate results | reproducibility is verified, not assumed |

## The three iron rules (all harnesses here enforce them)

1. **Never edit an output to satisfy a gate.** Change the input or the config.
2. **Always keep at least one negative control** — a check that must fail.
3. **Every run must be reproducible from its run directory alone.**

## Available harnesses

| Name | Task it wraps | What a gate looks like | Start here if |
|---|---|---|---|
| [`gated-qa/`](gated-qa/) | answer questions from a corpus, with citations | every claim resolves to retrieved text; ≥1 `expect: unresolved` item stays unresolved | you want the reference harness, closest to `ras` |
| [`golden-set-runner/`](golden-set-runner/) | run any list of checks, tiered, with remedies | tier-1 pass rate ≥ threshold; no check skipped or hand-graded | your task already has tests, you just want the loop + journaling |
| [`doc-diff-gate/`](doc-diff-gate/) | keep a document in sync with a code/config source | every number/flag in the doc appears in the source inventory | docs drift from code (write-ups, notes, READMEs) |
| [`report-loop/`](report-loop/) | generate a report/artifact, then gate its shape | required sections present, no placeholder tokens, no invented references | you generate reports, notes or summaries and need a shape check |

## Pick one

- Unsure → **`golden-set-runner/`**. It is the loop with the task left blank.
- Retrieval / citations → **`gated-qa/`**.
- Docs vs code divergence → **`doc-diff-gate/`**.
- Generated prose → **`report-loop/`**.

## Using a harness

```bash
cp -r harnesses/golden-set-runner ~/my-task && cd ~/my-task
# 1. edit harness.yaml (task, thresholds, remedies)
# 2. fill evals/golden.yaml and evals/negative.yaml
python3 run.py --plan            # print the plan and the gates, run nothing
python3 run.py                   # the loop, max_attempts from harness.yaml
python3 run.py --report          # re-render runs/<latest>/report.md
```

Exit codes: `0` all gates passed, `1` a gate failed (the remedy and the next
attempt are in the run directory), `2` the harness itself is misconfigured.

## What is deliberately *not* in these harnesses

No model calls, no network, no API keys. Every gate here is stdlib Python over
local files, so a verdict is reproducible on a laptop and on lxplus alike. Where
your task genuinely needs a model (drafting prose, summarising), keep the model
on the **EXECUTE** side and keep every gate deterministic — the harness must
never ask a model whether the harness worked.
