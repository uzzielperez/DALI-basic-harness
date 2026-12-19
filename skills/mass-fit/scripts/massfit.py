#!/usr/bin/env python3
"""Extended unbinned mass fits with gates, in numpy/scipy only.

Building blocks: double-sided Crystal Ball (``dscb``), exponential (``expo``) and a template shape taken
from simulation (``template``: peaking or partially reconstructed backgrounds). Tails are fitted to MC once
(``fit_shape_to_mc``) and stored with their covariance; the data fit keeps them fixed. Every fit goes
through ``gate``; ``shape_systematic`` resamples the fixed shape parameters from the stored covariance.

The fit quality words follow the MINUIT convention so the gates read the same for RooFit, zfit and this
module: ``status`` 0 = converged, ``cov_qual`` 3 = accurate, positive-definite covariance.

    python3 massfit.py demo                       # toy: signal + background, fit, gate, shape systematic
    python3 massfit.py demo --cap 300             # same toy with a hard-coded yield cap -> gate FAILS

ROOT/zfit users: ``gate_from_roofit(RooFitResult)`` applies the same gates to a RooFit result.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from dataclasses import dataclass, field

import numpy as np
from scipy import optimize

# ------------------------------------------------------------------ shapes (unnormalised, vectorised)


def dscb_raw(x, mu, sigma, aL, nL, aR, nR):
    """Double-sided Crystal Ball: Gaussian core, power-law tails on both sides."""
    t = (np.asarray(x, float) - mu) / sigma
    out = np.exp(-0.5 * t * t)
    lo, hi = t < -aL, t > aR
    if np.any(lo):
        A = (nL / aL) ** nL * math.exp(-0.5 * aL * aL)
        B = nL / aL - aL
        out[lo] = A * (B - t[lo]) ** (-nL)
    if np.any(hi):
        A = (nR / aR) ** nR * math.exp(-0.5 * aR * aR)
        B = nR / aR - aR
        out[hi] = A * (B + t[hi]) ** (-nR)
    return out


def expo_raw(x, c):
    return np.exp(c * (np.asarray(x, float)))


class Shape:
    """A normalised pdf on [lo, hi] built from a raw function of x and named parameters."""

    def __init__(self, name, raw, pars, lo, hi, ngrid=2001):
        self.name, self.raw, self.pars, self.lo, self.hi = name, raw, list(pars), lo, hi
        self.grid = np.linspace(lo, hi, ngrid)

    def pdf(self, x, p):
        args = [p[k] for k in self.pars]
        norm = np.trapz(self.raw(self.grid, *args), self.grid)
        if not np.isfinite(norm) or norm <= 0:
            return np.full(np.shape(x), np.nan)
        return self.raw(x, *args) / norm


def dscb(name, lo, hi, mu, sigma, aL, nL, aR, nR):
    """DSCB shape; the arguments are the parameter names it reads."""
    return Shape(name, dscb_raw, [mu, sigma, aL, nL, aR, nR], lo, hi)


def expo(name, lo, hi, c):
    return Shape(name, lambda x, cc: expo_raw(x - lo, cc), [c], lo, hi)


def template(name, lo, hi, mc_sample, weights=None, bandwidth=None, ngrid=801):
    """Fixed shape from simulation (peaking or part-reco background): Gaussian KDE evaluated once on a grid."""
    from scipy.stats import gaussian_kde
    s = np.asarray(mc_sample, float)
    sel = (s >= lo) & (s <= hi)
    w = None if weights is None else np.asarray(weights, float)[sel]
    kde = gaussian_kde(s[sel], bw_method=bandwidth, weights=w)
    g = np.linspace(lo, hi, ngrid)
    v = kde(g)
    v /= np.trapz(v, g)
    return Shape(name, lambda x: np.interp(x, g, v), [], lo, hi)


# ------------------------------------------------------------------ parameters and model


@dataclass
class Param:
    name: str
    value: float
    lo: float
    hi: float
    fixed: bool = False
    kind: str = "shape"          # shape | yield | bkg_yield
    physical_lo: float | None = None   # e.g. 0 for a background yield that cannot be negative


def yield_range(n_events: int, allow_negative: bool = False) -> tuple[float, float]:
    """Yield limits derived from the sample size, never typed in. Upper: N + 5 sqrt(N) + 10."""
    n = max(int(n_events), 0)
    hi = n + 5.0 * math.sqrt(n) + 10.0
    lo = -(5.0 * math.sqrt(n) + 10.0) if allow_negative else 0.0
    return lo, hi


@dataclass
class Model:
    params: dict = field(default_factory=dict)
    components: list = field(default_factory=list)   # (shape, yield parameter name)

    def add_param(self, p: Param):
        self.params[p.name] = p
        return p

    def add(self, shape: Shape, yield_name: str):
        self.components.append((shape, yield_name))

    @property
    def floating(self):
        return [k for k, p in self.params.items() if not p.fixed]

    def values(self):
        return {k: p.value for k, p in self.params.items()}

    def nll(self, x, values):
        dens = np.zeros(len(x))
        ntot = 0.0
        for shape, yn in self.components:
            dens += values[yn] * shape.pdf(x, values)
            ntot += values[yn]
        if not np.all(np.isfinite(dens)) or np.any(dens <= 0):
            return 1e300
        return ntot - float(np.sum(np.log(dens)))


@dataclass
class FitResult:
    values: dict
    errors: dict
    cov: list
    floating: list
    status: int
    cov_qual: int
    nll: float
    start: str
    attempts: list

    def to_json(self):
        return {"values": self.values, "errors": self.errors, "cov": self.cov, "floating": self.floating,
                "status": self.status, "cov_qual": self.cov_qual, "nll": self.nll, "start": self.start,
                "attempts": self.attempts}


def _hessian(f, x0, steps):
    n = len(x0)
    H = np.zeros((n, n))
    f0 = f(x0)
    for i in range(n):
        ei = np.zeros(n); ei[i] = steps[i]
        H[i, i] = (f(x0 + ei) - 2 * f0 + f(x0 - ei)) / steps[i] ** 2
        for j in range(i + 1, n):
            ej = np.zeros(n); ej[j] = steps[j]
            H[i, j] = H[j, i] = (f(x0 + ei + ej) - f(x0 + ei - ej) - f(x0 - ei + ej) + f(x0 - ei - ej)) / (
                4 * steps[i] * steps[j])
    return H


def _fit_once(model, x, start):
    """One MIGRAD-like minimisation in internal units u = (v - lo) / (hi - lo), then a numerical Hessian."""
    names = model.floating
    base = model.values()
    base.update(start or {})
    lo = np.array([model.params[k].lo for k in names], float)
    span = np.array([model.params[k].hi - model.params[k].lo for k in names], float)
    u0 = np.clip((np.array([base[k] for k in names], float) - lo) / span, 0.0, 1.0)

    def f_ext(v):
        vals = dict(base)
        vals.update(zip(names, v))
        return model.nll(x, vals)

    def f(u):
        return f_ext(lo + u * span)

    res = optimize.minimize(f, u0, method="L-BFGS-B", bounds=[(0.0, 1.0)] * len(names),
                            options={"maxiter": 10000, "ftol": 1e-13, "gtol": 1e-8})
    if not res.success:   # polish once from where it stopped
        res = optimize.minimize(f, res.x, method="L-BFGS-B", bounds=[(0.0, 1.0)] * len(names),
                                options={"maxiter": 10000, "ftol": 1e-13, "gtol": 1e-8})
    best = lo + res.x * span
    status = 0 if (res.success and np.isfinite(res.fun) and res.fun < 1e299) else 1
    steps = np.maximum(1e-4 * np.abs(best), 1e-5 * span)
    try:
        H = _hessian(f_ext, best, steps)
        eig = np.linalg.eigvalsh(H)
        cov = np.linalg.inv(H)
        cov_qual = 3 if (np.all(eig > 0) and np.all(np.isfinite(cov)) and np.all(np.diag(cov) > 0)) else 1
    except np.linalg.LinAlgError:
        cov, cov_qual = np.full((len(names), len(names)), np.nan), 0
    vals = dict(base)
    vals.update(zip(names, (float(v) for v in best)))
    errs = {k: (float(math.sqrt(cov[i, i])) if np.isfinite(cov[i, i]) and cov[i, i] > 0 else float("nan"))
            for i, k in enumerate(names)}
    return FitResult(vals, errs, np.asarray(cov).tolist(), names, status, cov_qual, float(res.fun), "", [])


def fit(model: Model, x, starts=None):
    """Fit with fallback start values. ``starts``: list of (label, {param: value}); the model's own values
    are tried first. Stops at the first attempt with status 0 and cov_qual 3, else keeps the best one
    (lowest status, then highest cov_qual, then lowest NLL)."""
    x = np.asarray(x, float)
    tries = [("model", None)] + list(starts or [])
    results = []
    for label, st in tries:
        r = _fit_once(model, x, st)
        r.start = label
        results.append(r)
        if r.status == 0 and r.cov_qual == 3:
            break
    best = min(results, key=lambda r: (r.status, -r.cov_qual, r.nll))
    best.attempts = [{"start": r.start, "status": r.status, "cov_qual": r.cov_qual} for r in results]
    return best


# ------------------------------------------------------------------ gates


def at_limit(value, err, lo, hi, frac=0.01, nsig=0.5):
    """'low', 'high' or None: within 1 % of the range or half an error of a bound."""
    tol_r = frac * (hi - lo)
    e = err if (err is not None and np.isfinite(err)) else 0.0
    if value - lo <= max(tol_r, nsig * e):
        return "low"
    if hi - value <= max(tol_r, nsig * e):
        return "high"
    return None


def gate(result, params, n_events=None):
    """Gate a fit. Returns {"pass", "checks": [{name, ok, detail}], "notes"}.

    - status must be 0 and cov_qual 3;
    - ANY floating parameter at a range limit fails, including yields: a fit can report status 0 / cov_qual 3
      while a yield sits at a hard-coded cap;
    - boundary rule: a background yield (kind ``bkg_yield``) at its physical zero lower bound, with status 0,
      passes with a note;
    - with ``n_events``, a yield whose upper limit is below the sample size fails (a typed-in cap).
    ``params`` maps name -> Param (limits and kinds); ``result`` is a FitResult or a dict of the same keys.
    """
    r = result.to_json() if hasattr(result, "to_json") else result
    checks, notes = [], []
    checks.append({"name": "status", "ok": r["status"] == 0, "detail": f"status {r['status']}"})
    checks.append({"name": "cov_qual", "ok": r["cov_qual"] == 3, "detail": f"covQual {r['cov_qual']}"})
    for k in r["floating"]:
        p = params[k]
        side = at_limit(r["values"][k], r["errors"].get(k), p.lo, p.hi)
        if side is None:
            continue
        if (side == "low" and p.kind == "bkg_yield" and p.lo == 0 and (p.physical_lo == 0 or p.physical_lo is None)
                and r["status"] == 0):
            notes.append(f"{k}: background yield at its physical zero lower bound (allowed, status 0)")
            continue
        what = "yield" if p.kind in ("yield", "bkg_yield") else "parameter"
        checks.append({"name": f"at_limit:{k}", "ok": False,
                       "detail": f"floating {what} {k} at its {side} limit"
                                 + (" (hard-coded cap? derive the range from the sample size)"
                                    if what == "yield" and side == "high" else "")})
    if n_events is not None:
        for k, p in params.items():
            if p.kind in ("yield", "bkg_yield") and not p.fixed and p.hi < n_events:
                checks.append({"name": f"range:{k}", "ok": False,
                               "detail": f"upper limit of {k} is below the sample size; use yield_range(N)"})
    return {"pass": all(c["ok"] for c in checks), "checks": checks, "notes": notes}


def gate_from_roofit(res, params=None):
    """Same gates for a RooFitResult (duck-typed: status(), covQual(), floatParsFinal()). ``params`` may
    give kinds by name ({name: "bkg_yield"}); limits come from the RooRealVars."""
    kinds = params or {}
    fl = res.floatParsFinal()
    names, vals, errs, ps = [], {}, {}, {}
    for i in range(fl.getSize()):
        v = fl.at(i)
        n = v.GetName()
        names.append(n)
        vals[n], errs[n] = v.getVal(), v.getError()
        ps[n] = Param(n, v.getVal(), v.getMin(), v.getMax(), kind=kinds.get(n, "shape"))
    return gate({"status": res.status(), "cov_qual": res.covQual(), "floating": names, "values": vals,
                 "errors": errs}, ps)


# ------------------------------------------------------------------ shapes from MC, shape systematic


def fit_shape_to_mc(sample, lo, hi, start=None, fix=()):
    """Fit a DSCB to a simulated sample; returns {"values", "cov", "names", "status", "cov_qual"} for the
    tail parameters, to store next to the MC (json) and fix in the data fit."""
    x = np.asarray(sample, float)
    x = x[(x >= lo) & (x <= hi)]
    m = Model()
    s = start or {}
    mid, w = float(np.median(x)), float(np.std(x))
    for p in (Param("mu", s.get("mu", mid), lo, hi), Param("sigma", s.get("sigma", 0.5 * w), 1e-3 * w, 5 * w),
              Param("aL", s.get("aL", 1.5), 0.2, 10), Param("nL", s.get("nL", 3.0), 1.01, 50),
              Param("aR", s.get("aR", 1.5), 0.2, 10), Param("nR", s.get("nR", 3.0), 1.01, 50)):
        p.fixed = p.name in fix
        m.add_param(p)
    lo_n, hi_n = yield_range(len(x))
    m.add_param(Param("n", float(len(x)), lo_n, hi_n, kind="yield"))
    m.add(dscb("sig", lo, hi, "mu", "sigma", "aL", "nL", "aR", "nR"), "n")
    r = fit(m, x, starts=[("narrow", {"sigma": 0.3 * w}), ("wide", {"sigma": w})])
    names = [k for k in r.floating if k != "n"]
    idx = [r.floating.index(k) for k in names]
    cov = np.asarray(r.cov)[np.ix_(idx, idx)]
    return {"values": {k: r.values[k] for k in names}, "names": names, "cov": cov.tolist(),
            "status": r.status, "cov_qual": r.cov_qual, "gate": gate(r, m.params)}


def shape_systematic(model, x, fixed, mean, cov, poi, n=100, seed=1, physical=None, max_redraw=100):
    """Resample fixed shape parameters from the MC covariance and refit N times.

    ``fixed``: names of the fixed parameters, in the order of ``mean``/``cov``. Unphysical draws (by
    ``physical(dict) -> bool``; default: every n* > 1, a* > 0, sigma* > 0) are redrawn. Refits that fail the
    gate are dropped and counted. Statistic: max(|16th|, |84th| percentile) of the relative shifts of
    ``poi``. Prefer this to freeing parameters the data cannot constrain."""
    rng = np.random.default_rng(seed)
    mean, cov = np.asarray(mean, float), np.asarray(cov, float)

    def default_phys(d):
        return all((v > 1 if k.startswith("n") else v > 0) for k, v in d.items()
                   if k[:1] in ("n", "a") or k.startswith("sigma"))

    phys = physical or default_phys
    nominal = fit(model, x)
    y0 = nominal.values[poi]
    saved = {k: model.params[k].value for k in fixed}
    shifts, failed, redraws = [], 0, 0
    try:
        for _ in range(n):
            for _r in range(max_redraw):
                d = dict(zip(fixed, rng.multivariate_normal(mean, cov)))
                if phys(d):
                    break
                redraws += 1
            else:
                failed += 1
                continue
            for k, v in d.items():
                model.params[k].value = float(v)
            r = fit(model, x, starts=[("nominal", {k: nominal.values[k] for k in nominal.floating})])
            if not gate(r, model.params)["pass"]:
                failed += 1
                continue
            shifts.append((r.values[poi] - y0) / y0)
    finally:
        for k, v in saved.items():
            model.params[k].value = v
    s = np.asarray(shifts)
    q16, q84 = (np.percentile(s, [16, 84]) if len(s) else (float("nan"), float("nan")))
    return {"poi": poi, "nominal": y0, "n_requested": n, "n_used": int(len(s)), "n_failed": failed,
            "n_redrawn": redraws, "q16": float(q16), "q84": float(q84),
            "rel_syst": float(max(abs(q16), abs(q84))) if len(s) else float("nan")}


# ------------------------------------------------------------------ toy demo


def toy(n_sig=800, n_bkg=1200, lo=5000.0, hi=6000.0, seed=7, tails=(1.5, 3.0, 2.0, 4.0)):
    """Made-up toy: DSCB signal at 5500 on an exponential background."""
    rng = np.random.default_rng(seed)
    g = np.linspace(lo, hi, 20001)
    pdf = dscb_raw(g, 5500.0, 40.0, *tails)
    cdf = np.cumsum(pdf); cdf /= cdf[-1]
    sig = np.interp(rng.random(n_sig), cdf, g)
    c = -1.5e-3
    u = rng.random(n_bkg)
    bkg = lo + np.log(1 + u * (math.exp(c * (hi - lo)) - 1)) / c
    return np.concatenate([sig, bkg])


def demo_model(x, lo=5000.0, hi=6000.0, cap=None, tails=(1.5, 3.0, 2.0, 4.0)):
    m = Model()
    m.add_param(Param("mu", 5490.0, 5400.0, 5600.0))
    m.add_param(Param("sigma", 35.0, 5.0, 150.0))
    for k, v in zip(("aL", "nL", "aR", "nR"), tails):
        m.add_param(Param(k, v, 0.1, 60.0, fixed=True))
    m.add_param(Param("c", -1e-3, -0.02, 0.02))
    lo_y, hi_y = yield_range(len(x))
    if cap is not None:
        hi_y = float(cap)            # what NOT to do: a typed-in cap
    m.add_param(Param("n_sig", 0.4 * len(x) if cap is None else 0.9 * cap, lo_y, hi_y, kind="yield"))
    m.add_param(Param("n_bkg", 0.6 * len(x), 0.0, yield_range(len(x))[1], kind="bkg_yield", physical_lo=0.0))
    m.add(dscb("sig", lo, hi, "mu", "sigma", "aL", "nL", "aR", "nR"), "n_sig")
    m.add(expo("bkg", lo, hi, "c"), "n_bkg")
    return m


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=["demo"])
    ap.add_argument("--cap", type=float, default=None, help="hard-code a signal yield cap (to see the gate fail)")
    ap.add_argument("--nsyst", type=int, default=20)
    a = ap.parse_args(argv)
    x = toy()
    m = demo_model(x, cap=a.cap)
    r = fit(m, x, starts=[("wide", {"sigma": 60.0}), ("flat-bkg", {"c": 0.0})])
    g = gate(r, m.params, n_events=len(x))
    out = {"fit": {k: r.values[k] for k in r.floating}, "errors": r.errors, "status": r.status,
           "cov_qual": r.cov_qual, "gate": g}
    if g["pass"] and a.nsyst:
        mc = toy(n_sig=4000, n_bkg=0, seed=11)
        shp = fit_shape_to_mc(mc, 5000.0, 6000.0)
        tails = ["aL", "nL", "aR", "nR"]
        idx = [shp["names"].index(t) for t in tails]
        cov = np.asarray(shp["cov"])[np.ix_(idx, idx)]
        out["shape_syst"] = shape_systematic(m, x, tails, [shp["values"][t] for t in tails], cov, "n_sig",
                                             n=a.nsyst)
    print(json.dumps(out, indent=1, default=float))
    return 0 if g["pass"] else 2


if __name__ == "__main__":
    sys.exit(main())
