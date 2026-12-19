---
name: analysis-chain
description: The umbrella skill for building a physics analysis as a Snakemake DAG - select, slim, BDT, mass fit, efficiencies and normalisation, result, systematics - with one config per slice (year, period or configuration), a gate file on every step that the next step reads, development in git worktrees, the provenance of every input recorded as "ours" or an external reference with a citation, and method choices decided from documents with the rationale recorded. Points to ntuple-slimming, bdt-selection, mass-fit, normalisation, batch-jobs, pipeline-dag-site and pipeline-walkthrough. Script chain_check.py checks the chain description, scaffolds the Snakefile and reads gates. Use for "build the analysis", "set up the analysis pipeline", "analysis chain", "replicate an analysis", "add a year/slice", "which step comes next".
---

# Analysis chain

An analysis is a DAG of steps that each turn files into files. Written as a Snakemake workflow, it can be
rerun, audited, split per slice and tracked on a page. This skill is the map; each step has its own skill.

```
select -> slim -> BDT -> mass fit -> efficiencies / normalisation -> result -> systematics
          ntuple-  bdt-    mass-fit   bdt-selection (efficiency,     normalisation   mass-fit (shape),
          slimming selection          corrections), normalisation                    alternative models
```

Every step runs as a batch job when it is heavy (`batch-jobs`); the status of the whole DAG per slice is a
site (`pipeline-dag-site`); the story of one result, factor by factor, is a page (`pipeline-walkthrough`).

Files: `scripts/chain_check.py` (check, scaffold, gate; stdlib), `example_chain.json` (a made-up chain to
copy), `agent.md`, `tests/test_chain.py`.

## 0. Hard rules

1. **The pipeline is the Snakemake DAG.** Every number in the result is produced by a rule from files; no
   number is typed into a later step, a note or a page. Hand-run scripts become rules before their
   outputs are used.
2. **One config per slice.** A slice (data-taking year, period, detector configuration) has its own config
   file; rules take `{slice}` as a wildcard and every output path contains it. Adding a slice is adding a
   config, not copying code. Slices never write into each other's folders.
3. **Gates on every step.** Each step writes a gate file (`{"pass": ..., "checks": [...]}`) and the next
   step reads it first and stops on a failure (`chain_check.py gate`). Fits, BDT checks, product checks
   and slimming manifests are all gates.
4. **Provenance of every input.** Each input is `ours` (produced by a step of this chain) or `external`
   (a cited reference: branching fractions, fragmentation fractions, published values). The result is
   ours; published values of the same quantity are references for comparison, never substituted.
5. **Decide method choices from documents.** When the chain needs a choice (a fit model, a figure of merit,
   a correction method), settle it from the analysis's own documents (notes, papers, earlier versions),
   record the choice, the rationale and the document, then tell the human what and why. Ask first only
   when the documents do not settle it.
6. **Develop in worktrees.** Changes to shared code are made in a git worktree on a branch, tested on a
   small slice or a toy, committed, then merged. Jobs run committed code only (`batch-jobs`). Parallel
   agents commit shared code before their jobs use it.
7. **Blind is blind.** Unpublished or blind results stay behind the `membrane`; gates report pass/fail,
   not blind values.

## 1. The chain as data

`chain.json` (or YAML) lists slices with their configs, steps in order with their kind and gate, inputs
with their origin, and decisions with rationale and documents. `chain_check.py check` finds: a step without
a gate, steps out of order, a gate path without `{slice}`, a slice without a config, an external input
without a citation, an "ours" input without a producing step, a decision without a rationale or document,
and a chain without a mass fit, normalisation or result step.

```bash
python3 scripts/chain_check.py check chain.json --repo .
python3 scripts/chain_check.py scaffold chain.json --out .      # Snakefile + config/<slice>.yaml skeleton
python3 scripts/chain_check.py gate out/2024a/fit/gate.json      # inside rules: stop on a failed gate
```

The scaffold writes one rule per step, each reading the previous gate, plus `all` and `all_<slice>`
targets; each rule body is a placeholder that fails until it is implemented.

## 2. Steps and their skills

| step | skill | gate (minimum) |
|---|---|---|
| select | (workspace) | input lists complete; trigger and pre-selection identical for data and simulation |
| slim | `ntuple-slimming` | manifest per output; data/simulation spec hash equal; size within estimate |
| BDT | `bdt-selection` | no self-scoring; re-scoring reproducible; inputs compared; working point and figure of merit stated |
| mass fit | `mass-fit` | status 0, covQual 3, no floating yield at a limit (boundary rule for backgrounds) |
| efficiencies | `bdt-selection`, `normalisation` | efficiencies from simulation with weights stated; corrections usable or pending |
| normalisation | `normalisation` | product of factors equals the pipeline result; external inputs cited |
| result | `pipeline-walkthrough` | per-slice results, combination, pending items listed |
| systematics | `mass-fit`, `normalisation` | resampled shapes, alternative models, correction systematics; none silently zero |
| batch | `batch-jobs` | `--allowed-rules`, dry-run guard, committed code |
| tracking | `pipeline-dag-site` | every rule's status per slice, blinding respected |

## 3. Working with the human

- The team board (e.g. `state/board.yaml`) holds one task per step and slice; the human aligns each
  task before expensive work (batch submissions, retraining a shared model, unblinding).
- Every decision gets its rationale on the result page (`pipeline-walkthrough` notes) and in `chain.json`.
- Report per slice: which steps passed their gates, which are pending, which decisions were made and why.

## 4. Test

```bash
python3 skills/analysis-chain/tests/test_chain.py
CHAIN_SNAKEMAKE="snakemake" python3 skills/analysis-chain/tests/test_chain.py   # also dry-runs the scaffold
```
