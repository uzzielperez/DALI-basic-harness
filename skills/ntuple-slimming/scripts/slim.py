#!/usr/bin/env python3
"""Slim ntuples: read only the needed tree and branches, apply one shared pre-selection, write a manifest.

    slim.py --spec slim.json --inputs chunk_000.txt --out /big/storage/slim/data_000.root
    slim.py --spec slim.json --inputs mc.txt --out .../mc_000.root --manifest .../mc_000.manifest.json
    slim.py --spec slim.json --inputs one_file.txt --measure            # sizes for slim_plan.py estimate

The spec (JSON, the SAME file for data and simulation) holds:
    {"tree": "DecayTree", "branches": ["B_M", "B_PT", ...], "cut": "(B_PT > 2000) & (abs(B_ETA) < 4.5)",
     "step_size": "200 MB"}
The cut is numexpr-style (`&`, `|`, `~`, comparisons, + - * / **, and abs/sqrt/log/exp/min/max/where); it
is parsed and checked, never passed to a bare eval. Branches the cut needs are read and dropped afterwards.

ROOT files need uproot (`pip install uproot`); `.npz` inputs and outputs work with numpy only (toys, tests).
Inputs may be xrootd URLs; keep the number of parallel readers small (slim_plan.py chunks).
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

FUNCS = {"abs": np.abs, "sqrt": np.sqrt, "log": np.log, "exp": np.exp, "min": np.minimum, "max": np.maximum,
         "where": np.where, "log10": np.log10}
OK_NODES = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Compare, ast.Name, ast.Load, ast.Constant, ast.Call,
            ast.BitAnd, ast.BitOr, ast.Invert, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow, ast.USub, ast.UAdd,
            ast.Mod, ast.Gt, ast.GtE, ast.Lt, ast.LtE, ast.Eq, ast.NotEq)


def cut_names(cut: str) -> set[str]:
    """Branch names used by a cut; raises ValueError on anything outside the allowed grammar."""
    if not cut or not cut.strip():
        return set()
    tree = ast.parse(cut, mode="eval")
    names = set()
    for node in ast.walk(tree):
        if not isinstance(node, OK_NODES):
            raise ValueError(f"cut: {type(node).__name__} not allowed (use & | ~ and comparisons)")
        if isinstance(node, ast.Call):
            if not (isinstance(node.func, ast.Name) and node.func.id in FUNCS) or node.keywords:
                raise ValueError("cut: only abs/sqrt/log/log10/exp/min/max/where calls are allowed")
        if isinstance(node, ast.Name) and node.id not in FUNCS:
            names.add(node.id)
    return names


def eval_cut(cut: str, arrays: dict) -> np.ndarray:
    n = len(next(iter(arrays.values()))) if arrays else 0
    if not cut or not cut.strip():
        return np.ones(n, bool)
    cut_names(cut)   # validates
    mask = eval(compile(ast.parse(cut, mode="eval"), "<cut>", "eval"), {"__builtins__": {}}, {**FUNCS, **arrays})
    mask = np.asarray(mask, bool)
    if mask.shape != (n,):
        raise ValueError("cut must give one boolean per event")
    return mask


def sha256_file(path, block=1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(block), b""):
            h.update(b)
    return h.hexdigest()


def spec_sha(spec: dict) -> str:
    """Hash of what defines the selection (tree, branches, cut), independent of key order."""
    core = {"tree": spec["tree"], "branches": sorted(spec["branches"]), "cut": spec.get("cut", "")}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()


def read_list(path) -> list[str]:
    return [l.split()[0] for l in Path(path).read_text().splitlines() if l.strip() and not l.startswith("#")]


def _iter_npz(files, tree, need):
    for f in files:
        d = np.load(f)
        yield {k: d[f"{tree}/{k}"] if f"{tree}/{k}" in d else d[k] for k in need}


def _iter_root(files, tree, need, step_size):
    import uproot  # optional dependency
    for f in files:
        for arr in uproot.iterate(f"{f}:{tree}", expressions=sorted(need), step_size=step_size, library="np"):
            yield arr


def slim(files, spec, out, measure=False):
    tree, keep, cut = spec["tree"], list(spec["branches"]), spec.get("cut", "")
    need = set(keep) | cut_names(cut)
    npz = all(str(f).endswith(".npz") for f in files)
    it = _iter_npz(files, tree, need) if npz else _iter_root(files, tree, need, spec.get("step_size", "200 MB"))
    n_in = n_out = 0
    parts = {k: [] for k in keep}
    for arr in it:
        mask = eval_cut(cut, arr)
        n_in += len(mask)
        n_out += int(mask.sum())
        for k in keep:
            parts[k].append(np.asarray(arr[k])[mask])
    cols = {k: (np.concatenate(v) if v else np.array([])) for k, v in parts.items()}
    Path(out).parent.mkdir(parents=True, exist_ok=True)
    if str(out).endswith(".npz"):
        np.savez_compressed(out, **{f"{tree}/{k}": v for k, v in cols.items()})
    else:
        import uproot
        with uproot.recreate(out) as f:
            f[tree] = cols
    return {"n_in": n_in, "n_out": n_out}


def input_bytes(files):
    tot = 0
    for f in files:
        if "://" in f:
            return None     # remote: give sizes in the list file (path size) to slim_plan.py
        tot += os.path.getsize(f)
    return tot


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--spec", required=True)
    ap.add_argument("--inputs", required=True, help="text file, one input per line")
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", help="default: <out>.manifest.json")
    ap.add_argument("--measure", action="store_true", help="print in/out bytes and events (for the estimate)")
    a = ap.parse_args(argv)
    spec = json.loads(Path(a.spec).read_text())
    files = read_list(a.inputs)
    t0 = time.time()
    counts = slim(files, spec, a.out)
    man = {"tool": "ntuple-slimming/slim.py", "time": int(t0), "seconds": round(time.time() - t0, 1),
           "inputs": files, "input_bytes": input_bytes(files), "tree": spec["tree"],
           "branches": sorted(spec["branches"]), "cut": spec.get("cut", ""), "spec_sha256": spec_sha(spec),
           "outputs": [{"path": a.out, "bytes": os.path.getsize(a.out), "sha256": sha256_file(a.out)}], **counts}
    mp = a.manifest or (a.out + ".manifest.json")
    Path(mp).write_text(json.dumps(man, indent=1))
    if a.measure:
        print(json.dumps({"in_bytes": man["input_bytes"], "out_bytes": man["outputs"][0]["bytes"],
                          "n_in": counts["n_in"], "n_out": counts["n_out"], "seconds": man["seconds"]}))
    else:
        print(f"slim: {counts['n_out']}/{counts['n_in']} events kept -> {a.out}; manifest {mp}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
