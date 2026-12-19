#!/usr/bin/env python3
"""Shared helpers for the membrane tools (stdlib only).

- policy: allowlist and protected scopes. The policy that applies to a file is
  the one of the workspace AND of every directory above the file itself, so
  pointing --workspace elsewhere does not switch it off. Anything given on the
  command line or in the environment can only tighten it;
- per-file exemptions from the protected scopes (exempt-protected.txt of the
  repo override only; broad patterns ignored; never-exempt list);
- the gate decision (hard denials -> protected scopes -> allowlist -> content),
  taken on the resolved path as well as on the given one;
- the state directory OUTSIDE the workspace (blinding key, value index,
  counters);
- the running account names (hidden automatically by membrane_filter.py).

Nothing here prints file content.
"""
import fnmatch
import getpass
import hashlib
import hmac
import json
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "..", "config")
DEFAULT_ALLOWLIST = os.path.join(CONFIG, "approved-crossings.txt")
DEFAULT_PROTECTED = os.path.join(CONFIG, "protected-results.txt")
OVERRIDE_DIR = os.path.join(".dali", "membrane")
REFS_FILE = os.path.join(OVERRIDE_DIR, "approved-references.txt")
KEY_DIR = os.path.join(".dali", "membrane", "keys")   # legacy location, still always denied
STATE_NAME = ".dali-membrane"

# Always denied, whatever the allowlist says: the de-identification state, the
# blinding keys (old and new location) and the rest of the membrane state.
HARD_DENY = [
    ".deid", ".deid/*", "*/.deid", "*/.deid/*",
    ".dali/membrane/keys", ".dali/membrane/keys/*",
    "*/.dali/membrane/keys", "*/.dali/membrane/keys/*",
    STATE_NAME, STATE_NAME + "/*", "*/" + STATE_NAME, "*/" + STATE_NAME + "/*",
    "*.membrane-key",
]
MAX_CONTENT = 5 * 1024 * 1024      # files up to this size are checked by content


# --------------------------------------------------------------- running ----
def safe_main(name, fn):
    """Run fn(); an unexpected error prints its type only. Tracebacks and
    exception texts can quote file content and absolute paths."""
    try:
        rc = fn()
        sys.stdout.flush()
        return rc
    except SystemExit:
        raise
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
        return 1
    except KeyboardInterrupt:
        return 130
    except OSError as e:
        sys.stderr.write("%s: error: %s\n" % (name, os.strerror(e.errno) if e.errno else type(e).__name__))
    except Exception as e:
        sys.stderr.write("%s: internal error (%s)\n" % (name, type(e).__name__))
    return 1


# ----------------------------------------------------------------- paths ----
def relpath(path, ws):
    path = os.path.abspath(path)
    ws = os.path.abspath(ws)
    if path == ws:
        return "."
    if path.startswith(ws.rstrip(os.sep) + os.sep):
        return os.path.relpath(path, ws)
    return path


def _is_policy_root(d):
    od = os.path.join(d, OVERRIDE_DIR)
    return (os.path.isfile(os.path.join(od, "approved-crossings.txt")) or
            os.path.isfile(os.path.join(od, "protected-results.txt")))


def policy_roots(start, max_up=24):
    """Every directory from `start` upwards that carries a policy, nearest first."""
    out, d = [], os.path.abspath(start)
    for _ in range(max_up):
        if _is_policy_root(d):
            out.append(d)
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    return out


def find_policy_root(ws, max_up=9):
    """Nearest directory holding `.dali/membrane/` config, or None."""
    r = policy_roots(ws, max_up)
    return r[0] if r else None


# ----------------------------------------------------------------- state ----
def _home():
    """Home directory from the password database. $HOME is not used: a caller
    could point it at a directory with a key it knows."""
    try:
        import pwd
        return pwd.getpwuid(os.getuid()).pw_dir
    except Exception:
        return os.path.expanduser("~")


def state_base():
    h = _home()
    priv = os.path.join(h, "private")
    return os.path.join(priv if os.path.isdir(priv) else h, STATE_NAME)


def state_dir(ws, create=False):
    """Per-workspace state directory, outside the workspace."""
    root = os.path.realpath(find_policy_root(ws) or ws)
    d = os.path.join(state_base(), hashlib.sha256(root.encode()).hexdigest()[:16])
    if create and not os.path.isdir(d):
        os.makedirs(d, mode=0o700, exist_ok=True)
        os.chmod(state_base(), 0o700)
        with open(os.path.join(d, "root"), "w") as f:
            f.write(root + "\n")
    return d


def master_key(ws, create=True):
    """32 secret bytes of this workspace, or None. Never printed."""
    p = os.path.join(state_dir(ws, create), "master.key")
    try:
        with open(p) as f:
            return bytes.fromhex(f.read().strip())
    except (OSError, ValueError):
        if not create:
            return None
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:             # another process just made it
        time.sleep(0.2)
        with open(p) as f:
            return bytes.fromhex(f.read().strip())
    with os.fdopen(fd, "w") as f:
        f.write(os.urandom(32).hex() + "\n")
    with open(p) as f:
        return bytes.fromhex(f.read().strip())


def fingerprint(ws, data):
    """Keyed fingerprint of file content (bytes). Keyed, so it cannot be used to
    test guesses of the content offline."""
    return hmac.new(master_key(ws), b"file:" + data, hashlib.sha256).hexdigest()[:24]


def counter_add(ws, kind, item, limit):
    """Daily budget of DISTINCT items. Returns True while within the limit."""
    p = os.path.join(state_dir(ws, True), "counters.json")
    today = time.strftime("%Y-%m-%d", time.gmtime())
    try:
        with open(p) as f:
            c = json.load(f)
    except (OSError, ValueError):
        c = {}
    if c.get("day") != today:
        c = {"day": today}
    items = c.setdefault(kind, [])
    new = [x for x in (item if isinstance(item, (list, set)) else [item]) if x not in items]
    if not new:
        return True
    if len(items) + len(new) > limit:
        return False
    items.extend(new)
    tmp = p + ".tmp%d" % os.getpid()
    with open(tmp, "w") as f:
        json.dump(c, f)
    os.replace(tmp, p)
    return True


# ------------------------------------------------------------- allowlist ----
def load_allowlist(path):
    inc, exc = [], []
    with open(path) as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            if line.startswith("!"):
                exc.append(line[1:])
            else:
                inc.append(line)
    return inc, exc


def resolve_allowlist(ws, explicit=None):
    """(path, base_dir) of the BASE allowlist: the repo override
    <root>/.dali/membrane/approved-crossings.txt, else the shipped default.
    `explicit` is accepted for compatibility; it is applied by gate() on top of
    the base and can only tighten it."""
    root = find_policy_root(ws)
    if root:
        p = os.path.join(root, OVERRIDE_DIR, "approved-crossings.txt")
        if os.path.isfile(p):
            return p, root
    return DEFAULT_ALLOWLIST, ws


def extra_allowlists(explicit=None):
    return [p for p in (explicit, os.environ.get("MEMBRANE_ALLOWLIST")) if p]


# ------------------------------------------------------------- protected ----
EXEMPT_FILE = "exempt-protected.txt"
EXEMPT_TAG = "exempt from protected scope"
_WILD = re.compile(r"[*?\[\]]")


def _shipped_denials():
    try:
        return _allow(DEFAULT_ALLOWLIST)[1]
    except OSError:
        return []


def never_exempt(rp):
    """True for paths no exemption can lift: the hard denials (blinding keys,
    de-identification state, membrane state), the membrane policy itself
    (.dali/) and the '!' lines of the shipped approved-crossings.txt."""
    rp = rp[2:] if rp.startswith("./") else rp
    pats = HARD_DENY + [".dali", ".dali/*", "*/.dali", "*/.dali/*"] + _shipped_denials()
    return _match_any({rp, rp.lstrip("/")}, pats, below=True)


def check_exempt_pattern(pat):
    """Why an exempt-protected.txt pattern is too broad, else None.

    Accepted: a workspace-relative fnmatch glob naming FILES, i.e.
      - no absolute path, no '..', no '!' prefix, no trailing '/', no '**';
      - the last component (the file name) is literal: no * ? [ ];
      - the file name is not a bare number (a year or run directory);
      - if the pattern has any wildcard, it has at least two components and
        the first one is literal (it is anchored to a named top directory);
      - it does not name anything on the never-exempt list.
    Wildcards in the middle components are allowed, e.g. one file per year:
      results/*/summary/check.json
    """
    p = pat.strip()
    if not p:
        return "empty"
    if p.startswith("!"):
        return "'!' has no meaning here (denials go in approved-crossings.txt)"
    if p.startswith("/") or p.startswith("~"):
        return "absolute path (use a path relative to the workspace)"
    if p.endswith("/"):
        return "directory pattern (exemptions name files)"
    if p.startswith("./"):
        p = p[2:]
    comps = p.split("/")
    if ".." in comps or "." in comps or "" in comps:
        return "'..', '.' or empty path component"
    if "**" in p:
        return "'**' is too broad"
    name = comps[-1]
    if _WILD.search(name):
        return "the file name must be literal (no * ? [ ] in the last component)"
    if re.fullmatch(r"[0-9]+", name):
        return "a bare number names a year or run directory, not a file"
    if _WILD.search(p) and (len(comps) < 2 or _WILD.search(comps[0])):
        return "a pattern with wildcards must start with a literal top directory"
    if never_exempt(p):
        return "on the never-exempt list (hard denial, membrane policy or shipped '!' line)"
    return None


class Protected:
    """Protected scopes. Config lines:
         glob:PATTERN | PATTERN   fnmatch on the path (also matches below it)
         run:RUNID                any path component containing RUNID (globs ok)
         year:YYYY                YYYY as a number token anywhere in the path
         root:DIR                 where protected results live (always scanned
                                  for the value index; not a scope itself)
         except:PATTERN           reviewed false positive: a path matching a
                                  year:/run: rule that is NOT a protected
                                  result (only exempts year:/run: matches,
                                  never an explicit glob)
         public:NUMBER            a public constant (PDG mass, fit window) that
                                  also appears in protected files; not scrubbed
       except: and public: loosen the policy, so they count only in the shipped
       config and the repo override, never in files named on the command line.
    """

    def __init__(self):
        self.globs, self.runs, self.years, self.roots, self.sources = [], [], [], [], []
        self.excepts, self.publics, self.extra_sources = [], [], []
        # per-file exemptions (exempt-protected.txt of the repo override only)
        self.exempts, self.exempt_rejected, self.exempt_file = [], [], None
        # origin of each scope rule: "repo" (workspace override, exemptable),
        # "shipped" or "extra" (command line / environment: never exemptable)
        self._origin = {}

    def add_file(self, path, tighten_only=False, origin=None):
        if not path or not os.path.isfile(path):
            return
        self.sources.append(os.path.abspath(path))
        if tighten_only:
            self.extra_sources.append(os.path.abspath(path))
        origin = origin or ("extra" if tighten_only else "shipped")
        n0 = (len(self.globs), len(self.runs), len(self.years))
        with open(path) as f:
            for line in f:
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                kind, _, val = line.partition(":")
                kind = kind.strip().lower()
                val = val.strip()
                if kind == "run" and val:
                    self.runs.append(val)
                elif kind == "year" and val:
                    self.years.append(re.compile(r"(?<![0-9])%s(?![0-9])" % re.escape(val)))
                elif kind == "root" and val:
                    self.roots.append(val.rstrip("/"))
                elif kind == "except" and val:
                    if not tighten_only:
                        self.excepts.append(val)
                elif kind == "public" and val:
                    if not tighten_only:
                        self.publics.extend(val.replace(",", " ").split())
                elif kind == "glob" and val:
                    self.globs.append(val)
                else:
                    self.globs.append(line)
        for kind, lst, start in (("g", self.globs, n0[0]), ("r", self.runs, n0[1]), ("y", self.years, n0[2])):
            for i in range(start, len(lst)):
                self._origin[(kind, i)] = origin

    def add_exemptions(self, path):
        """Read the human's per-file exemptions (exempt-protected.txt of the
        repo override). Lines failing check_exempt_pattern() are ignored and
        kept in exempt_rejected as (line number, pattern, why)."""
        self.exempt_file = os.path.abspath(path)
        if not os.path.isfile(path):
            return
        self.sources.append(self.exempt_file)        # a change re-builds the value index
        with open(path) as f:
            for n, line in enumerate(f, 1):
                pat = line.split("#", 1)[0].strip()
                if not pat:
                    continue
                why = check_exempt_pattern(pat)
                if why:
                    self.exempt_rejected.append((n, pat, why))
                else:
                    self.exempts.append(pat)

    def empty(self):
        return not (self.globs or self.runs or self.years)

    def _hits(self, rp):
        """[(reason, origin)] of every scope rule matching rp (except: applied)."""
        hits = []
        for i, g in enumerate(self.globs):
            if fnmatch.fnmatch(rp, g) or fnmatch.fnmatch(rp, g.rstrip("/") + "/*"):
                hits.append(("protected glob", self._origin.get(("g", i), "shipped")))
        if hits:
            return hits                # except: never lifts an explicit glob
        if any(fnmatch.fnmatch(rp, e) for e in self.excepts):
            return hits
        if self.runs:
            comps = rp.split("/")
            for i, r in enumerate(self.runs):
                pat = "*%s*" % r
                if any(fnmatch.fnmatch(c, pat) for c in comps):
                    hits.append(("protected run", self._origin.get(("r", i), "shipped")))
        for i, y in enumerate(self.years):
            if y.search(rp):
                hits.append(("protected year", self._origin.get(("y", i), "shipped")))
        return hits

    def exemption(self, rp):
        """The exempt-protected.txt pattern that lifts the protected scopes of
        rp, else None. An exemption applies only when rp is protected solely by
        rules of the repo override (never by the shipped config or by a file
        given on the command line / in the environment) and rp is not on the
        never-exempt list."""
        rp = rp[2:] if rp.startswith("./") else rp
        if not self.exempts or never_exempt(rp):
            return None
        hits = self._hits(rp)
        if not hits or any(o != "repo" for _, o in hits):
            return None
        for e in self.exempts:
            if fnmatch.fnmatch(rp, e):
                return e
        return None

    def match(self, rp):
        """Reason string if rel/abs path rp is protected, else None. A path the
        human exempted (exempt-protected.txt) is not protected: it is neither
        refused as a protected result nor registered in the value index."""
        rp = rp[2:] if rp.startswith("./") else rp
        hits = self._hits(rp)
        if not hits or self.exemption(rp):
            return None
        for kind in ("protected glob", "protected run", "protected year"):
            if any(h == kind for h, _ in hits):
                return kind
        return None


def load_protected(ws, extra=None):
    """Union of: shipped config/protected-results.txt, the repo override
    <root>/.dali/membrane/protected-results.txt, $MEMBRANE_PROTECTED
    (os.pathsep-separated files) and extra files (--protected)."""
    p = Protected()
    p.add_file(DEFAULT_PROTECTED, origin="shipped")
    root = find_policy_root(ws)
    if root:
        p.add_file(os.path.join(root, OVERRIDE_DIR, "protected-results.txt"), origin="repo")
        # exemptions: ONLY from the repo override, never from the environment
        # or the command line (those can only tighten)
        p.add_exemptions(os.path.join(root, OVERRIDE_DIR, EXEMPT_FILE))
    for f in (os.environ.get("MEMBRANE_PROTECTED") or "").split(os.pathsep) + list(extra or []):
        if f:
            p.add_file(f, tighten_only=True)
    p.root_dir = root or os.path.abspath(ws)
    return p


# ------------------------------------------------------------- overrides ----
OVERRIDES_FILE = "overrides.txt"
REDACT = "override: redact"          # crosses only through membrane_filter / membrane_tail, protected values scrubbed
REDACT_ALL = "override: redact-all"  # same, with every number hidden
OVERRIDE_KINDS = ("pass", "redact", "redact-all")


def load_overrides(root):
    """Human overrides of the repo: <root>/.dali/membrane/overrides.txt. Lines:
         pass: PATTERN        # reason (who, date)   crosses as it is
         redact: PATTERN      # reason               only through the filter, protected values hidden
         redact-all: PATTERN  # reason               only through the filter, every number hidden
       PATTERN is an fnmatch glob relative to the repo root ('*' also crosses '/').
       Overrides lift the protected scopes, the allowlist and the content check for the
       matching paths. They never lift hard denials (keys, de-identification state) or the
       '!' lines of approved-crossings.txt. Read only from the repo override directory,
       never from the shipped config, the environment or the command line. Writing this file
       is a write into the membrane policy, which the audit hook reports for agents: only
       the human edits it (by hand or with membrane_override.py)."""
    out = []
    path = os.path.join(root, OVERRIDE_DIR, OVERRIDES_FILE)
    if not os.path.isfile(path):
        return out
    with open(path) as f:
        for line in f:
            body, _, reason = line.partition("#")
            kind, _, pat = body.strip().partition(":")
            kind, pat = kind.strip().lower(), pat.strip()
            if kind in OVERRIDE_KINDS and pat:
                out.append((kind, pat, reason.strip()))
    return out


def override_for(reps, root):
    """(kind, pattern, reason) of the first override matching any of reps, else None.
    redact-all beats redact beats pass when several match (the strictest wins)."""
    hits = [o for o in load_overrides(root) if _match_any(reps, [o[1]], below=True)]
    for k in ("redact-all", "redact", "pass"):
        for o in hits:
            if o[0] == k:
                return o
    return None


# ------------------------------------------------------------------ gate ----
PROSE_EXT = {".md", ".txt", ".rst", ".tex"}
_PROSE_OK = re.compile(
    r"(?<![\w.])(?:19|20)\d\d(?:-\d\d(?:-\d\d)?)?(?![\w.]*\d)"   # years and dates
    r"|(?<![\w.,/])\d(?![\w,/]|\.\d)"                               # single digits (list items)
    r"|(?:(?<=\W)|^)[A-Za-z][A-Za-z_-]*(?:\d{1,2}|(?:19|20)\d\d)(?![\w.]*\d)")            # identifiers: T20, Run2


def number_free_prose(path):
    """True for a small prose file without any number in it other than years,
    dates, list digits and identifiers: a plan that merely has a protected year
    in its NAME."""
    if os.path.splitext(path)[1].lower() not in PROSE_EXT:
        return False
    try:
        if os.path.getsize(path) > 1024 * 1024:
            return False
        with open(path, errors="replace") as f:
            txt = f.read()
    except OSError:
        return False
    return not re.search(r"\d", _PROSE_OK.sub(" ", txt))


_AL_CACHE, _PROT_CACHE = {}, {}


def _allow(path):
    if path not in _AL_CACHE:
        _AL_CACHE[path] = load_allowlist(path)
    return _AL_CACHE[path]


def _match_any(reps, pats, below=False):
    return any(fnmatch.fnmatch(r, p) or (below and fnmatch.fnmatch(r, p + "/*")) for r in reps for p in pats)


def gate(path, ws, allowlist=None, protected=None, extra_protected=None, content=True, refresh=True):
    """Decide whether `path` may cross. Returns (ok, rel, reason).

    Both the path as given and its resolved target must pass, under the policy
    of the workspace and of every workspace the file itself sits in. With
    content=True a file that is allowed by name is also compared with the
    protected results by content (copies, renames, hard links)."""
    ws_abs, ws_real = os.path.abspath(ws), os.path.realpath(ws)
    lit, real = os.path.abspath(path), os.path.realpath(path)
    if lit == ws_abs or lit.startswith(ws_abs.rstrip(os.sep) + os.sep):
        lit = os.path.normpath(os.path.join(ws_real, os.path.relpath(lit, ws_abs)))
    prot0 = protected if protected is not None else load_protected(ws, extra_protected)
    roots = []
    for start in (ws_real, os.path.dirname(real), os.path.dirname(lit)):
        for r in policy_roots(start):
            r = os.path.realpath(r)
            if r not in roots:
                roots.append(r)
    show = relpath(lit, os.path.realpath(resolve_allowlist(ws)[1]))

    # 1. hard denials, anywhere
    base = os.path.realpath(state_base())
    if real == base or real.startswith(base + os.sep) or _match_any(
            {lit.lstrip("/"), real.lstrip("/"), show}, HARD_DENY):
        return False, show, "hard denial (de-id state / blinding key)"

    main_root = os.path.realpath(prot0.root_dir)
    verdict = (True, show, "allowlist")
    overrides = []
    exempt = None
    for root in (roots or [ws_real]):
        al = os.path.join(root, OVERRIDE_DIR, "approved-crossings.txt")
        al = al if os.path.isfile(al) else DEFAULT_ALLOWLIST
        if not os.path.exists(al):
            raise FileNotFoundError(al)
        if root == main_root:
            prot = prot0
        else:
            if root not in _PROT_CACHE:
                _PROT_CACHE[root] = load_protected(root, extra_protected)
            prot = _PROT_CACHE[root]
        reps = {relpath(real, root)}
        if lit.startswith(root + os.sep):
            reps.add(relpath(lit, root))
        # 2. human overrides (overrides.txt of this root): lift scopes, allowlist, content
        ov = override_for(reps, root)
        if ov:
            if _match_any(reps, _allow(al)[1], below=True):
                verdict = (False, show, "denylist")
                continue
            overrides.append(ov)
            continue
        # 2b. protected scopes (a human exemption lifts them, nothing else)
        for r in sorted(reps):
            why = prot.match(r)
            if why and not (why != "protected glob" and number_free_prose(real)):
                return False, show, why + " (read it via membrane_view.py)"
            ex = None if why else prot.exemption(r)
            if ex:
                exempt = ex
        # 3. denials, then the allowlist
        inc, exc = _allow(al)
        if _match_any(reps, exc, below=True):
            verdict = (False, show, "denylist")
        elif verdict[0] and not all(_match_any({r}, inc, below=True) for r in reps):
            verdict = (False, show, "not in allowlist")
    if overrides and verdict[0]:
        kinds = {o[0] for o in overrides}
        o = next(x for x in overrides if x[0] == ("redact-all" if "redact-all" in kinds else
                                                  "redact" if "redact" in kinds else "pass"))
        why = " (human override: %s)" % (o[2] or o[1])
        if o[0] == "pass":
            return True, show, "override: pass" + why
        return False, show, (REDACT_ALL if o[0] == "redact-all" else REDACT) + why + \
            " - read it through membrane_filter.py --files or membrane_tail.py"
    # 4. allowlists from the caller: tighten only
    for al in extra_allowlists(allowlist):
        inc, exc = _allow(al)
        reps = {show, relpath(real, main_root), relpath(real, ws_real)}
        if _match_any(reps, exc, below=True) or not _match_any(reps, inc, below=True):
            if verdict[0]:
                verdict = (False, show, "not in allowlist")
    # 5. content: a copy of a protected result, or event-level data, under an
    #    innocent name. Also for files not in the allowlist, because
    #    membrane_view must know that a copy is protected.
    if content and verdict[2] != "denylist" and os.path.isfile(real):
        import membrane_index as mi
        why = mi.classify_content(real, roots or [ws_real], prot0, refresh=refresh)
        if why and (verdict[0] or why.startswith("protected")):
            return False, show, why
    if exempt:
        if verdict[0]:
            return True, show, "allowlist (%s: %s)" % (EXEMPT_TAG, exempt)
        if verdict[2] == "not in allowlist":
            return False, show, "not in allowlist (%s, but an exemption is not an approval)" % EXEMPT_TAG
    return verdict


# --------------------------------------------------- approved references ----
def approved_refs(root):
    """Fingerprints the human registered in approved-references.txt."""
    out = set()
    try:
        with open(os.path.join(root, REFS_FILE)) as f:
            for line in f:
                w = line.split("#", 1)[0].split()
                if w and re.fullmatch(r"[0-9a-f]{24}", w[0]):
                    out.add(w[0])
    except OSError:
        pass
    return out


# --------------------------------------------------------------- account ----
def account_names():
    """Names of the running account (USER, LOGNAME, getpass, HOME basename,
    $MEMBRANE_EXTRA_USERS) plus the GECOS full name. Never printed."""
    names = set()
    for v in (os.environ.get("USER"), os.environ.get("LOGNAME")):
        if v:
            names.add(v)
    try:
        names.add(getpass.getuser())
    except Exception:
        pass
    for home in (os.environ.get("HOME", ""), _home()):
        hb = os.path.basename(home.rstrip("/"))
        if hb and hb not in ("home", "tmp", "root") and re.fullmatch(r"[A-Za-z0-9_.-]+", hb):
            names.add(hb)
    for v in (os.environ.get("MEMBRANE_EXTRA_USERS") or "").split(","):
        if v.strip():
            names.add(v.strip())
    full = set()
    try:
        import pwd
        pw = pwd.getpwuid(os.getuid())
        names.add(pw.pw_name)
        g = pw.pw_gecos.split(",")[0].strip()
        if " " in g and len(g) >= 5:
            full.add(g)
    except Exception:
        pass
    names = {n for n in names if len(n) >= 3 and n not in ("root", "nobody")}
    return names, full


def account_rules():
    """Compiled regexes (token type USER) for the running account."""
    names, full = account_names()
    rules = []
    if full:
        rules.append(re.compile("|".join(re.escape(x) for x in sorted(full, key=len, reverse=True)),
                                re.IGNORECASE))
    if names:
        alt = "|".join(re.escape(x) for x in sorted(names, key=len, reverse=True))
        rules.append(re.compile(r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % alt, re.IGNORECASE))
    return rules


def host_rule():
    """Regex for the short name of this machine, or None."""
    import socket
    h = socket.gethostname().split(".")[0]
    if len(h) < 4 or h == "localhost":
        return None
    return re.compile(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(h), re.IGNORECASE)


# ---------------------------------------------------------------- events ----
def find_marked(start, max_up=24):
    """Nearest directory from `start` upwards with the `.dali/membrane.on` marker."""
    d = os.path.abspath(start)
    for _ in range(max_up):
        if os.path.isfile(os.path.join(d, ".dali", "membrane.on")):
            return d
        parent = os.path.dirname(d)
        if parent == d:
            return None
        d = parent
    return None


def events_log_path(ws):
    """$MEMBRANE_EVENTS_LOG, else <root>/membrane_events.log when the workspace
    (or a parent) carries the `.dali/membrane.on` marker, else None."""
    env = os.environ.get("MEMBRANE_EVENTS_LOG")
    if env:
        return env
    d = find_marked(ws)
    return os.path.join(d, "membrane_events.log") if d else None


def note_exempt(ws, tool, what, reason):
    """Log a crossing approved through a per-file exemption (tag EXEMPT)."""
    if EXEMPT_TAG in reason:
        append_event(events_log_path(ws), "EXEMPT", tool, what, reason)


def append_event(path, decision, tool, what, detail=""):
    if not path:
        return
    try:
        with open(path, "a") as f:
            f.write("%s | %s | %s | %s | %s\n" % (
                time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), decision, tool, what, detail))
    except OSError:
        pass
