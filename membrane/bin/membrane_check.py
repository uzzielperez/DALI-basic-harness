#!/usr/bin/env python3
"""Membrane gate: check a file path against the approved-crossings allowlist
and the protected-results scopes.

Exit 0 = approved (may be read/quoted, still pass through membrane_filter.py).
Exit 1 = denied. Exit 2 = no allowlist configured.

Order of checks: hard denials (de-id state, blinding keys) -> protected
scopes (read those only via membrane_view.py; a file the human listed in
<root>/.dali/membrane/exempt-protected.txt skips this step only) -> '!'
denials -> allowlist. An exempted file still needs the allowlist; its approval
prints "OK ... (ALLOW: exempt from protected scope)" and is logged as EXEMPT.

The path is checked as given and after resolving symlinks, and an allowed file
is also compared by content with the protected results (copies, renames).

Policy: the workspace override <root>/.dali/membrane/{approved-crossings,
protected-results}.txt (searched from the workspace AND from the file upwards),
else the shipped config. --allowlist, $MEMBRANE_ALLOWLIST, --protected and
$MEMBRANE_PROTECTED can only tighten it. Printed paths are pseudonymized.

Usage: membrane_check.py [--workspace WS] [--allowlist FILE] [--protected FILE]
                         [--quiet] path [path...]
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import membrane_common as mc  # noqa: E402

DEFAULT_ALLOWLIST = mc.DEFAULT_ALLOWLIST
load_allowlist = mc.load_allowlist
relpath = mc.relpath


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default=os.environ.get("BUBBLE", "."))
    ap.add_argument("--allowlist", default=None)
    ap.add_argument("--protected", action="append", default=[],
                    help="extra protected-results config (repeatable)")
    ap.add_argument("--quiet", action="store_true")
    ap.add_argument("paths", nargs="+")
    args = ap.parse_args()

    al, _ = mc.resolve_allowlist(args.workspace)
    for p in [al] + mc.extra_allowlists(args.allowlist):
        if not os.path.exists(p):
            print("membrane: no allowlist", file=sys.stderr)
            return 2
    from membrane_filter import Membrane
    m = Membrane(args.workspace, args.protected, value_scrub=False)

    for n, pat, why in m.prot.exempt_rejected:
        print("membrane: %s line %d ignored (%s): %s" % (mc.EXEMPT_FILE, n, why, m.process(pat).strip()),
              file=sys.stderr)
    rc = 0
    for p in args.paths:
        ok, rp, reason = mc.gate(p, args.workspace, args.allowlist, m.prot)
        if not ok:
            rc = 1
            if reason.startswith(("denylist", "hard")) and "/" in rp:
                # the names of raw files and credentials are not repeated
                rp = os.path.join(os.path.dirname(rp), m.token_for(os.path.basename(rp), "PATH"))
        if not args.quiet:
            rp = m.process(rp).strip()
            if ok and mc.EXEMPT_TAG in reason:
                print("OK    %s (ALLOW: %s)" % (rp, mc.EXEMPT_TAG))
            else:
                print("OK    %s" % rp if ok else "DENY  %s (%s)" % (rp, reason))
        if ok:
            mc.note_exempt(args.workspace, "membrane_check", rp, reason)
    m.flush()
    return rc


if __name__ == "__main__":
    sys.exit(mc.safe_main("membrane_check", main))
