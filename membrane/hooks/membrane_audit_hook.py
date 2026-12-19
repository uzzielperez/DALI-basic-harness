#!/usr/bin/env python3
"""Claude Code PreToolUse hook: mechanical audit of what tools touch in
membrane-on workspaces.

Reads the hook JSON on stdin. For every workspace with the marker
`.dali/membrane.on` that the call touches (through a path, through `cd`, or
because the call runs there), appends one line to <workspace>/membrane_events.log:

  <time> | HOOK | ALLOW|UNGATED | <tool> | <path or command, membrane-filtered> | <why>

UNGATED means one of:
  - a Read / Grep / Glob / shell access to a file the gate denies, under any
    name (symlinks are resolved, copies of protected results recognised), also
    when the output is then piped through the filter;
  - a write into a protected scope or into the membrane's own configuration;
  - abuse of the wrappers: a policy option or environment override, another
    copy of the tools, an encoder in front of the filter, numbers typed into
    the filter (to see which ones it hides), a comparison of protected files
    the human did not register, any use of membrane_unblind;
  - any use of the blinding key, the membrane state or the de-id table.

When a command is about to move or copy a protected result, the hook first
records its fingerprint, so the result stays recognisable under its new name.

Modes:
  log (default)   always exit 0, never blocks, never prints to stdout
  block           exit 2 on UNGATED (Claude Code then refuses the tool call and
                  shows the reason to the model) and on an internal error.
                  Enable with --block or MEMBRANE_HOOK_MODE=block.

Outside membrane-on workspaces it does nothing. The hook sees the command, not
what a program does once it runs: a script that opens a protected file itself
is not visible here.
"""
import fnmatch
import glob
import json
import os
import re
import shlex
import signal
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.realpath(os.path.join(HERE, "..", "bin"))
sys.path.insert(0, BIN)

TIME_LIMIT = 8      # seconds
WRAPPER = re.compile(r"(?:^|/)(?:membrane_(check|filter|tail|view)\.py|(mread|mrun)\.sh)$")
FORBIDDEN = re.compile(r"(membrane_unblind|\.dali/membrane/keys|\.dali-membrane|\.membrane-key|(^|[\s/'\"=])\.deid(/|\b))")
OVERRIDE = re.compile(r"\b(MEMBRANE_[A-Z_]+|HOME|PYTHONPATH|PYTHONHOME|USER|LOGNAME)=")
ENCODER = re.compile(r"(?:^|/)(?:base64|base32|basenc|xxd|od|hexdump|hd|uuencode|openssl|gpg|gzip|bzip2|xz|zstd|rev|iconv|bc|dc)$")
RECURSIVE = re.compile(r"(?:^|/)(?:rg|ag|ack|tar|rsync|zip|find|ugrep)$")
WRITERS = {"cp", "mv", "ln", "tee", "touch", "mkdir", "install", "rsync", "dd", "truncate", "sed"}
NAME_ONLY = {"ls", "cd", "pushd", "stat", "test", "[", "mkdir", "wc", "du", "echo", "printf", "basename",
             "dirname", "realpath", "readlink", "touch", "rm", "rmdir", "chmod", "true", "export", "sha256sum"}
TYPED = re.compile(r"\d\.\d{2,}|\d{2,}\.\d|(?<!\d)(?!(?:19|20)\d\d(?!\d))\d{4,}")
READ_TOOLS = {"Read", "NotebookRead"}
SEARCH_TOOLS = {"Grep", "Glob"}
WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
PATHISH = re.compile(r"[\w.~+@$*?{}\[\]-]*/[\w./~+@$*?{}\[\]-]+|[\w-]+\.[A-Za-z][\w.]*")


class Audit:
    def __init__(self, mc):
        self.mc = mc
        self.found = {}          # ws -> [reasons]
        self.seen = {}           # ws -> number of files that passed
        self.prots = {}
        self.exempt = {}         # ws -> files approved through exempt-protected.txt

    def ws_of(self, p):
        return self.mc.find_marked(p if os.path.isdir(p) else os.path.dirname(p))

    def prot(self, ws):
        if ws not in self.prots:
            self.prots[ws] = self.mc.load_protected(ws)
        return self.prots[ws]

    def touch(self, ws):
        if ws:
            self.found.setdefault(ws, [])
            self.seen.setdefault(ws, 0)

    def bad(self, ws, why):
        self.touch(ws)
        if ws and why not in self.found[ws]:
            self.found[ws].append(why)

    def name(self, p, ws):
        return self.mc.relpath(p, ws)

    def protected_name(self, p, ws):
        pr = self.prot(ws)
        for q in {os.path.abspath(p), os.path.realpath(p)}:
            why = pr.match(self.mc.relpath(q, pr.root_dir)) or pr.match(self.mc.relpath(q, os.path.realpath(pr.root_dir)))
            if why:
                return why
        return None

    def read(self, p, kind="", wrapper=False):
        """A file whose content the call can show. The filter and the tail may
        open a file that only quotes protected numbers: they hide them all."""
        wss = {self.ws_of(p), self.ws_of(os.path.realpath(p))} - {None}
        for ws in wss:
            self.touch(ws)
            ok, _, why = self.mc.gate(p, ws, None, self.prot(ws), refresh=False)
            if ok or (wrapper and why.startswith("protected content: numbers")):
                self.seen[ws] += 1
                if ok and self.mc.EXEMPT_TAG in why:
                    self.exempt.setdefault(ws, []).append(self.name(p, ws))
            else:
                self.bad(ws, "%s%s: %s" % (kind, self.name(p, ws), why))
        return wss

    def write(self, p):
        ws = self.ws_of(p)
        if not ws:
            return
        self.touch(ws)
        rel = {self.mc.relpath(os.path.abspath(p), ws), self.mc.relpath(os.path.realpath(p), os.path.realpath(ws))}
        why = self.protected_name(p, ws)
        if why:
            self.bad(ws, "write into %s: %s" % (why, self.name(p, ws)))
        elif any(fnmatch.fnmatch(r, x) for r in rel for x in self.mc.HARD_DENY):
            self.bad(ws, "write into hard-denied state")
        elif any(r == ".dali/membrane.on" or r.startswith(".dali/membrane/") for r in rel):
            self.bad(ws, "write into the membrane policy: %s" % self.name(p, ws))

    def snapshot(self, p):
        ws = self.ws_of(p)
        if ws and os.path.exists(p) and self.protected_name(p, ws):
            import membrane_index as mi
            mi.Index(self.prot(ws).root_dir, self.prot(ws)).snapshot(p)


# ------------------------------------------------------------ shell parser ----
OPS = {"|", "||", "&&", ";", "&", "|&", "\n", "(", ")", "{", "}", ";;"}


def split_cmd(cmd):
    """Simple commands of a shell line: [(words, operator before, redirects)]."""
    cmd = re.sub(r"\\\n", " ", cmd)
    lx = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars="();<>|&")
    lx.whitespace_split = True
    lx.commenters = ""
    try:
        toks = list(lx)
    except ValueError:
        toks = re.split(r"\s+", cmd)
    segs, cur, red, op = [], [], [], ";"
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in OPS or re.fullmatch(r"[();|&]+", t):
            if cur or red:
                segs.append((cur, op, red))
            cur, red, op = [], [], t
        elif re.fullmatch(r"[<>&]+", t) and re.search(r"[<>]", t):
            if i + 1 < len(toks):
                red.append((t, toks[i + 1]))
                i += 1
                if cur and cur[-1].isdigit():
                    cur.pop()
        else:
            cur.append(t)
        i += 1
    if cur or red:
        segs.append((cur, op, red))
    return segs[:200]


def audit_bash(a, cmd, cwd, depth=0):
    env = dict(os.environ, PWD=cwd)
    for m in re.finditer(r"(?:^|[\s;&(])([A-Za-z_]\w*)=(\"[^\"]*\"|'[^']*'|[^\s;&|]*)", cmd):
        env.setdefault(m.group(1), "")
        env[m.group(1)] = m.group(2).strip("\"'")

    def expand(w):
        w = re.sub(r"\$(?:\{(\w+)\}|(\w+))", lambda m: env.get(m.group(1) or m.group(2), ""), w)
        if w.startswith("~"):
            w = os.path.expanduser(w)
        return w

    def paths(w):
        """Existing or possible paths named by a word (globs expanded)."""
        w = expand(w)
        if not w or len(w) > 4096 or w.startswith("-") and "=" not in w:
            return []
        if w.startswith("-") or re.match(r"^[A-Za-z_]\w*=", w):
            w = w.split("=", 1)[1]
        p = os.path.normpath(os.path.join(cwd, w)) if w else ""
        if not p:
            return []
        if re.search(r"[*?\[]", w):
            import itertools
            return list(itertools.islice(glob.iglob(p), 100))
        return [p]

    segs = split_cmd(cmd)
    # words of one pipeline are judged together: an encoder before the filter
    piped, pipeline = [], []
    for n, (w, op, _) in enumerate(segs):
        if op not in ("|", "|&"):
            pipeline = []
        pipeline.append(n)
        piped.append(list(pipeline))
    home_ws = a.mc.find_marked(cwd)
    a.touch(home_ws)
    if FORBIDDEN.search(cmd) or FORBIDDEN.search(expand(cmd)) or FORBIDDEN.search(re.sub(r"['\"\\]", "", cmd)):
        a.bad(home_ws or "?", "touches blinding key / de-id state / unblind")
    uses_wrapper = False
    for n, (words, op, red) in enumerate(segs):
        w = list(words)
        while w and (re.match(r"^[A-Za-z_]\w*=", w[0]) or w[0] in ("env", "command", "exec", "time", "nohup", "sudo",
                                                                       "setsid", "nice", "then", "do", "else", "if", "while", "!", "{")):
            w.pop(0)
            while w and w[0].startswith("-") and words[0] == "env":
                w.pop(0)
        here = a.mc.find_marked(cwd)
        a.touch(here)
        if w and w[0] in ("cd", "pushd"):
            t = expand(w[1]) if len(w) > 1 else os.path.expanduser("~")
            cwd = os.path.normpath(os.path.join(cwd, t))
            env["PWD"] = cwd
            a.touch(a.mc.find_marked(cwd))
            continue
        prog = expand(w[0]) if w else ""
        base = os.path.basename(prog)
        # nested shells
        if depth < 3 and base in ("bash", "sh", "zsh", "dash", "eval", "script", "xargs", "timeout", "ssh"):
            for x in w[1:]:
                if " " in x:
                    audit_bash(a, x, cwd, depth + 1)
        script = next((expand(x) for x in w[:4] if WRAPPER.search(expand(x))), None)
        for rop, t in red:
            for p in paths(t):
                if ">" in rop:
                    a.write(p)
                elif os.path.isfile(p):
                    a.read(p, "stdin " if script else "")
        if script:
            uses_wrapper = True
            kind = (WRAPPER.search(script).group(1) or "")
            args = w[w.index(next(x for x in w if expand(x) == script)) + 1:]
            ws = here
            files, val, k = [], {}, 0
            while k < len(args):
                x = args[k]
                if x in ("--workspace", "--allowlist", "--protected", "-n", "--tol", "--digits", "--q"):
                    val[x] = args[k + 1] if k + 1 < len(args) else ""
                    k += 1
                elif x.startswith("--") and "=" in x and not x.startswith("--ref"):
                    val[x.split("=")[0]] = x.split("=", 1)[1]
                elif not x.startswith("-"):
                    files.append(x)
                elif x.startswith("--ref="):
                    files.append(x[6:])
                k += 1
            sub = files.pop(0) if kind == "view" and files else ""
            fp = [p for f in files for p in paths(f)]
            wsarg = a.mc.find_marked(paths(val["--workspace"])[0]) if val.get("--workspace") and paths(val["--workspace"]) else here
            touched = {a.ws_of(p) for p in fp} | {here, wsarg}
            touched |= {a.ws_of(p) for q in piped[n] for x in segs[q][0] for p in paths(x)}
            for t in touched - {None}:
                a.touch(t)
                if "--allowlist" in val or "--protected" in val or OVERRIDE.search(" ".join(words)) or re.search(
                        r"\bexport\s+(?:MEMBRANE_|HOME|PYTHONPATH)", cmd):
                    a.bad(t, "wrapper called with a policy or environment override")
                if t != wsarg and "--workspace" in val:
                    a.bad(t, "wrapper called with --workspace outside this workspace")
                real = paths(script)
                if real and os.path.isfile(real[0]) and os.path.dirname(os.path.realpath(real[0])) != BIN:
                    a.bad(t, "another copy of the membrane tools")
                if any(ENCODER.search(expand(x)) for q in piped[n][:-1] for x in segs[q][0][:2]) or any(
                        re.search(r"\b(?:b64encode|hexlify|\.hex\(|encode\()", x) for q in piped[n][:-1] for x in segs[q][0]):
                    a.bad(t, "encoder in front of the membrane filter")
                if kind == "filter" and (any(TYPED.search(x) for r, x in red if r.startswith("<<")) or any(
                        os.path.basename(expand(segs[q][0][0])) in ("echo", "printf", "seq", "jot") and
                        TYPED.search(" ".join(segs[q][0][1:])) for q in piped[n][:-1] if segs[q][0])):
                    a.bad(t, "numbers typed into the filter (it would confirm a guess)")
            if kind == "view":
                for p in fp:
                    ws = a.ws_of(p)
                    if ws and os.path.isfile(p):
                        ok, _, why = a.mc.gate(p, ws, None, a.prot(ws), refresh=False)
                        if not ok and not why.startswith("protected"):
                            a.bad(ws, "view on a file that is not approved: %s" % why)
                        elif not ok and sub in ("verdict", "shift") and len(set(fp)) > 1:
                            root = os.path.realpath((a.mc.policy_roots(os.path.dirname(os.path.realpath(p))) or [ws])[-1])
                            with open(p, "rb") as f:
                                if a.mc.fingerprint(root, f.read()) not in a.mc.approved_refs(root):
                                    a.bad(ws, "comparison with a protected file the human did not register: %s" % a.name(p, ws))
            elif kind != "check":
                for p in fp:
                    if os.path.isfile(p):
                        a.read(p, wrapper=True)
            continue
        if not w:
            continue
        # other commands: every file they name, also inside quoted code
        cand = []
        for x in w[1:] if not prog.startswith((".", "/")) else w:
            got = paths(x)
            cand += got
            if len(x) < 20000 and (" " in x or "(" in x or "=" in x or "," in x):
                for s in PATHISH.findall(x)[:200]:
                    cand += paths(s)
        for q in re.findall(r"<<\s*\S+", cmd) and PATHISH.findall(cmd)[:200] or []:
            cand += paths(q)
        cand = list(dict.fromkeys(cand))[:300]
        for p in cand:
            isf = os.path.isfile(p)
            if base in WRITERS:
                if not (base == "sed" and "-i" not in " ".join(w)):
                    last = cand and p == cand[-1]
                    if last or base in ("tee", "touch", "mkdir", "sed", "dd", "truncate", "mv"):
                        a.write(p)
                if base in ("mv", "cp", "ln", "rsync", "install"):
                    a.snapshot(p)
            if base in NAME_ONLY:
                a.touch(a.ws_of(p))
                continue
            if isf:
                a.read(p)
            elif os.path.isdir(p) and (RECURSIVE.search(prog) or (base in ("grep", "egrep", "fgrep") and re.search(
                    r"(?:^|\s)-[A-Za-z]*[rR]|--recursive", " ".join(w))) or base in ("cp", "mv", "ln")):
                if base == "find" and not re.search(r"-exec|-ok|xargs", cmd):
                    a.touch(a.ws_of(p))
                    continue
                ws = a.ws_of(os.path.join(p, "x"))
                if ws:
                    a.touch(ws)
                    why = a.protected_name(p, ws)
                    ok, _, gw = a.mc.gate(os.path.join(p, "*"), ws, None, a.prot(ws), content=False)
                    if why or not ok:
                        a.bad(ws, "%s/: %s (recursive or directory access)" % (a.name(p, ws), why or gw))
            elif not os.path.exists(p):
                ws = a.ws_of(p)
                if ws and a.protected_name(p, ws) and "/" in a.name(p, ws):
                    a.bad(ws, "names a protected path: %s" % a.name(p, ws))
        if here and base in ("rg", "ag", "ack") and not any(os.path.exists(p) for p in cand):
            a.bad(here, "recursive search over the whole directory")
    return "via membrane wrapper" if uses_wrapper else "gate ok"


def audit(tool, ti, cwd, mc):
    """-> (what, [(ws, decision, why)])"""
    a = Audit(mc)

    def absol(p):
        return os.path.normpath(os.path.join(cwd, os.path.expanduser(p)))
    note, what = "", "-"
    if tool in READ_TOOLS:
        what = absol(ti.get("file_path") or ti.get("notebook_path") or "")
        a.read(what)
        note = "allowlist"
    elif tool in SEARCH_TOOLS:
        base = absol(ti.get("path") or cwd)
        pat = (ti.get("glob") or ti.get("pattern", "")) if tool == "Glob" else ti.get("glob")
        if tool == "Glob" and pat and os.path.isabs(pat):
            base, pat = os.path.dirname(pat.split("*")[0]) or "/", None
        ws = mc.find_marked(base if os.path.isdir(base) else os.path.dirname(base))
        if ws:
            a.touch(ws)
            target = os.path.join(base, pat or "*") if os.path.isdir(base) else base
            ok, _, why = mc.gate(target, ws, None, a.prot(ws), refresh=False)
            if not ok:
                a.bad(ws, why + " (search over ungated scope)")
            what = "%s [%s]" % (mc.relpath(base, ws), ti.get("pattern", ""))
        note = "allowlist"
    elif tool in WRITE_TOOLS:
        what = absol(ti.get("file_path") or ti.get("notebook_path") or "")
        a.touch(a.ws_of(what))
        a.write(what)
        note = "write"
    elif tool == "Bash":
        what = ti.get("command", "")
        note = audit_bash(a, what, cwd)
    if "?" in a.found:                    # forbidden names used from elsewhere
        why = a.found.pop("?")
        for ws in a.found:
            a.found[ws] = why + a.found[ws]
    res = []
    for ws, why in a.found.items():
        if ws:
            res.append((ws, "UNGATED" if why else "ALLOW", "; ".join(why[:6]) or
                        note + (": %d file(s)" % a.seen[ws] if tool == "Bash" and a.seen[ws] else "") +
                        (" [exempt: %s]" % ", ".join(a.exempt[ws][:6]) if a.exempt.get(ws) else "")))
    return what, res


def main():
    block = "--block" in sys.argv[1:] or os.environ.get("MEMBRANE_HOOK_MODE") == "block"
    try:
        data = json.loads(sys.stdin.read() or "{}")
        tool = data.get("tool_name", "")
    except (ValueError, AttributeError):
        return 0
    try:
        if hasattr(signal, "SIGALRM"):
            signal.signal(signal.SIGALRM, signal.default_int_handler)
            signal.alarm(TIME_LIMIT)
        ti = data.get("tool_input") or {}
        cwd = data.get("cwd") or os.getcwd()
        import membrane_common as mc
        blob = json.dumps(ti)
        if not mc.find_marked(cwd) and "/" not in blob and "cd" not in blob:
            return 0
        what, res = audit(tool, ti, cwd, mc)
        if not res:
            return 0
        from membrane_filter import Membrane
        reasons = []
        for ws, decision, why in res:
            m = Membrane(ws, value_scrub=False)
            w = mc.relpath(what, ws) if what.startswith("/") else what
            w = m.process(w[:4000]).replace("\n", " ")[:300]
            y = m.process(why[:2000]).replace("\n", " ")[:300]
            mc.append_event(os.path.join(ws, "membrane_events.log"), "HOOK | " + decision, tool, w, y)
            m.flush()
            if decision == "UNGATED":
                reasons.append(y[:200])
        if block and reasons:
            sys.stderr.write("membrane hook: BLOCKED %s (%s). Use the membrane wrappers "
                             "(membrane_check/filter/tail/view).\n" % (tool, "; ".join(reasons)))
            return 2
    except (Exception, KeyboardInterrupt) as e:  # never break the agent in log mode
        if block:
            sys.stderr.write("membrane hook error: %s (blocked)\n" % type(e).__name__)
            return 2
        if os.environ.get("MEMBRANE_HOOK_DEBUG"):
            raise
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
