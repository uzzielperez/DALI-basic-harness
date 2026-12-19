# DALI setup interview

The `setup` step of the `dali` skill and the easy-setup prompt both run this interview. Keep them in step: the home
page and `docs/SETUP.md` embed this text, and `skills/dali/tests/test_setup_interview.py` checks that they match.

## Rules for the agent

- Ask **one question at a time** and wait for the answer. Offer the default in brackets; an empty answer or "ok" takes
  the default.
- Detect before asking. Look at the repository (code folders, `Snakefile`/`*.smk`, `docs/`, papers, CI files) and
  propose what you found. Ask only what you cannot see.
- Never read data files (ROOT, parquet, HDF5, tuples). Read code and docs only.
- Record every answer in `state/setup.yaml` as you go, so an interrupted setup resumes where it stopped.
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
  - Is there a Snakefile already? If not, DALI builds one from your code and notes:
    claims → reconcile (you approve) → build.

**Q3. Slices and blinding.**
  - How is the analysis split: per year, per configuration, or a single slice? Each slice becomes one tab or section.
  - Are any results unpublished or blind? If yes, list them (years, run ids or output folders). They go into
    `.dali/membrane/protected-results.txt`, so no agent and no page ever shows their values. [default: none]

**Q4. How to track the DAG and its results.**
  - (a) *Website* [default]: a clickable per-slice pipeline site (`pipeline-dag-site`).

    Ask: CERN WebEOS or GitLab Pages? While anything is blind, it must be restricted by CERN SSO.
  - (b) *LaTeX*: a write-up with the DAG and the plots (`analysis-writeup-builder`).

    Ask: Overleaf (through its git bridge) or a local `.tex` file?
  - (c) *Markdown*: one page per slice under `docs/pipeline/`, with a Mermaid DAG and relative links to the plots.

**Recap.** Show the answers as a short table and the plan below, then ask: "Go?"

## After "go"

1. **Index:** `python3 .dali/bin/index_code.py <every code folder and Snakefile> -o state/code_graph.json`, then
   `python3 .dali/bin/index_code.py check state/code_graph.json`.
2. **Membrane:** write the Q3 entries into `.dali/membrane/protected-results.txt` (show me the diff), then run
   `python3 .dali/membrane/tests/selftest.py`.
3. **RAG** (Q1 b): load `build-rag` and build the brain from the given paths. Report the number of documents and chunks.
4. **DAG:**
   - If there is no Snakefile, run claims → reconcile, then **stop for my approval**, then build.
   - Run `snakemake -n` first and show me the plan.
   - Run for real only after I say go.
5. **Tracking:**
   - **Q4 a:** load `pipeline-dag-site` and write `site.yaml` with one tab per slice, blind keys marked. Build with
     `dag_site.py`. Give step-by-step publishing instructions for the chosen host: for WebEOS, the site creation form
     and the EOS path; for GitLab Pages, the `.gitlab-ci.yml` job and the SSO access setting.
   - **Q4 b:** load `analysis-writeup-builder` and build the document in the chosen target.
   - **Q4 c:** `python3 <skills dir>/pipeline-dag-site/dag_site.py --config site.yaml --out docs/pipeline --format markdown`.
   - In every format, blind values never appear.
6. **Finish:** show what was installed (the install banner), where the tracking output is (a path or URL), and how to
   continue: `run <step>`, `status`, `report`. Also mention that the `pipeline-investigator` agent checks any table or
   plot and writes a notebook for investigating it.
