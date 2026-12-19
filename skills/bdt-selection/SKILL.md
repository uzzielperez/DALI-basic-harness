---
name: bdt-selection
description: Builds and checks a multivariate (BDT) selection step - k-fold or A/B training with folds assigned by event number so no event is scored by a model that saw it, a re-scoring reproducibility check, a data/simulation comparison of the input variables, a working point optimised with a stated figure of merit (Punzi or S/sqrt(S+B)), the selection efficiency from simulation with its weights stated, and the data/simulation correction (preferred: a clean control channel and a double ratio; fallback: pass/fail fits in the signal region applied only when usable, else a pending systematic). Never retrains a shared model without its own task. Use for "BDT", "MVA selection", "k-fold", "working point", "figure of merit", "BDT efficiency", "data/MC correction of the BDT".
---

# BDT selection

One step of an analysis chain (see `analysis-chain`): a classifier that separates signal from background,
its working point, and an efficiency the normalisation can trust. Generic: any classifier with
`fit(X, y, w)` / `score(X)` plugs in (TMVA, XGBoost, scikit-learn through a small wrapper).

Files: `scripts/bdt_tools.py` (numpy/scipy; `python3 scripts/bdt_tools.py demo`), `agent.md`,
`tests/test_bdt.py` (made-up toys; the scikit-learn test is skipped when it is absent).

## 0. Hard rules

1. **No event is scored by a model that trained on it.** Folds come from the event number
   (`eventNumber % k`; k = 2 is the A/B split), the same rule for data and simulation and stable across
   reruns. `check_no_self_scoring` is a gate of the scoring rule.
2. **Re-scoring is reproducible.** Scoring the same events again (another job, another machine) gives the
   stored scores within a stated tolerance; the check is a gate. A model that cannot be re-scored is not
   used.
3. **Inputs are compared before training.** Each input variable, data (a background-subtracted signal or a
   control sample) against simulation with its correction weights: weighted KS distance per variable,
   flagged above a stated threshold. A flagged variable is corrected, dropped, or justified in writing.
4. **The working point has a stated figure of merit.** Punzi (`eff / (a/2 + sqrt(B))`, with `a` stated)
   when the signal yield is unknown or blind; `S / sqrt(S+B)` only with an expected signal yield whose
   source is cited. Background from sidebands scaled into the window, never from the blind signal region.
5. **The efficiency comes from simulation, with its weights stated** (`mc_efficiency(..., weight_names=[...])`;
   "none" is a statement too). The same weights are used in every ratio it enters.
6. **Data/simulation correction.**
   - Preferred: a **clean control channel** with the same topology and a double ratio
     `c = eps_data / eps_MC`. For a particle that is hard to tag, a substitute candidate built from a
     similar, abundant one (a "fake" of the hard particle) gives the control sample.
   - Fallback: **pass/fail fits in the signal region**, with a `usable` flag: both fits converged and
     gated, no yield at a range limit, relative error < 100 %.
   - Not usable: **do not apply** it; keep a systematic and mark it **pending**.
7. **A shared model is never retrained without its own task.** Other steps and slices depend on it;
   retraining changes their inputs. Propose a board task, with the reason and the affected steps.
8. Blind analyses: no signal-region data in training, optimisation or plots while blind (`membrane`).

## 1. Functions

| function | purpose |
|---|---|
| `assign_folds(eventNumber, k)` | folds from the event number |
| `train_kfold(X, y, eventNumber, k, make_model, w)` / `score_kfold(bundle, X, eventNumber)` | k models; each event scored by the model of its fold |
| `check_no_self_scoring`, `rescore_check` | gates 1 and 2 |
| `compare_inputs(data, mc, mc_weights)` | gate 3 |
| `optimise_wp(sig, bkg, fom, a, s_scale, b_scale)` | rule 4, returns the curve too (plot it) |
| `mc_efficiency(scores, cut, weights, weight_names)` | rule 5 |
| `double_ratio`, `passfail_efficiency`, `choose_correction` | rule 6 |
| `Fisher`, `sklearn_bdt()` | a toy classifier and an optional BDT |

## 2. As pipeline rules

`bdt_train` (writes the models and `train_folds`), `bdt_score` (one per sample and slice; gates 1-2),
`bdt_inputs_check` (gate 3, plots per variable), `bdt_wp` (figure of merit, curve plot, chosen cut),
`bdt_eff` (efficiency and weights) and `bdt_correction` (method, factor, `usable`, or pending systematic).
Each writes a JSON the next rule reads.

## 3. Test

```bash
python3 skills/bdt-selection/tests/test_bdt.py
python3 skills/bdt-selection/scripts/bdt_tools.py
```

## 4. Report

k and fold rule, classifier and inputs, flagged inputs and what was done, figure of merit and working
point, MC efficiency with its weights, correction method and factor (or "pending systematic" and why).
