---
name: handback
description: Encrypted agent-to-agent handoff of DALI session state via handback.link. Packages the workspace pipeline state (objective, summary, decisions, constraints, open questions, tasks, sources) into a private, portable link another agent can read back as structured data, and resumes from such a link. Use at `report` / session-end to hand work off, or at session-start / handoff-resume when the user pastes a handback.link URL or says "hand this off", "pick up from this link", "save on handback".
---

# Handback — session handoff for the DALI orchestrator

## Purpose

Move DALI work between agents and sessions without re-deriving it from a chat
transcript. At the end of a session the orchestrator packs the workspace state
into a **handback** handoff — an AES-256-GCM-encrypted document whose key rides
in the URL fragment, so the host stores only ciphertext — and returns a private
link. A later session (or a different agent) reads that link back as structured
state, not prose, and can propose changes as a new sealed version.

This is a **capability skill**: it does not drive the pipeline. The `dali`
orchestrator loads it at the `report`/session-end edge and at the resume edge,
around the same execute → validate → correct loop.

## How it reaches handback

The terminal agent has no browser, so it does not use handback's WebMCP page.
It uses the **`handback` MCP server** (`handback_mcp.py`, registered in
`opencode.jsonc`), which speaks the same REST API and does the same client-side
crypto. Tools:

| Tool | Use |
|---|---|
| `stage_handoff(state, retention_days?)` | create v1, returns the full link |
| `get_handoff_receipt(url_or_id)` | versions + expiry, no decrypt |
| `read_handoff(url_or_id, sections?, version?)` | decrypt + return sections |
| `stage_contribution(url_or_id, base_version, note, operations)` | propose a new version |

The live backend is `https://handback.link` (env `HANDBACK_BASE_URL`). The shim
is **exit-ready**: pointing that env at a self-hosted Worker needs no code
change. Do not depend on the public service being permanent — treat it as one
deployment we can swap out.

## Preconditions

- `handback` MCP server enabled (check `opencode.jsonc` → `mcp.handback`).
- Membrane active: the state you package may contain unpublished numbers or
  names — **package only what the membrane would let cross into context.** Never
  put raw-data paths, account names, or secrets into a handoff; it is encrypted
  but the *link holder* can read it, and links get copied.
- Retention: pick `retention_days` ∈ {1, 7, 30, null}. Default 7. A handoff
  holding unpublished results should not be `null` (never expires).

## Mapping DALI state → handback state

Build the `state` object from workspace files (read them through the membrane):

| handback field | DALI source |
|---|---|
| `objective` | the pipeline goal (one sentence) from `state/pipeline.yaml` / `AGENTS.md` |
| `summary` | current status: which steps are done, which is next (from `state/log.jsonl`, `reports/workflow.md`) |
| `decisions[]` | approved steps + rationale from `state/log.jsonl` (`{decision, rationale}`) |
| `constraints[]` | hard rules the next agent must honour (`{kind, text}`): membrane denials, "never edit an output to pass a gate", seeds pinned, max-3-attempts |
| `openQuestions[]` | contents of `state/open_questions.md` |
| `tasks[]` | remaining pipeline steps as `{title, status}` (status ∈ todo/in_progress/blocked/done) |
| `sources[]` | cited `doc_path`s / claim provenance as `{title, url}` |
| `handoffNote` | the single `NEXT:` action |

Keep each field within handback's bounds (objective ≤ 600, summary ≤ 4000, ≤ 50
decisions/constraints/openQuestions, ≤ 100 tasks/sources). Truncate to the
vital few; the durable detail stays in the workspace, which the link's reader
can be pointed at.

## Steps

### Hand off (report / session-end)

1. Assemble `state` from the table above (membrane-gated reads only).
2. `stage_handoff(state, retention_days=7)`.
3. Report the **whole** returned URL to the user, including the `#k=...`
   fragment — without the fragment the link cannot be opened. Put the full link
   in `reports/workflow.md`; in chat give the link on its own line.
4. Log the handoff (link id + seal, not the key) to `state/log.jsonl`.

### Resume (session-start / handoff-resume)

1. `read_handoff(url, sections=["objective","summary","tasks","openQuestions"])`
   to reload state as data, not transcript.
2. Reconcile against the workspace on disk (the link is a snapshot; the repo is
   the source of truth). If they diverge, trust the workspace and note it.
3. Continue the loop. To record what you changed, `stage_contribution` against
   the **current** version (read it first; stale bases are refused).

### Contribute (another agent's turn)

`stage_contribution(url, base_version=<current>, note=..., operations=[...])`.
Operations are additive/status only — `set_summary`, `add_decision`, `add_task`,
`set_task_status`, `add_source`, `add_open_question`. There is **no delete**: a
receiving agent cannot remove a constraint the owner set. `set_task_status`
needs `status`; `add_source` needs `url`.

## Validation

- The returned link must start `https://handback.link/h/` (or your
  `HANDBACK_BASE_URL`) and contain `#k=`. A link without the fragment is useless
  — regenerate, do not hand it over.
- After `stage_handoff`, `read_handoff` should return `seal: verified`. A
  `mismatch` verdict means the document was altered outside the approval path —
  stop and investigate.
- `stage_contribution` must come back `contributed` with `version = base+1`;
  `stale_base` / `version_conflict` means re-read the current version first.

## Failure Recovery

- **403 / network error from the MCP server**: the public host or its Cloudflare
  edge changed. Do not retry blindly. Switch `HANDBACK_BASE_URL` to the
  self-hosted Worker (`docs/HANDBACK-SELFHOST.md`) — this is the planned exit,
  not a workaround.
- **`read_handoff` "no #k= fragment"**: the user pasted a truncated link; ask
  for the full URL including everything after `#`.
- **`stale_base`**: someone advanced the handoff; `read_handoff` again and
  re-propose against the returned `currentVersion`.
- **Interop doubt** (a link from the web UI won't open here or vice-versa): run
  `handback_interop_test.py` — it proves the shim's crypto/hash byte-match the
  upstream TS.
- Escalate to the human after 3 failed attempts; never hand off state you have
  not membrane-checked.

## Definition of done

- [ ] `state` assembled from membrane-checked workspace files only
- [ ] `stage_handoff` returned a full link with `#k=` and `read_handoff` shows `seal: verified`
- [ ] full link recorded in `reports/workflow.md`; key not echoed to logs
- [ ] on resume: workspace-vs-link divergence reconciled, loop continues
