#!/usr/bin/env python3
"""Normalisation of a measurement to a reference channel: the ratio formula, per slice, then combined.

    norm.py --config norm.json --repo .              # prints the table, writes --out JSON if given
    norm.py --config norm.json --repo . --out out/norm/result.json

Config (JSON; YAML too if PyYAML is installed):
  {"quantity": "B(sig)",
   "formula": "B(sig) = B(norm) * N(sig)/N(norm) * eps(norm)/eps(sig)",
   "factors": [
     {"name": "N_sig",  "kind": "fit", "file": "out/{slice}/fit/sig.json", "key": "n_sig", "err_key": "n_sig_err",
      "power": 1, "stat": true},
     {"name": "N_norm", "kind": "fit", "file": "out/{slice}/fit/norm.json", "key": "n", "err_key": "n_err",
      "power": -1, "stat": true},
     {"name": "eff_ratio", "kind": "eff", "file": "out/{slice}/eff/ratio.json", "key": "ratio", "err_key": "err",
      "power": 1},
     {"name": "B_norm", "kind": "ext", "value": 1.0e-5, "err": 0.1e-5, "power": 1, "correlated": true,
      "citation": "PDG 20XX, <decay>"}],
   "systematics": [{"name": "shape", "file": "out/{slice}/syst.json", "key": "rel_shape", "correlated": false}],
   "slices": ["2024a", "2024b"],
   "check": {"file": "out/{slice}/result.json", "key": "value", "rel_tol": 1e-6}}

Rules enforced: only kind "ext" factors may carry a typed `value`, and every ext factor needs a `citation`;
pipeline numbers are read from files. Uncertainties are relative and added in quadrature per slice;
`correlated: true` parts (external inputs, shared corrections) are fully correlated between slices in the
combination (BLUE with that covariance). Statistical parts are uncorrelated. Stdlib + numpy.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np


def load_cfg(path):
    t = Path(path).read_text()
    if str(path).endswith((".yaml", ".yml")):
        import yaml
        return yaml.safe_load(t)
    return json.loads(t)


def _get(d, key):
    for k in str(key).split("."):
        d = d[int(k)] if isinstance(d, list) else d[k]
    return d


def read_value(repo, spec, slice_):
    p = Path(repo) / spec["file"].replace("{slice}", slice_)
    data = json.loads(p.read_text())
    v = float(_get(data, spec["key"]))
    e = float(_get(data, spec["err_key"])) if spec.get("err_key") else None
    return v, e


def validate(cfg):
    errs = []
    for f in cfg["factors"]:
        if f.get("kind") == "ext":
            if not f.get("citation"):
                errs.append(f"external input {f['name']} has no citation")
            if "value" not in f or "err" not in f:
                errs.append(f"external input {f['name']} needs value and err")
        else:
            if "value" in f:
                errs.append(f"{f['name']}: pipeline factors are read from files, not typed in (only ext may have value)")
            if not f.get("file") or not f.get("key"):
                errs.append(f"{f['name']}: needs file and key")
    return errs


def slice_result(cfg, repo, s):
    val, rows = 1.0, []
    stat2 = unc2 = cor2 = 0.0
    for f in cfg["factors"]:
        if f.get("kind") == "ext":
            v, e = float(f["value"]), float(f["err"])
        else:
            v, e = read_value(repo, f, s)
        pw = float(f.get("power", 1))
        val *= v ** pw
        rel = abs(pw) * (e / v if (e is not None and v) else 0.0)
        part = "stat" if f.get("stat") else ("correlated" if f.get("correlated") else "uncorrelated")
        rows.append({"name": f["name"], "kind": f.get("kind", ""), "value": v, "err": e, "power": pw, "rel": rel,
                     "part": part, "citation": f.get("citation")})
        if part == "stat":
            stat2 += rel ** 2
        elif part == "correlated":
            cor2 += rel ** 2
        else:
            unc2 += rel ** 2
    for sy in cfg.get("systematics", []):
        if sy.get("pending"):
            rows.append({"name": sy["name"], "kind": "syst", "rel": None, "part": "pending"})
            continue
        r = float(_get(json.loads((Path(repo) / sy["file"].replace("{slice}", s)).read_text()), sy["key"])) \
            if sy.get("file") else float(sy["rel"])
        rows.append({"name": sy["name"], "kind": "syst", "rel": r,
                     "part": "correlated" if sy.get("correlated") else "uncorrelated"})
        if sy.get("correlated"):
            cor2 += r * r
        else:
            unc2 += r * r
    out = {"slice": s, "value": val, "rel_stat": math.sqrt(stat2), "rel_uncorr": math.sqrt(unc2),
           "rel_corr": math.sqrt(cor2), "factors": rows,
           "pending": [r["name"] for r in rows if r["part"] == "pending"]}
    out["rel_total"] = math.sqrt(stat2 + unc2 + cor2)
    chk = cfg.get("check")
    if chk:
        ref, _ = read_value(repo, chk, s)
        tol = float(chk.get("rel_tol", 1e-6))
        out["check"] = {"pipeline": ref, "rel_diff": abs(val - ref) / abs(ref) if ref else float("inf"), "tol": tol}
        out["check"]["pass"] = out["check"]["rel_diff"] <= tol
    return out


def combine(results):
    """BLUE with C_ij = delta_ij (stat_i^2 + uncorr_i^2) + corr_i corr_j (absolute), fully correlated parts."""
    v = np.array([r["value"] for r in results])
    u = np.array([r["value"] * math.hypot(r["rel_stat"], r["rel_uncorr"]) for r in results])
    c = np.array([r["value"] * r["rel_corr"] for r in results])
    C = np.diag(u ** 2) + np.outer(c, c)
    Ci = np.linalg.inv(C)
    one = np.ones(len(v))
    w = Ci @ one / (one @ Ci @ one)
    val = float(w @ v)
    tot = math.sqrt(float(w @ C @ w))
    uncorr = math.sqrt(float(w @ np.diag(u ** 2) @ w))
    corr = math.sqrt(max(float(w @ np.outer(c, c) @ w), 0.0))
    return {"value": val, "err": tot, "err_uncorr": uncorr, "err_corr": corr,
            "weights": {r["slice"]: float(x) for r, x in zip(results, w)}}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--config", required=True)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--out")
    a = ap.parse_args(argv)
    cfg = load_cfg(a.config)
    errs = validate(cfg)
    if errs:
        for e in errs:
            print(f"norm: {e}", file=sys.stderr)
        return 3
    res = [slice_result(cfg, a.repo, s) for s in cfg.get("slices", ["all"])]
    out = {"quantity": cfg.get("quantity"), "formula": cfg.get("formula"), "slices": res}
    if len(res) > 1:
        out["combined"] = combine(res)
    print(f"{cfg.get('formula', '')}")
    for r in res:
        chk = r.get("check")
        tag = "" if not chk else (" check PASS" if chk["pass"] else f" check FAIL (rel diff {chk['rel_diff']:.2e})")
        pend = f" pending: {', '.join(r['pending'])}" if r["pending"] else ""
        print(f"  {r['slice']}: {r['value']:.4g} (stat {r['rel_stat']:.1%}, uncorr {r['rel_uncorr']:.1%}, "
              f"corr {r['rel_corr']:.1%}){tag}{pend}")
    if "combined" in out:
        c = out["combined"]
        print(f"  combined: {c['value']:.4g} +- {c['err']:.2g} (uncorr {c['err_uncorr']:.2g}, corr {c['err_corr']:.2g})")
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(json.dumps(out, indent=1))
    bad = any(r.get("check") and not r["check"]["pass"] for r in res)
    return 4 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
