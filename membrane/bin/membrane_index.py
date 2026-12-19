#!/usr/bin/env python3
"""Index of the numbers found in protected result files (stdlib only).

membrane_filter.py uses it to blank protected numbers in any text, and the gate
uses it to recognise a protected result under another name.

What is stored (in the state directory outside the workspace): keyed hashes of
the roundings of each number, 8 bytes each, never the numbers. Because a scrub
tells the reader "this number exists in a protected file", the index also holds
DECOYS: invented values, derived from the key, that are scrubbed in the same
way. A sweep over candidate numbers therefore returns a crowd, not the results.

Freshness: every call stats the known directories and protected files and
re-reads only what changed, so a new result is covered at once. The whole
workspace is scanned (no depth limit), except VCS/cache/venv/hidden directories
and the directories the allowlist denies; symlinked directories are not
followed. A protected file that is moved away stays covered.
"""
import array
import fnmatch
import hashlib
import json
import os
import re
import time

import membrane_common as mc

NUM_RE = re.compile(r"(?:(?<![\w.)\]])[-+])?(?<![\d.])(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?")
MIN_SIG = 4          # numbers printed with fewer significant digits are not matched
MIN_SIG_LOG = 5      # ... for numbers that occur only in (long) log files
MAX_SIG = 10
LOG_EXT = {".log", ".out", ".err", ".txt"}
SKIP_DIRS = {"__pycache__", "node_modules", "site-packages", "venv", "env"}
MAX_FILE = 20 * 1024 * 1024
MAX_DIRS = 20000
MAX_NUMBERS = 200000
RACY = 3.0           # an mtime this close to the scan time is not trusted
DECOYS = 20          # invented values per decade
DECADES = range(-6, 10)
DOC_TAINT = 2.5
MIGRATED = "except-checked"   # marker in the moved registry: _migrate_moved ran


# ---------------------------------------------------------- number -> key ----
def parse(tok):
    """(digits, exponent of the first digit, printed sig. digits, is_int) or None."""
    s = tok.lstrip("+-").lower()
    m, _, e = s.partition("e")
    exp = int(e) if e else 0
    if abs(exp) > 400:
        return None
    ip, dot, fp = m.partition(".")
    al = ip + fp
    d = al.lstrip("0")
    if not d:
        return None
    E = len(ip) - 1 - (len(al) - len(d)) + exp
    if not dot:
        d = d.rstrip("0")
    return d, E, len(d), (not dot and not e)


def roundings(d, E, kmin):
    """Canonical (digits without trailing zeros, exponent) of every rounding of
    the number to kmin..10 significant digits (up and down)."""
    n = len(d)
    if len(d.rstrip("0")) <= 2:          # 4500.0, 280: round numbers say nothing
        return
    for k in range(min(kmin, n), min(n, MAX_SIG) + 1):
        if n < kmin:
            return
        t = int(d[:k])
        cands = [t] if (k == n or d[k] < "5") else [t, t + 1]
        for c in cands:
            c = str(c)
            e = E + (1 if len(c) > k else 0)
            c = c.rstrip("0")
            if len(c) > 2:
                yield c, e


def text_key(d, E):
    if len(d) > MAX_SIG:
        t = int(d[:MAX_SIG]) + (1 if d[MAX_SIG] >= "5" else 0)
        t = str(t)
        if len(t) > MAX_SIG:
            E += 1
        d = t
    return d.rstrip("0"), E


class Hasher:
    def __init__(self, key):
        self.key = hashlib.sha256(b"index:" + key).digest()

    def h(self, d, E):
        return int.from_bytes(hashlib.blake2b(("%s:%s" % (d, E)).encode(), key=self.key,
                                              digest_size=8).digest(), "big")

    def stored(self, d, E, kmin):
        for c, e in roundings(d, E, kmin):
            yield self.h(c, e)
            if len(c) >= 6:
                yield self.h(c, "m")    # any power of ten (unit changes)

    def decoys(self):
        out = []
        for dec in DECADES:
            for i in range(DECOYS):
                x = int.from_bytes(hashlib.blake2b(("decoy:%d:%d" % (dec, i)).encode(), key=self.key,
                                                   digest_size=8).digest(), "big")
                out.extend(self.stored(str(10 ** 9 + x % (9 * 10 ** 9)), dec, MIN_SIG))
        return out


def publics_of(prot):
    out = set()
    for v in prot.publics:
        m = NUM_RE.fullmatch(v)
        p = parse(v) if m else None
        if p:
            out.add(text_key(p[0], p[1]))
    return out


# ------------------------------------------------------------------ index ----
def _is_text(path):
    try:
        with open(path, "rb") as f:
            return b"\0" not in f.read(4096)
    except OSError:
        return False


class Index:
    """Value index of one policy root."""

    def __init__(self, root, prot):
        self.root = os.path.realpath(root)
        self.prot = prot
        self.dir = mc.state_dir(self.root, create=True)
        self.hasher = Hasher(mc.master_key(self.root))
        self.public = publics_of(prot)
        # scopes added by a caller (--protected) get their own index files, so
        # they cannot reset what is remembered under the human's policy
        ex = "\n".join(prot.extra_sources)
        self.tag = "-" + hashlib.sha256(ex.encode()).hexdigest()[:8] if ex else ""
        self.meta_p = os.path.join(self.dir, "index%s.json" % self.tag)
        self.bin_p = os.path.join(self.dir, "index%s.bin" % self.tag)
        self.reg = os.path.join(self.dir, "moved")
        self.meta, self.vals = None, None
        self.incomplete = False
        try:
            with open(self.meta_p) as f:
                self.meta = json.load(f)
        except (OSError, ValueError):
            self.meta = None

    # -- building --
    def _conf(self):
        h = hashlib.sha256(b"v4")
        for p in self.prot.sources + [os.path.join(self.root, mc.OVERRIDE_DIR, "approved-crossings.txt")]:
            try:
                with open(p, "rb") as f:
                    h.update(f.read() + b"\0")
            except OSError:
                pass
        return h.hexdigest()

    def _skip(self, rel, name, exc):
        if name.startswith(".") or name in SKIP_DIRS:
            return True
        return any(e in (rel + "/*", rel) for e in exc) and self.prot.match(rel) is None

    def _hash_file(self, p):
        with open(p, "rb") as f:
            data = f.read()
        fp = mc.fingerprint(self.root, data)
        kmin = MIN_SIG_LOG if os.path.splitext(p)[1].lower() in LOG_EXT else MIN_SIG
        hs = set()
        for i, m in enumerate(NUM_RE.finditer(data.decode("utf-8", "replace"))):
            if i > MAX_NUMBERS:
                self.incomplete = True
                break
            q = parse(m.group(0))
            if q and text_key(q[0], q[1]) not in self.public:
                hs.update(self.hasher.stored(q[0], q[1], kmin))
        return fp, hs

    def _harmless(self, p, rel):
        """A document without numbers that only has a protected year or run in
        its name: the gate lets it pass, so its content is not protected."""
        return self.prot.match(rel) != "protected glob" and mc.number_free_prose(p)

    def snapshot(self, path):
        """Remember a protected file (or directory) that is about to be moved or
        copied, so that it stays recognisable. Called by the hook and refresh."""
        todo = [path] if os.path.isfile(path) else [
            os.path.join(dp, f) for dp, _, fs in os.walk(path) for f in fs][:200]
        for p in todo:
            try:
                rel = mc.relpath(os.path.realpath(p), self.root)
                # only what the policy protects (with its except: lines): a
                # protected directory also holds exempted code, which must not
                # become a "protected copy" of itself
                if self.prot.match(rel) is None or os.path.getsize(p) > mc.MAX_CONTENT or \
                        not _is_text(p) or self._harmless(p, rel):
                    continue
                self._save_moved(*self._hash_file(p))
            except OSError:
                pass

    def _save_moved(self, fp, hs):
        os.makedirs(self.reg, mode=0o700, exist_ok=True)
        p = os.path.join(self.reg, fp)
        if not os.path.exists(p):
            with open(p + ".tmp%d" % os.getpid(), "wb") as f:
                array.array("Q", sorted(hs)).tofile(f)
            os.replace(p + ".tmp%d" % os.getpid(), p)

    def _exempted(self, rel):
        return self.prot.match(rel) is None and any(fnmatch.fnmatch(rel, e) for e in self.prot.excepts)

    def _migrate_moved(self, exempt):
        """One-time clean-up of registries written before snapshot() honoured
        except:: drop entries that are the current content of a file the policy
        exempts (that file's own fingerprint, taken when its directory moved)."""
        if os.path.isdir(self.reg):
            names = {n for n in os.listdir(self.reg) if len(n) == 24}
            for rel in exempt:
                p = os.path.join(self.root, rel)
                try:
                    if os.path.getsize(p) > mc.MAX_CONTENT:
                        continue
                    with open(p, "rb") as f:
                        fp = mc.fingerprint(self.root, f.read())
                    if fp in names:
                        os.unlink(os.path.join(self.reg, fp))
                        names.discard(fp)
                except OSError:
                    pass
        os.makedirs(self.reg, mode=0o700, exist_ok=True)
        with open(os.path.join(self.reg, MIGRATED), "w") as f:
            f.write("1\n")

    def refresh(self):
        """Bring the index up to date. Returns (protected files, hashes)."""
        conf = self._conf()
        old = self.meta
        migrate = not os.path.exists(os.path.join(self.reg, MIGRATED))
        fresh = old is None or old.get("conf") != conf or not os.path.exists(self.bin_p) or migrate
        dirs = {} if fresh else old["dirs"]
        files = {} if fresh else old["files"]
        segs = {}
        if fresh and not self.tag and old is not None and old.get("conf") != conf and os.path.isdir(self.reg):
            # the human changed the policy: start again from what it says now
            for n in os.listdir(self.reg):
                if n != MIGRATED:
                    os.unlink(os.path.join(self.reg, n))
        if not fresh:
            segs = self._segments(old)
        al = os.path.join(self.root, mc.OVERRIDE_DIR, "approved-crossings.txt")
        exc = mc._allow(al if os.path.isfile(al) else mc.DEFAULT_ALLOWLIST)[1]
        now = time.time()
        changed = fresh
        top = [""]
        for r in self.prot.roots:
            if os.path.isdir(os.path.join(self.root, r)):
                top.append(os.path.normpath(r))
        stack = [d for d in top if d not in dirs]
        for d, mt in list(dirs.items()):
            try:
                cur = os.stat(os.path.join(self.root, d)).st_mtime_ns
            except OSError:
                del dirs[d]
                changed = True
                continue
            if cur != mt:
                stack.append(d)
        seen = set()
        cand = set(files)
        exempt = []
        while stack:
            d = stack.pop()
            if d in seen:
                continue
            seen.add(d)
            if len(dirs) > MAX_DIRS:
                self.incomplete = True
                break
            ap = os.path.join(self.root, d)
            try:
                st = os.stat(ap)
                ents = list(os.scandir(ap))
            except OSError:
                continue
            racy = now - st.st_mtime < RACY
            if dirs.get(d) != (0 if racy else st.st_mtime_ns):
                dirs[d] = 0 if racy else st.st_mtime_ns
                changed = True
            if any(e.name == "pyvenv.cfg" for e in ents):
                continue
            for e in ents:
                rel = os.path.join(d, e.name) if d else e.name
                if e.is_dir(follow_symlinks=False):
                    if rel not in dirs and not self._skip(rel, e.name, exc):
                        stack.append(rel)
                elif self.prot.match(rel) is not None and e.is_file():
                    cand.add(rel)
                elif migrate and e.is_file() and self._exempted(rel):
                    exempt.append(rel)
        if migrate:
            self._migrate_moved(exempt)
        for rel in sorted(cand):
            p = os.path.join(self.root, rel)
            try:
                st = os.stat(p)
            except OSError:
                if rel in files:                        # moved or deleted
                    self._save_moved(files[rel]["fp"], set(segs.get(rel, ())))
                    del files[rel]
                    segs.pop(rel, None)
                    changed = True
                continue
            f = files.get(rel)
            if f and f["m"] == st.st_mtime_ns and f["s"] == st.st_size:
                continue
            m = 0 if now - st.st_mtime < RACY else st.st_mtime_ns
            if st.st_size > MAX_FILE or not _is_text(p):
                new = {"m": m, "s": st.st_size, "fp": "", "n": 0}
                hs = set()
            else:
                try:
                    if self._harmless(p, rel):
                        fp, hs = "", set()
                    else:
                        fp, hs = self._hash_file(p)
                except OSError:
                    continue
                new = {"m": m, "s": st.st_size, "fp": fp, "n": len(hs)}
            if f != new:
                changed = True
            files[rel] = new
            segs[rel] = array.array("Q", sorted(hs))
        if changed:
            self._write(conf, dirs, files, segs)
        self.meta = {"conf": conf, "dirs": dirs, "files": files}
        self.vals = None
        return len(files), sum(f["n"] for f in files.values())

    def _segments(self, meta):
        out = {}
        try:
            a = array.array("Q")
            with open(self.bin_p, "rb") as f:
                a.fromfile(f, os.path.getsize(self.bin_p) // 8)
        except (OSError, EOFError):
            return out
        off = 0
        for rel, f in meta["files"].items():
            out[rel] = a[off:off + f["n"]]
            off += f["n"]
        return out

    def _write(self, conf, dirs, files, segs):
        pid = os.getpid()
        with open(self.bin_p + ".tmp%d" % pid, "wb") as f:
            for rel in files:
                array.array("Q", segs.get(rel, ())).tofile(f)
        with open(self.meta_p + ".tmp%d" % pid, "w") as f:
            json.dump({"conf": conf, "dirs": dirs, "files": files}, f)
        os.replace(self.bin_p + ".tmp%d" % pid, self.bin_p)
        os.replace(self.meta_p + ".tmp%d" % pid, self.meta_p)

    # -- using --
    def load(self):
        if self.vals is None:
            s = set()
            for seg in self._segments(self.meta).values() if self.meta else ():
                s.update(seg)
            fps = {f["fp"] for f in self.meta["files"].values()} if self.meta else set()
            if os.path.isdir(self.reg):
                for n in os.listdir(self.reg):
                    if len(n) != 24:
                        continue
                    fps.add(n)
                    try:
                        a = array.array("Q")
                        p = os.path.join(self.reg, n)
                        with open(p, "rb") as f:
                            a.fromfile(f, os.path.getsize(p) // 8)
                        s.update(a)
                    except (OSError, EOFError):
                        pass
            fps.discard("")
            if s:
                s.update(self.hasher.decoys())
            self.vals, self.fps = s, fps
        return self.vals


_CACHE = {}


def index_for(root, prot=None, refresh=True):
    """Loaded Index of a policy root, or None if it protects nothing."""
    root = os.path.realpath(root)
    if root in _CACHE:
        return _CACHE[root]
    prot = prot or mc.load_protected(root)
    ix = None
    if not prot.empty():
        ix = Index(root, prot)
        if refresh:          # the hook never builds it: that can take long
            ix.refresh()
        ix.load()
    _CACHE[root] = ix
    return ix


def other_workspaces(roots):
    """Roots of other membrane-on workspaces that have an index. Text piped from
    them must be scrubbed too, whatever --workspace says."""
    base, out = mc.state_base(), []
    try:
        names = os.listdir(base)
    except OSError:
        return out
    for n in names[:200]:
        d = os.path.join(base, n)
        try:
            with open(os.path.join(d, "root")) as f:
                r = f.read().strip()
        except OSError:
            continue
        if (r and r not in roots and os.path.exists(os.path.join(d, "index.json")) and
                os.path.isfile(os.path.join(r, ".dali", "membrane.on"))):
            out.append(r)
    return out


# ---------------------------------------------------------------- scanning ----
class Scanner:
    """Checks numbers of a text against one or more indexes."""

    def __init__(self, indexes):
        self.ix = [i for i in indexes if i is not None and i.load()]

    def __bool__(self):
        return bool(self.ix)

    def is_public(self, tok):
        q = parse(tok)
        return bool(q) and any(text_key(q[0], q[1]) in i.public for i in self.ix)

    def weight(self, tok, shift=0):
        """0 = no hit, 1 = hit on 3-4 digits, 1.5 = hit on 5 or more."""
        q = parse(tok)
        if not q:
            return 0
        d, E, n, isint = q
        if n < MIN_SIG or (isint and n == 4 and E == 3 and d[:2] in ("19", "20")):
            return 0
        c, E = text_key(d, E + shift)
        if len(c) <= 2:
            return 0
        for i in self.ix:
            if (c, E) in i.public:
                return 0
        # unit changes. Short numbers only when written as a very small number
        # or with an exponent: otherwise they would collide too often.
        small = "e" in tok.lower() or E <= -4
        shifts = (0, 3, -3, 6, -6, 2, -2) if len(c) >= 5 else (0, 3, -3, 6, -6, 9, -9) if small else (0,)
        for i in self.ix:
            if any(i.hasher.h(c, E + s) in i.vals for s in shifts) or (
                    len(c) >= 6 and i.hasher.h(c, "m") in i.vals):
                return 1.5 if len(c) >= 5 else 1
        return 0

    def scan(self, text):
        """(hits: token -> weight, number of distinct checked numbers)"""
        hits, seen = {}, set()
        for m in NUM_RE.finditer(text):
            t = m.group(0).lstrip("+-")
            if t in seen:
                continue
            q = parse(t)
            if not q or q[2] < MIN_SIG or (q[3] and q[2] == 4 and q[0][:2] in ("19", "20")):
                continue
            if len(q[0].rstrip("0")) <= 2 or self.is_public(t):
                continue
            seen.add(t)
            w = self.weight(t)
            if w:
                hits[t] = w
        return hits, len(seen)


def siblings(hits, text):
    """Numbers of the text that differ from a hit in one digit only. They are
    scrubbed with it, so a list of candidates does not show which was right."""
    def masks(t):
        return {t[:i] + "?" + t[i + 1:] for i, c in enumerate(t) if c.isdigit()}
    want = set()
    for h in hits:
        want |= masks(h)
    out = set()
    for m in NUM_RE.finditer(text):
        t = m.group(0).lstrip("+-")
        if t not in hits and not want.isdisjoint(masks(t)):
            out.add(t)
    return out


NUMBERS_ONLY = "protected content: numbers of a protected result"


def tainted(hits, n):
    """True if the text as a whole looks like (part of) a protected result."""
    return sum(hits.values()) >= DOC_TAINT and len(hits) >= 0.4 * max(n, 1)


def classify_content(path, roots, prot0, refresh=True):
    """Why a file's CONTENT may not cross although its name would allow it."""
    try:
        if os.path.getsize(path) > mc.MAX_CONTENT:
            return None
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    main = os.path.realpath(prot0.root_dir)
    ixs = [index_for(r, prot0 if r == main else None, refresh) for r in roots]
    for r, i in zip(roots, ixs):
        if i is not None:
            if mc.fingerprint(r, data) in i.fps:
                return "protected content: same as a protected result (read it via membrane_view.py)"
    sc = Scanner(ixs)
    if b"\0" in data[:4096]:
        return None
    if sc:
        hits, n = sc.scan(data.decode("utf-8", "replace"))
        if tainted(hits, n):
            return NUMBERS_ONLY + " (membrane_filter / membrane_tail show it with every number hidden)"
    return None
