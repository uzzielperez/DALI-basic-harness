---
name: idea-board
description: Turn a researcher's raw research ideas into a markdown kanban board (a GitHub-project-style table, one column per stage) that pastes and renders natively in Obsidian and CodiMD, plus optionally a self-contained private HTML board. Captures ideas from chat, a notes file, or state/open_questions.md, triages each into a card (one-line title, plain-language "why it matters", effort, EV/impact, owner, tags, links), places it in a stage column (Backlog / In progress / Blocked / Done), and emits the board plus a NEXT action. Use when the user says idea-board, kanban, "board my ideas", "research board", "organize my ideas", "backlog of ideas", or after a brainstorm / research-hedge sweep that produced candidate directions.
---

# Idea-Board — subtask skill for the DALI orchestrator

## How this skill relates to the orchestrator

DALI is **one agent that morphs by loading skills** (see `skills/dali/SKILL.md`
"Morphing"). This skill:

- is **loaded on demand** when the user wants research ideas organized into a
  board/backlog, or when a `research_sweep` / brainstorm step hands off candidate
  directions that need a place to live;
- **does its one job** (capture → triage → place → render), then hands control
  back — it does not schedule pipeline steps or decide global order;
- **reuses the orchestrator loop** via the run command + check contract below;
- is **registered** in `state/pipeline.yaml` only when used as a recurring
  pipeline step (e.g. a weekly board refresh); it is usually run interactively.

It is the *presentation/planning* counterpart to `research-hedge` (which scores
directions) and `timekeeper` (which ranks open tasks 80/20). Feed it their
output; it turns prose and scores into a board a human can move cards on.

## Purpose

Take messy research ideas — half-sentences, bullet notes, an EV table, an
open-questions list — and produce **one kanban board in markdown** that:

1. pastes into **Obsidian** and renders as a board (native markdown tables;
   optional Obsidian Tasks checkboxes and `#tags`);
2. pastes into **CodiMD / HedgeDoc** and renders (same CommonMark table, no
   Obsidian-only syntax in the portable variant);
3. optionally renders as a **private, self-contained HTML** file the researcher
   opens locally — no server, no upload, nothing leaves the machine.

The board is a planning artifact, not a results artifact: it carries *intent*
(what to try, why, how hard, what's next), never numbers gated by the membrane.

## The board format (the one decision that matters)

Obsidian and CodiMD share **GitHub-flavored markdown tables** but do **not**
share a kanban plugin. So the portable, both-render format is a **table-as-board:
one column per stage, one row per card slot.** It renders identically in both
editors, needs no plugin, and is trivial to move a card by cutting a cell.

```
| Backlog | In progress | Blocked | Done |
|---|---|---|---|
| **ECAL GNN as PQK proxy**<br>⏱ S · EV high<br>why: cheap falsifier for the tagging bet<br>`#ml #ecal`<br>⛔ needs GPU allocation | **Rerun 5-qubit tagging baseline**<br>⏱ M · in flight<br>why: decides if the PQK classifier survives<br>`#ml #tagging` | | **Rebuild rag brain on new bib**<br>✅ done 2026-11-20 |
```

Rules that keep it paste-safe in both targets:

- One `<br>`-separated card per cell; empty cells are just `|` `|`.
- Card anatomy (each part optional, fixed order): `**title**` · `⏱ S|M|L` +
  `EV high/med/low` · `why: <one plain sentence>` · `` `#tags` `` ·
  `owner:` · `⛔ <blocker>` · `✅ done <date>`.
- No raw `|` inside a card (escape as `∣`); no tabs; no HTML in the portable
  variant.
- A card that is also a task can use Obsidian Tasks syntax on its own line
  (`- [ ] title 📅 2026-12-01`) in the Obsidian-only variant — but keep the
  portable variant checkbox-free so CodiMD does not render it as broken.

Offer the **Obsidian-only variant** (Dataview/Board-view front-matter, `[[wikilinks]]`,
Tasks emojis) only when the user says they use Obsidian exclusively; default to
the portable variant that renders in both.

### Stage columns (default set)

| Column | Meaning |
|---|---|
| **Backlog** | captured ideas not yet committed to |
| **In progress** | actively being worked this cycle |
| **Blocked** | waiting on a human decision, resource, or upstream result (name the blocker in the card) |
| **Done** | finished or deliberately killed (a killed idea moves here with `killed:` reason — never deleted) |

Add a column only on request (e.g. `Researching` between Backlog and In
progress, or `Parked` for timekeeper's trivial many).

## Preconditions

- An idea source: the user's message, a notes file they point at, or
  `state/open_questions.md` / `reports/research-hedge.md` (the EV table seeds
  `EV` on each card). If none, ask for the ideas first — do not invent them.
- Output location: default `reports/idea-board.md` (+ `reports/idea-board.html`
  when HTML mode is on). Confirm the path if the workspace layout differs.
- No raw data involved; membrane not required. **Never paste unpublished numbers
  or gated results onto a card** — cards carry intent and pointers, not values.
  Reference a gated number by its file, not its content.

## Steps

### Phase A — capture

1. Collect raw ideas from the source. Split into atomic candidates: one testable
   intent per idea ("try X to see if Y"), not paragraphs.
2. De-duplicate against the existing board (if any) by title similarity; an idea
   already on the board is *updated in place*, never added twice.

### Phase B — triage into cards

3. For each idea build a card: a ≤8-word title, a one-sentence `why:` in plain
   language (a colleague should get it at lunch), an effort `⏱ S|M|L`, and an
   `EV` band. If a `research-hedge` EV table or `timekeeper 8020` scores exist,
   pull the band from there — do not re-score here.
4. Tag with `#topic` slugs; set `owner:` if a name is known; set `⛔ blocker` if
   the idea cannot start yet.

### Phase C — place on the board

5. New, uncommitted ideas → **Backlog**. Anything the user says they're doing →
   **In progress**. Ideas with a hard blocker → **Blocked** with the blocker
   named. Finished/killed → **Done**.
6. Order cards top-to-bottom within a column by EV (high first); within equal EV
   by effort (small first) so the vital few sit at the top-left.

### Phase D — render

7. Write the portable markdown board to `reports/idea-board.md` with a one-line
   header (project · date · counts per column) and a `NEXT:` line naming the
   single top-left card.
8. **Obsidian variant** (on request): same table plus a front-matter block and,
   optionally, a parallel `- [ ]` task list with `📅` due dates for the Obsidian
   Tasks plugin. Keep it in the same file under a clearly separated section, or
   a sibling `reports/idea-board.obsidian.md`.
9. **Private HTML mode** (on request, or "make it a page"): render the board to a
   **self-contained** `reports/idea-board.html` — inline CSS, no external assets,
   no scripts that phone home, no CDN. Four stage columns as flex cards, color-
   coded, card anatomy preserved. It must open by double-click with no network.
   Reuse the house style of `reports/workflow.html` if one exists.

### 🔗 LINK 1 — run command (what the orchestrator executes)

```
default:  this skill, driven interactively (read ideas → write the board)
html:     python3 scripts/idea_board_render.py --workspace . \
            --board reports/idea-board.md -o reports/idea-board.html
```

Outputs: `reports/idea-board.md` (always), `reports/idea-board.html` (HTML mode).

## Validation

### 🔗 LINK 2 — check contract (what the orchestrator asserts)

PASS iff ALL of:
- every captured idea appears in exactly one column (no idea lost, no idea
  duplicated);
- every card has a non-empty `title` and a non-empty `why:` sentence;
- the portable board has **no** Obsidian-only syntax (no `[[wikilinks]]`, no
  Dataview block, no Tasks emoji) outside the clearly-marked Obsidian-only
  section, so it renders in CodiMD;
- no raw `|` inside a card cell (would break the table) and no tabs;
- HTML mode only: `reports/idea-board.html` is self-contained — zero external
  `http(s)://` references (no CDN, no remote font/script).

Verdict: the skill prints a one-line `verdict: PASS/FAIL` with the counts; when
run as a pipeline step, write it to `state/idea_board.json` (key `verdict`).

### 🔗 LINK 3 — register the step in `state/pipeline.yaml`

Only when run as a recurring step (e.g. weekly board refresh):

```yaml
- step: idea_board
  skill: idea-board
  needs: [research_sweep]     # optional; seeds EV from the sweep
  run: "interactive; html via scripts/idea_board_render.py"
  check:
    type: negative_control    # an idea dropped from the board MUST fail the check
    file: state/idea_board.json
    key: verdict
    bound: PASS
  outputs:
    - reports/idea-board.md
    - reports/idea-board.html
```

### 🔗 LINK 4 — capability-skill needs

| Need | Skill / tool to load |
|---|---|
| EV/impact bands for the cards | `research-hedge` (its `jev_scores.json`) |
| 80/20 ranking to order columns | `timekeeper` (`timekeeper 8020`) |
| Resuming/planning across sessions | `timekeeper` |
| Turning the board into a durable note | `writing-internal-note` |
| Handing the board off to another agent | `handback` |
| Recall of prior ideas at capture time | `rag-memory` MCP (`brain_search`) |

## Failure Recovery

- Ideas too vague to make a card (no testable intent): do not guess a `why:` —
  park the raw text under a `Backlog → needs sharpening` card and ask the
  researcher to make it falsifiable. Never fabricate a rationale.
- An idea already on the board: update the existing card in place; do not add a
  second copy. If the two versions conflict, keep both and flag `contested`.
- A card would need a gated number to make sense: reference the file path, not
  the value; if the number is unpublished, leave it off the card.
- HTML not rendering / broken table after paste: almost always a stray `|` or a
  tab inside a cell — escape/strip and re-render, do not hand-edit the HTML.
- **Escalate to the human after 3 failed attempts.** Never invent an idea, a
  rationale, or an EV band to fill a card or satisfy the check.

## Definition of done

- [ ] Every captured idea is on the board exactly once, in a stage column
- [ ] Every card has a title + plain-language `why:` (+ effort/EV where known)
- [ ] Portable variant renders in both Obsidian and CodiMD (no plugin-only syntax)
- [ ] `NEXT:` line names the single top-left card
- [ ] If HTML mode: `reports/idea-board.html` is self-contained (no external refs)
- [ ] `state/idea_board.json` verdict written (pipeline mode) / attempt logged to `state/log.jsonl`
