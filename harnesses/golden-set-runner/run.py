#!/usr/bin/env python3
"""golden-set-runner — a domain-free execute→validate→correct loop.

This is the harness with the task left blank: it runs a list of *checks*,
applies *gates* to their results, and on failure applies a pre-declared
*remedy* from harness.yaml and retries. It ships with a trivial built-in check
kind (`file_contains`) so it runs out of the box; replace or add kinds for your
task.

Stdlib only. No network, no model, no API keys. Reproducible from runs/<id>/ alone.

    python3 run.py --plan      # print plan + gates, run nothing
    python3 run.py             # one loop (PLAN→EXECUTE→VALIDATE→CORRECT)
    python3 run.py --report    # re-render the latest run's report.md

Exit codes: 0 all gates passed · 1 a gate failed · 2 harness misconfigured.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from pathlib import Path

try:
    import yaml  # optional; falls back to a tiny reader below
except Exception:  # pragma: no cover
    yaml = None

ROOT = Path(__file__).resolve().parent


# ------------------------------------------------------------------ config I/O
def load_yaml(path: Path):
    text = path.read_text(encoding="utf-8")
    if yaml is not None:
        return yaml.safe_load(text)
    return _mini_yaml(text)  # stdlib fallback (flat key: value + lists of maps)


def _mini_yaml(text: str):
    """Very small YAML subset: nested maps, lists of maps, scalars. Enough for
    the shipped harness.yaml/eval files; install PyYAML for full syntax."""
    root: dict = {}
    stack = [(-1, root)]

    def coerce(v: str):
        v = v.strip()
        if v in ("", "~", "null"):
            return None
        if v[0] in "\"'" and v[-1] == v[0]:
            return v[1:-1]
        low = v.lower()
        if low in ("true", "false"):
            return low == "true"
        try:
            return int(v)
        except ValueError:
            try:
                return float(v)
            except ValueError:
                return v

    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip(" "))
        line = raw.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if line.startswith("- "):
            item = line[2:].strip()
            if not isinstance(parent, list):
                continue
            if ":" in item:  # a map item; open a dict for it
                d: dict = {}
                parent.append(d)
                k, _, v = item.partition(":")
                d[k.strip()] = coerce(v)
                stack.append((indent + 1, d))
            else:
                parent.append(coerce(item))
            continue
        if line.endswith(":"):  # open a child map or list
            key = line[:-1].strip()
            child: dict = {}
            if isinstance(parent, dict):
                parent[key] = child
            stack.append((indent, child))
            continue
        k, _, v = line.partition(":")
        if isinstance(parent, dict):
            parent[k.strip()] = coerce(v)
    return root


def load_lists(path: Path):
    """Golden/negative files: a list of check dicts."""
    data = load_yaml(path)
    if isinstance(data, dict):
        return data.get("checks", [])
    return data or []


# ------------------------------------------------------------------ check kinds
def check_file_contains(check: dict, cfg: dict) -> bool:
    """expect_keywords must literally appear in the named file(s)."""
    target = ROOT / check["file"]
    if not target.is_file():
        return False
    text = target.read_text(encoding="utf-8", errors="replace").lower()
    terms = check.get("expect_keywords", [])
    return all(t.lower() in text for t in terms)


def check_command_zero(check: dict, cfg: dict) -> bool:
    """A check passes iff its shell command exits 0 (the task's own test)."""
    import subprocess

    rc = subprocess.run(check["command"], shell=True, cwd=ROOT).returncode
    return rc == 0


KINDS = {
    "file_contains": check_file_contains,
    "command_zero": check_command_zero,
}


# ------------------------------------------------------------------ the loop
def config_hash(cfg: dict) -> str:
    blob = json.dumps(cfg, sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()[:12]


def run_checks(checks, cfg):
    results = []
    for c in checks:
        kind = c.get("kind", "file_contains")
        fn = KINDS.get(kind)
        if fn is None:
            results.append({**c, "pass": False, "error": f"unknown kind {kind}"})
            continue
        try:
            results.append({**c, "pass": bool(fn(c, cfg))})
        except Exception as exc:  # a crashing check is a failed check
            results.append({**c, "pass": False, "error": str(exc)})
    return results


def gate_tiers(golden_results, cfg):
    """tier1_min: fraction of tier-1 checks that must pass."""
    t1 = [r for r in golden_results if r.get("tier", 1) == 1]
    if not t1:
        return False, "no tier-1 checks defined"
    rate = sum(r["pass"] for r in t1) / len(t1)
    need = cfg.get("gates", {}).get("tier1_min", 1.0)
    return rate >= need, f"tier1 pass rate {rate:.2f} (need {need:.2f})"


def gate_negative(neg_results, cfg):
    """Negative controls must FAIL. If every negative passes, the harness is
    grading nothing — that is a gate failure, not a success."""
    if not neg_results:
        return False, "no negative controls defined (rule 2)"
    return any(not r["pass"] for r in neg_results), \
        f"{sum(not r['pass'] for r in neg_results)}/{len(neg_results)} negatives failed (need >=1)"


def apply_remedy(attempt, cfg):
    remedies = cfg.get("remedies", [])
    if attempt - 1 < len(remedies):
        return remedies[attempt - 1]
    return None


def write_report(run_dir: Path, cfg, plan, attempts):
    lines = [f"# Harness run {run_dir.name}", "",
             f"config hash: `{config_hash(cfg)}`", "",
             "## Plan", *[f"- {p}" for p in plan], "", "## Attempts"]
    for a in attempts:
        lines.append(f"### Attempt {a['attempt']}")
        for g in a["gates"]:
            lines.append(f"- gate `{g['gate']}`: {'PASS' if g['pass'] else 'FAIL'} — {g['detail']}")
        if a.get("remedy"):
            lines.append(f"- remedy applied: `{a['remedy']}`")
        lines.append("")
    lines.append("## Reproduce")
    lines.append("```bash\npython3 run.py\n```")
    (run_dir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--report", action="store_true")
    args = ap.parse_args(argv)

    try:
        cfg = load_yaml(ROOT / "harness.yaml")
        golden = load_lists(ROOT / "evals" / "golden.yaml")
        negative = load_lists(ROOT / "evals" / "negative.yaml")
    except Exception as exc:
        print(f"misconfigured: {exc}", file=sys.stderr)
        return 2

    plan = [f"task: {cfg.get('task', '(unnamed)')}",
            f"golden checks: {len(golden)}  negative controls: {len(negative)}",
            f"max_attempts: {cfg.get('run', {}).get('max_attempts', 3)}",
            "gates: tier1_min, negative_control_present"]
    if args.plan:
        print("\n".join(["PLAN"] + [f"  - {p}" for p in plan]))
        return 0

    if args.report:
        runs = sorted((ROOT / "runs").glob("*"))
        if not runs:
            print("no runs yet", file=sys.stderr)
            return 2
        write_report(runs[-1], cfg, plan, json.loads((runs[-1] / "attempts.json").read_text()))
        print(f"re-rendered {runs[-1] / 'report.md'}")
        return 0

    run_dir = ROOT / "runs" / time.strftime("%Y%m%d-%H%M%S")
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "config.yaml").write_text((ROOT / "harness.yaml").read_text(), encoding="utf-8")

    max_attempts = int(cfg.get("run", {}).get("max_attempts", 3))
    attempts = []
    verdict = 1
    for attempt in range(1, max_attempts + 1):
        gres = run_checks(golden, cfg)
        nres = run_checks(negative, cfg)
        g1, d1 = gate_tiers(gres, cfg)
        g2, d2 = gate_negative(nres, cfg)
        gates = [{"gate": "tier1_min", "pass": g1, "detail": d1},
                 {"gate": "negative_control", "pass": g2, "detail": d2}]
        entry = {"attempt": attempt, "gates": gates, "golden": gres, "negative": nres}
        remedy = None
        if not (g1 and g2) and attempt < max_attempts:
            remedy = apply_remedy(attempt, cfg)
            entry["remedy"] = remedy
        attempts.append(entry)
        (run_dir / f"attempt-{attempt}.json").write_text(
            json.dumps(entry, indent=2), encoding="utf-8")
        print(f"attempt {attempt}: " + "  ".join(
            f"{g['gate']}={'PASS' if g['pass'] else 'FAIL'}" for g in gates))
        if g1 and g2:
            verdict = 0
            break
        if remedy:
            print(f"  remedy: {remedy}")

    (run_dir / "attempts.json").write_text(json.dumps(attempts, indent=2), encoding="utf-8")
    write_report(run_dir, cfg, plan, attempts)
    print(f"verdict: {'PASS' if verdict == 0 else 'FAIL'}  run: {run_dir}")
    return verdict


if __name__ == "__main__":
    raise SystemExit(main())
