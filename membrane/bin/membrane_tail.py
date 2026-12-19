#!/usr/bin/env python3
"""Tail a log through the membrane: last N lines, secret-redacted and
pseudonymized. Refuses files the allowlist gate denies (including protected
results and hard denials).

Usage: membrane_tail.py [--workspace WS] [--allowlist FILE] [--protected FILE]
                        [-n 20] file.log [file.log ...]
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import membrane_common as mc  # noqa: E402
import membrane_index as mi  # noqa: E402
from membrane_filter import Membrane  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default=os.environ.get("BUBBLE", "."))
    ap.add_argument("--allowlist", default=None,
                    help="extra allowlist; it can only tighten the workspace policy")
    ap.add_argument("--protected", action="append", default=[],
                    help="extra protected-results config (repeatable)")
    ap.add_argument("-n", type=int, default=20)
    ap.add_argument("files", nargs="+")
    args = ap.parse_args()

    al, _ = mc.resolve_allowlist(args.workspace)
    for p in [al] + mc.extra_allowlists(args.allowlist):
        if not os.path.exists(p):
            print("membrane_tail: no allowlist", file=sys.stderr)
            return 2
    m = Membrane(args.workspace, args.protected)
    denied, hidden = [], set()
    for fn in args.files:
        ok, rp, reason = mc.gate(fn, args.workspace, args.allowlist, m.prot)
        if reason.startswith((mi.NUMBERS_ONLY, mc.REDACT_ALL)):     # readable, with every number hidden
            ok = True
            hidden.add(fn)
        elif reason.startswith(mc.REDACT):         # human override: readable, protected values scrubbed
            ok = True
        if ok and reason.startswith("override"):
            mc.append_event(mc.events_log_path(args.workspace), "OVERRIDE", "membrane_tail", rp, reason)
        if ok:
            mc.note_exempt(args.workspace, "membrane_tail", m.process(rp).strip(), reason)
        if ok and not os.path.isfile(fn):
            ok, reason = False, "not a readable file"
        if not ok:
            denied.append("%s (%s)" % (rp, reason))
    if denied:
        print("membrane_tail: DENIED by allowlist: %s" % m.process(", ".join(denied)),
              file=sys.stderr)
        mc.append_event(mc.events_log_path(args.workspace), "REFUSED", "membrane_tail",
                        m.process(", ".join(denied)), "")
        m.flush()
        return 1

    for fn in args.files:
        try:
            with open(fn, "rb") as f:
                lines = f.read().decode("utf-8", "replace").splitlines(True)
                lines = lines[-args.n:] if args.n > 0 else []
        except OSError as e:
            print("membrane_tail: cannot read %s: %s" % (m.process(fn), m.process(str(e))),
                  file=sys.stderr)
            m.flush()
            return 1
        print("===== %s (last %d lines, membrane-filtered) =====" %
              (m.process(os.path.basename(fn)), len(lines)))
        m.hide_numbers = fn in hidden
        sys.stdout.write(m.process("".join(lines)))
        m.hide_numbers = False
    m.flush()
    m.report()
    if m.secret_hits:
        sys.stderr.write("membrane: %d secret pattern hit(s) redacted\n" % m.secret_hits)
    return 0


if __name__ == "__main__":
    sys.exit(mc.safe_main("membrane_tail", main))
