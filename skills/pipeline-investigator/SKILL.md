---
name: pipeline-investigator
description: Checks ONE table or plot of a pipeline-DAG site (a rule card, results-table row or inline plot built by pipeline-dag-site) against the Snakemake rule that produced it - freshness, reproducibility, fit health, sanity, gates, regression - and writes a ready-to-run Jupyter notebook (plus a percent-format .py twin) that loads the rule's exact inputs, rebuilds the item and exposes the knobs to investigate the issue. Use for "check this plot", "why does this table look wrong", "give me a notebook to investigate <rule/plot>", "reproduce this figure". Never edits the pipeline; respects the membrane for unpublished results.
---

# Pipeline investigator

Companion of `pipeline-dag-site`: that skill builds a per-slice (per year or
configuration) clickable pipeline site; this one takes **one item** from such a
site and returns a verdict plus a notebook to dig into it.

The full procedure (hard rules, the checks, the notebook layout, the report)
is the agent definition next to this file, `agent.md`. It is written once and
used two ways:

- **as a callable agent** (recommended, own context window): `install.sh`
  installs it as `pipeline-investigator` for Claude Code
  (`.claude/agents/pipeline-investigator.md`) and opencode
  (`.opencode/agent/pipeline-investigator.md`); launch it on the item;
- **inline, as a skill**: read `agent.md` next to this file and follow its
  *Hard rules* and *Steps* in the current session.

In short:

1. Do not change the pipeline (no edits, no reruns of pipeline rules).
2. Load `membrane` first for anything unpublished; protected notebooks blind
   by default and are left unrun for the human.
3. Explicit paths only on shared filesystems (AFS, EOS, CVMFS); scratch goes to
   `investigate/`.
4. Locate the rule -> check (freshness, reproducible, fit health, sanity,
   gates, regression) -> write `investigate/<rule>_<item>_<date>.ipynb` + `.py`
   twin -> test on a `SUBSET` if not protected, clear outputs -> report.
