# DALI agent — setup for your IDE

> **This whole harness is in beta.** Every instruction in these docs, in
> `AGENTS.md`, and in the DALI skills is still being tested and may change
> between releases. Breakages are expected — please report them.

> Website-ready page for dali-agent.web.cern.ch (agent-setup style).
> Mirrors README.md "Setup — pick your IDE" 1:1; keep both in sync.

One command wires the DALI agent — skills, membrane, sandbox, and
instructions — into your editor. The agent itself is IDE-agnostic: files,
shell, and Snakemake only.

## Easy setup prompt (recommended)

Paste this into your agent, in the repository you want to set up. It installs the harness, shows you the install
summary, then runs the setup interview (`skills/dali/SETUP_INTERVIEW.md`, copied to `.dali/SETUP_INTERVIEW.md`).
The interview has four questions, asked one at a time: mode (lightweight, or lightweight + RAG), your pipeline, slices
and blinding, and how to track the DAG (website: a DAG status site, a step-by-step result page with
`pipeline-walkthrough`, or both; LaTeX; or markdown). For a physics analysis, Q2 also offers the analysis track:
`analysis-chain` (the DAG with gates and provenance), `ntuple-slimming`, `bdt-selection`, `mass-fit`,
`normalisation` and `batch-jobs` (HTCondor or Slurm). The agent then shows a recap and waits for your
"go". Saying `setup` to an installed DALI agent runs the same interview.
Blind outputs you name in the interview, and the upstream files the code graph shows carry the same numbers
(`index_code.py upstream`, you confirm), go into `.dali/membrane/protected-results.txt` in its real syntax
(`glob: out/summary.md`, `year: 2024`, `run: <id>`); the agent proves each entry with `membrane_check.py` (DENY), and
every tracking output (website, LaTeX, markdown) is built from one `site.yaml` (plus `page.yaml` for the walkthrough
page, with the same blinding keys) that never lists, links or opens a protected file. The installer records what it installed, including the per-IDE skills path, in `.dali/install.json`;
`python3 .dali/bin/banner.py` shows it again at any time. It also prints suggested `.gitignore` lines (`out/`,
`.snakemake/`, `state/`) without editing your `.gitignore`. `DALI_SKIP_SELFTEST=1` skips the ~20-30 s membrane
self-test at install.

```text
Set up DALI in this repository, then interview me.

1. Install. Ask me which IDE if you cannot tell (claude-code, opencode, cursor,
   codex, copilot, vscode, vibe):
     git clone https://github.com/uzzielperez/DALI-basic-harness.git /tmp/dali-harness \
       || git -C /tmp/dali-harness pull
     /tmp/dali-harness/install/install.sh --ide <IDE> --scope project --workspace "$PWD"
   Show me the install summary exactly as printed: version, skills, agents and
   the membrane self-test.

2. Read .dali/SETUP_INTERVIEW.md and run it with me. It asks four questions, one
   at a time:
     mode (lightweight, or lightweight + RAG),
     my pipeline,
     slices and blinding,
     how to track the DAG (website, LaTeX or markdown).
   Then show me a recap. Do nothing expensive or outward-facing until I say go.

3. After "go", follow the same file:
     index my code,
     protect blind results with the membrane,
     build the RAG brain if I chose it,
     run the DAG (dry run first),
     build the tracking output with publishing instructions.
   Finish with where everything is.
```

The manual route, per IDE, follows.

| IDE | Skills land in | Callable agent | Instructions file |
|---|---|---|---|
| [opencode](#opencode) | `.opencode/skill/` or `~/.config/opencode/skill/` | `agent/dali.md` — `/agent dali` | `AGENTS.md` |
| [Claude Code](#claude-code) | `.claude/skills/` or `~/.claude/skills/` | `agents/dali.md` — `@dali` | `CLAUDE.md` |
| [Cursor](#cursor) | `.cursor/skills/` or `~/.cursor/skills/` | `.cursor/agents/dali.md` (custom mode) | `AGENTS.md` |
| [Codex](#codex) | `.codex/skills/` or `~/.codex/skills/` | `.codex/agents/dali.md` | `AGENTS.md` |
| [GitHub Copilot](#github-copilot) | `.github/skills/` | `/dali` prompt (`.github/prompts/`) | `AGENTS.md` + `.github/copilot-instructions.md` |
| [VS Code](#vs-code) | `.github/skills/` (native MCP client) | `/dali` prompt (`.github/prompts/`) | `AGENTS.md` |
| [Vibe (Mistral)](#vibe-mistral) | `.agents/skills/` | `.agents/dali.md` | `AGENTS.md` |

Every target gets the same four things: the skills, the enforcement toolkits
copied to `<workspace>/.dali/{membrane,sandbox}`, a marker-delimited
instructions block, and a **callable DALI agent** (single source:
`install/dali-agent.md`, adapted per IDE dialect). Re-running the installer
updates in place; `--uninstall` removes exactly what was installed; `--check`
(alias `--diff`) shows what an update would change without writing anything.

## Prerequisites (lxplus / CERN)

| Requirement | Notes |
|---|---|
| lxplus or any machine with CVMFS + AFS | LCG stack and EOS data access |
| Kerberos ticket | `kinit` for EOS access |
| Python 3.9+ | Membrane scripts are stdlib-only |
| bubblewrap | For `sandbox_run.sh` (available on lxplus) |

## Get the harness

You do **not** need git, or a CERN account, to get the harness. Pick any route:

**1. Clone from the public GitHub mirror (the light option — recommended)** —
a `git clone` is lighter than the ZIP, and it is the route that makes later
updates trivial (just `git pull`, see "Updating an existing install"):

```bash
git clone https://github.com/uzzielperez/DALI-basic-harness.git /tmp/dali-harness
cd /tmp/dali-harness
```

**2. Download a ZIP (no git, no account)** — grab the
[latest ZIP](https://github.com/uzzielperez/DALI-basic-harness/archive/refs/heads/main.zip),
unzip it, and `cd` into the `DALI-basic-harness-main/` folder:

```bash
curl -fsSL -o dali-harness.zip https://github.com/uzzielperez/DALI-basic-harness/archive/refs/heads/main.zip
unzip dali-harness.zip && cd DALI-basic-harness-main
```

**3. CERN members with access** — the source of truth lives on GitLab
(`gitlab.cern.ch/lasalle/DALI-nucleus`, CERN SSO required):

```bash
git clone https://gitlab.cern.ch/lasalle/DALI-nucleus /tmp/dali-harness
```

(Or use your local checkout; substitute its path below. In every route the
installer is `install/install.sh`.)

> **Getting the harness is only half the install.** Whichever route you pick,
> you still run `install/install.sh` (next section) to copy the skills into your
> IDE config — e.g. `~/.config/opencode/skill/` for opencode. "Light" refers to
> how you *fetch* the sources, not to skipping the install step.

The PyPI package [`rag-ai-scientist`](https://pypi.org/project/rag-ai-scientist/)
is a **companion**, not a second copy of this harness: it ships the `ras`
harness runner, `dali-onboard` and (from 0.2.8) the `dali-index-code` code
indexer, but **not** `install/install.sh`, the skills set, the membrane or the
sandbox. Get those from this repository (git clone or ZIP above) and run
`install/install.sh`; add the package only if you want its commands:

```bash
pip install rag-ai-scientist          # optional companion
```

### One-command onboarding for a new project (`dali-onboard`)

Since `rag-ai-scientist >= 0.1.10` the PyPI package also ships the DALI
onboarding state machine (LangGraph, Python >= 3.10). Give it a paper and a
codebase (paths or URLs) and it embeds them into a project RAG brain
(`.dali/brain`), lets you test the brain (human gate), plans the reproduction
steps with an LLM, then runs an execute → validate → correct loop with a
human gate per step, ending in a smoke-test gate:

```bash
pip install rag-ai-scientist
dali-onboard --workspace ~/my-analysis
# equivalent: rag-ai-scientist onboard --workspace ~/my-analysis
```

Deterministic nodes do all the work; the LLM (Groq / OpenAI-compatible) only
proposes the plan and fixes, and every proposal is executed and validated by
the harness before being accepted. Sessions checkpoint under
`.dali/onboard/` and resume across invocations.

## Indexing your code (`index` stage)

`install.sh` copies the code indexer into every workspace it installs into:

| File | Installed at | Source in this repo |
|---|---|---|
| indexer | `<workspace>/.dali/bin/index_code.py` | `skills/dali/scripts/index_code.py` |
| output schema | `<workspace>/.dali/schemas/code_graph.schema.json` | `skills/dali/schemas/code_graph.schema.json` |

It is a single standard-library Python file (Python >= 3.8, no dependencies).
The same file ships in `rag-ai-scientist >= 0.2.8` as the `dali-index-code`
command. Pass every code root of your workspace; Snakefiles and `*.smk` are
parsed for rules:

```bash
# static graph of several roots (directories or single files)
python3 .dali/bin/index_code.py src/ include/ macros/ workflow/ scripts/ -o state/code_graph.json
# no roots: uses whichever of analysis/ src/ include/ macros/ workflow/ scripts/ python/ options/ Snakefile exist
python3 .dali/bin/index_code.py -o state/code_graph.json

# optional: runtime edges from one small run
strace -f -o state/run.strace -e trace=open,openat,execve,clone,clone3,fork,vfork <your command>
python3 .dali/bin/index_code.py trace state/run.strace -o state/trace_edges.json
python3 .dali/bin/index_code.py merge state/code_graph.json state/trace_edges.json -o state/code_graph.merged.json
python3 .dali/bin/index_code.py check state/code_graph.json state/trace_edges.json
```

Output format: [`docs/INDEX_SCHEMA.md`](INDEX_SCHEMA.md) (`schema_version` "1.0"; machine-readable
JSON Schema in `skills/dali/schemas/code_graph.schema.json`).

`static` means a literal reference resolved to an exact file, `inferred` a
heuristic match (basename, Snakemake wildcard pattern), `traced` an access seen
at run time. The indexer reads source code only: data files are recorded by
name and never opened, `.git`, build and cache directories are pruned, files
over 2 MB are skipped, and symlinks leading out of the roots are not followed
(important on AFS/EOS); a root that is itself a symlink is fine. Tests: `python3 skills/dali/tests/test_index_code.py`.

## Updating an existing install

The harness is in beta and moves fast — new skills, membrane fixes, and agent
definition changes land regularly. Updating is a two-step **refresh, then
apply**: first refresh the harness sources, then re-run the same `install.sh`
command you used at install time. Re-running the installer updates everything
in place (skills, instructions block, `.dali/` toolkits) — nothing to
uninstall first.

**Step 1 — refresh the harness sources**, using the same route you installed
from:

- **Git clone route** (the light option — this is why the clone is
  recommended):
  ```bash
  cd /tmp/dali-harness && git pull
  ```
- **ZIP route:** re-download the
  [latest ZIP](https://github.com/uzzielperez/DALI-basic-harness/archive/refs/heads/main.zip)
  and unpack it over the existing checkout (or unpack fresh and use the new
  path below):
  ```bash
  curl -fsSL -o dali-harness.zip https://github.com/uzzielperez/DALI-basic-harness/archive/refs/heads/main.zip
  unzip -o dali-harness.zip
  ```
- **pip companion** (only updates `ras`, `dali-onboard`, `dali-index-code`;
  the harness itself still comes from the git or ZIP route):
  ```bash
  pip install -U rag-ai-scientist
  ```

Which version do you have? `install/install.sh --version` prints the harness
version (`VERSION` file) and git sha; a successful install ends with a summary
box showing the same, plus the IDE, scope, workspace, skills and agents
installed and the membrane self-test result (plain ASCII when not on a
terminal; colour only on a terminal with `NO_COLOR` unset).

**Step 2 — see what the update would change** (optional but recommended):
from your analysis workspace root, run `--check` (alias `--diff`). It compares
your installed skills, instructions block, and `.dali/` toolkits against the
refreshed sources and prints the drift — new skills, changed or missing files
— without writing anything. Exit code 1 means an update is available:

```bash
/path/to/harness/install/install.sh --check --ide opencode --workspace "$PWD"
```

**Step 3 — apply the update** by re-running the exact same `install.sh`
command you used at install time (drop `--check`):

```bash
/path/to/harness/install/install.sh --ide opencode --workspace "$PWD"
```

This pulls in the updated skills set and rewrites the instructions block and
toolkits in place. Marker-delimited blocks are replaced, not duplicated, so
re-running is safe.

## opencode

1. **Install opencode** — see [opencode.ai/docs](https://opencode.ai/docs)

   ```bash
   curl -fsSL https://opencode.ai/install | bash
   ```

2. **Install the DALI harness** — from your analysis workspace root:

   ```bash
   /tmp/dali-harness/install/install.sh --ide opencode --workspace "$PWD"
   ```

   Add `--scope user` to install skills and the membrane-preflight plugin
   globally (`~/.config/opencode/`) instead of per workspace.

3. **Launch the DALI agent (`/agent dali` in opencode, `@dali` in Claude
   Code, `/dali` in Copilot — or just say `setup`) and it takes over**

   ```bash
   opencode
   ```

4. **Try a prompt**

   ```txt
   setup
   ```

## Claude Code

1. **Install Claude Code** — see the [setup guide](https://docs.anthropic.com/en/docs/claude-code/setup)

   ```bash
   curl -fsSL https://claude.ai/install.sh | bash
   ```

2. **Install the DALI harness** — from your analysis workspace root:

   ```bash
   /tmp/dali-harness/install/install.sh --ide claude-code --workspace "$PWD"
   ```

3. **Launch the DALI agent (`/agent dali` in opencode, `@dali` in Claude
   Code, `/dali` in Copilot — or just say `setup`) and it takes over**

   ```bash
   claude
   ```

4. **Try a prompt**

   ```txt
   extract the pipeline from the notes in docs/ and show me state/pipeline.yaml
   ```

## Cursor

1. **Install Cursor** — from [cursor.com](https://cursor.com); MCP support is
   built in.

2. **Install the DALI harness** — from your analysis workspace root:

   ```bash
   /tmp/dali-harness/install/install.sh --ide cursor --workspace "$PWD"
   ```

   Skills go to `.cursor/skills/` (repo) — use `--scope user` for
   `~/.cursor/skills/` shared across all your analyses.

3. **Open the workspace, launch the DALI agent (see table above), say `setup`**
   Optional MCP servers (RAG, Overleaf, GitLab CERN): merge
   `.dali/mcp/cursor.json` into `~/.cursor/mcp.json`, then
   **Ctrl+Shift+P** → "MCP: Reload".

4. **Try a prompt**

   ```txt
   run all and give me status
   ```

## Codex

1. **Install Codex** — see the [Codex guide](https://developers.openai.com/codex/)

   ```bash
   npm i -g @openai/codex
   ```

2. **Install the DALI harness** — from your analysis workspace root:

   ```bash
   /tmp/dali-harness/install/install.sh --ide codex --workspace "$PWD"
   ```

3. **Launch the DALI agent (`/agent dali` in opencode, `@dali` in Claude
   Code, `/dali` in Copilot — or just say `setup`) and it takes over**

   ```bash
   codex
   ```

4. **Try a prompt**

   ```txt
   status
   ```

## GitHub Copilot

1. **Install the Copilot extension** and enable agent mode in your editor.

2. **Install the DALI harness** — from your analysis workspace root:

   ```bash
   /tmp/dali-harness/install/install.sh --ide copilot --workspace "$PWD"
   ```

   Skills go to `.github/skills/`, and `.github/copilot-instructions.md` gets
   a pointer to `AGENTS.md` + `skills/dali/SKILL.md`.

3. **Open Copilot Chat in agent mode, run `/dali`, say `setup`**

4. **Try a prompt**

   ```txt
   run selection and validate against the paper reference
   ```

## VS Code

VS Code is covered by the Copilot flow above (same skills dir), plus native
MCP: merge `.dali/mcp/vscode.json` via the MCP extension / settings.

```bash
/tmp/dali-harness/install/install.sh --ide vscode --workspace "$PWD"
```

## Vibe (Mistral)

1. **Install Vibe** — see the [install guide](https://docs.mistral.ai/vibe/code/cli/install-setup)

   ```bash
   curl -LsSf https://mistral.ai/vibe/install.sh | bash
   vibe --setup
   ```

2. **Install the DALI harness** — Vibe discovers project skills from
   `.agents/skills/`:

   ```bash
   /tmp/dali-harness/install/install.sh --ide vibe --workspace "$PWD"
   ```

3. **Add the optional MCP server** — merge `.dali/mcp/vibe.toml` into
   `~/.vibe/config.toml`, then `/reload` and `/mcp status` inside Vibe.

4. **Launch the DALI agent (see table above), say `setup`**

   ```bash
   vibe
   ```

## Verify the install (any IDE)

```bash
python3 .dali/membrane/tests/selftest.py        # 187 checks, synthetic data
sandbox/bin/sandbox_run.sh --workspace "$PWD" --timeout 60 -- echo confined
```

## Commands the agent understands

`setup` · `extract` · `run <step>` / `run all` · `status` · `report`

## Tips

- Start the agent from the analysis workspace root — that is where `.dali/`,
  `AGENTS.md`, and the Snakemake pipeline live.
- Arm the membrane before discussing unpublished numbers; the membrane
  preflight plugin asks about it at session start in opencode.
- Credentials live in env vars or gitignored files, never in version control.
- `--dry-run` shows exactly what would change; `--uninstall` reverses it.
- `--check` (alias `--diff`) compares your installed skills, instructions block,
  and `.dali/` toolkits against the repo and prints the drift — new skills,
  changed or missing files — without writing anything. Exit code 1 means an
  update is available; re-run the same install command to apply it. See
  [Updating an existing install](#updating-an-existing-install) for the full
  refresh-then-apply procedure per install route.

## Troubleshooting

**Skills not found by the agent** — confirm the installer wrote to the path in
the table above, and that your agent version loads skills from there (opencode:
`.opencode/skill/`, singular; Vibe: `.agents/skills/`).

**Membrane selftest fails** — you need Python 3.9+; the scripts are
stdlib-only, no venv required.

**sandbox_run.sh: "bwrap not found"** — install bubblewrap (present on
lxplus); without it, EXECUTE-phase code runs unconfined and the harness
contract is broken.

**Instructions block duplicated after re-running** — it should not be (the
block is marker-delimited and replaced in place); delete everything between
`<!-- BEGIN DALI HARNESS ... -->` and `<!-- END DALI HARNESS -->` once, then
re-run.
