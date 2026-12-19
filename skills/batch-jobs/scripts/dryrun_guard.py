#!/usr/bin/env python3
"""Dry-run guard for a Snakemake batch submission: exit nonzero if the run would do anything it should not.

Checks the jobs of `snakemake -n` (run here, or read from a saved dry-run log):
  - every job's rule is in --allowed-rules;
  - no output belongs to another slice (a path component or token equal to another slice name);
  - optionally, at most --max-jobs jobs.

    dryrun_guard.py --snakemake "snakemake -s Snakefile" --allowed-rules select slim --slice 2024a \
        --slices 2024a,2024b -- all_2024a
    dryrun_guard.py --from-file dryrun.log --allowed-rules select slim --slice 2024a --slices 2024a,2024b

Exit codes: 0 ok, 1 usage, 2 the dry run itself failed, 3 a forbidden rule or output would run.
Stdlib only. Works with the dry-run text of snakemake 7 and 8.
"""
from __future__ import annotations

import argparse
import re
import shlex
import subprocess
import sys

RULE_RE = re.compile(r"^\s*(?:local)?(?:rule|checkpoint) ([A-Za-z_][\w]*):\s*$")
OUT_RE = re.compile(r"^\s+output:\s*(.*)$")
FORBIDDEN_FLAGS = ("--unlock", "--touch", "-t", "--forceall", "-F", "--cleanup-metadata")


def parse_dryrun(text: str) -> list[dict]:
    """[{rule, outputs}] for every job block in a snakemake dry-run log."""
    jobs, cur = [], None
    for line in text.splitlines():
        m = RULE_RE.match(line)
        if m:
            cur = {"rule": m.group(1), "outputs": []}
            jobs.append(cur)
            continue
        m = OUT_RE.match(line)
        if m and cur is not None:
            cur["outputs"] += [p.strip() for p in m.group(1).split(",") if p.strip()]
    return jobs


def slice_token_re(name: str) -> re.Pattern:
    return re.compile(r"(^|[/_.\-])" + re.escape(name) + r"($|[/_.\-])")


def check(jobs, allowed, slice_=None, slices=(), max_jobs=None) -> list[str]:
    problems = []
    allowed = set(allowed)
    others = [s for s in slices if s and s != slice_]
    pats = {s: slice_token_re(s) for s in others}
    for j in jobs:
        if allowed and j["rule"] not in allowed:
            problems.append(f"rule {j['rule']} is not in --allowed-rules")
        for o in j["outputs"]:
            for s, p in pats.items():
                if p.search(o):
                    problems.append(f"rule {j['rule']} would write {o}, which belongs to slice {s}")
    if max_jobs is not None and len(jobs) > max_jobs:
        problems.append(f"{len(jobs)} jobs > --max-jobs {max_jobs}")
    return problems


def run_dryrun(snakemake: str, allowed, targets, extra=(), timeout=600):
    cmd = shlex.split(snakemake) + ["-n"] + list(extra)
    if allowed:
        cmd += ["--allowed-rules", *allowed]
    if targets:
        cmd += ["--", *targets]
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout + p.stderr


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--snakemake", help="snakemake command, e.g. 'snakemake -s Snakefile'")
    ap.add_argument("--from-file", help="read a saved dry-run log instead of running snakemake")
    ap.add_argument("--allowed-rules", nargs="+", default=[], required=True)
    ap.add_argument("--slice")
    ap.add_argument("--slices", default="", help="comma-separated list of every slice name")
    ap.add_argument("--max-jobs", type=int)
    ap.add_argument("--extra", default="", help="extra snakemake arguments (quoted)")
    ap.add_argument("targets", nargs="*")
    a = ap.parse_args(argv)
    extra = shlex.split(a.extra)
    bad = [f for f in extra if f in FORBIDDEN_FLAGS]
    if bad:
        print(f"[guard] refused: {' '.join(bad)} must never be part of a batch submission", file=sys.stderr)
        return 3
    if a.from_file:
        text, rc = open(a.from_file).read(), 0
    elif a.snakemake:
        rc, text = run_dryrun(a.snakemake, a.allowed_rules, a.targets, extra)
    else:
        ap.error("give --snakemake or --from-file")
        return 1
    if rc != 0:
        print("[guard] dry run failed (a needed input is produced by a rule that is not allowed, or a lock):",
              file=sys.stderr)
        print("\n".join(text.strip().splitlines()[-15:]), file=sys.stderr)
        return 2
    jobs = parse_dryrun(text)
    problems = check(jobs, a.allowed_rules, a.slice, [s.strip() for s in a.slices.split(",")], a.max_jobs)
    rules = sorted({j["rule"] for j in jobs})
    print(f"[guard] {len(jobs)} job(s); rules: {', '.join(rules) if rules else 'none (nothing to do)'}")
    if problems:
        for p in problems:
            print(f"[guard] FAIL {p}", file=sys.stderr)
        return 3
    print("[guard] OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
