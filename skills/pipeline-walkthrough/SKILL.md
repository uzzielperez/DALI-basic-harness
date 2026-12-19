---
name: pipeline-walkthrough
description: Builds a step-by-step result page for any Snakemake analysis — the result with its uncertainties, a table of the factors of the final formula (each value ± error read from its output file, with source note and citation), the formula worked through with those values, how to run it from start to finish, one section per pipeline step in pipeline order (rule docstring, code linked to the repository, outputs, gates, every plot inline), the Snakemake rules list, the agent that runs it, open items, notes, a "what changed in this run" button and citations. Every number is read from output files; blind keys are never read and protected files are never listed, linked, copied or opened. HTML (self-contained, plots copied) or markdown. Use when the user says "result page", "walkthrough page", "step-by-step page", "show how the result is built", "page like the replication page", or wants the story of one result rather than the status of the pipeline (that is pipeline-dag-site).
---

# Pipeline walkthrough

A static page that tells the story of **one result** of a Snakemake analysis: what the result is, which
factors make it, where each factor comes from, and every step of the pipeline in order with its code and
plots. Generic: nothing analysis-specific lives in the skill; the workspace supplies a `page.yaml`.

Worked example (a published measurement, built by a project script that this skill generalises):
<https://lb2lg.web.cern.ch/docs/replicate_2016/index.html>.

Files next to this one: `walkthrough.py` (the builder; stdlib, PyYAML optional), `example_page.yaml` (a
config to copy), `agent.md` (a callable agent that drives this skill), `tests/` (a tiny synthetic workflow,
`tests/toy.py`, and the tests). The builder imports `../pipeline-dag-site/dag_site.py` for the Snakemake
`--summary`/`--rulegraph` parser (7.x and 8.x) and the protected-file rules: keep the two skills side by
side, or copy both files into the repository.

**Which skill?** `pipeline-dag-site` shows the *status* of the whole pipeline: a clickable DAG per slice, a
card per rule, blinding and unblinding conditions. `pipeline-walkthrough` tells the *result story*: factors,
formula, steps in order, plots inline. Use both together: the DAG site for tracking, the walkthrough for
readers who want to see how the number is made. They read the same Snakefile and honour the same
protected files.

## 0. Hard rules

1. **Every number is read from an output file.** `page.yaml` names files and keys (`file:`, `key:`,
   `error_key:`), never values; the builder refuses a `value:` in `result` or `factors`. The agent never
   types a number into the page, the config or the notes.
2. **The page is built by the pipeline, not by the agent.** Make `walkthrough.py` a Snakemake rule (or a
   script the human runs). The agent writes the config and checks the build on the synthetic workflow.
3. **Blind values are never read.** With `blinding.blind: true`, every key in `blinding.hidden_keys` (or a
   spec with `blind: true`) is shown as "blinded" and its file is not opened, in the result, the factors,
   the worked example, the gates and the "what changed" panel. Do not add code that reads them.
4. **Protected files are never listed, linked, copied or opened**: paths matched by
   `<repo>/.dali/membrane/protected-results.txt` (`glob:`, plain globs, `year:`, `run:`, `except:`) or by
   `protected_files:` in `page.yaml`. Steps say "N protected output(s), not listed" and "plot(s) protected,
   not shown". Rule source shown on the page may name such paths (it is code, not a value).
5. **In a membrane workspace** the built page of a blind analysis is itself a protected file: do not read
   it, and do not copy it elsewhere to read it. Verify on `tests/toy.py` and ask the human to look.
6. **Access.** A page with unpublished results goes only behind CERN SSO (GitLab Pages *Only project
   members*, or WebEOS restricted to an e-group), as in `pipeline-dag-site` sections 3 and 3b.
7. Nothing private (names of people, credentials, unpublished numbers) goes into the skill or examples.

## 1. Config (`page.yaml`)

All paths are relative to `--repo`. Keys use dots for nesting and integers for list indices (`n_sig.0`).
`example_page.yaml` is a complete, commented example for the toy workflow.

| key | what |
|---|---|
| `title`, `subtitle`, `about` | page title, top-bar text, markdown "About" section |
| `repo: {url, branch, style}` | code links: `<url>/-/blob/<commit>/<path>#L<a>-<b>` (GitLab) or `/blob/` (GitHub, auto-detected); the build commit when the file is committed and clean, else the branch |
| `snakefiles: [..]`, `targets`, `snakemake_args`, `vars` | the workflow; `include:` is followed; `vars` fills `{NAME}` in Snakefile paths that come from config |
| `result: {label, file, key, error_key \| errors, unit, note, format, digits}` | the headline; `errors: [{label, key, file?, headline: false?}]` are shown as ± parts |
| `run_info: [{label, file, key}]` | small facts about the run (freeze time, run commit) |
| `factors: [{label, symbol, file, key, error_key, source_note, citation, step, kind, power}]` | the factors of the final formula, in order; `power: -1` divides; `kind: fit\|sim\|ext` colours the card; `step:` links to that rule's section |
| `formula: {latex \| text \| html, combine: product, compare_to: {file, key}, tolerance, explain}` | the formula, drawn as HTML (`\frac`, sub/superscripts, Greek, `\mathcal{B}`); with `product` the running product line by line, compared with the result (or `compare_to`), a warning when they differ |
| `steps: auto \| {exclude, titles, text, plots, gates} \| [explicit steps]` | auto: one section per rule in pipeline order (`snakemake --rulegraph`, ties by Snakefile order); explicit: `[{rule?, title, text, code, outputs, plots, gates}]` |
| gates | `{file: gates.json}` (a dict name → status/detail/value, or a list of them) or `[{label, file, key, min, max, expect}]` |
| `run_commands: [{label, cmd}]`, `agent: {name, file, ask, text}` | the "run it from start to finish" box and the agent section (its definition file rendered) |
| `open_items: FILE.md`, `notes: [..]`, `citations: [{id, text, url}]` | `- [x]`/`[~]`/`[?]`/`[ ]`/`[-]` lines become a status table; factors cite by `id` |
| `blinding: {blind, hidden_keys, blind_text}`, `protected_files: [..]` | rules 3 and 4 |
| `what_changed: {previous_dir, current_dir \| git_ref, label, code_paths, extra}` | the header button and panel: result, errors and factors of this run against the same files under a previous run folder, or at a git ref (then the commits since are listed) |
| `slices: [{id, label, vars, snakemake_args, blind}]` | optional: one page per slice (`{slice}` is replaced in every path) plus an index |
| `max_code_lines` | scripts longer than this (default 400) are linked, not embedded |

Plots of a step: the image outputs of its rule (`.png .svg .jpg .gif .webp`, also inside directory outputs),
then the globs in `steps.plots[rule]`. A plot is shown once, in the first step (pipeline order) that claims it.
PDFs are listed as outputs only.

## 2. Build

```bash
python3 walkthrough.py --config page.yaml --out docs/walkthrough --repo . --snakemake "snakemake"
python3 walkthrough.py --config page.yaml --out docs/walkthrough --repo . --format markdown   # README.md, plots linked
```

- `--snakemake CMD`: the snakemake to query (`--rulegraph` for the order, `--summary` for outputs and
  status; both dry runs, nothing is executed). Use the one that runs the pipeline. If the query fails the
  builder reads the Snakefile text instead and says so on the page; `--no-snakemake` forces that.
- HTML: one self-contained `index.html` (inline CSS, a small script for the plot viewer) plus `plots/`.
  Markdown: `README.md` with images linked by relative path into the repository (nothing copied).
- As a pipeline rule:

```python
rule walkthrough:
    input: "page.yaml", "out/result.json"
    output: "docs/walkthrough/index.html"
    shell: "python3 scripts/walkthrough.py --config page.yaml --out docs/walkthrough --repo ."
```

## 3. Publish

Same hosts and access rules as `pipeline-dag-site` (section 3: GitLab Pages behind SSO; section 3b: CERN
WebEOS). Published results may go on a public site; anything unpublished only behind SSO.

## 4. Test without real numbers

```bash
python3 tests/test_walkthrough.py                                   # snakemake stubbed
WALKTHROUGH_SNAKEMAKE="python3 -m snakemake" python3 tests/test_walkthrough.py   # also with a real snakemake
python3 tests/toy.py /tmp/toy --run && python3 walkthrough.py --config example_page.yaml --repo /tmp/toy --out /tmp/toy-site
```
The tests check the sections, numbers read from files, pipeline order of steps and plots, code links,
gates, the "what changed" diff, slices, markdown, that blind keys are never read, that protected files
never appear, and that a typed-in value is refused.

## 5. Report

Tell the human: the config path, the built folder, which values are blinded or protected, how the page is
rebuilt (the rule), where it is published and who can open it.
