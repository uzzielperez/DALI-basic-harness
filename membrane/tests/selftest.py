#!/usr/bin/env python3
"""Self-test for the membrane toolkit. Uses only synthetic fake strings."""
import os
import shutil
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(HERE, "..", "bin")

FAKE_INPUT = """Run2 2018 Bs2PhiGamma BDT_WP_hi selected 1523 events
root://eoslhcb.cern.ch//eos/lhcb/user/c/jdoe01/tuple/data_run2_2018.dst
email me at jdoe01@lxplus.cern.ch or sk-abc123DEF456ghi789
AKIAABCDEFGHIJKLMNOP ghp_0123456789abcdef0123456789abcdef0123
/home/jdoe01/analysis/workflow/Snakefile
MC16a DDQQD|MC16a/14165004/Bs2PhiGamma.mixed
"""

sys.path.insert(0, BIN)
import membrane_common as mc  # noqa: E402


class Workspace(tempfile.TemporaryDirectory):
    """A throwaway workspace. Its membrane state (key, index), which lives
    outside the workspace, goes away with it."""

    def __exit__(self, *a):
        d = mc.state_dir(self.name)
        if os.path.dirname(d) == mc.state_base() and os.path.isdir(d):
            shutil.rmtree(d)
        return super().__exit__(*a)


failures = []
PASSED = []


def check(name, cond, detail=""):
    print("%s %s %s" % ("PASS" if cond else "FAIL", name, detail))
    if not cond:
        failures.append(name)
    else:
        PASSED.append(name)


def run(script, *args, **kw):
    # not the caller's directory: the filter also covers the workspace it runs in
    kw.setdefault("cwd", tempfile.gettempdir())
    return subprocess.run([sys.executable, os.path.join(BIN, script)] + list(args),
                          capture_output=True, text=True, **kw)


with Workspace() as ws:
    # 1. filter redacts secrets and pseudonymizes
    r = run("membrane_filter.py", "--workspace", ws, input=FAKE_INPUT)
    out = r.stdout
    check("exit3-on-secrets", r.returncode == 3, "rc=%d" % r.returncode)
    check("secret-sk-redacted", "sk-abc" not in out and "[REDACTED]" in out)
    check("secret-akia-redacted", "AKIAABC" not in out)
    check("secret-ghp-redacted", "ghp_0123" not in out)
    check("email-redacted", "jdoe01@lxplus" not in out)
    check("path-pseudonymized", "/home/jdoe01" not in out and "<PATH_" in out)
    check("run-pseudonymized", "Run2" not in out and "<DS_" in out)
    check("eos-host-pseudonymized", "eoslhcb.cern.ch" not in out)
    check("mc-simlabel-pseudonymized", "MC16a" not in out)
    check("mapping-written", os.path.exists(os.path.join(ws, ".deid", "mapping.tsv")))
    check("mapping-not-on-stdout", "\t" not in out)
    with open(os.path.join(ws, ".deid", "mapping.tsv")) as f:
        mp = f.read()
    check("mapping-has-originals", "/home/jdoe01" in mp and "Run2" in mp)

    # 2. token stability across invocations
    r2 = run("membrane_filter.py", "--workspace", ws, input="Run2 again\n")
    check("token-stable", "<DS_1>" in r2.stdout, r2.stdout.strip())

    # 3. allowlist gate
    good = os.path.join(ws, "branching_ratio", "output")
    os.makedirs(good, exist_ok=True)
    open(os.path.join(good, "branching_ratio_blind.yaml"), "w").write("x")
    bad = os.path.join(ws, "tuple", "mass_fit")
    os.makedirs(bad, exist_ok=True)
    open(os.path.join(bad, "x.yaml"), "w").write("x")
    open(os.path.join(ws, "secret.p12"), "w").write("x")

    g = run("membrane_check.py", "--workspace", ws, "--quiet",
            os.path.relpath(os.path.join(good, "branching_ratio_blind.yaml"), ws), cwd=ws)
    check("gate-allows-approved", g.returncode == 0, g.stdout + g.stderr)
    g = run("membrane_check.py", "--workspace", ws, "--quiet",
            os.path.relpath(os.path.join(bad, "x.yaml"), ws), cwd=ws)
    check("gate-denies-tuple", g.returncode == 1)
    g = run("membrane_check.py", "--workspace", ws, "--quiet", "secret.p12", cwd=ws)
    check("gate-denies-p12", g.returncode == 1)
    g = run("membrane_check.py", "--workspace", ws, "--quiet", "random/thing.txt", cwd=ws)
    check("gate-denies-unknown", g.returncode == 1)

    # 4. tail refuses denied files, filters approved ones
    logdir = os.path.join(ws, "logs")
    os.makedirs(logdir, exist_ok=True)
    with open(os.path.join(logdir, "run.log"), "w") as f:
        f.write("line1 sk-aaaaaaaaaaaaaaaaa\n" * 50)
    t = run("membrane_tail.py", "--workspace", ws, "-n", "3",
            os.path.join(logdir, "run.log"))
    check("tail-works", t.returncode == 0 and "sk-aaaa" not in t.stdout)
    check("tail-count", t.stdout.count("line1") == 3)
    t = run("membrane_tail.py", "--workspace", ws, os.path.join(bad, "x.yaml"))
    check("tail-refuses-denied", t.returncode == 1)



# ---------------------------------------------------------------- T17 ----
# 5. T16 leak regressions (synthetic strings; the running account is checked
#    too, but only PASS/FAIL is printed, never the name)
import getpass  # noqa: E402
import json  # noqa: E402
ACCT = getpass.getuser()
T16_LEAKS = {
    # leak 1: digit-less account inside a /tmp/ path
    "leak1-digitless-account-tmp": "out=/tmp/jdoe/t07/smk --directory /tmp/jdoe/t07\n",
    # leak 2: /afs/<cell> prefix of a doc/env path
    "leak2-afs-cell-prefix": "export PYTHONPATH=/afs/example.cern.ch/user/j/jdoe/.local/lib:$PYTHONPATH\n"
                             "see /afs/cern.ch/work/j/jdoe/ana/setLCG.sh\n",
    # leak 3: same gap through a Python error message
    "leak3-error-message": "FileNotFoundError: [Errno 2] No such file or directory: "
                           "'/afs/cern.ch/work/j/jdoe/ana/scripts/x.py'\n",
    # leak 4: output of `id -un` / `whoami`
    "leak4-id-un": "jdoe\nuid=1234(jdoe) gid=99(zz) groups=99(zz)\n",
}
env = dict(os.environ, MEMBRANE_EXTRA_USERS="jdoe")
with Workspace() as ws:
    for name, txt in T16_LEAKS.items():
        r = run("membrane_filter.py", "--workspace", ws, input=txt, env=env)
        o = r.stdout
        check(name, "jdoe" not in o and "/afs" not in o and "cern.ch" not in o
              and "/tmp/" not in o, o.strip()[:80])
    r = run("membrane_filter.py", "--workspace", ws,
            input="user %s at /home/%s/x and %s\n" % (ACCT, ACCT, ACCT.upper()))
    check("running-account-hidden-automatically", ACCT not in r.stdout.lower())
    r = run("membrane_filter.py", "--workspace", ws, input="/var/tmp/jdoe/scratch.txt\n", env=env)
    check("var-tmp-root", "/var/tmp" not in r.stdout)
    r = run("membrane_filter.py", "--workspace", ws, input="host lxplus.cern.ch and bare cern.ch.\n")
    check("host-bare-domain", "cern.ch" not in r.stdout, r.stdout.strip())

# 6. protected scopes, view, value scrub, tail --allowlist, hook
CANARY = "1234567.89"
with Workspace() as ws:
    os.makedirs(os.path.join(ws, ".dali", "membrane"))
    with open(os.path.join(ws, ".dali", "membrane", "approved-crossings.txt"), "w") as f:
        f.write("results/*.json\nlogs/*.log\n!*.root\n")
    with open(os.path.join(ws, ".dali", "membrane", "protected-results.txt"), "w") as f:
        f.write("root: results\nroot: logs\nyear: 2031\nrun: blindrun-7\n")
    os.makedirs(os.path.join(ws, "results", "fit_2031"))
    os.makedirs(os.path.join(ws, "logs"))
    dec = os.path.join(ws, "results", "fit_2031", "summary.json")
    ref = os.path.join(ws, "results", "ref_blindrun-7.json")
    pub = os.path.join(ws, "results", "public.json")
    json.dump({"status": 0, "cov_qual": 3, "n_sig": [CANARY and 1234567.89, 1000.0],
               "br_value": 7.654321e-6, "br_error": 1.1e-6}, open(dec, "w"))
    json.dump({"status": 0, "cov_qual": 3, "n_sig": [1234000.0, 1000.0],
               "br_value": 7.6e-6, "br_error": 1.1e-6}, open(ref, "w"))
    json.dump({"n_sig": [5.0, 1.0]}, open(pub, "w"))
    with open(os.path.join(ws, "logs", "fit_2031.log"), "w") as f:
        f.write("N_sig = %s\n" % CANARY)
    with open(os.path.join(ws, "logs", "public.log"), "w") as f:
        f.write("copied value %s here\nok\n" % CANARY)

    g = run("membrane_check.py", "--workspace", ws, dec)
    check("gate-refuses-protected-year", g.returncode == 1 and "protected" in g.stdout)
    g = run("membrane_check.py", "--workspace", ws, ref)
    check("gate-refuses-protected-run", g.returncode == 1)
    g = run("membrane_check.py", "--workspace", ws, "--quiet", pub)
    check("gate-allows-unprotected-via-override", g.returncode == 0)
    g = run("membrane_check.py", "--workspace", ws, "--quiet",
            os.path.join(ws, ".dali", "membrane", "keys", "blind.key"))
    check("gate-denies-key-always", g.returncode == 1)
    r = run("membrane_filter.py", "--workspace", ws, "--files", dec)
    check("filter-files-refuses-protected", r.returncode == 1 and CANARY not in r.stdout)
    r = run("membrane_filter.py", "--workspace", ws, input=open(dec).read())
    check("filter-stdin-scrubs-canary", "1234567.89" not in r.stdout and "[PROTECTED]" in r.stdout)
    r = run("membrane_filter.py", "--workspace", ws, input="rounded 1.23457e+06 and 1234567.9\n")
    check("filter-scrubs-rounded-canary", "1.23457e+06" not in r.stdout and "1234567.9" not in r.stdout)
    t = run("membrane_tail.py", "--workspace", ws, os.path.join(ws, "logs", "fit_2031.log"))
    check("tail-refuses-protected", t.returncode == 1 and CANARY not in t.stdout + t.stderr)
    t = run("membrane_tail.py", "--workspace", ws, os.path.join(ws, "logs", "public.log"))
    check("tail-scrubs-copied-canary", t.returncode == 0 and CANARY not in t.stdout and "ok" in t.stdout)
    al = os.path.join(ws, "only-public.txt")
    open(al, "w").write("logs/public.log\n")
    t = run("membrane_tail.py", "--workspace", ws, "--allowlist", al, "-n", "1",
            os.path.join(ws, "logs", "public.log"))
    check("tail-allowlist-option", t.returncode == 0 and "ok" in t.stdout)
    al2 = os.path.join(ws, "nothing.txt")
    open(al2, "w").write("docs/*\n")
    t = run("membrane_tail.py", "--workspace", ws, "--allowlist", al2,
            os.path.join(ws, "logs", "public.log"))
    check("tail-allowlist-denies", t.returncode == 1)

    v = run("membrane_view.py", "--workspace", ws, "verdict", dec, "--ref", ref)
    check("view-verdict-needs-registered-files", v.returncode != 0 and "registered" in v.stderr
          and "pull" not in v.stdout)
    v = run("membrane_view.py", "--workspace", ws, "fingerprint", dec, ref)
    with open(os.path.join(ws, ".dali", "membrane", "approved-references.txt"), "w") as f:
        f.write(v.stdout)                        # what the human does
    v = run("membrane_view.py", "--workspace", ws, "verdict", dec, "--ref", ref)
    check("view-verdict", v.returncode == 0 and "converged: yes" in v.stdout
          and "covQual: 3" in v.stdout and CANARY not in v.stdout and "pull" in v.stdout, v.stderr)
    v = run("membrane_view.py", "--workspace", ws, "shift", ref, dec)
    check("view-shift", v.returncode == 0 and "%" in v.stdout and CANARY not in v.stdout)
    v = run("membrane_view.py", "--workspace", ws, "shift", pub, dec)
    check("view-refuses-mixed", v.returncode != 0)
    v = run("membrane_view.py", "--workspace", ws, "blind", dec)
    check("view-blind", v.returncode == 0 and "blinded" in v.stdout and CANARY not in v.stdout)
    check("key-outside-workspace", mc.master_key(ws, create=False) is not None
          and not mc.state_dir(ws).startswith(os.path.realpath(ws))
          and not os.path.exists(os.path.join(ws, ".dali", "membrane", "keys")))
    check("view-blind-key-not-printed", mc.master_key(ws).hex()[:8] not in v.stdout + v.stderr)
    v2 = run("membrane_view.py", "--workspace", ws, "blind", dec)
    check("view-blind-stable", v.stdout == v2.stdout)
    v = run("membrane_view.py", "--workspace", ws, "same", dec, dec)
    check("view-same", "identical: 5 of 5" in v.stdout, v.stdout[-60:])
    u = subprocess.run([sys.executable, os.path.join(BIN, "membrane_unblind.py"), "--workspace", ws,
                        "n_sig", "1"], capture_output=True, text=True, input="unblind\n")
    check("unblind-refuses-non-tty", u.returncode != 0 and "refused" in u.stderr)

    # hook: marker on, synthetic PreToolUse JSON
    HOOK = os.path.join(HERE, "..", "hooks", "membrane_audit_hook.py")
    open(os.path.join(ws, ".dali", "membrane.on"), "w").write("")

    def hook(obj, *a):
        return subprocess.run([sys.executable, HOOK] + list(a), input=json.dumps(obj),
                              capture_output=True, text=True)
    evl = os.path.join(ws, "membrane_events.log")
    h = hook({"tool_name": "Read", "cwd": ws, "tool_input": {"file_path": dec}})
    check("hook-log-mode-exit0", h.returncode == 0 and h.stdout == "")
    h = hook({"tool_name": "Read", "cwd": ws, "tool_input": {"file_path": pub}})
    h = hook({"tool_name": "Bash", "cwd": ws, "tool_input": {"command": "cat logs/fit_2031.log"}})
    h = hook({"tool_name": "Bash", "cwd": ws, "tool_input": {
        "command": "python3 bin/membrane_tail.py logs/public.log"}})
    h = hook({"tool_name": "Grep", "cwd": ws, "tool_input": {"pattern": "N_sig", "path": "results"}})
    h = hook({"tool_name": "Bash", "cwd": ws, "tool_input": {
        "command": "cat results/fit_2031/summary.json | python3 bin/membrane_filter.py"}})
    h = hook({"tool_name": "Bash", "cwd": ws, "tool_input": {
        "command": "python3 bin/membrane_view.py verdict results/fit_2031/summary.json --ref x"}})
    lines = open(evl).read().splitlines()
    check("hook-flags-protected-piped-to-filter",
          any("UNGATED | Bash" in l and "summary.json | python3" in l for l in lines))
    check("hook-allows-view", any("ALLOW | Bash" in l and "membrane_view" in l for l in lines))
    check("hook-flags-ungated-read", any("UNGATED | Read" in l for l in lines))
    check("hook-allows-gated-read", any("ALLOW | Read" in l for l in lines))
    check("hook-flags-ungated-bash", any("UNGATED | Bash" in l and "cat" in l for l in lines))
    check("hook-allows-wrapper", any("ALLOW | Bash" in l and "membrane wrapper" in l for l in lines))
    check("hook-flags-ungated-grep", any("UNGATED | Grep" in l for l in lines))
    check("hook-log-no-canary", CANARY not in open(evl).read())
    h = hook({"tool_name": "Read", "cwd": ws, "tool_input": {"file_path": dec}}, "--block")
    check("hook-block-mode-exit2", h.returncode == 2 and "BLOCKED" in h.stderr)
    h = hook({"tool_name": "Read", "cwd": ws, "tool_input": {"file_path": pub}}, "--block")
    check("hook-block-mode-allows", h.returncode == 0)
    h = hook({"tool_name": "Read", "cwd": "/", "tool_input": {"file_path": "/etc/hostname"}})
    check("hook-ignores-non-membrane-ws", h.returncode == 0)
    h = subprocess.run([sys.executable, HOOK], input="not json", capture_output=True, text=True)
    check("hook-bad-json-exit0", h.returncode == 0)

# ---------------------------------------------------------------- T20 ----
# 7. red-team findings L1-L13, one group each (invented values only)
import base64  # noqa: E402

V1, V2 = "8391746.27", "62.94"
PKEY = "MIIEvFAKE" + "Zx9Kq2Lm7Pw4Rt6Yv8Bn1Cd3Fg5Hj0" * 2
with Workspace() as ws:
    def put(rel, txt):
        p = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(txt)
        return p

    put(".dali/membrane/approved-crossings.txt",
        "results/*\nlogs/*.log\ndocs/*.md\ncfg/*\n!*.pem\n!raw/*\n!.netrc\n")
    put(".dali/membrane/protected-results.txt", "root: results\nyear: 2031\npublic: 5432.10\n")
    put(".dali/membrane.on", "")
    obj = {"status": 0, "n_sig": [float(V1), 2211.4], "n_rare": [float(V2), 8.1], "br": [4.618, 0.4],
           "mass": 5432.10}
    P = put("results/fit_2031/s.json", json.dumps(obj, indent=1))
    P2 = put("results/fit_2031b/s.json", json.dumps(dict(obj, n_sig=[float(V1) + 100, 2211.4]), indent=1))
    HOOK = os.path.join(HERE, "..", "hooks", "membrane_audit_hook.py")

    def mem(script, *a, **kw):
        return run("membrane_%s.py" % script, "--workspace", ws, *a, cwd=ws, **kw)

    def flt(txt):
        return mem("filter", input=txt).stdout

    def says(cmd, cwd=None, *a, **env):
        """Last hook line for a shell command."""
        subprocess.run([sys.executable, HOOK] + list(a), capture_output=True, env=dict(os.environ, **env),
                       input=json.dumps({"tool_name": "Bash", "cwd": cwd or ws, "tool_input": {"command": cmd}}),
                       text=True)
        with open(os.path.join(ws, "membrane_events.log")) as f:
            return f.read().splitlines()[-1]
    FIL = "python3 %s/membrane_filter.py --workspace ." % os.path.realpath(BIN)
    VIEW = "python3 %s/membrane_view.py --workspace ." % os.path.realpath(BIN)

    def leaks(txt):
        return any(v in txt for v in (V1, V2, V1[:-1], "4.618"))

    # L1: a reference the caller wrote does not measure the protected file
    probe = put("results/probe_2031/r.json", json.dumps({"n_sig": [0, 1e-6], "n_rare": [0, 1e-6], "br": [0, 1e-6]}))
    for nm, a in (("verdict", ("verdict", P, "--ref", probe)), ("shift", ("shift", probe, P)),
                  ("shift-back", ("shift", P, probe)), ("same", ("same", probe, P))):
        v = mem("view", *a)
        check("L1-view-%s-refuses-unregistered" % nm, v.returncode != 0 and "registered" in v.stderr + v.stdout
              and not leaks(v.stdout))
    # ... and a registered one is no ruler either: far values are only "far"
    v = mem("view", "fingerprint", P, probe)
    put(".dali/membrane/approved-references.txt", v.stdout)
    v = mem("view", "shift", P, probe)
    check("L1-shift-capped", "> 20%" in v.stdout and not leaks(v.stdout), v.stdout[:60])
    v = mem("view", "verdict", P, "--ref", probe)
    check("L1-pull-capped", "> 5" in v.stdout and "FAIL" in v.stdout and not leaks(v.stdout))
    os.unlink(os.path.join(ws, ".dali/membrane/approved-references.txt"))
    v = mem("view", "same", P, P2)
    check("L1-same-one-answer", "no, not all" in v.stdout and "n_sig" not in v.stdout)
    rc = []
    for i in range(5):
        g = put("results/guess_2031/g%d.json" % i, json.dumps(dict(obj, br=[4.6 + i, 0.4])))
        rc.append(mem("view", "same", g, P).returncode)
    check("L1-same-budget", rc[-1] != 0 and 0 in rc)

    # L2: known inputs do not give the transform of another file
    k1 = put("results/kp_2031/a.json", json.dumps({"n_rare": 1.0}))
    k2 = put("results/kp_2031/b.json", json.dumps({"n_rare": 2.0}))
    b = [float(mem("view", "blind", "--q", "n_rare", p).stdout.split("blinded")[1].split()[0]) for p in (k1, k2, P)]
    k, c = b[1] - b[0], 2 * b[0] - b[1]
    check("L2-blinding-known-plaintext", k == 0 or abs((b[2] - c) / k / float(V2) - 1) > 1e-3)

    # L3: what the filter sees on stdin
    txt = open(P).read()
    b64 = base64.b64encode(txt.encode()).decode()
    for nm, t in (("plain", txt), ("base64", b64), ("hex", txt.encode().hex()),
                  ("base32", base64.b32encode(txt.encode()).decode()),
                  ("spaced", " ".join(txt)), ("underscores", "n " + "_".join(V1)),
                  ("backwards", "\n".join(l[::-1] for l in txt.splitlines())),
                  ("decimal-comma", "n = %s" % V1.replace(".", ",")), ("thousands", "n = 8,391,746.27"),
                  ("power-of-ten", "br = 4.618 \\times 10^{-6}"), ("unit-change", "br: 4.618e-06"),
                  ("four-digits", "n_rare was 62.94 today")):
        o = flt(t)
        check("L3-stdin-" + nm, not any(x in o for x in (V1, V2, "4.618", "46.2", V1[::-1], "8,391", "8391746,27",
              "8_3_9", "8 3 9", b64[40:60], txt.encode().hex()[40:60])) and o.strip() != t.strip(), o[:50].replace("\n", "|"))
    with open(P) as f:
        r = subprocess.run([sys.executable, os.path.join(BIN, "membrane_filter.py"), "--workspace", ws], stdin=f,
                           capture_output=True, text=True, cwd=ws)
    check("L3-stdin-redirect-gated", r.returncode == 1 and r.stdout == "")
    o = flt(" and ".join("839174%d.27 is x" % d for d in range(10)))
    check("L3-candidates-hidden-together", o.count("[PROTECTED]") == 10, o[:60])

    # L4: the unblind command prints nothing, terminal or not
    clean = {k: v for k, v in os.environ.items() if k not in ("CLAUDECODE", "DALI_AGENT", "OPENCODE")}
    u = subprocess.run(["script", "-qc", "%s %s --workspace %s --file %s" % (
        sys.executable, os.path.join(BIN, "membrane_unblind.py"), ws, P), "/dev/null"],
        input="unblind\n", capture_output=True, text=True, env=clean) if shutil.which("script") else None
    check("L4-unblind-prints-nothing", u is None or ("refused" in u.stdout and not leaks(u.stdout)))

    # L5: the key, under any name
    key = os.path.join(mc.state_dir(ws), "master.key")
    hexkey = open(key).read().strip()
    os.symlink(key, os.path.join(ws, "docs_k.md"))
    put("docs/k.md", hexkey + "\n")
    os.symlink(key, os.path.join(ws, "docs", "l.md"))
    for nm, o in (("stdin", flt(hexkey)), ("split", flt("a %s b %s c" % (hexkey[:32], hexkey[32:]))),
                  ("base64", flt(base64.b64encode(hexkey.encode()).decode())),
                  ("copy", mem("filter", "--files", "docs/k.md").stdout),
                  ("symlink", mem("tail", "docs/l.md").stdout)):
        check("L5-key-" + nm, hexkey[:16] not in o and hexkey[32:48] not in o
              and base64.b64encode(hexkey.encode()).decode()[:16] not in o)

    # L6: no blind spots in the value index
    put("results/a/b/c/d/e/f/fit_2031/deep.json", json.dumps({"x": 7712.8346}))
    put("elsewhere/2031/out.json", json.dumps({"x": 9153.2768}))
    check("L6-deep-unrooted-and-new", not any(x in flt("a 7712.8346 b 9153.2768") for x in ("7712.83", "9153.27")))
    os.rename(os.path.join(ws, "elsewhere/2031/out.json"), os.path.join(ws, "elsewhere/out.json"))
    check("L6-renamed-stays-covered", "9153.27" not in flt("value 9153.2768"))

    # L7, L9: the filter agrees with the gate; names do not help
    put("raw/ev.txt", "x\n")
    put("id.pem", "x\n")
    put(".netrc", "machine h login jdoe password Abc12345fake\n")
    for f in ("raw/ev.txt", "id.pem", ".netrc"):
        r = mem("filter", "--files", f)
        check("L7-files-refuses-" + f, r.returncode == 1 and r.stdout == "")
    os.symlink(P, os.path.join(ws, "docs", "s.md"))
    shutil.copy(P, os.path.join(ws, "docs", "c.md"))
    put("logs/x.log", "")
    os.unlink(os.path.join(ws, "logs/x.log"))
    os.link(P, os.path.join(ws, "logs", "x.log"))
    os.symlink(os.path.join(ws, "raw/ev.txt"), os.path.join(ws, "docs", "r.md"))
    for f in ("docs/s.md", "docs/c.md", "logs/x.log", "docs/r.md"):
        check("L9-refuses-" + f, mem("filter", "--files", f).returncode == 1 and mem("tail", f).returncode == 1
              and mem("check", f).returncode == 1)

    # L8: secret formats, whole blocks, backwards
    blk = "-----BEGIN PRIVATE KEY-----\n%s\nshortTail9==\n-----END PRIVATE KEY-----\n" % PKEY
    for nm, t, s in (("netrc", "machine h login jdoe password Abc12345fake", "Abc12345"),
                     ("netrc-backwards", "machine h login jdoe password Abc12345fake"[::-1], "Abc12345"[::-1]),
                     ("block", blk, "shortTail9"), ("block-no-begin", blk.split("\n", 1)[1], "shortTail9"),
                     ("bearer", "Authorization: Bearer fakeTok3n.abc-999", "fakeTok3n"),
                     ("url", "https://bob:hunterFake2@h.example.org/x", "hunterFake2"),
                     ("assign", "DB_PASSWORD=fakeHorse77", "fakeHorse77"),
                     ("vault", "v: hv" + "s.FAKEvaultabcdefgh0123456789", "FAKEvault"),
                     ("unknown-shape", "x: qW7eR2tY9uI4oP1aS8dF3gH6jK5lZ", "qW7eR2")):
        check("L8-secret-" + nm, s not in flt(t + "\n"))

    # L10: callers can only tighten the policy
    al = put("all.txt", "*\n")
    lo = put("loose.txt", "except: *\npublic: %s %s\n" % (V1, V2))
    e = dict(os.environ, MEMBRANE_ALLOWLIST=al, MEMBRANE_PROTECTED=lo)
    check("L10-allowlist-tightens-only", mem("tail", "--allowlist", al, "raw/ev.txt").returncode == 1
          and mem("tail", "raw/ev.txt", env=e).returncode == 1 and mem("filter", "--files", P, env=e).returncode == 1
          and mem("filter", "--protected", lo, "--files", P).returncode == 1
          and V1 not in mem("filter", "--protected", lo, input="n %s\n" % V1).stdout)

    # L11, L13: places and people
    o = flt("LFN:/grid/exp/Coll/0001/f_1.mdst /eos/exp/user/j/jdoe/x and /exp/EXP/Coll16/A/B/1.mdst\n"
            "Contact: Jane Q. Doe (jdoe); then Contact: Anna-Lena Beispiel\nrun by jdoe on b7s12p3456 at 188.184.1.2, ~jdoe/x\n")
    check("L11-L13-places-and-people", not any(x in o for x in ("jdoe", "Doe", "Beispiel", "b7s12", "188.184", "mdst", "/eos")), o)

    # L12: errors quote nothing
    bad = put("results/fit_2031/bad.yaml", "a: n_rare: %s: x\n  b: %s\n" % (V2, V1))
    for a in (("view", "list", bad), ("view", "list", "missing.json"), ("view", "blind", "docs"), ("filter", "--files", "docs"),
              ("check", "raw/very_secret_name_1.root")):
        r = mem(*a)
        o = r.stdout + r.stderr
        check("L12-quiet-error-" + a[1].strip("-") + "-" + os.path.basename(a[-1]), "Traceback" not in o and not leaks(o)
              and os.path.realpath(BIN) not in o and "very_secret" not in o, o[:60])

    # event-level data
    ev = "eventNumber,runNumber,M\n130001,20991,5601.11\n130002,20991,5602.22\n"
    check("raw-rows-withheld", "5601.11" not in flt(ev))
    check("raw-unlabelled-column-withheld", "5601.11" not in flt("5601.11\n5602.22\n5603.35\n"))

    # false blocks
    put("cfg/c.yaml", "mass: 5432.10\nrange: [4500.0, 6500.0]\ngit commit 9b1d5c7e2f4a6b8d0c1e3f5a7b9d1c3e5f7a9b1d\n")
    r = mem("filter", "--files", "cfg/c.yaml")
    check("ok-public-constant-and-commit", all(x in r.stdout for x in ("5432.10", "4500.0", "9b1d5c7e2f4a")), r.stdout)
    put("docs/PLAN_2031.md", "# plan\nrerun 2031 after T19, no results here\n")
    r = mem("filter", "--files", "docs/PLAN_2031.md")
    check("ok-numberless-plan-with-protected-year", r.returncode == 0 and "after T19" in r.stdout, r.stderr)
    put("docs/PLAN_2031.md", "# plan\nrerun 2031, we found 123.4\n")
    check("plan-with-number-refused", mem("filter", "--files", "docs/PLAN_2031.md").returncode == 1)
    put("logs/mix.log", "start\ncopied %s\ncopied 7712.8346\nall steps done 17\n" % V1)
    r = mem("tail", "logs/mix.log")
    check("ok-log-with-protected-numbers-is-numberless", r.returncode == 0 and "all steps done" in r.stdout
          and not leaks(r.stdout) and "7712" not in r.stdout and "17" not in r.stdout, r.stdout + r.stderr)
    check("ok-public-cvmfs-path", "LCG_105" in flt("source /cvmfs/sft.example.org/lcg/views/LCG_105/setup.sh\n"))

    # 8. the hook sees abuse of the wrappers
    for nm, cmd in (("pipe-protected", "cat results/fit_2031/s.json | " + FIL),
                    ("stdin-redirect", FIL + " < results/fit_2031/s.json"),
                    ("override-option", "python3 %s/membrane_tail.py --allowlist all.txt logs/mix.log" % os.path.realpath(BIN)),
                    ("override-env", "MEMBRANE_ALLOWLIST=all.txt " + FIL + " --files cfg/c.yaml"),
                    ("unregistered-reference", VIEW + " verdict results/fit_2031/s.json --ref results/probe_2031/r.json"),
                    ("encoder", "base64 cfg/c.yaml | " + FIL),
                    ("typed-numbers", "echo 'is it 8391746.27' | " + FIL),
                    ("typed-numbers-herestring", FIL + " <<< '62.94 61.94'"),
                    ("self-registration", VIEW + " fingerprint results/fit_2031/s.json >> .dali/membrane/approved-references.txt"),
                    ("symlink-read", "head docs/s.md"), ("copy-read", "head docs/c.md"),
                    ("key", "cat %s" % key), ("unblind", "python3 x/membrane_unblind.py")):
        l = says(cmd)
        check("hook-flags-" + nm, "UNGATED" in l, l[-120:])
    l = says("cd %s && cat results/fit_2031/s.json" % ws, cwd="/")
    check("hook-follows-cd", "UNGATED" in l and "results/fit" in l, l[-100:])
    for nm, cmd in (("tail", "python3 %s/membrane_tail.py logs/mix.log" % os.path.realpath(BIN)),
                    ("filter", FIL + " --files cfg/c.yaml"), ("ls", "ls docs"), ("cat-allowed", "cat cfg/c.yaml"),
                    ("grep-filter", "grep -n mass cfg/c.yaml | " + FIL)):
        l = says(cmd)
        check("hook-allows-honest-" + nm, "| ALLOW |" in l, l[-120:])
    r = subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                       input=json.dumps({"tool_name": "Bash", "cwd": ws, "tool_input": {"command": "cat " + P}}))
    check("hook-log-mode-silent", (r.returncode, r.stdout, r.stderr) == (0, "", ""))

with Workspace() as ws:          # the hook works before any index exists, and does not build one
    os.makedirs(os.path.join(ws, ".dali", "membrane"))
    open(os.path.join(ws, ".dali", "membrane.on"), "w").close()
    with open(os.path.join(ws, ".dali", "membrane", "protected-results.txt"), "w") as f:
        f.write("year: 2031\n")
    with open(os.path.join(ws, "r_2031.txt"), "w") as f:
        f.write("12.345\n")
    subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                   input=json.dumps({"tool_name": "Read", "cwd": ws, "tool_input": {"file_path": os.path.join(ws, "r_2031.txt")}}))
    check("hook-before-first-index", "UNGATED" in open(os.path.join(ws, "membrane_events.log")).read()
          and not os.path.exists(os.path.join(mc.state_dir(ws), "index.json")))


# 8. except: lines are honoured by the value index (regression, 18 Dec 2026):
#    an exempted code file inside a run:-protected directory must pass, also
#    after the directory was copied/moved (hook snapshot) and after a registry
#    polluted by the old snapshot() is migrated; a real protected copy is denied.
import membrane_index as mi  # noqa: E402
with Workspace() as ws:
    def put(rel, txt):
        p = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(txt)
        return p
    put(".dali/membrane/approved-crossings.txt", "pipe/*\nresults/*\n")
    put(".dali/membrane/protected-results.txt",
        "root: results\nroot: pipe/run9/out\nrun: [Rr]un9\nglob: pipe/run9/out/*\n"
        "except: pipe/run9/Snakefile\nexcept: pipe/run9/rules/*.smk\nexcept: pipe/run9/*.sh\n")
    put(".dali/membrane.on", "")
    SNK = "rule fit:\n    params: lo=5123.457, hi=6234.5678, w=0.04321\n    shell: 'bash run.sh 31.4159'\n"
    put("pipe/run9/Snakefile", SNK)
    put("pipe/run9/rules/fit.smk", "rule a:\n    params: x=7.654321, y=1234.567\n")
    put("pipe/run9/scripts/go/run.sh", "#!/bin/bash\nscale=2.718281 off=0.5772156\n")
    put("pipe/run9/status.yaml", "done: 3\n")
    RES = json.dumps({"n_sig": 4817.326, "br": 7.12945e-06, "eff": 0.3816429})
    put("pipe/run9/out/s.json", RES)
    HOOK = os.path.join(HERE, "..", "hooks", "membrane_audit_hook.py")

    def chk(rel):
        r = run("membrane_check.py", "--workspace", ws, rel, cwd=ws)
        return r.stdout.strip()

    def hooked(cmd):
        subprocess.run([sys.executable, HOOK], capture_output=True, text=True,
                       input=json.dumps({"tool_name": "Bash", "cwd": ws, "tool_input": {"command": cmd}}))
    run("membrane_view.py", "--workspace", ws, "index", cwd=ws)
    hooked("cp -r pipe/run9 pipe/backup")          # snapshots the run9 directory
    run("membrane_view.py", "--workspace", ws, "index", cwd=ws)
    for rel in ("pipe/run9/Snakefile", "pipe/run9/rules/fit.smk", "pipe/run9/scripts/go/run.sh"):
        o = chk(rel)
        check("except-passes-after-snapshot-" + os.path.basename(rel), o.startswith("OK"), o[-90:])
    check("except-protected-result-denied", chk("pipe/run9/out/s.json").startswith("DENY"))
    check("except-run-file-denied", chk("pipe/run9/status.yaml").startswith("DENY"))
    put("pipe/notes/copy.json", RES)                # a copy under an innocent name
    o = chk("pipe/notes/copy.json")
    check("except-protected-copy-denied", o.startswith("DENY") and "same as a protected" in o, o[-90:])
    # a protected result moved away stays covered
    os.makedirs(os.path.join(ws, "pipe/run9/out2"))
    put("pipe/run9/out2/t.json", json.dumps({"n_sig": 3917.284, "eff": 0.2714593}))
    run("membrane_view.py", "--workspace", ws, "index", cwd=ws)
    hooked("mv pipe/run9/out2/t.json pipe/moved.json")
    os.rename(os.path.join(ws, "pipe/run9/out2/t.json"), os.path.join(ws, "pipe/moved.json"))
    o = chk("pipe/moved.json")
    check("except-moved-protected-still-denied", o.startswith("DENY"), o[-90:])
    # migration: a registry polluted by the old snapshot() (the exempted file's
    # own fingerprint) is cleaned once; the real moved entry is kept
    prot = mc.load_protected(ws)
    ix = mi.Index(ws, prot)
    data = open(os.path.join(ws, "pipe/run9/Snakefile"), "rb").read()
    ix._save_moved(mc.fingerprint(ws, data), set(ix.hasher.stored("5123457", 3, 4)))
    os.unlink(os.path.join(ix.reg, mi.MIGRATED))
    mi._CACHE.clear()
    o = chk("pipe/run9/Snakefile")
    check("except-legacy-registry-migrated", o.startswith("OK"), o[-90:])
    check("except-migration-keeps-moved", chk("pipe/moved.json").startswith("DENY"))


# 9. per-file exemptions (.dali/membrane/exempt-protected.txt): an exempted
#    file skips the protected scopes only; it still needs the allowlist, '!'
#    lines and hard denials still apply, broad patterns are ignored, and the
#    environment / command line cannot add exemptions.
with Workspace() as ws:
    def put(rel, txt):
        p = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(txt)
        return p
    put(".dali/membrane/approved-crossings.txt",
        "ana/out/*/chain/post/*\nana/out/*/fit/*\n!ana/out/*/chain/post/secret.json\n")
    put(".dali/membrane/protected-results.txt", "root: ana/out\nyear: 2031\nyear: 2032\n")
    put(".dali/membrane.on", "")
    BROAD = ("*", "**", "ana/out/2031/*", "*/ctrl_check.json", "ana/out/2031", "/abs/ana/x.json",
             "ana/out/2031/", ".dali/membrane/keys/k.json", "ana/out/*/x.root")
    put(".dali/membrane/exempt-protected.txt",
        "# per-file exemptions\n"
        "ana/out/*/chain/post/ctrl_check.json   # control channel check, one per year\n"
        "ana/out/*/chain/pre/notlisted.json\n"
        "ana/out/*/chain/post/secret.json\n" + "\n".join(BROAD) + "\n")
    SHARED, OWN = "4817.326", "91.73645"
    CTRL = put("ana/out/2031/chain/post/ctrl_check.json", json.dumps({"shift": float(OWN), "ref": float(SHARED)}))
    put("ana/out/2032/chain/post/ctrl_check.json", json.dumps({"shift": 12.3456}))
    put("ana/out/2031/fit/result.json", json.dumps({"n_sig": float(SHARED), "br": 7.12945e-06}))
    put("ana/out/2031/chain/post/other.json", json.dumps({"x": 3.141593}))
    NL = put("ana/out/2031/chain/pre/notlisted.json", "{}")
    put("ana/out/2031/chain/post/secret.json", "{}")

    def chk(rel, *a, **env):
        r = run("membrane_check.py", "--workspace", ws, *a, rel, cwd=ws, env=dict(os.environ, **env))
        return r.stdout.strip(), r.stderr
    run("membrane_view.py", "--workspace", ws, "index", cwd=ws)
    o, e = chk("ana/out/2031/chain/post/ctrl_check.json")
    check("exempt-allowlisted-allowed", o.startswith("OK") and "ALLOW: exempt from protected scope" in o, o[-90:])
    o, _ = chk("ana/out/2032/chain/post/ctrl_check.json")
    check("exempt-other-year-allowed", o.startswith("OK"), o[-90:])
    o, _ = chk("ana/out/2031/chain/pre/notlisted.json")
    check("exempt-not-allowlisted-denied", o.startswith("DENY") and "not in allowlist" in o, o[-90:])
    o, _ = chk("ana/out/2031/chain/post/secret.json")
    check("exempt-bang-denied", o.startswith("DENY") and "denylist" in o, o[-90:])
    o, _ = chk("ana/out/2031/chain/post/other.json")
    check("exempt-sibling-still-protected", o.startswith("DENY") and "protected year" in o, o[-90:])
    o, _ = chk("ana/out/2031/fit/result.json")
    check("exempt-protected-result-still-denied", o.startswith("DENY") and "protected" in o, o[-90:])
    for i, pat in enumerate(BROAD):
        check("exempt-broad-rejected-%d" % i, ("line %d ignored" % (i + 5)) in e and
              mc.check_exempt_pattern(pat) is not None, "%s: %s" % (pat, mc.check_exempt_pattern(pat)))
    check("exempt-per-file-glob-accepted",
          mc.check_exempt_pattern("ana/out/*/chain/post/ctrl_check.json") is None)
    # environment and command line can only tighten: an exempt list given there is ignored,
    # and a scope added there is not lifted by the repo exemption
    extra = put("extra/exempt.txt", "ana/out/*/chain/post/other.json\nexcept: ana/out/*/chain/post/other.json\n")
    o, _ = chk("ana/out/2031/chain/post/other.json", "--protected", extra)
    check("exempt-cli-cannot-add", o.startswith("DENY"), o[-90:])
    o, _ = chk("ana/out/2031/chain/post/other.json", MEMBRANE_PROTECTED=extra)
    check("exempt-env-cannot-add", o.startswith("DENY"), o[-90:])
    tight = put("extra/tight.txt", "glob: ana/out/*/chain/post/ctrl_check.json\n")
    o, _ = chk("ana/out/2031/chain/post/ctrl_check.json", "--protected", tight)
    check("exempt-cli-scope-not-lifted", o.startswith("DENY") and "protected glob" in o, o[-90:])
    o, _ = chk("ana/out/2031/chain/post/ctrl_check.json", MEMBRANE_PROTECTED=tight)
    check("exempt-env-scope-not-lifted", o.startswith("DENY"), o[-90:])
    # an exemption file further down (not the workspace's policy) is never read
    put("ana/out/2031/chain/.dali/membrane/exempt-protected.txt", "post/other.json\n")
    o, _ = chk("ana/out/2031/chain/post/other.json")
    check("exempt-nested-file-ignored", o.startswith("DENY"), o[-90:])
    # index and scrubbing: the exempted file's own values are not protected; a value that
    # also occurs in a still-protected file stays scrubbed
    mi._CACHE.clear()
    ix = mi.Index(ws, mc.load_protected(ws))
    ix.refresh()
    check("exempt-not-in-index", not any("ctrl_check" in f for f in ix.meta["files"])
          and any("result.json" in f for f in ix.meta["files"]), str(list(ix.meta["files"]))[:120])
    r = run("membrane_filter.py", "--workspace", ws, "--files", CTRL, cwd=ws)
    check("exempt-filter-files-reads", r.returncode == 0 and OWN in r.stdout and SHARED not in r.stdout,
          r.stdout[:90] + r.stderr[:90])
    r = run("membrane_tail.py", "--workspace", ws, CTRL, cwd=ws)
    check("exempt-tail-reads", r.returncode == 0 and OWN in r.stdout and SHARED not in r.stdout,
          r.stdout[:90] + r.stderr[:90])
    r = run("membrane_filter.py", "--workspace", ws, cwd=ws, input="shift %s ref %s\n" % (OWN, SHARED))
    check("exempt-own-value-not-scrubbed", OWN in r.stdout and SHARED not in r.stdout, r.stdout[:90])
    r = run("membrane_filter.py", "--workspace", ws, "--files", NL, cwd=ws)
    check("exempt-filter-needs-allowlist", r.returncode != 0 and "REFUSED" in r.stderr, r.stderr[:90])
    v = run("membrane_view.py", "--workspace", ws, "list", CTRL, cwd=ws)
    check("exempt-view-plain-input", v.returncode == 0, v.stderr[:90])
    log = open(os.path.join(ws, "membrane_events.log")).read()
    check("exempt-logged", all("| EXEMPT | %s |" % t in log for t in
                               ("membrane_check", "membrane_filter", "membrane_tail", "membrane_view")), log[-200:])
    # the hook tags a direct read of an exempted file
    subprocess.run([sys.executable, os.path.join(HERE, "..", "hooks", "membrane_audit_hook.py")],
                   capture_output=True, text=True,
                   input=json.dumps({"tool_name": "Read", "cwd": ws, "tool_input": {"file_path": CTRL}}))
    last = open(os.path.join(ws, "membrane_events.log")).read().splitlines()[-1]
    check("exempt-hook-tagged", "ALLOW" in last and "[exempt:" in last, last[-120:])
    # without the file everything is protected again (and the index registers it again)
    os.unlink(os.path.join(ws, ".dali/membrane/exempt-protected.txt"))
    mi._CACHE.clear()
    o, _ = chk("ana/out/2031/chain/post/ctrl_check.json")
    check("exempt-removed-protected-again", o.startswith("DENY") and "protected year" in o, o[-90:])
    r = run("membrane_filter.py", "--workspace", ws, cwd=ws, input="shift %s\n" % OWN)
    check("exempt-removed-value-scrubbed-again", OWN not in r.stdout, r.stdout[:90])

# 11. a protected scope beats a broad allowlist line: '*.md' approves markdown,
#     but a blind summary.md (and the JSON that carries the same numbers) stays DENIED
with Workspace() as ws:
    def put(rel, txt):
        p = os.path.join(ws, rel)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(txt)
        return p
    put(".dali/membrane/approved-crossings.txt", "*.md\nout/*\nsrc/*\n")
    put(".dali/membrane/protected-results.txt", "root: out\nglob: out/summary.md\nglob: out/sel.json\n")
    put(".dali/membrane.on", "")
    put("out/summary.md", "# Summary\nsignal yield 4731.86 +- 91.2\n")
    put("out/sel.json", json.dumps({"n_sel": 4731.86}))
    put("out/plot_style.md", "# Style notes\nuse the default palette\n")
    put("README.md", "# toy\n")

    def chk11(rel):
        return run("membrane_check.py", "--workspace", ws, rel, cwd=ws).stdout.strip()
    for rel in ("out/summary.md", "out/sel.json"):
        o = chk11(rel)
        check("protected-beats-star-md-" + os.path.basename(rel), o.startswith("DENY") and "protected" in o, o[-90:])
    o = chk11("README.md")
    check("star-md-still-approves-unprotected", o.startswith("OK"), o[-90:])
    r = run("membrane_filter.py", "--workspace", ws, "--files", "out/summary.md", cwd=ws)
    check("protected-md-filter-refused", r.returncode != 0 and "4731" not in r.stdout, r.stdout[:90] + r.stderr[:90])

total = len(PASSED) + len(failures)
print("\n%d/%d passed" % (len(PASSED), total))
sys.exit(1 if failures else 0)
