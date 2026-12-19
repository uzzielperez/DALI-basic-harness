---
name: ntuple-slimming
description: Slims large ntuples (ROOT trees) for an analysis - reads only the needed tree and branches, applies the identical pre-selection to data and simulation from one shared spec, estimates the output size and CPU time from one file before running, checks the destination and the quota, splits the inputs into chunked jobs with a limited number of parallel xrootd readers, writes to large storage (not the home area) and leaves a manifest per output (input list, tree, branches, cut, spec hash, sha256). Scripts: slim_plan.py (estimate, chunks, compare manifests) and an uproot-based slim.py. Use for "slim the ntuples", "skim", "reduce the tuples", "pre-selection", "how big will the output be", "which branches do we need".
---

# Ntuple slimming

The first heavy step of an analysis chain (see `analysis-chain`): turn large centrally produced ntuples
into small files with only what the analysis reads. Most slimming disasters are avoidable: a full home
quota, a storage system flooded by hundreds of readers, data and simulation selected differently, or an
output nobody can trace back to its inputs. Generic: the workspace supplies the spec.

Files: `scripts/slim.py` (the slimmer: uproot for ROOT, numpy-only `.npz` for toys), `scripts/slim_plan.py`
(estimate, chunks, compare), `agent.md`, `tests/test_slimming.py` (made-up toys; the ROOT test is skipped
without uproot).

## 0. Hard rules

1. **One spec for data and simulation.** Tree, branches and pre-cut live in one JSON file used by every
   sample. Each manifest records `spec_sha256`; `slim_plan.py compare data.manifest.json mc.manifest.json`
   must pass before any efficiency is taken from the slimmed simulation. A cut that must differ (e.g. a
   truth match) is applied later, in its own rule, never hidden in the slim.
2. **Read only what is needed.** Name the tree and the branches; branches used only by the cut are read and
   dropped. Never read `*` from a large tree.
3. **Estimate before running.** Slim ONE representative file with `--measure`, then
   `slim_plan.py estimate`. Report input size, estimated output (with a 30 % margin) and CPU hours.
4. **Check the destination and the quota.** Outputs go to large storage (project or EOS space), never the
   home area; `estimate` refuses a home or AFS user destination. On EOS `df` does not show the quota: take
   the free bytes from `eos quota` and pass `--free-bytes`. More than 80 % of the free space: stop and ask.
5. **Chunked jobs, few readers.** Split the input list with `slim_plan.py chunks` (bounded input per job),
   run them as batch jobs (`batch-jobs`), and limit concurrency: a few parallel xrootd readers per job and
   a cap on running jobs. If a storage path hangs, stop (the EOS circuit breaker in `batch-jobs`).
6. **A manifest for every output**: inputs, input bytes, tree, branches, cut, spec hash, events in/out,
   output size and sha256. Downstream rules declare the manifest as input, so provenance is in the DAG.
7. **Do not read data files to decide what to keep.** Decide branches from the analysis code (what the
   later steps read), not by browsing tuples.

## 1. Spec

```json
{"tree": "DecayTree",
 "branches": ["B_M", "B_PT", "B_ETA", "eventNumber", "runNumber", "nPVs"],
 "cut": "(B_PT > 2000) & (abs(B_ETA) < 4.5)",
 "step_size": "200 MB"}
```

Cut grammar: comparisons joined with `&`, `|`, `~` (numexpr style), arithmetic, and
`abs sqrt log log10 exp min max where`. Anything else (attributes, `and`/`or`, other calls) is refused, so a
spec cannot run code. Keep `eventNumber` (BDT folds) and whatever the efficiency and correction steps need.

## 2. Workflow

```bash
python3 scripts/slim.py --spec slim.json --inputs one_file.txt --out $BIG/slim/probe.root --measure > one.json
python3 scripts/slim_plan.py estimate --inputs all.txt --measured one.json --dest $BIG/slim --free-bytes N
python3 scripts/slim_plan.py chunks --inputs all.txt --max-gb-per-job 20 --out-dir chunks/
# one batch job per chunk (batch-jobs), each:
python3 scripts/slim.py --spec slim.json --inputs chunks/chunk_007.txt --out $BIG/slim/data_007.root
python3 scripts/slim_plan.py compare $BIG/slim/data_000.root.manifest.json $BIG/slim/mc_000.root.manifest.json
```

As Snakemake rules: one rule with a `{chunk}` wildcard, the spec as an input (so a spec change re-runs the
slim), the manifest as an output, and a merge or `hadd` rule afterwards that keeps the manifests.

## 3. Test

```bash
python3 skills/ntuple-slimming/tests/test_slimming.py
```

## 4. Report

Spec path and hash, input size and number of files, estimate vs. actual output size, events in/out per
sample, chunks and jobs, destination, and the result of `compare` for data vs. simulation.
