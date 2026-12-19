# Agents in the DALI harness — named sub-sessions with their own prompt and permissions

> Website-ready page for dali-agent.web.cern.ch (`agents.html`). Companion to
> `docs/AUTHORING_A_SKILL.md` (the other half of the same decision) and to
> `install/dali-agent.md` (the orchestrator definition).

> **Beta.** The harness is in beta and so is this page. The agent mechanism
> itself (markdown + front-matter in an `agent/` directory) is what is actually
> installed and used here; the examples are taken from real files in the repo and
> in `~/.config/opencode/agent/`.

## What an agent is in the DALI harness

An **agent** is a named, self-contained sub-session with:

- its **own system prompt** — a short imperative brief that says what the worker
  does and in what order;
- its **own tool / permission surface** — a `permission:` block that allows,
  denies or asks per command pattern, independent of whoever launched it;
- its **own context window** — it can read a whole repo, burn 200 tool calls, and
  hand back one paragraph without any of that polluting the caller.

It is launched *on demand* (in opencode via the `task` tool, naming it with
`subagent_type: <name>`) and returns a **single final message** to whoever
launched it. Nothing streams back mid-run; you get a report.

Definitions are plain markdown files with front-matter, one per agent, in
`~/.config/opencode/agent/<name>.md` (or per workspace in `.opencode/agent/`).
This is the real format used here — the site's own publisher is defined exactly
like this:

```markdown
---
description: Keeps a documentation site in sync with its source repo. Use when
  asked to update, refresh, check freshness of, or publish the docs site...
mode: subagent
permission:
  bash:
    "bash ~/bin/publish-docs *": allow
    "git -C <repo> status*": allow
    "git -C <repo> log*": allow
    # commit/push are intentionally NOT listed: they fall through to "*": ask
    "rm *": deny
    "*": ask
---

You are the docs-publisher agent: you keep the site in sync with the repo,
and nothing else. Fixed paths... Workflow (always in this order)... Hard rules...
```

Three things to notice: the `description` is written as a *trigger* (it is the
only thing visible before selection), `mode: subagent` marks it as
launchable-by-others rather than the top-level agent, and the permission block is
**allow-listed with a catch-all `ask`** so anything unanticipated needs a human.

## Agent vs skill — the decision rule

These are two different things and the harness uses both. A **skill** (see
`docs/AUTHORING_A_SKILL.md`) is a *procedure injected into the session you are
already in*: steps, scripts, conventions. Same context window, same permissions,
no isolation — cheap and low-latency.

An **agent** is a *worker*: a separate session with its own instructions, its own
context, and a narrowed permission set. Use one when the work is multi-step,
parallelizable, needs a **different permission surface**, or would otherwise
drown the main context — sweeping a large repo, publishing a website, running a
long audit.

> **Rule of thumb.** If you would do it yourself with a checklist, write a
> **skill**. If you would hand it to a colleague who reports back, write an
> **agent**.

|  | Skill | Agent |
|---|---|---|
| **Context** | Shares the caller's context window | Own context window; returns one final message |
| **Permissions** | Inherits the caller's | Its own `permission:` block (allow / deny / ask) |
| **Cost / latency** | Cheap, in-place, no launch cost | Costlier: a fresh session, its own tool calls |
| **Isolation** | None — it can derail the session | Contained: a bad run costs the sub-session only |
| **Best for** | Conventions, formats, repeatable procedures, gate contracts | Long sweeps, audits, publishing, parallel fan-out, narrowed-trust jobs |

**They compose.** A skill can launch agents (the orchestrator skill can say "hand
the audit to `pipeline-auditor`"); an agent can load skills (its prompt says "load
the `membrane` skill before any data read"). Skills are the knowledge; agents are
the manpower.

## The main orchestrator

The top-level DALI orchestrator is not a subagent — it is the session you talk to.
It is assembled by `install/install.sh` from three pieces:

- **`install/dali-agent.md`** — the callable agent definition (single source,
  adapted per IDE: `/agent dali` in opencode, `@dali`, `/dali` prompt, custom
  mode). Installed to `~/.config/opencode/agent/dali.md` or
  `.opencode/agent/dali.md`.
- **`.dali/AGENTS-FULL.md`** — the full workspace contract written into your
  workspace (the short instructions block goes to `AGENTS.md`; the full tasks —
  `setup`, `extract`, `run`, `report`, `status` — to this file for agents that
  load a longer brief).
- **the `dali` skill** — the morphing contract, stage list and validation rules it
  loads on activation.

The orchestrator **owns the workspace**: the pipeline DAG and its Snakemake files,
`state/pipeline.yaml` as single source of truth, and the **execute → validate →
correct** loop on every step. Its stages each write a state file the next one
reads: `setup → index → claims → reconcile` (stops for human approval)
`→ build → run <step>|all → report`.

It **delegates to specialist agents** rather than doing everything inline — the
website, a repo-wide sweep, a long audit all go out as sub-sessions — while
keeping the gated loop and the hard rules for itself. Those rules, verbatim from
the installed contract:

- **All data access goes through the membrane**: `membrane_check.py` before
  reads, `membrane_filter.py` for anything quoted to the model,
  `membrane_tail.py` for logs.
- **EXECUTE-phase code runs confined** via `sandbox/bin/sandbox_run.sh`.
- **Never invent a reference number** or tolerance; inferred values are marked
  `needs_review` and flagged.
- **Never edit an output to satisfy a gate** — change the input or the config.
- **Escalate to the human after 3 failed attempts** on the same step.

Note the tension with the authoring guide's headline ("one agent, many skills —
never fork new agents"): routine *domain* work is morphing, not delegation.
Agents are for jobs that need isolation or a different permission surface, not
for each pipeline step.

## Agents that ship with the harness

| Name | What it does | When to call it |
|---|---|---|
| `dali-agent` / `dali` | The primary workspace orchestrator described above: owns the DAG, the stages and the gated loop; morphs by loading skills. | Installed as the top-level agent — you talk to it, you do not launch it as a subagent. |
| `explore` | Fast codebase exploration: find files by pattern, locate a definition or endpoint, answer "how does X work" and "where is Y implemented". | Any read-only question about an unfamiliar repo that would otherwise fill your context with grep output. |
| `general` | General-purpose multi-step worker: an independently completable unit of work, or deep multi-step research. | Parallelizable fan-out (several independent items at once) and tasks that need many steps but only a short answer. |
| `pipeline-dag-site` | Builds a per-slice clickable pipeline site from Snakemake workflows: one tab per slice (data-taking year or configuration) plus a combination, the rule graph as an SVG whose boxes open a card per rule (status, outputs, plots inline), a results table, and for blind analyses the blinding status and unblinding conditions (blind values are never read). Skill + agent: `skills/pipeline-dag-site/`. Worked example (published data): <https://lb2lg.web.cern.ch/docs/replicate_2016/index.html>. | "make a DAG site", "pipeline website per year", "show the pipeline status". |
| `pipeline-walkthrough` | Builds a step-by-step result page for any Snakemake analysis: the result with its uncertainties, a table of the factors of the final formula (each value ± error read from its output file, with its source and citation), the formula worked through, how to run it, one section per pipeline step in pipeline order (docstring, linked code, gates, every plot inline), the rules list, the agent, open items, notes, a "what changed in this run" button and citations. Every number is read from output files; blind values are never read, protected files never shown. HTML or markdown. Works with `pipeline-dag-site` (status) as the result story. Skill + agent: `skills/pipeline-walkthrough/`. | "make a result page", "walkthrough page", "show how the result is built", "step-by-step page". |
| `pipeline-investigator` | Takes ONE table or plot from such a site, checks it against the rule that produced it (freshness, reproducible, fit health, sanity, gates, regression) and writes a notebook plus `.py` twin that rebuilds it with the knobs to investigate. Never edits the pipeline; blinds protected items by default. Skill + agent: `skills/pipeline-investigator/`. | "check this plot", "why does this table look wrong", "give me a notebook for this rule". |
| `analysis-chain` | The umbrella for a physics analysis as a Snakemake DAG: select → slim → BDT → mass fit → efficiencies/normalisation → result → systematics, one config per slice, a gate file on every step that the next step reads, worktrees for development, the provenance of every input ("ours" or a cited external reference), and method choices decided from documents with the rationale recorded. `chain_check.py` checks the chain description, scaffolds the Snakefile and reads gates. Delegates each step to the skills below. Skill + agent: `skills/analysis-chain/`. | "build the analysis", "analysis chain", "add a slice", "what is missing in the pipeline". |
| `ntuple-slimming` | Slims ntuples: only the needed tree and branches, the identical pre-selection for data and simulation from one spec, an output-size estimate from one file, destination and quota checks (large storage, not home), chunked jobs with few parallel xrootd readers, and a manifest (inputs, cuts, spec hash, sha256) per output. Skill + agent: `skills/ntuple-slimming/`. | "slim the ntuples", "skim", "how big will the output be". |
| `bdt-selection` | A BDT step that can be trusted: folds by event number (no event scored by a model that saw it), a re-scoring reproducibility check, data/MC input comparison, a working point with a stated figure of merit, the MC efficiency with its weights stated, and the data/MC correction (control-channel double ratio preferred; signal-region pass/fail only if usable, else a pending systematic). Never retrains a shared model without its own task. Skill + agent: `skills/bdt-selection/`. | "BDT", "k-fold", "working point", "BDT efficiency", "data/MC correction". |
| `mass-fit` | Extended unbinned mass fits (double-sided Crystal Ball, exponential, MC templates for peaking and partially reconstructed backgrounds), tails fixed from MC with covariance stored, fallback start values, and gates: status and covQual, any floating yield at a range limit fails (ranges derived from the sample size, never hard-coded), background at its physical zero passes with a note. Shape systematic by resampling the fixed parameters from the MC covariance. Skill + agent: `skills/mass-fit/`. | "mass fit", "yield extraction", "why is this yield capped", "shape systematic". |
| `normalisation` | The ratio to a reference channel: formula written once, efficiency ratio from simulation, external inputs with citations, statistical / uncorrelated / correlated uncertainties, a product check against the pipeline result, per slice then combined (BLUE). Skill + agent: `skills/normalisation/`. | "normalisation", "external inputs", "combine the years", "uncertainty budget". |
| `batch-jobs` | Batch jobs on HTCondor (lxplus) or Slurm: JobFlavour from the expected wall time, request_cpus, waiter jobs for dependencies, `--allowed-rules` on every Snakemake submission plus a dry-run guard that fails if another rule or slice would run, committed code only, never `--unlock` while others run, an EOS circuit breaker, Kerberos/proxy preflight and a job-status digest. Skill + agent: `skills/batch-jobs/`. | "submit to condor", "run on the batch", "waiter job", "held jobs", "job status". |

The list is **extensible** — `explore` and `general` are the built-ins, the others
are files anyone can add. The mechanism is exactly the one below.

Specialist agents ship inside their skill as `skills/<name>/agent.md`.
`install.sh` installs each one as a callable agent named after the skill:
`.claude/agents/<name>.md` (Claude Code, project scope; `~/.claude/agents/`
with `--scope user`) and `.opencode/agent/<name>.md` (opencode). Other IDEs
get the skill, whose `SKILL.md` says how to run the same procedure inline.

*Site maintainers:* the publisher that maintains this site is a
maintainer-local agent (it carries this workspace's EOS paths and publish
rights). It is not part of the distributed harness, so it is not listed here or
installed by `install.sh` — see *Maintainer-only agents & the publish gate* below.

## How to make your own agent

**Where definitions live:** `~/.config/opencode/agent/<name>.md` (global) or
`.opencode/agent/<name>.md` (this workspace only). One file, front-matter plus
prompt. Restart/reload the IDE and it is selectable.

### A worked example: `pipeline-auditor.md`

A read-only auditor: it may read the repo and ask git questions, it may not write
anything or touch raw data, and it must come back with a fixed-shape report.

```markdown
---
description: Audits an analysis note or draft against its analysis code repo -
  extracts the pipeline steps, builds the DAG and the gate inventory, and emits
  the per-bin per-year missing-results matrix mapping every blank number to the
  concrete command that fills it. Use when the user says "audit the note",
  "what still needs to be run", "check the draft against the repo", or before
  circulating an analysis note.
mode: subagent
permission:
  bash:
    "git -C * status*": allow
    "git -C * log*": allow
    "git -C * diff*": allow
    "ls *": allow
    "diff *": allow
    "cmp *": allow
    "python3 */bin/membrane_check.py *": allow
    "python3 */bin/membrane_filter.py *": allow
    "python3 */bin/membrane_tail.py *": allow
    # writes and deletes are never needed by an auditor:
    "rm *": deny
    "mv *": deny
    "cp *": deny
    "sed -i *": deny
    "*": ask
---

You audit one analysis note against one code repo. Read-only.

1. Read the repo (pipeline config, Snakefiles / step scripts, validation
   references) and the draft note.
2. Build the step list and the DAG the repo actually implements, and the gate
   inventory: every check that can fail a step, with where it is enforced.
3. Build the missing-results matrix: one row per bin (and per year where the
   analysis is split by year), one column per quantity the note quotes or
   leaves blank. For every blank, name the concrete command to run.
4. Touch no raw data file except through the membrane: gate every read with
   membrane_check.py, quote only membrane_filter.py output, tail logs only via
   membrane_tail.py.
5. Never invent a reference number, tolerance, or gate name. If the repo does
   not say, write "not in repo".

Hard rules: change nothing - no edits, no writes, no rm. If a step would need
one, stop and report it instead of doing it.

Final message, exactly these four sections, no preamble:
  DAG:        ordered steps, one line each
  GATES:      gate, enforced-by file, current status
  MISSING:    markdown table bin | year | quantity | command to run
  ESCALATE:   anything ambiguous or requiring a write, as questions
```

### The rules when writing one

- **Make the `description` trigger-rich.** It is how the agent gets selected —
  state what it does *and* when, with the literal phrases a user would say. Vague
  descriptions never fire; over-broad ones fire on the wrong job.
- **Keep the system prompt short and imperative.** Numbered steps in the order to
  do them, present tense, no background essay. The worker has no memory of your
  session — everything it needs is in that file.
- **Declare the narrowest permission set that still works.** Allow-list specific
  command patterns, explicitly `deny` destructive ones, and end with `"*": ask` so
  anything you did not think of reaches a human rather than running.
- **State the hard constraints inside the prompt**, not only in the docs: membrane
  gating for data reads, sandboxed execution for EXECUTE-phase code, no invented
  reference numbers, escalate rather than force. A subagent does not inherit your
  `AGENTS.md` habits by osmosis.
- **Specify exactly what the final message must contain.** Named sections, fixed
  order. That is the entire interface — a report whose shape you can parse is a
  report you can act on.

### How to test it

Invoke it **once on a deliberately small task** — one directory, one short note,
one question. Read the returned message and check three things: did it fire at all
(description), did it stay inside its permissions (you should see no `ask` prompts
you did not expect), and did the report have the promised shape. Then iterate on
the `description` and the prompt, not on the task. Only widen the permission block
if the small run demonstrably needs it.

### When NOT to make an agent

- **Single-step edits** — renaming, a one-line fix. The launch costs more than the
  work.
- **Anything needing your live judgement mid-way** — an agent returns once, at the
  end; there is no steering it while it runs.
- **Anything you would rather just do with a checklist** — that is a skill (see
  `docs/AUTHORING_A_SKILL.md`), and it keeps you in the loop with full context.

## Maintainer-only agents & the publish gate

Some agents are *not* for general users: the agent that publishes this site, or
one that touches production data. Two things must hold, and they are orthogonal —
getting one wrong is the usual accident.

1. **Don't distribute it.** Keep the definition out of `skills/` and out of
   `install.sh`. A maintainer agent lives only in the maintainer's own
   `~/.config/opencode/agent/`, never in the repo the public clones. If it *is*
   in the repo for versioning, `install.sh` must skip it (an allow-list of what
   to copy, not a deny-list of what to hide).
2. **The gate must live outside the agent.** A `permission:` block in an agent
   file is *client-side*: it is a convenience for whoever wrote it, and anyone
   who clones the repo can read, edit or delete it. It is **not** a security
   boundary. The real gate has to be enforced by something the caller cannot
   rewrite.

### Where the gate actually goes (strongest first)

| Layer | How | Who it stops |
|---|---|---|
| **Filesystem ACL** | EOS docroot writable only by a maintainer group/key; the publish command runs as that identity | anyone without the grant — the only boundary that actually holds on shared infra |
| **Server-side check** | publish endpoint verifies the caller's Kerberos/VOMS principal against an allow-list before writing | anyone who bypasses the local tooling entirely |
| **Secret never present** | the publish credential is not in the workspace at all; fetched per-run from a vault | an agent that was tricked or prompt-injected into publishing |
| **Human checkpoint** | publish is `ask` / a signed confirmation, never `allow` | the agent acting on its own initiative — but not a human who *is* the caller |
| **Agent permission block** | `"*": ask`, no publish pattern allowed | only the author's own mistakes — trivially bypassed by a fork |

Rule of thumb: if a stranger could `git clone` your repo and, by editing one
file, gain the right to publish — you do not have a gate, you have a default. Put
the check on the server or in the filesystem ACL, keep the credential out of the
clone, and let the agent's permission block be the last, cosmetic layer.

## Related

- **Skill Catalogue** (`skills.html`) — what the orchestrator loads, and the
  skills an agent can load in turn.
- **Authoring a Skill** (`docs/AUTHORING_A_SKILL.md`) — the other half of the
  decision: when a checklist beats a worker.
- **Harnesses** (`docs/HARNESSES.md`) — the gated loop the orchestrator runs, as
  reusable scaffolds.
- **Setup** (`docs/SETUP.md`) — how `install.sh` wires the DALI agent definition
  and the `.dali/` toolkits into your IDE and workspace.
- **Playable Demo** (`docs/DEMO.md`) — a gated session on a real analysis, start
  to finish.
