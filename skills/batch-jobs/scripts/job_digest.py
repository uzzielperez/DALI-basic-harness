#!/usr/bin/env python3
"""Job-status digest for HTCondor (and Slurm): one markdown block a human or a notifier can read.

    job_digest.py                                    # runs condor_q -json for the current user
    job_digest.py --condor-json q.json               # from a saved `condor_q -json` (tests, offline)
    job_digest.py --slurm-text squeue.txt            # from `squeue -h -o "%i|%j|%T|%M|%r"`
    job_digest.py --logs logs/batch                  # add the last "snakemake exit N" of each *.out

Groups by batch name: idle / running / held (with the hold reason) / other. Held jobs and nonzero exits
are listed first, because they need a human. No job arguments or environment are printed (they can hold
paths or tokens). Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

STATUS = {1: "idle", 2: "running", 3: "removed", 4: "completed", 5: "held", 6: "transferring", 7: "suspended"}
EXIT_RE = re.compile(r"snakemake exit (\d+)")


def from_condor(ads):
    jobs = []
    for ad in ads:
        jobs.append({"id": f"{ad.get('ClusterId')}.{ad.get('ProcId', 0)}",
                     "batch": ad.get("JobBatchName") or f"cluster {ad.get('ClusterId')}",
                     "state": STATUS.get(int(ad.get("JobStatus", 0)), "unknown"),
                     "reason": (ad.get("HoldReason") or "").split(". ")[0][:160]})
    return jobs


def from_slurm(text):
    m = {"PENDING": "idle", "RUNNING": "running", "COMPLETED": "completed", "FAILED": "held",
         "CANCELLED": "removed", "TIMEOUT": "held", "OUT_OF_MEMORY": "held"}
    jobs = []
    for line in text.splitlines():
        p = line.strip().split("|")
        if len(p) < 3:
            continue
        jobs.append({"id": p[0], "batch": p[1], "state": m.get(p[2], p[2].lower()),
                     "reason": p[4] if len(p) > 4 and p[2] != "RUNNING" else ""})
    return jobs


def log_exits(logdir):
    """{log stem: last snakemake exit code} from *.out files."""
    out = {}
    for f in sorted(Path(logdir).glob("*.out")):
        codes = EXIT_RE.findall(f.read_text(errors="replace"))
        if codes:
            out[f.stem] = int(codes[-1])
    return out


def digest(jobs, exits=None, title="Batch jobs"):
    by = defaultdict(lambda: defaultdict(list))
    for j in jobs:
        by[j["batch"]][j["state"]].append(j)
    lines = [f"**{title}**: {len(jobs)} job(s) in {len(by)} batch(es)"]
    held = [j for j in jobs if j["state"] == "held"]
    bad = {k: v for k, v in (exits or {}).items() if v != 0}
    if held or bad:
        lines.append("")
        lines.append("Needs attention:")
        for j in held:
            lines.append(f"- held {j['id']} ({j['batch']}): {j['reason'] or 'no reason given'}")
        for k, v in bad.items():
            lines.append(f"- {k}: snakemake exit {v}")
    lines.append("")
    lines.append("| batch | idle | running | held | other |")
    lines.append("|---|---|---|---|---|")
    for b in sorted(by):
        s = by[b]
        other = sum(len(v) for k, v in s.items() if k not in ("idle", "running", "held"))
        lines.append(f"| {b} | {len(s['idle'])} | {len(s['running'])} | {len(s['held'])} | {other} |")
    if exits:
        ok = sum(1 for v in exits.values() if v == 0)
        lines.append("")
        lines.append(f"Finished logs: {ok} ok, {len(bad)} failed.")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--condor-json")
    ap.add_argument("--slurm-text")
    ap.add_argument("--logs")
    ap.add_argument("--title", default="Batch jobs")
    a = ap.parse_args(argv)
    if a.slurm_text:
        jobs = from_slurm(Path(a.slurm_text).read_text())
    else:
        if a.condor_json:
            raw = Path(a.condor_json).read_text()
        else:
            p = subprocess.run(["condor_q", "-json", "-attributes",
                                "ClusterId,ProcId,JobStatus,HoldReason,JobBatchName"],
                               capture_output=True, text=True, timeout=120)
            if p.returncode != 0:
                print("job_digest: condor_q failed (Kerberos ticket? schedd?)", file=sys.stderr)
                return 2
            raw = p.stdout
        jobs = from_condor(json.loads(raw) if raw.strip() else [])
    exits = log_exits(a.logs) if a.logs else None
    print(digest(jobs, exits, a.title))
    held = any(j["state"] == "held" for j in jobs) or any(v != 0 for v in (exits or {}).values())
    return 1 if held else 0


if __name__ == "__main__":
    sys.exit(main())
