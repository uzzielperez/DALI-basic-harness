#!/usr/bin/env python3
"""Preflight before submitting batch jobs: credentials, committed code, locks, and an EOS circuit breaker.

    preflight.py --repo . --code-paths scripts rules Snakefile
    preflight.py --repo . --need-proxy                       # grid jobs: a valid VOMS proxy too
    preflight.py --repo . --probe /eos/<experiment>/<area>   # EOS circuit breaker (one stat, with a timeout)

Checks (exit 0 only if all pass):
  kerberos   `klist -s` succeeds (HTCondor and EOS need a ticket)
  proxy      `voms-proxy-info --exists --valid 1:00` (only with --need-proxy)
  committed  no uncommitted changes in --code-paths (jobs must run committed code)
  locks      no .snakemake/locks in the repo: another snakemake may be running. Never --unlock while
             others run; wait, or ask the human.
  eos        each --probe path answers a single `stat` within --timeout seconds. If it hangs, the
             breaker trips: a file under state/ records it, the check fails, and every later preflight
             refuses until the human deletes that file. Never retry a hanging EOS path in parallel.
Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path


def sh(cmd, timeout=30):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, p.stdout + p.stderr
    except FileNotFoundError:
        return 127, f"{cmd[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, "timeout"


def check_kerberos(run=sh):
    rc, _ = run(["klist", "-s"])
    return rc == 0, "Kerberos ticket valid" if rc == 0 else "no valid Kerberos ticket: run kinit"


def check_proxy(run=sh):
    rc, _ = run(["voms-proxy-info", "--exists", "--valid", "1:00"])
    return rc == 0, ("grid proxy valid for 1 h or more" if rc == 0 else
                     "no valid grid proxy: the human creates it in their own terminal (voms-proxy-init)")


def check_committed(repo, paths, run=sh):
    rc, out = run(["git", "-C", str(repo), "status", "--porcelain", "--", *paths])
    if rc != 0:
        return False, "git status failed"
    dirty = [l for l in out.splitlines() if l.strip()]
    return not dirty, ("code committed" if not dirty else f"{len(dirty)} uncommitted path(s): commit first")


def check_locks(repo):
    d = Path(repo) / ".snakemake" / "locks"
    locks = list(d.iterdir()) if d.is_dir() else []
    return not locks, ("no snakemake locks" if not locks else
                       f"{len(locks)} snakemake lock(s): another run may be active. Do not --unlock; wait or ask")


def breaker_file(repo):
    return Path(repo) / "state" / "eos_breaker.json"


def check_eos(repo, path, timeout=20, run=sh):
    bf = breaker_file(repo)
    if bf.exists():
        return False, f"EOS circuit breaker is open ({bf}); a human must check EOS and delete the file"
    rc, _ = run(["stat", "-c", "%n", path], timeout=timeout)
    if rc == 124:
        bf.parent.mkdir(parents=True, exist_ok=True)
        bf.write_text(json.dumps({"path": path, "time": int(time.time()), "timeout_s": timeout}))
        return False, f"EOS path hung for {timeout} s: breaker tripped. Stop, report the path, do not retry"
    return rc == 0, ("EOS path answers" if rc == 0 else f"EOS path not reachable (rc {rc})")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--repo", default=".")
    ap.add_argument("--code-paths", nargs="+", default=["."])
    ap.add_argument("--need-proxy", action="store_true")
    ap.add_argument("--probe", nargs="*", default=[])
    ap.add_argument("--timeout", type=int, default=20)
    a = ap.parse_args(argv)
    results = [("kerberos",) + check_kerberos()]
    if a.need_proxy:
        results.append(("proxy",) + check_proxy())
    results.append(("committed",) + check_committed(a.repo, a.code_paths))
    results.append(("locks",) + check_locks(a.repo))
    for p in a.probe:                      # sequential, one stat each; stop at the first hang
        ok, msg = check_eos(a.repo, p, a.timeout)
        results.append(("eos",) + (ok, msg))
        if not ok:
            break
    for name, ok, msg in results:
        print(f"[preflight] {'PASS' if ok else 'FAIL'} {name}: {msg}")
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    sys.exit(main())
