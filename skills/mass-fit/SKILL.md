---
name: mass-fit
description: Builds, runs and gates extended unbinned mass fits (double-sided Crystal Ball signal, exponential combinatorial, peaking and partially reconstructed backgrounds as templates from simulation), with tails fixed from MC and their covariance stored, fallback start values, and gates that fail any floating yield at a range limit even when the fit reports status 0 / covQual 3. Shape systematics by resampling the fixed parameters from the MC covariance. numpy/scipy script with a RooFit adapter. Use when a pipeline step fits a mass distribution, when a yield looks capped or a fit "converged" suspiciously, or for "mass fit", "yield extraction", "fit model", "shape systematic", "fit gate".
---

# Mass fit

One step of an analysis chain (see `analysis-chain`): extract yields from a mass distribution with a
model whose shapes come from simulation, and prove the fit is healthy before anything downstream uses it.
Generic: the workspace supplies the model; the skill supplies the building blocks, the gates and the
shape systematic.

Files: `scripts/massfit.py` (numpy + scipy; `python3 scripts/massfit.py demo` runs a toy), `agent.md`
(a callable agent), `tests/test_massfit.py` (made-up toys; a ROOT test is skipped when ROOT is absent).

## 0. Hard rules

1. **Every fit is gated, and the gate is a file the next step reads.** Write `status`, `cov_qual`, the
   list of parameters at a limit and the verdict next to the yields. Downstream rules refuse a failed gate.
2. **status 0 and covQual 3 are necessary, not sufficient.** A minimiser can report a converged fit with an
   accurate covariance while a yield sits at a hard-coded cap. **Any floating yield at a range limit is a
   FAIL.**
3. **Yield ranges are derived from the sample size, never typed in.** `yield_range(N)` gives
   `[0, N + 5 sqrt(N) + 10]` (or a symmetric negative lower limit for a signal yield that may fluctuate below
   zero). A yield whose upper limit is below the number of events in the fit range fails the gate.
4. **Boundary rule.** A *background* yield at its physical zero lower bound, with status 0, passes with a
   note (a background that is absent is a valid answer). **Any other parameter at a limit fails**: a signal
   yield at zero, a width at its floor, a tail at its ceiling.
5. **Tails come from simulation.** Fit the signal MC once, store the values **and the covariance** next to
   the MC sample, and fix them in the data fit. Do not free parameters the data cannot constrain.
6. **Systematics resample, they do not free.** The shape systematic resamples the fixed parameters from the
   stored covariance (below). Alternative models (another background shape, a different template) are
   reported as their own systematic; fits with extra free parameters are cross-checks only, never the
   nominal or the systematic.
7. **Fallback start values only change where the minimiser starts**, never the model, the ranges or the
   fixed parameters. Record which start was kept.
8. **Blind analyses**: in a signal region that is blind, fit and gate without printing the yield; the gate
   file carries status, cov_qual and at-limit flags, not values (see the `membrane` skill).

## 1. Building blocks (`massfit.py`)

| block | use |
|---|---|
| `dscb(name, lo, hi, mu, sigma, aL, nL, aR, nR)` | signal and normalisation peaks: Gaussian core, power-law tails both sides |
| `expo(name, lo, hi, c)` | combinatorial background |
| `template(name, lo, hi, mc_sample, weights)` | peaking or partially reconstructed backgrounds: a smoothed shape from simulation, fixed |
| `Param(name, value, lo, hi, fixed, kind)` | `kind`: `shape`, `yield`, `bkg_yield` (the boundary rule applies to `bkg_yield` only) |
| `yield_range(N, allow_negative)` | yield limits from the sample size |
| `fit(model, x, starts=[(label, {...}), ...])` | extended unbinned likelihood; the model's values first, then each fallback start until status 0 and covQual 3; the best attempt is kept and all attempts are recorded |
| `gate(result, params, n_events)` | the gates of section 0 |
| `gate_from_roofit(RooFitResult, kinds)` | the same gates for RooFit (zfit: build the same dict from its result) |
| `fit_shape_to_mc(sample, lo, hi)` | DSCB tails from MC, with covariance, for storing |
| `shape_systematic(model, x, fixed, mean, cov, poi, n)` | section 2 |

Peaking backgrounds with a known rate are constrained (fixed or Gaussian-constrained yield from their
expected number), not floated free. Their expected number comes from a cited branching fraction and an MC
efficiency, recorded as in `normalisation`.

## 2. Shape systematic by resampling

1. Draw the fixed shape parameters from a multivariate Gaussian with the stored MC mean and covariance.
2. Redraw unphysical draws (n ≤ 1, a ≤ 0, sigma ≤ 0, or a custom `physical()`); count the redraws.
3. Refit the data N times (N ≥ 100 for the final number; fewer for a check), each from the nominal minimum.
4. Refits that fail the gate are dropped and **counted**; report the count.
5. Statistic: `max(|16th|, |84th| percentile)` of the relative shifts of the parameter of interest.

## 3. As a pipeline rule

```python
rule massfit:
    input:  data="out/{slice}/slim/data.root", tails="out/{slice}/mc/tails.json"
    output: fit="out/{slice}/fit/fit.json", gate="out/{slice}/fit/gate.json", plot="out/{slice}/fit/fit.png"
    script: "scripts/fit.py"            # builds the model, calls fit() and gate(), writes both files
```

The next rule reads `gate.json` first and stops on `"pass": false`.

## 4. Test

```bash
python3 skills/mass-fit/tests/test_massfit.py
python3 skills/mass-fit/scripts/massfit.py demo            # passes
python3 skills/mass-fit/scripts/massfit.py demo --cap 300  # status 0, covQual 3, gate FAILS (yield at cap)
```

## 5. Report

Per fit: status, covQual, kept start, parameters at a limit (and boundary-rule notes), gate verdict, the
shape systematic with N used / failed / redrawn, and the alternative-model shifts. Values of blind yields
are not reported.
