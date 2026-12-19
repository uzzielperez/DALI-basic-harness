---
name: pipeline-dag-site
description: Builds a tabbed, clickable pipeline-DAG website from Snakemake workflows — one tab per configuration (e.g. per data-taking year plus a combination), each with the rule graph as an SVG whose boxes link to a card per rule (docstring, outputs and their status from `snakemake --summary`, plots inline), a results table read from JSON outputs, an optional embedded hand-written report, and for blind analyses the blinding status plus the unblinding trigger and preconditions. Blind values are never read by the builder. Publishes to GitLab Pages or CERN WebEOS restricted by CERN SSO, or writes plain markdown (`--format markdown`) with relative links to the plots. Use when the user says "DAG site", "pipeline website", "trackable DAG", "per-year tabs", "GitLab Pages behind SSO", "show the pipeline status", or wants a per-slice status site of the pipeline (for a step-by-step result page use pipeline-walkthrough).
---

# Pipeline DAG site

Turns one or more Snakemake workflows into a static website that anyone on the project can open to see
**what the pipeline is, what has run, and what it produced** — per tab (year, configuration, combination).
Generic: nothing analysis-specific lives in the skill; the workspace supplies a `site.yaml`.

Files next to this one: `dag_site.py` (the builder), `example_site.yaml` (a config to copy),
`agent.md` (a callable agent that drives this skill). Its companion, `pipeline-investigator`, takes one
table or plot of such a site and writes a notebook to investigate it.

Typical use: one slice per tab, i.e. per data-taking year or per configuration, plus a combination tab.

**For a step-by-step result page** (the result, the factors of its formula with their sources, the formula
worked through, one section per step with code and every plot inline) use the companion skill
`pipeline-walkthrough`. Both read the same Snakefile and honour the same protected files, and they are
meant to be used together: this DAG site for the status of the pipeline, the walkthrough for the story of
the result. Its worked example is <https://lb2lg.web.cern.ch/docs/replicate_2016/index.html>.

## 0. Hard rules

1. **The page is built by the pipeline, not by the agent.** Run `dag_site.py` as a pipeline step (a
   Snakemake rule or a script the human runs). The agent writes the config and the builder, never the
   numbers into the page.
2. **Blind values are never read.** For a tab with `blind: true`, every result whose key is in
   `blinding.hidden_keys` (or has `blind: true`) is shown as "blinded" and its file is not opened. Do not
   add code that reads them "just to check".
3. **In a membrane workspace** the built page of a blind analysis is itself a protected file. Do not read
   it, script around the gate to inspect it, or copy it elsewhere to read it. Verify the builder on a
   synthetic workflow instead (section 4), and ask the human to look at the real page.
4. **Access.** A site with unpublished results goes only to GitLab Pages with access control set to
   *Only project members* — never to a public web site. The human sets that in GitLab before the first
   deploy (section 3).
5. Nothing private (names of people, credentials, unpublished numbers) goes into the skill or examples.

## 1. Config (`site.yaml`)

```yaml
title: "My analysis: pipeline DAG"
subtitle: "..."
access_note: "Project members only (GitLab Pages, CERN SSO)."
blinding:
  hidden_keys: [br, n_sig]          # JSON keys never read on blind tabs
  blind_text: "What is hidden and why."
  unblinding:
    trigger: "Who approves unblinding and how (e.g. review committee sign-off on a frozen git tag)."
    preconditions:                   # status: open | partial | done | advisory
      - {name: "Review sign-off", status: open, text: "...", note: "..."}
protected_files: [out/summary.md]    # never listed, linked or opened (plus .dali/membrane/protected-results.txt)
tabs:
  - id: "2017"                       # anchor; also the folder for copied plots/embeds
    label: "2017"
    blind: true                      # hide hidden_keys on this tab
    planned: false                   # true: draw the DAG with every rule 'planned' (no status query)
    snakefile: workflow/Snakefile    # relative to --repo
    targets: [all]                   # optional, default [all]
    snakemake_args: [--config, year=2017]   # optional (per-tab configuration)
    dag_title: "Pipeline DAG"
    intro: "HTML shown at the top of the tab"
    embed: docs/report_2017          # optional: a folder with index.html, copied and shown in an iframe
    results:
      - {label: "N_norm", file: out/2017/result.json, key: n_norm.0, err: n_norm.1, digits: 4}
    plots: {fit: [out/2017/plots/fit.png]}   # rule -> plots shown inline on its card
    notes: ["HTML note"]
```

Keys in `results` use dots for nesting and integers for list indices (`n_sig.0`).

## 2. Build

```bash
python3 dag_site.py --config site.yaml --out site/ --repo .
```
Needs Python 3 with PyYAML, Snakemake importable as `python3 -m snakemake`, and graphviz `dot`. It runs
`snakemake --rulegraph` and `--summary` (dry runs; nothing is executed). Status colours: done (all outputs
up to date), partial, stale (an update is pending), missing, planned. Prefer a pipeline rule, e.g.

```python
rule site:
    input: "site.yaml", expand("out/{y}/result.json", y=YEARS)
    output: "docs/site/index.html"
    shell: "python3 scripts/dag_site.py --config site.yaml --out docs/site --repo ."
```

### Markdown instead of a website (`--format markdown`)

```bash
python3 dag_site.py --config site.yaml --out docs/pipeline --repo . --format markdown
```
Writes `docs/pipeline/README.md` (one row per tab), `docs/pipeline/<tab>.md` (the DAG as a Mermaid
diagram, which GitLab and GitHub render, the results table, one section per rule with its outputs and
status, and its plots as images linked by **relative path into the repository**: nothing is copied) and
`docs/pipeline/unblinding.md`. Same config, same blinding rule: a hidden key on a blind tab is written as
**blinded** and its file is never opened. Graphviz is not needed for this format. Tests:
`python3 tests/test_markdown_export.py` (Snakemake is stubbed).

### Which snakemake, and protected files

- `--snakemake CMD` selects the snakemake that is queried (`--rulegraph`, `--summary`); default `snakemake` on the
  PATH, else `python3 -m snakemake`. Use the same one that runs the pipeline. Snakemake 7 and 8 are both supported
  (the `--summary` table is read by its header). A rule without outputs (`all`) shows the worst status of its inputs.
- Paths matched by `<repo>/.dali/membrane/protected-results.txt` (`glob:`/plain globs, `year:`, `run:`, `except:`) or
  listed under `protected_files:` in `site.yaml` are never listed, linked, copied or opened, in either format: result
  rows show "protected", rule cards say "N protected output(s), not listed", plots say "plot protected, not shown".

## 3. Publish on GitLab Pages behind SSO (project members only)

1. **The human, once:** GitLab project → *Settings → General → Visibility, project features,
   permissions* → *Pages* → **Only project members**. Save. (On CERN GitLab, login is CERN SSO.)
   Do this **before** the first deploy of anything unpublished.
2. Add to `.gitlab-ci.yml` (in the `pages` job, after `public/` is created):
   `[ -d docs/site ] && cp -r docs/site public/site || true`. Pages deploy from the default branch.
3. Commit the built `docs/site/` (CI runners usually cannot read the analysis' EOS outputs, so the
   site is built where the outputs are and committed), merge to the default branch, and the human checks
   *Deploy → Pages* for the URL and opens it logged in and logged out (logged out must be refused).

## 3b. Publish on CERN WebEOS (alternative to GitLab Pages)

1. **Folder.** Pick an EOS folder for the site, e.g. `/eos/user/<u>/<username>/www/<site>/` or a project
   space. Build into it: `python3 dag_site.py --config site.yaml --out <that folder>/pipeline --repo .`
   (or build locally and copy the folder).
2. **The human, once:** in the CERN Web Services portal create a new site of type *EOS folder*, give the
   site name and the folder path. Give the WebEOS service read access to the folder (in CERNBox share it
   with the `a:wwweos` account as viewer), as the portal's instructions say.
3. **Access control:** for unpublished results, restrict the site in the portal (*Authorization*) to an
   e-group or a list of people before the first copy; check logged out that access is refused. Public
   access only for published results.
4. Rebuild after every pipeline run (make the build a Snakemake rule); the site serves the new files
   at once, with no CI step.

## 4. Test the builder without seeing real numbers

Make a throw-away workflow with a fake `result.json` holding a planted value, one blind and one open tab,
build it, and assert that the planted value appears only on the open tab and that the SVG links to the
rule cards. A ten-line Snakefile is enough.

## 5. Report

Tell the human: the config path, the built folder (or `docs/pipeline/` for markdown), which tabs are blind and what they hide, the CI change,
whether Pages access control is confirmed, and the URL once deployed.
