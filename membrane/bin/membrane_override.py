#!/usr/bin/env python3
"""membrane_override: the human lets a specific file or pattern through the membrane.

    membrane_override.py --workspace . list
    membrane_override.py --workspace . add pass       'config/mc_corrections.yaml' --reason "input paths, no results"
    membrane_override.py --workspace . add redact     'docs/NORMALISATION_PLAN.md'             --reason "plan; hide protected values"
    membrane_override.py --workspace . add redact-all 'validation_out/x/fit.log'               --reason "structure only"
    membrane_override.py --workspace . remove 'docs/NORMALISATION_PLAN.md'

Kinds:
  pass        the file crosses as it is (normal reads allowed)
  redact      the file crosses only through membrane_filter.py --files / membrane_tail.py,
              with the values of protected results replaced by [PROTECTED]
  redact-all  as redact, with every number hidden

Overrides never lift hard denials (blinding keys, de-identification state) or the '!' lines of
approved-crossings.txt. Every crossing granted by an override is logged as OVERRIDE in the
membrane events log.

Who may use it: the HUMAN. `add` and `remove` refuse inside an agent session (CLAUDECODE,
DALI_AGENT, OPENCODE set) and ask the human to type the pattern back. Those checks can be faked
from any shell of the same account, so they are a speed bump, not the control. The controls are:
the audit hook reports any agent write into .dali/membrane/ (this file included), every line
carries who and when, and the file is in git, so each override is reviewed in the history.
Agents must never run add/remove, and never ask for an override in order to read a result.
"""
import argparse
import datetime as dt
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import membrane_common as mc  # noqa: E402

AGENT_VARS = ("CLAUDECODE", "DALI_AGENT", "OPENCODE", "CLAUDE_CODE_ENTRYPOINT")


def path_of(ws):
    root = mc.find_policy_root(ws)
    if not root:
        sys.exit("membrane_override: no .dali/membrane/ policy above %s" % ws)
    return os.path.join(root, mc.OVERRIDE_DIR, mc.OVERRIDES_FILE), root


def human_only(pattern):
    if any(os.environ.get(v) for v in AGENT_VARS):
        sys.exit("membrane_override: refused inside an agent session. The human runs this "
                 "in their own terminal.")
    if not sys.stdin.isatty():
        sys.exit("membrane_override: refused: needs an interactive terminal.")
    typed = input("Type the pattern again to confirm: ").strip()
    if typed != pattern:
        sys.exit("membrane_override: not confirmed.")


def main():
    ap = argparse.ArgumentParser(description="human overrides of the membrane")
    ap.add_argument("--workspace", default=".")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    a = sub.add_parser("add")
    a.add_argument("kind", choices=mc.OVERRIDE_KINDS)
    a.add_argument("pattern")
    a.add_argument("--reason", required=True)
    r = sub.add_parser("remove")
    r.add_argument("pattern")
    args = ap.parse_args()
    path, root = path_of(args.workspace)

    if args.cmd == "list":
        ovs = mc.load_overrides(root)
        if not ovs:
            print("no overrides (%s)" % os.path.relpath(path, root))
        for k, p, why in ovs:
            print("%-10s %-50s # %s" % (k, p, why))
        return 0

    human_only(args.pattern)
    lines = open(path).read().splitlines() if os.path.isfile(path) else [
        "# Human overrides of the membrane (membrane_override.py). Only the human edits this file.",
        "# kind: PATTERN   # reason (who, date). Kinds: pass | redact | redact-all."]
    if args.cmd == "add":
        stamp = "%s, %s" % (getpass.getuser(), dt.date.today().isoformat())
        reason = " ".join(args.reason.replace("#", " ").split())
        lines.append("%s: %s   # %s (%s)" % (args.kind, args.pattern, reason, stamp))
    else:
        keep = [ln for ln in lines if ln.partition("#")[0].partition(":")[2].strip() != args.pattern]
        if len(keep) == len(lines):
            sys.exit("membrane_override: no override for %s" % args.pattern)
        lines = keep
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
    mc.append_event(mc.events_log_path(args.workspace), "POLICY", "membrane_override",
                    "%s %s" % (args.cmd, args.pattern), "")
    print("membrane_override: %s %s (commit %s to keep it reviewed)"
          % (args.cmd, args.pattern, os.path.relpath(path, root)))
    return 0


if __name__ == "__main__":
    sys.exit(mc.safe_main("membrane_override", main))
