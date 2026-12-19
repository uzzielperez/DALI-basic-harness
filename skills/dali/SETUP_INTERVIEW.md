# DALI setup interview

The `setup` step of the `dali` skill and the easy-setup prompt both run this interview. Keep them in step: the home
page and `docs/SETUP.md` embed this text, and `skills/dali/tests/test_setup_interview.py` checks that they match.

## Rules for the agent

- Ask **one question at a time** and wait for the answer. Offer the default in brackets; an empty answer or "ok" takes
  the default.
- Detect before asking. Look at the repository (code folders, `Snakefile`/`*.smk`, `docs/`, papers, CI files) and
  propose what you found. Ask only what you cannot see.
- Never read data files (ROOT, parquet, HDF5, tuples). Read code and docs only.
- Record every answer in `state/setup.yaml` as you go, so an interrupted setup resumes where it stopped (format
  below).
- Paths you need come from `.dali/install.json` (written by `install.sh`): `skills_dir` (e.g. `.claude/skills` for
  Claude Code, `.opencode/skill` for opencode), `dag_site` (the `dag_site.py` path), `walkthrough`, `chain_check`, `indexer`. Never guess them.
- Before doing anything expensive or outward-facing (building a RAG brain, running the DAG for real, creating a
  website, pushing to Overleaf), show the recap and wait for "go".

## Questions

**Q1. Mode.**
  - (a) *Lightweight* [default]: the harness, the membrane and the code index, and the DAG run with an
    execute → validate → correct loop.
  - (b) *Lightweight + RAG*: everything in (a), plus a RAG brain built with the `build-rag` skill from your papers and
    notes.

    Ask: where are the papers and notes? (folders, PDFs, an Overleaf project.)

**Q2. Your pipeline.** Say what you found, e.g. "I see code in src/ and macros/ and a Snakefile in workflow/". Ask:
  - Is that every code folder, or are there more?
  - Only if you found **no** `Snakefile`/`*.smk`: DALI builds one from your code and notes (claims → reconcile, you
    approve → build). Is that what you want? If a Snakefile was found, do not ask this; just confirm its path.
  - Which `snakemake` runs it? Default: `snakemake` on the PATH (`command -v snakemake`; show its `--version`). The
    same command is used for the run and for the tracking page (`dag_site.py --snakemake`).

  - **Analysis track.** If the pipeline is a physics analysis (you see selections, fits, efficiencies, ntuples), ask
    which steps it has or needs and offer the matching skills [default: all that match]:
    `analysis-chain` (the umbrella: the DAG select → slim → BDT → mass fit → efficiencies/normalisation → result →
    systematics, one config per slice, gates, provenance, decisions from documents), `ntuple-slimming`,
    `bdt-selection`, `mass-fit`, `normalisation`, and `batch-jobs` (HTCondor on lxplus, or Slurm) for the heavy
    steps. Ask which batch system, if any. Record the answer; do not change the pipeline yet.

  Then index the code at once (cheap, source only), so Q3 can use the graph:
  `python3 .dali/bin/index_code.py <every code folder and Snakefile> -o state/code_graph.json`.

**Q3. Slices and blinding.**
  - How is the analysis split: per year, per configuration, or a single slice? Each slice becomes one tab or section.
  - Are any results unpublished or blind? If yes, list them (output files or folders, years, run ids). [default: none]
  - **Upstream carriers.** A blind number usually also sits in the files it was computed from. For every blind output,
    run `python3 .dali/bin/index_code.py upstream state/code_graph.json <output>` and propose what it lists (the inputs
    of the rule or script that writes it, and further up). Ask which of them carry the same numbers and must be
    protected too, e.g. "out/summary.md is written by rule summary from out/sel.json: protect out/sel.json too?" Do not
    open the files to decide; ask.
  - Write each confirmed entry in the real `protected-results.txt` syntax (one per line):

    | You said | Entry |
    |---|---|
    | one file, e.g. out/summary.md | `glob: out/summary.md` |
    | a folder | `glob: out/2024/*` |
    | a year | `year: 2024` |
    | a run id | `run: blind-run-0042` |
    | where results live (always indexed, not a scope) | `root: out` |

    Plain globs without a prefix also work; `except:` and `public:` loosen the policy and are for the human only.

**Q4. How to track the DAG and its results.**
  - (a) *Website* [default]. Ask which page:
    - *DAG site*: a clickable per-slice pipeline site with the status of every rule (`pipeline-dag-site`);
    - *Walkthrough page*: a step-by-step result page, from the result and the factors of its formula to every
      step with its code and plots (`pipeline-walkthrough`);
    - *Both* [default]: the DAG site for status, the walkthrough for the result story.

    Ask: CERN WebEOS or GitLab Pages? While anything is blind, it must be restricted by CERN SSO.
  - (b) *LaTeX*: a write-up with the DAG and the plots (`analysis-writeup-builder`).

    Ask: Overleaf (through its git bridge) or a local `.tex` file?
  - (c) *Markdown*: one page per slice under `docs/pipeline/`, with a Mermaid DAG and relative links to the plots.

**Recap.** Show the answers as a short table and the plan below, then ask: "Go?"

## After "go"

1. **Index:** `python3 .dali/bin/index_code.py <every code folder and Snakefile> -o state/code_graph.json`, then
   `python3 .dali/bin/index_code.py check state/code_graph.json`.
2. **Membrane:** write the Q3 entries into `.dali/membrane/protected-results.txt` (show me the diff). Then prove
   each one: `python3 .dali/membrane/bin/membrane_check.py --workspace . <path>` for every protected file (and one
   file per folder, year or run entry) must print `DENY ... protected ...`, even though the default allowlist
   approves `*.md`/`*.json`. Show me those lines. Then run the self-test with a clean home, so no account-local state
   interferes: `HOME=$(mktemp -d) python3 .dali/membrane/tests/selftest.py` (all checks pass, ~20-30 s).
3. **RAG** (Q1 b): load `build-rag` and build the brain from the given paths. Report the number of documents and chunks.
4. **Analysis track** (Q2, if chosen): load `analysis-chain`, write `chain.json` from the Snakefile and the
   documents (slices with configs, steps with gates, inputs with origin, decisions with rationale), run
   `python3 CC check chain.json --repo .` (`CC` is the `chain_check` path from `.dali/install.json`) and show me the
   problems as a list of proposed board tasks, one per step and slice, each naming its skill. Change nothing in the
   pipeline before I approve a task. With `batch-jobs`, run its `preflight.py` and show the result.
5. **DAG** (with the Q2 snakemake, written `SM` below):
   - If there is no Snakefile, run claims → reconcile, then **stop for my approval**, then build.
   - Dry run first and show me the plan: `SM -s <Snakefile> -n`.
   - Run for real only after I say go: `SM -s <Snakefile> --cores N` (N: ask, default 1 on a shared login node).
   - Never print the content of a protected output while the run reports progress.
6. **Tracking.** First, for every option, write `site.yaml` at the repository root (`pipeline-dag-site` format):
   one tab per Q3 slice; `blind: true` on every tab that has Q3 entries; `blinding.hidden_keys` listing the JSON keys
   of the protected results (take the key names from the code that writes them, never from the files); and
   `protected_files:` repeating the Q3 file entries. `dag_site.py` also reads `.dali/membrane/protected-results.txt`
   itself and never lists, links, copies or opens a protected file. `DS` below is the `dag_site` path from
   `.dali/install.json` (e.g. `.claude/skills/pipeline-dag-site/dag_site.py`); `WT` is its `walkthrough` path.
   - **Q4 a:** DAG site (or both): load `pipeline-dag-site`; `python3 DS --config site.yaml --out <site dir> --snakemake "SM"`.
     Walkthrough (or both): load `pipeline-walkthrough`, write `page.yaml` (result, factors and formula read from
     the code that writes the result; the same blinding keys and protected files as `site.yaml`), then
     `python3 WT --config page.yaml --out <site dir>/walkthrough --snakemake "SM"`. Give
     step-by-step publishing instructions for the chosen host: for WebEOS, the site creation form and the EOS path
     (skill section 3b); for GitLab Pages, the `.gitlab-ci.yml` job and the SSO access setting (section 3).
   - **Q4 b:** load `analysis-writeup-builder` and build the document in the chosen target, with the DAG and plots
     taken from the same `site.yaml` (protected files excluded).
   - **Q4 c:** `python3 DS --config site.yaml --out docs/pipeline --format markdown --snakemake "SM"`, then show me the
     status line of each tab and ask whether to commit `docs/pipeline/` and `site.yaml` (they are meant to be
     committed: the pages link the plots by relative path).
   - In every format, blind values never appear. Check without printing them: `grep -c` for the protected file names
     in the output must give 0.
7. **Finish:** show what was installed: run `NO_COLOR=1 python3 .dali/bin/banner.py` and paste its plain summary
   (your tool output is not a terminal, so the coloured panda would arrive as escape codes); tell me that
   `FORCE_COLOR=1 python3 .dali/bin/banner.py` shows the full banner in my own terminal. Both read
   `.dali/install.json`. Then say where the tracking output is (a path or URL) and how to continue: `run <step>`,
   `status`, `report`. Also mention that the `pipeline-investigator` agent checks any table or plot and writes a
   notebook for investigating it.

## `state/setup.yaml`

Written as the interview goes; a later `setup` resumes from the first missing key.

```yaml
# DALI setup interview answers (schema 1). Keys:
#   mode:      lightweight | lightweight+rag                          (Q1)
#   rag_docs:  [paths]                       only for lightweight+rag  (Q1 b)
#   pipeline:  code: [folders], snakefile: path | null,
#              build_snakefile: bool, snakemake: command               (Q2)
#   analysis:  [analysis-chain, ntuple-slimming, bdt-selection, mass-fit, normalisation, batch-jobs] | []  (Q2)
#   batch:     condor | slurm | none                                  (Q2, with batch-jobs)
#   slices:    [names]                       one tab per slice          (Q3)
#   protected: [protected-results.txt entries, real syntax]            (Q3)
#   carriers:  {blind output: [confirmed upstream files]}              (Q3)
#   tracking:  website | latex | markdown                              (Q4)
#   website:   dag-site | walkthrough | both     only for tracking: website (Q4 a)
#   host:      webeos | gitlab-pages | overleaf | local-tex | null      (Q4)
#   go:        false until the user says go
#   done:      [index, membrane, rag, analysis, dag_dry_run, dag_run, tracking]  steps finished
schema: 1
mode: lightweight
pipeline:
  code: [src/]
  snakefile: workflow/Snakefile
  build_snakefile: false
  snakemake: snakemake
analysis: []
slices: [toy]
protected: ["root: out", "glob: out/summary.md", "glob: out/sel.json"]
carriers:
  out/summary.md: [out/sel.json]
tracking: markdown
host: null
go: true
done: [index, membrane, dag_dry_run, dag_run, tracking]
```
