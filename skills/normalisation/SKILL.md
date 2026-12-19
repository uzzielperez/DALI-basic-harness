---
name: normalisation
description: Turns yields into a physics result by normalising to a reference channel - the ratio formula written once, the efficiency ratio from simulation, external inputs (branching fractions, fragmentation fractions) with citations, uncertainties split into statistical, uncorrelated and correlated parts, a product check against the number the pipeline wrote, per slice first and then combined with the correlated parts kept correlated (BLUE). Script norm.py. Use for "normalisation", "branching fraction from the ratio", "efficiency ratio", "external inputs", "combine the years", "uncertainty budget", "does the product match the result".
---

# Normalisation

The last physics step of an analysis chain (see `analysis-chain`): measure a ratio to a well-known
reference channel, so that most systematic effects cancel, and multiply by the external inputs.
Generic: the workspace supplies the formula and where each factor is written.

Files: `scripts/norm.py` (numpy; reads a JSON or YAML config), `example_norm.json` (a config to copy, with
placeholder citations), `agent.md`, `tests/test_norm.py` (a made-up toy workspace).

## 0. Hard rules

1. **Write the formula once**, in the config and on the result page, e.g.
   `B(sig) = B(norm) * [N(sig)/N(norm)] * [eps(norm)/eps(sig)] * [f(norm)/f(sig)]`. Every factor is a
   line in the config with its power (+1 or -1).
2. **Pipeline numbers are read from files** (`file`, `key`, `err_key`); `norm.py` refuses a typed value
   for any factor that is not external.
3. **External inputs carry a citation** (review or paper, year, the exact quantity). No citation, no
   number. They are marked `correlated: true`: the same value enters every slice.
4. **The efficiency ratio comes from simulation**, both channels with the same weights and the same
   selection steps; data/simulation corrections enter as separate factors with their own uncertainties
   (see `bdt-selection` for the correction rules). Prefer the ratio to two separate efficiencies so
   common effects cancel, and state which ones do.
5. **Classify every uncertainty**: statistical (fit yields), uncorrelated systematic (per-slice), or
   correlated (external inputs, shared corrections, shared simulation). A systematic that is not ready is
   listed as `pending`, never silently zero; the result is labelled as missing it.
6. **Product check.** The product of the factors must reproduce the number the pipeline wrote (`check`,
   relative tolerance); a mismatch is a FAIL (exit 4) and means the pipeline and the formula disagree.
7. **Per slice, then combined.** Each slice is computed and checked on its own; the combination is a BLUE
   average with the correlated parts fully correlated, and the weights are reported.
8. **Ours vs. reference.** The result is the value our own chain computes. Published or external values of
   the same quantity are shown as a reference for comparison, never substituted.
9. Blind analyses: run the chain without printing the signal yield or the result (`membrane`); the
   product check still runs and reports pass or fail only.

## 1. Config

See `example_norm.json` and the docstring of `norm.py`: `quantity`, `formula`, `factors`
(`name, kind: fit|eff|ext|corr, file, key, err_key, power, stat, correlated, citation`), `systematics`
(`name, file+key` or `rel`, `correlated`, or `pending: true`), `slices`, `check`.
`{slice}` in a path is replaced by the slice name.

## 2. Run

```bash
python3 scripts/norm.py --config norm.json --repo . --out out/norm/result.json
```

Prints the formula, each slice with its statistical, uncorrelated and correlated relative uncertainties,
the product check and pending items, then the combination. As a Snakemake rule, its inputs are every
factor file, so a changed yield or efficiency re-runs the normalisation; `pipeline-walkthrough` renders the
factor table and the worked formula from the same files.

## 3. Test

```bash
python3 skills/normalisation/tests/test_norm.py
```

## 4. Report

The formula, the factor table (value, uncertainty, source file or citation), per-slice results with the
uncertainty split, the product check, pending systematics, the combination and its weights.
