#!/usr/bin/env python3
"""Tools for a multivariate (BDT) selection step: folds, scoring, checks, working point, efficiency, corrections.

numpy/scipy only. The classifier is pluggable: anything with fit(X, y, w) and score(X). A Fisher
discriminant (``Fisher``) is included so that the whole chain runs on toys; ``sklearn_bdt()`` returns a
gradient-boosted classifier when scikit-learn is installed. TMVA/XGBoost models fit the same interface
through a small wrapper.

    python3 bdt_tools.py demo        # toy: k-fold train, re-score check, input comparison, WP, efficiency
"""
from __future__ import annotations

import json
import math
import sys

import numpy as np

# ------------------------------------------------------------------ folds


def assign_folds(event_number, k: int) -> np.ndarray:
    """Fold of every event from its event number (deterministic, the same for data and MC, rerun-stable).
    k = 2 is the A/B split (even/odd)."""
    en = np.asarray(event_number).astype(np.int64)
    return np.abs(en) % k


class Fisher:
    """Linear Fisher discriminant: a tiny, deterministic stand-in classifier for toys and tests."""

    def fit(self, X, y, w=None):
        X, y = np.asarray(X, float), np.asarray(y, int)
        w = np.ones(len(y)) if w is None else np.asarray(w, float)
        m1 = np.average(X[y == 1], axis=0, weights=w[y == 1])
        m0 = np.average(X[y == 0], axis=0, weights=w[y == 0])
        S = np.cov(X[y == 1].T, aweights=w[y == 1]) + np.cov(X[y == 0].T, aweights=w[y == 0])
        self.coef = np.linalg.solve(np.atleast_2d(S) + 1e-9 * np.eye(X.shape[1]), m1 - m0)
        self.offset = -0.5 * float(self.coef @ (m1 + m0))
        return self

    def score(self, X):
        return 1.0 / (1.0 + np.exp(-(np.asarray(X, float) @ self.coef + self.offset)))


def sklearn_bdt(**kw):
    """Gradient-boosted trees from scikit-learn wrapped to fit(X, y, w) / score(X). ImportError if absent."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    class _BDT:
        def __init__(self):
            self.m = HistGradientBoostingClassifier(random_state=0, **kw)

        def fit(self, X, y, w=None):
            self.m.fit(X, y, sample_weight=w)
            return self

        def score(self, X):
            return self.m.predict_proba(X)[:, 1]
    return _BDT()


def train_kfold(X, y, event_number, k, make_model, w=None):
    """Train k models; model i never sees events of fold i. Returns {"k", "models", "train_folds"}."""
    f = assign_folds(event_number, k)
    models, train_folds = [], []
    for i in range(k):
        sel = f != i
        models.append(make_model().fit(np.asarray(X)[sel], np.asarray(y)[sel],
                                       None if w is None else np.asarray(w)[sel]))
        train_folds.append(sorted(set(range(k)) - {i}))
    return {"k": k, "models": models, "train_folds": train_folds}


def score_kfold(bundle, X, event_number):
    """Score every event with the model that did not train on its fold. Returns (scores, model index)."""
    f = assign_folds(event_number, bundle["k"])
    s = np.empty(len(f))
    for i, m in enumerate(bundle["models"]):
        sel = f == i
        if np.any(sel):
            s[sel] = m.score(np.asarray(X)[sel])
    return s, f


def check_no_self_scoring(bundle, event_number, model_index) -> bool:
    f = assign_folds(event_number, bundle["k"])
    return all(int(fi) not in bundle["train_folds"][int(mi)] for fi, mi in zip(f, model_index))


def rescore_check(scores_a, scores_b, tol=1e-6) -> dict:
    """Re-scoring reproducibility: the stored scores and a fresh scoring of the same events must agree."""
    a, b = np.asarray(scores_a, float), np.asarray(scores_b, float)
    if a.shape != b.shape:
        return {"pass": False, "detail": f"different lengths {a.shape} vs {b.shape}"}
    d = float(np.max(np.abs(a - b))) if len(a) else 0.0
    return {"pass": d <= tol, "max_abs_diff": d, "tol": tol}


# ------------------------------------------------------------------ data/MC input comparison


def weighted_ks(a, b, wa=None, wb=None) -> float:
    a, b = np.asarray(a, float), np.asarray(b, float)
    wa = np.ones(len(a)) if wa is None else np.asarray(wa, float)
    wb = np.ones(len(b)) if wb is None else np.asarray(wb, float)
    xs = np.sort(np.concatenate([a, b]))
    ia, ib = np.argsort(a), np.argsort(b)
    ca = np.concatenate([[0], np.cumsum(wa[ia])]) / wa.sum()
    cb = np.concatenate([[0], np.cumsum(wb[ib])]) / wb.sum()
    fa = ca[np.searchsorted(a[ia], xs, side="right")]
    fb = cb[np.searchsorted(b[ib], xs, side="right")]
    return float(np.max(np.abs(fa - fb)))


def compare_inputs(data: dict, mc: dict, mc_weights=None, data_weights=None, max_ks=0.05) -> dict:
    """Per input variable: weighted KS distance between data (e.g. sWeighted signal or a control sample)
    and simulation (with its correction weights). Variables above ``max_ks`` are flagged."""
    out = {}
    for k in data:
        ks = weighted_ks(data[k], mc[k], data_weights, mc_weights)
        out[k] = {"ks": round(ks, 4), "flag": ks > max_ks}
    return {"variables": out, "flagged": sorted(k for k, v in out.items() if v["flag"]), "max_ks": max_ks}


# ------------------------------------------------------------------ working point


def optimise_wp(sig_scores, bkg_scores, sig_w=None, bkg_w=None, fom="punzi", a=3.0, s_scale=1.0, b_scale=1.0,
                cuts=None) -> dict:
    """Scan cuts and maximise a stated figure of merit.

    fom = "s_sqrt_sb": S / sqrt(S + B)  (S = s_scale * eff_sig, needs an expected signal yield)
    fom = "punzi":     eff_sig / (a/2 + sqrt(B))  (no signal yield needed; a = significance in sigma)
    B = b_scale * weighted background count passing (e.g. sideband events scaled into the signal window)."""
    s, b = np.asarray(sig_scores, float), np.asarray(bkg_scores, float)
    sw = np.ones(len(s)) if sig_w is None else np.asarray(sig_w, float)
    bw = np.ones(len(b)) if bkg_w is None else np.asarray(bkg_w, float)
    cuts = np.linspace(0, 1, 101)[:-1] if cuts is None else np.asarray(cuts)
    best, curve = None, []
    for c in cuts:
        eff = sw[s > c].sum() / sw.sum()
        B = b_scale * bw[b > c].sum()
        if fom == "punzi":
            v = eff / (a / 2.0 + math.sqrt(B))
        elif fom == "s_sqrt_sb":
            S = s_scale * eff
            v = S / math.sqrt(S + B) if S + B > 0 else 0.0
        else:
            raise ValueError(f"unknown figure of merit {fom}")
        curve.append((float(c), float(v)))
        if best is None or v > best[1]:
            best = (float(c), float(v), float(eff), float(B))
    return {"fom": fom, "a": a if fom == "punzi" else None, "cut": best[0], "value": best[1],
            "sig_eff": best[2], "bkg": best[3], "curve": curve}


# ------------------------------------------------------------------ efficiency and corrections


def mc_efficiency(scores, cut, weights=None, weight_names=()) -> dict:
    """Selection efficiency from simulation with a weighted binomial error. ``weight_names`` states which
    weights were applied (e.g. ["pid", "kinematic", "tracking"]); an empty list says "unweighted"."""
    s = np.asarray(scores, float)
    w = np.ones(len(s)) if weights is None else np.asarray(weights, float)
    p = s > cut
    W = w.sum()
    eff = w[p].sum() / W
    err = math.sqrt(((w[p] ** 2).sum() * (1 - eff) ** 2 + (w[~p] ** 2).sum() * eff ** 2)) / W
    return {"eff": float(eff), "err": float(err), "cut": cut, "weights": list(weight_names) or ["none"]}


def double_ratio(eff_data, err_data, eff_mc, err_mc) -> dict:
    """Data/MC correction from a clean control channel: c = eps_data / eps_MC (uncorrelated errors)."""
    c = eff_data / eff_mc
    e = c * math.sqrt((err_data / eff_data) ** 2 + (err_mc / eff_mc) ** 2)
    return {"method": "control-channel double ratio", "factor": c, "err": e, "usable": True, "apply": True}


def passfail_efficiency(n_pass, err_pass, n_fail, err_fail, converged=True, in_range=True) -> dict:
    """Efficiency in data from pass/fail fits in the signal region, with a ``usable`` flag:
    both fits converged (and gated), yields not at a range limit, and relative error < 100 %."""
    tot = n_pass + n_fail
    eff = n_pass / tot if tot > 0 else float("nan")
    err = (math.sqrt((n_fail * err_pass) ** 2 + (n_pass * err_fail) ** 2) / tot ** 2) if tot > 0 else float("inf")
    rel = err / eff if eff and eff > 0 else float("inf")
    usable = bool(converged and in_range and np.isfinite(rel) and rel < 1.0 and 0 < eff <= 1)
    why = [] if usable else [m for m, bad in (("fit not converged", not converged),
                                              ("yield at a range limit", not in_range),
                                              ("relative error >= 100 %", not rel < 1.0),
                                              ("efficiency outside (0, 1]", not 0 < eff <= 1)) if bad]
    return {"eff": eff, "err": err, "rel_err": rel, "usable": usable, "why_not": why}


def choose_correction(control=None, passfail=None, eff_mc=None, err_mc=None) -> dict:
    """Preferred: control-channel double ratio. Fallback: pass/fail in the signal region, applied only if
    usable. Otherwise: no correction, a systematic marked pending."""
    if control is not None:
        return double_ratio(*control)
    if passfail is not None and passfail["usable"] and eff_mc:
        r = double_ratio(passfail["eff"], passfail["err"], eff_mc, err_mc or 0.0)
        r["method"] = "signal-region pass/fail double ratio (fallback)"
        return r
    return {"method": "none", "factor": 1.0, "err": None, "usable": False, "apply": False,
            "systematic": "pending",
            "why": (passfail or {}).get("why_not", ["no control channel and no pass/fail measurement"])}


# ------------------------------------------------------------------ demo


def toy(n=4000, seed=3, shift=0.0):
    rng = np.random.default_rng(seed)
    en = rng.integers(0, 2**31, 2 * n)
    Xs = rng.normal([1.0, 0.5, 0.0], 1.0, (n, 3))
    Xb = rng.normal([-0.5, -0.5, shift], 1.2, (n, 3))
    return np.vstack([Xs, Xb]), np.r_[np.ones(n, int), np.zeros(n, int)], en


def main(argv=None):
    X, y, en = toy()
    b = train_kfold(X, y, en, 5, Fisher)
    s, mi = score_kfold(b, X, en)
    s2, _ = score_kfold(b, X, en)
    out = {"no_self_scoring": check_no_self_scoring(b, en, mi), "rescore": rescore_check(s, s2)}
    wp = optimise_wp(s[y == 1], s[y == 0], fom="punzi", a=3, b_scale=0.1)
    wp.pop("curve")
    out["wp"] = wp
    out["eff_mc"] = mc_efficiency(s[y == 1], wp["cut"], weight_names=[])
    out["correction"] = choose_correction(passfail=passfail_efficiency(40, 30, 10, 25))
    print(json.dumps(out, indent=1, default=float))
    return 0


if __name__ == "__main__":
    sys.exit(main())
