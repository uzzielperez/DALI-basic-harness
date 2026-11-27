---
name: research-hedge
description: Literature sweep + JEV expected-value triage of candidate research directions. Does a fast/light web search pass and a slow/deep search pass over user-supplied research directions, scores each direction with the JEV (System 1) calibrated EV model paired with the LLM (System 2) for synthesis, and ends the day with a quick ranked report. Optionally builds an updatable RAG brain of the fetched papers plus a full web UI to watch new papers flowing in. Use when the user says research-hedge, research bets, EV of research directions, survey these directions, or wants a literature-backed ranking of where to invest effort.
---

# Research-Hedge — subtask skill for the DALI orchestrator

## How this skill relates to the orchestrator

DALI is **one agent that morphs by loading skills** (see `skills/dali/SKILL.md`
"Morphing"). This skill:

- is **loaded on demand** when the pipeline reaches a `research_sweep` step or
  the user asks to evaluate/survey/rank research directions;
- **does its one job** (sweep → score → report), then hands control back;
- **reuses the orchestrator loop** via the run command + check contract below;
- is **registered** in `state/pipeline.yaml` when used as a pipeline step.

## Purpose

Given N candidate research directions (user-supplied, or seeded from
`state/open_questions.md`), decide where to spend the next weeks of effort:
ground each direction in the live literature, score it as a calibrated
probabilistic bet, and rank by expected value. Deliverable of the default
(light) mode: **one quick report by end of day**.

## The two-system model (JEV)

JEV is the **System 1** layer: a quantitative triage / expected-value scoring
engine that emits calibrated probabilities and EV numbers — not prose. The
LLM is **System 2**: it generates and synthesizes proposals and explains
reasoning. Never let one do the other's job:

| Layer | Job | Output |
|---|---|---|
| System 2 (LLM) | generate directions, search queries, cluster findings, write the report | prose, clusters, rationale |
| System 1 (JEV) | score each direction on fixed axes, rank by EV | JSON scores + ranking only |

JEV score card per direction (all axes 0–1, estimated from *cited evidence*
found in the sweep — never vibes):

- `p_impact` — probability the direction yields a publishable/adoptable result
  within the horizon
- `p_feasible` — probability it is executable with current resources
- `time_to_result` — months (median estimate)
- `competition_risk` — probability it is scooped within the horizon
- `novelty` — 1 − overlap with the fetched literature cluster

```
EV = p_impact × p_feasible × impact_weight − cost_weight × time_to_result
     − scoop_penalty × competition_risk
```

`impact_weight=1.0`, `cost_weight=0.15`, `scoop_penalty=0.4` by default;
overridable in `state/research_hedge.yaml`. Every score carries the paper
titles it was derived from; a score with no citations is invalid.

## Preconditions

- Directions input: user message, or `state/research_hedge.yaml`
  (`directions:` list). If neither, ask the user for 2–6 directions first.
- Web access: `websearch` / `webfetch` tools (or an MCP search server).
- Optional brain mode: `python3` + `chromadb` + an embedding model in env
  (same stack as the rag-memory indexes).
- No raw data involved; membrane not required. Never paste unpublished results
  into search queries.

## Steps

### Phase A — light and fast pass (target: minutes, not hours)

1. For each direction, generate 2–3 terse search queries (one per facet:
   method, application, competitor).
2. Run them with the **fast/light thinking mode**: `websearch` (or
   `rag-memory_brain_search` first — existing brains may already cover it),
   keep top ~5 hits per query. Collect: title, venue, year, one-line finding.
3. Deduplicate into a seed bibliography (`state/research_hedge/seed.json`).

### Phase B — deep search pass (runs while A is being reviewed)

4. For each direction, expand from the seed hits: citation neighbors, the two
   most-cited seed papers' references, arXiv listing for the last 12 months,
   and one "who is racing on this" query (groups, recent conference talks).
5. Append to `state/research_hedge/bibliography.jsonl` — one paper per line:
   `{id, title, url, venue, year, direction, summary, added}`. This file is
   append-only and is the single source for both the report and the brain.

### Phase C — JEV triage (System 1)

6. Score every direction against the score card. Output ONLY the JSON table to
   `state/research_hedge/jev_scores.json`, one entry per direction, each axis
   with `evidence: [paper ids]`. Sort by EV.

### Phase D — System 2 synthesis + report (end-of-day deliverable)

7. Write `reports/research-hedge.md`: one section per direction (ranked by EV)
   with the verdict, the score table, 3–5 key papers with one-line findings,
   the kill criterion ("abandon if X appears"), and the single next action.
   Regenerate `reports/research-hedge.html` in the same house style as
   `reports/workflow.html`.

   **Plain-language narration (required, in chat AND at the top of the report).**
   Before any table, tell the story a colleague who skipped the sweep could
   repeat at lunch — no jargon, no axis names, no paper ids in this block:

   - Open with the one-sentence landscape: what the field is doing right now.
   - Per direction, one plain paragraph answering *what's worth what*: "This is
     worth X weeks of your time because …" / "This is worth reading but not
     doing because …" / "This is worth watching because someone big is one
     paper away from …". Say the number in words too: "clearly worth it",
     "marginal", "not worth it for us".
   - Translate every JEV axis into its consequence: high scoop risk → "Google
     published two of these last month"; low feasibility → "we'd need hardware
     we don't have"; unscored → "we found nothing to go on, so we refuse to
     guess".
   - Name the loser as loudly as the winner — a hedge is only honest if it says
     what to drop and why.
   - **End with two concrete lines the user can act on today** (required, in
     chat AND at the bottom of the narration block, each labeled so they scan):

     - **First exploration task** — the *smallest real thing* that turns the
       top-ranked bet from "the report says so" into "we saw it with our own
       eyes": one command, one script, one notebook, one paper to reproduce,
       one baseline to rerun. Size it in hours-to-weeks, name the exact input
       and the exact output, and state the number that decides pass/fail
       (e.g. "rerun the 5-qubit tagging baseline on our ECAL GNN task; if the
       PQK classifier is not within 5% of classical parity, the bet dies").
       It must be doable *before the next session*, not "do the project".
     - **End in sight** — what the finish line of the whole direction actually
       looks like, and when you'd reach it: the artifact (note, submission,
       merged feature), the venue or decision it unblocks, and the honest
       date given `time_to_result` plus the scoop risk ("a 4-page note to the
       HEP agentic-harness thread by ~Feb, ahead of the 2-quarter window
       closing; after that this line is dead regardless"). If the end is *not*
       in sight (unscored / evidence gap / negative EV), say that in one
       blunt sentence instead of inventing one.

     These two lines are the contract with the user: the first makes the bet
     falsifiable this week, the second says what "done" means and when it stops
     being worth chasing. Never leave the report with a next action that is
     neither of these two shapes.

   - Close with the single next action, one sentence, in the imperative (this
     is the First exploration task, restated).

   The tables and JSON stay underneath as the audit trail; the narration is
   what the human actually reads.

### Phase E — optional: updatable RAG brain + web UI

Only on request ("build the brain", "make it inspectable").

8. Build the brain: embed `bibliography.jsonl` summaries into a chroma
   collection at `state/research_hedge/rag_db/` (same rebuild pattern as the
   rag-memory indexes; native embeddings).
9. UI: a small server (`scripts/research_hedge_ui.py`, Flask or stdlib
   `http.server` + static page) serving: ranked directions with live EV scores,
   the bibliography newest-first, and a search box over the brain. Serve on a
   localhost port; the page re-reads the JSONL so new papers appear on refresh.
10. Update loop: re-running this skill appends to `bibliography.jsonl`,
    re-embeds only new entries, rewrites `jev_scores.json`, and the UI picks
    it up without restart.

### 🔗 LINK 1 — run command (what the orchestrator executes)

```
phases A–D: this skill, driven interactively (search + write, no sandbox job)
brain:      python3 scripts/research_hedge_build.py --workspace .
ui:         python3 scripts/research_hedge_ui.py --workspace . --port 8765
```
Outputs: `state/research_hedge/bibliography.jsonl`,
`state/research_hedge/jev_scores.json`, `reports/research-hedge.md`.

## Validation

### 🔗 LINK 2 — check contract (what the orchestrator asserts)

PASS iff ALL of:
- every direction in the input list appears in `jev_scores.json`;
- every score axis has ≥1 `evidence` entry resolving to a paper id in
  `bibliography.jsonl` (no uncited numbers);
- every URL in `bibliography.jsonl` was actually fetched/searched this run
  (no invented references — same rule as dali claims);
- `reports/research-hedge.md` exists and lists directions in EV order.
Verdict file: `state/research_hedge/jev_scores.json` (key `verdict`).

### 🔗 LINK 3 — register the step in `state/pipeline.yaml`

```yaml
- step: research_sweep
  skill: research-hedge
  needs: []
  run: "phases A-D (interactive); brain/UI optional via scripts/"
  check:
    type: negative_control   # a direction with zero fetched evidence MUST fail
    file: state/research_hedge/jev_scores.json
    key: verdict
    bound: PASS
  outputs:
    - state/research_hedge/bibliography.jsonl
    - state/research_hedge/jev_scores.json
    - reports/research-hedge.md
```

### 🔗 LINK 4 — capability-skill needs

| Need | Skill / tool to load |
|---|---|
| Cross-repo recall at sweep start | `rag-memory` MCP (`brain_search`) |
| Formal review of the report | `reviewer-referee` |
| Quick inline feedback | `reviewer-commenter` |
| Turning the report into a durable note | `writing-internal-note` |
| Handing the sweep off to another agent | `handback` |

## Failure Recovery

- Search API down / no results for a direction: mark it `p_impact: null,
  status: unscored` rather than guessing; report it as an evidence gap.
- Chroma/embedding failure in Phase E: the report (A–D) must still ship — the
  brain is optional, never block the end-of-day deliverable on it.
- Score disagreement between passes: keep both, flag the direction
  `contested: true`, escalate — do not average silently.
- **Escalate to the human after 3 failed attempts.** Never invent a citation
  or paper to satisfy the evidence check.

## Definition of done

- [ ] All input directions scored with cited evidence
- [ ] `reports/research-hedge.md` (+ `.html`) written, EV-ordered
- [ ] Negative control (uncited direction) failed as required
- [ ] Attempt logged to `state/log.jsonl`
- [ ] If brain mode: `rag_db` rebuilt, UI serving, new entries visible on refresh
