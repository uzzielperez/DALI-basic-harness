#!/usr/bin/env python3
"""membrane_view: read protected results IN CODE, print only what may cross.

The gate (membrane_check.py) refuses protected files. This tool reads them
itself and prints only:

  list    FILE            quantity NAMES available (no values)
  verdict FILE --ref REF  converged (fit status == 0), covQual, and per
                          quantity the pull (FILE - REF)/sigma rounded to
                          0.1 sigma with PASS/FAIL against --tol (default 1.0).
                          Protected inputs: beyond 5 sigma only "> 5" is shown.
  shift   A B             relative shift (B - A)/|A| in %, rounded
                          (--digits 1 by default, at most 2; 1 if protected).
                          Protected inputs: beyond 20 % only "> 20%" is shown.
  same    A B             1 if a quantity is bit-identical in A and B, else 0.
                          Protected files that are not registered get ONE answer
                          for the file as a whole (see below)
  blind   FILE            value * k + c; k and c are derived from a secret
                          master key, the file content and the quantity name,
                          so no two files share a transform
  fingerprint FILE...     the lines a HUMAN pastes into
                          .dali/membrane/approved-references.txt to allow
                          verdict/shift on these files
  index                   bring the protected-value index up to date
                          (prints counts only)

Why registration: a pull or a shift against a file whose numbers the caller
chose is a ruler that measures the other file. So verdict and shift on
protected files need BOTH files in approved-references.txt, by content. A file
compared with itself needs no registration. `same` can confirm a guess, so for
unregistered protected files it needs the same quantities in both (at least 3),
says only whether ALL are identical, and has a small daily budget.

Inputs must be protected, or allowed by the gate. If one input is protected,
all must be. Inputs are JSON (or YAML if PyYAML is importable).
Optional --q NAME (repeatable, fnmatch) selects quantities.
Every call is appended to the workspace's membrane_events.log when the
workspace carries .dali/membrane.on (or $MEMBRANE_EVENTS_LOG is set).

Usage: membrane_view.py [--workspace WS] [--protected FILE] CMD ...
"""
import argparse
import fnmatch
import hashlib
import hmac
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import membrane_common as mc  # noqa: E402
import membrane_index as mi  # noqa: E402
from membrane_filter import Membrane  # noqa: E402

STATUS_KEYS = ("status", "fit_status", "minuit_status")
SAME_PER_DAY = 3         # distinct unregistered pairs
SAME_MIN_Q = 3           # quantities such a pair must share
BLIND_PER_DAY = 50       # distinct files
MAX_PULL = 5.0
MAX_SHIFT = 20.0         # percent
COVQ_KEYS = ("cov_qual", "covQual", "covqual", "cov_quality")


# --------------------------------------------------------------- loading ----
def load(path):
    with open(path, "rb") as f:
        txt = f.read().decode("utf-8", "replace")
    try:
        return json.loads(txt)
    except ValueError:
        pass
    try:
        import yaml
    except ImportError:
        raise SystemExit("membrane_view: not JSON and PyYAML unavailable")
    try:
        return yaml.safe_load(txt)
    except Exception:      # the parser's message quotes the file
        raise SystemExit("membrane_view: the file is neither valid JSON nor valid YAML")


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def quantities(obj):
    """name -> (value, error or None) for every numeric leaf."""
    out = {}

    def walk(o, pre):
        if isinstance(o, dict):
            for k, v in o.items():
                name = "%s.%s" % (pre, k) if pre else str(k)
                if isinstance(v, list) and len(v) == 2 and all(_num(x) for x in v):
                    out[name] = (float(v[0]), abs(float(v[1])))
                elif _num(v):
                    err = None
                    for ek in (k.replace("value", "error"), k + "_err", k + "_error",
                               k.replace("_val", "_err")):
                        if ek != k and _num(o.get(ek)):
                            err = abs(float(o[ek]))
                            break
                    out[name] = (float(v), err)
                else:
                    walk(v, name)
        elif isinstance(o, list):
            for i, v in enumerate(o):
                walk(v, "%s[%d]" % (pre, i))
    walk(obj, "")
    return out


def find_key(obj, keys):
    if isinstance(obj, dict):
        for k in keys:
            if k in obj and _num(obj[k]):
                return obj[k]
        for v in obj.values():
            r = find_key(v, keys)
            if r is not None:
                return r
    return None


def select(q, pats):
    if not pats:
        return q
    return {k: v for k, v in q.items() if any(fnmatch.fnmatch(k, p) for p in pats)}


# -------------------------------------------------------------- blinding ----
def blind_transform(key, fp, name, value):
    """(k, c) for one quantity of one file. k in [0.5, 2] x 10^j with j in
    [-3, 3]; c within 5 x the value's magnitude x 10^j. Derived, not stored."""
    def u(tag):
        d = hmac.new(key, ("blind:%s:%s:%s" % (tag, fp, name)).encode(), hashlib.sha256).digest()
        return int.from_bytes(d[:8], "big") / 2.0 ** 64
    j = 10.0 ** int(u("j") * 7 - 3)
    mag = 10.0 ** round(math.log10(abs(value))) if value else 1.0
    return (0.5 + 1.5 * u("k")) * j, (2 * u("c") - 1) * 5 * mag * j


def safe_name(n):
    """Quantity names come from the file: no long digit runs in them."""
    return re.sub(r"\d{4,}|\d+\.\d+", "#", n)[:80]


UNREG = ("protected files compared here must both be registered by the human in "
         ".dali/membrane/approved-references.txt (ask for it; `membrane_view.py fingerprint FILE...` "
         "prints the lines to add)")


# ------------------------------------------------------------------ main ----
def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--workspace", default=os.environ.get("BUBBLE", "."))
    ap.add_argument("--protected", action="append", default=[])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("list"); s.add_argument("file")
    s = sub.add_parser("verdict"); s.add_argument("file"); s.add_argument("--ref", required=True)
    s.add_argument("--tol", type=float, default=1.0); s.add_argument("--q", action="append")
    s = sub.add_parser("shift"); s.add_argument("a"); s.add_argument("b")
    s.add_argument("--digits", type=int, default=1); s.add_argument("--q", action="append")
    s = sub.add_parser("same"); s.add_argument("a"); s.add_argument("b"); s.add_argument("--q", action="append")
    s = sub.add_parser("blind"); s.add_argument("file"); s.add_argument("--q", action="append")
    s = sub.add_parser("fingerprint"); s.add_argument("files", nargs="+")
    sub.add_parser("index")
    a = ap.parse_args()

    ws = a.workspace
    m = Membrane(ws, a.protected, value_scrub=False)
    prot = m.prot
    log = mc.events_log_path(ws)
    out = []

    def refuse(why):
        mc.append_event(log, "REFUSED", "membrane_view", a.cmd, why)
        raise SystemExit("membrane_view: refused: " + why)

    def owner(p):
        """The workspace the file belongs to: the OUTERMOST policy above it, so
        neither --workspace nor a policy planted further down changes it."""
        r = mc.policy_roots(os.path.dirname(os.path.realpath(p)))
        return os.path.realpath(r[-1] if r else prot.root_dir)

    def fp_of(p):
        with open(p, "rb") as f:
            return mc.fingerprint(owner(p), f.read())

    def check_inputs(paths, compare=False):
        """True if the inputs are protected."""
        flags = []
        for p in paths:
            ok, rp, reason = mc.gate(p, ws, None, prot)
            flags.append(reason.startswith("protected"))
            if ok:      # an exempted file is an ordinary (unprotected) input
                mc.note_exempt(ws, "membrane_view", m.process(rp).strip(), reason)
            if not ok and not flags[-1]:
                refuse("input not approved (%s)" % reason)
            if not os.path.isfile(p):
                refuse("no such file")
        if any(flags) and not all(flags):
            refuse("mixing protected and unprotected inputs would reveal the protected value")
        if compare and any(flags):
            fps = [fp_of(p) for p in paths]
            own = {owner(p) for p in paths}
            refs = mc.approved_refs(own.pop()) if len(own) == 1 else set()
            if not set(fps) <= refs and len(set(fps)) > 1:
                return "unregistered"
        return any(flags)

    if a.cmd == "index":
        ix = mi.index_for(prot.root_dir, prot)
        nf, nh = ix.refresh() if ix else (0, 0)
        out.append("index up to date: %d protected file(s), %d hashes" % (nf, nh))
    elif a.cmd == "fingerprint":
        out.append("# a human adds these lines to .dali/membrane/approved-references.txt")
        for f in a.files:
            check_inputs([f])
            out.append("%s  %s" % (fp_of(f), mc.relpath(os.path.realpath(f), owner(f))))
    elif a.cmd == "list":
        check_inputs([a.file])
        q = quantities(load(a.file))
        for k in sorted(q):
            out.append("%s%s" % (safe_name(k), "  (has error)" if q[k][1] else ""))
        out.append("%d quantities" % len(q))
    elif a.cmd == "verdict":
        pr = check_inputs([a.file, a.ref], compare=True)
        new, ref = load(a.file), load(a.ref)
        st, cq = find_key(new, STATUS_KEYS), find_key(new, COVQ_KEYS)
        out.append("converged: %s" % ("n/a" if st is None else ("yes" if st == 0 else "NO")))
        out.append("covQual: %s" % ("n/a" if cq is None else int(cq) if cq in (-1, 0, 1, 2, 3) else "other"))
        if pr == "unregistered":
            sys.stdout.write(m.process("\n".join(out) + "\n"))
            m.flush()
            refuse(UNREG)
        qn, qr = select(quantities(new), a.q), quantities(ref)
        npass = nfail = nskip = 0
        for k in sorted(qn):
            if k not in qr:
                continue
            sig = qr[k][1] or qn[k][1]
            if not sig:
                nskip += 1
                continue
            pull = round((qn[k][0] - qr[k][0]) / sig, 1) + 0.0
            ok = abs(pull) <= a.tol
            npass += ok; nfail += not ok
            shown = "> %.0f" % MAX_PULL if pr and abs(pull) > MAX_PULL else "%+.1f" % pull
            out.append("%-28s pull %s sigma  %s" % (safe_name(k), shown, "PASS" if ok else "FAIL"))
        out.append("verdict: %s (%d pass, %d fail, %d without error skipped; tol %.1f sigma)"
                   % ("PASS" if nfail == 0 and npass > 0 else "FAIL", npass, nfail, nskip, a.tol))
    elif a.cmd == "shift":
        pr = check_inputs([a.a, a.b], compare=True)
        if pr == "unregistered":
            refuse(UNREG)
        d = max(0, min(1 if pr else 2, a.digits))
        qa, qb = select(quantities(load(a.a)), a.q), quantities(load(a.b))
        for k in sorted(qa):
            if k not in qb:
                continue
            va, vb = qa[k][0], qb[k][0]
            if va == 0:
                txt = "0%" if vb == 0 else "n/a (reference is 0)"
            else:
                s = round((vb - va) / abs(va) * 100, d) + 0.0
                txt = "> %.0f%%" % MAX_SHIFT if pr and abs(s) > MAX_SHIFT else "%+.*f%%" % (d, s)
            out.append("%-28s shift %s" % (safe_name(k), txt))
    elif a.cmd == "same":
        pr = check_inputs([a.a, a.b], compare=True)
        qa, qb = select(quantities(load(a.a)), a.q), quantities(load(a.b))
        if pr == "unregistered":
            if a.q or set(qa) != set(qb) or len(qa) < SAME_MIN_Q:
                refuse("`same` on unregistered protected files needs the same quantities in both "
                       "(at least %d) and no --q" % SAME_MIN_Q)
            for f in (a.a, a.b):
                if not mc.counter_add(owner(f), "same", "-".join(sorted([fp_of(a.a), fp_of(a.b)])), SAME_PER_DAY):
                    refuse("daily budget of %d unregistered `same` comparisons used up" % SAME_PER_DAY)
            out.append("identical: %s (%d quantities; details only for registered files)"
                       % ("yes, all" if all(qa[k] == qb[k] for k in qa) else "no, not all", len(qa)))
            qa = {}
        n1 = 0
        for k in sorted(qa):
            if k not in qb:
                continue
            same = int(qa[k] == qb[k])
            n1 += same
            out.append("%-28s %d" % (safe_name(k), same))
        if qa or pr != "unregistered":
            out.append("identical: %d of %d" % (n1, len([k for k in qa if k in qb])))
    elif a.cmd == "blind":
        check_inputs([a.file])
        fp = fp_of(a.file)
        if not mc.counter_add(owner(a.file), "blind", fp, BLIND_PER_DAY):
            refuse("daily budget of %d blinded files used up" % BLIND_PER_DAY)
        key = mc.master_key(owner(a.file))
        q = select(quantities(load(a.file)), a.q)
        for k in sorted(q):
            kk, cc = blind_transform(key, fp, k, q[k][0])
            err = " +- %.4g" % (q[k][1] * kk) if q[k][1] else ""
            out.append("%-28s blinded %.6g%s" % (safe_name(k), q[k][0] * kk + cc, err))

    text = m.process("\n".join(out) + "\n")
    m.flush()
    sys.stdout.write(text)
    files = [getattr(a, x) for x in ("file", "ref", "a", "b") if getattr(a, x, None)] + getattr(a, "files", [])
    mc.append_event(log, "VIEW-%s" % a.cmd.upper(), "membrane_view",
                    m.process(" ".join(mc.relpath(f, ws) for f in files)), "lines=%d" % len(out))
    m.flush()
    return 0


if __name__ == "__main__":
    sys.exit(mc.safe_main("membrane_view", main))
