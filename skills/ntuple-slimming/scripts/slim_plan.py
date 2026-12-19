#!/usr/bin/env python3
"""Plan a slimming campaign before running it: size estimate, quota, destination, chunks, manifests.

    slim_plan.py estimate --inputs all.txt --measured one_file.json --dest /big/storage/slim [--free-bytes N]
    slim_plan.py chunks   --inputs all.txt --max-gb-per-job 20 --out-dir chunks/
    slim_plan.py compare  data.manifest.json mc.manifest.json      # identical selection for data and MC?

`all.txt`: one input per line, optionally "path size_in_bytes" (needed for remote xrootd inputs).
`one_file.json`: the output of `slim.py --measure` on ONE representative file.

estimate fails (exit 3) when the destination is under the AFS home or $HOME (use large storage), or when the
estimate (with a 30 % margin) is more than 80 % of the free space. On EOS, `df` does not show your quota:
pass the free bytes from `eos quota` with --free-bytes. Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
from pathlib import Path


def read_sizes(path):
    out = []
    for l in Path(path).read_text().splitlines():
        if not l.strip() or l.startswith("#"):
            continue
        p = l.split()
        size = int(p[1]) if len(p) > 1 else (os.path.getsize(p[0]) if "://" not in p[0] else None)
        out.append((p[0], size))
    return out


def human(n):
    for u in ("B", "kB", "MB", "GB", "TB", "PB"):
        if abs(n) < 1000:
            return f"{n:.1f} {u}"
        n /= 1000
    return f"{n:.1f} EB"


def bad_destination(dest: str) -> str | None:
    d = os.path.realpath(os.path.expanduser(dest))
    home = os.path.realpath(os.path.expanduser("~"))
    if d == home or d.startswith(home + os.sep):
        return "destination is under $HOME: slim outputs go to large storage (project/EOS space)"
    if d.startswith("/afs/") and "/user/" in d:
        return "destination is an AFS user area: slim outputs go to large storage (project/EOS space)"
    return None


def estimate(sizes, measured, free_bytes, margin=0.3, max_frac=0.8):
    unknown = [p for p, s in sizes if s is None]
    if unknown:
        raise ValueError(f"{len(unknown)} input(s) without a size; give 'path size' lines for remote files")
    total_in = sum(s for _, s in sizes)
    ratio = measured["out_bytes"] / measured["in_bytes"]
    est = total_in * ratio * (1 + margin)
    per_file_s = measured.get("seconds", 0.0)
    res = {"n_files": len(sizes), "input_bytes": total_in, "ratio": ratio, "estimate_bytes": int(est),
           "estimate_cpu_hours": round(per_file_s * len(sizes) / 3600, 2), "free_bytes": free_bytes,
           "keep_fraction_events": (measured["n_out"] / measured["n_in"]) if measured.get("n_in") else None}
    res["fits"] = free_bytes is None or est <= max_frac * free_bytes
    return res


def chunks(sizes, max_bytes):
    out, cur, cur_b = [], [], 0
    for p, s in sizes:
        s = s or 0
        if cur and cur_b + s > max_bytes:
            out.append(cur)
            cur, cur_b = [], 0
        cur.append(p)
        cur_b += s
    if cur:
        out.append(cur)
    return out


def compare(a, b):
    """Problems that make two manifests not comparable (data vs simulation)."""
    p = []
    if a["spec_sha256"] != b["spec_sha256"]:
        p.append("selection differs (spec_sha256): data and simulation must use the same slim spec")
    for k in ("tree", "cut"):
        if a.get(k) != b.get(k):
            p.append(f"{k} differs")
    if sorted(a["branches"]) != sorted(b["branches"]):
        p.append("branch lists differ")
    return p


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("estimate")
    e.add_argument("--inputs", required=True)
    e.add_argument("--measured", required=True)
    e.add_argument("--dest", required=True)
    e.add_argument("--free-bytes", type=int, help="free quota (EOS: from `eos quota`)")
    c = sub.add_parser("chunks")
    c.add_argument("--inputs", required=True)
    c.add_argument("--max-gb-per-job", type=float, default=20)
    c.add_argument("--max-readers", type=int, default=4, help="parallel xrootd readers per job (advice)")
    c.add_argument("--out-dir", required=True)
    m = sub.add_parser("compare")
    m.add_argument("manifests", nargs=2)
    a = ap.parse_args(argv)

    if a.cmd == "estimate":
        why = bad_destination(a.dest)
        if why:
            print(f"slim_plan: FAIL {why}", file=sys.stderr)
            return 3
        free = a.free_bytes
        if free is None and os.path.isdir(a.dest):
            free = shutil.disk_usage(a.dest).free
        try:
            r = estimate(read_sizes(a.inputs), json.loads(Path(a.measured).read_text()), free)
        except ValueError as ex:
            print(f"slim_plan: {ex}", file=sys.stderr)
            return 1
        print(json.dumps(r, indent=1))
        print(f"estimate {human(r['estimate_bytes'])} from {human(r['input_bytes'])} in {r['n_files']} files; "
              f"free {human(free) if free is not None else 'unknown'}; ~{r['estimate_cpu_hours']} CPU h")
        if not r["fits"]:
            print("slim_plan: FAIL the estimate exceeds 80 % of the free space; slim harder or free space",
                  file=sys.stderr)
            return 3
        return 0
    if a.cmd == "chunks":
        sz = read_sizes(a.inputs)
        ch = chunks(sz, a.max_gb_per_job * 1e9)
        out = Path(a.out_dir)
        out.mkdir(parents=True, exist_ok=True)
        width = max(3, int(math.log10(max(len(ch), 1))) + 1)
        for i, files in enumerate(ch):
            (out / f"chunk_{i:0{width}d}.txt").write_text("\n".join(files) + "\n")
        print(f"{len(ch)} chunk(s) in {out}; run at most {a.max_readers} parallel readers per job and limit "
              f"concurrent jobs (e.g. HTCondor max_materialize) so the storage is not flooded")
        return 0
    probs = compare(*(json.loads(Path(p).read_text()) for p in a.manifests))
    for p in probs:
        print(f"compare: FAIL {p}", file=sys.stderr)
    if not probs:
        print("compare: same tree, branches and cut")
    return 3 if probs else 0


if __name__ == "__main__":
    sys.exit(main())
