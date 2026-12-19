#!/usr/bin/env python3
"""Membrane: pseudonymize + secret-redact text crossing from a bubble workspace.

Reads stdin (or --files), writes deidentified text to stdout. The mapping table
(token -> original) is appended to a LOCAL-only TSV and never printed. Exit 3 if
any secret pattern matched (so callers can hard-fail).

Order of rewriting:
  1. secrets.patterns            -> [REDACTED]
  2. binary content, and text in a readable encoding (base64, hex, dumps,
     escapes, spaced or reversed digits)  -> [ENCODED ... WITHHELD]
  3. event-level rows (raw.patterns)      -> [EVENT DATA WITHHELD]
  4. numbers found in protected result files -> [PROTECTED]; if the text as a
     whole looks like a protected result, every number in it goes
  5. the running account name(s) and this host -> <USER_n>, <HOST_n>
  6. pseudonymize.patterns       -> <DS_n> <PATH_n> <HOST_n> <USER_n> ...

--files refuses every file that membrane_check.py denies (exit 1), and so does
`< FILE` when stdin is a file of the workspace. Protected results are read with
membrane_view.py only.

Text that arrives through a pipe has no name: the filter can only recognise
what it contains. It cannot recognise an arbitrary transformation of a protected
number (a cipher, arithmetic, letters for digits). The audit hook flags the
command that read the file; see README, "What this does not protect against".

Usage:
  membrane_filter.py [--workspace WS] [--quiet-secrets] --files FILE...
  some_command | membrane_filter.py [--workspace WS]
"""
import argparse
import base64
import binascii
import os
import re
import sys
import unicodedata

HERE = os.path.dirname(os.path.abspath(__file__))
CONFIG = os.path.join(HERE, "..", "config")
sys.path.insert(0, HERE)
import membrane_common as mc  # noqa: E402
import membrane_index as mi  # noqa: E402

ENC = "[ENCODED TEXT WITHHELD]"
EVT = "[EVENT DATA WITHHELD]"
PROT = "[PROTECTED]"
MAX_CANDIDATES = 5000     # distinct numbers checked in one text
LIST_MIN = 30             # a text that is mostly numbers, at least this many
BARE_MIN = 3              # lines that hold one unlabelled decimal number each
HITS_PER_TEXT = 10
HITS_PER_DAY = 60
GIT_WORD = re.compile(r"(?i)\b(?:commit|version|revision|rev|git|head|sha1?|merge|parent|tree|branch|tag)\b")
SECRET_WORD = re.compile(r"(?i)secret|token|passw|key|auth|credential")
STOP = set("""the and for with from this that hand default user users public private data work home tmp
test tests snakemake python bash root nobody none null true false you them him her yourself itself other
others all any each both someone anyone everyone humans human agent agents model claude pipeline script
scripts program code design mistake accident using running means name names group admin system cron batch
condor slurm git gitlab github make year magnet bin bins sample samples region category file files line
lines number numbers eye construction definition itself default shared common project projects analysis
analyst expert reference run runs output input results result lhcb atlas cms alice local opt var
""".split())


def load_patterns(path):
    pats = []
    with open(path) as f:
        for line in f:
            line = line.rstrip("\n")
            if not line or line.lstrip().startswith("#"):
                continue
            pats.append(line)
    return pats


# ------------------------------------------------------- encoded content ----
MAGIC = (b"\x1f\x8b", b"BZh", b"\xfd7zXZ", b"PK\x03\x04", b"\x28\xb5\x2f\xfd", b"\x78\x9c", b"\x78\x01",
         b"\x78\xda", b"\x89HDF", b"\x93NUMPY", b"PAR1", b"root\0", b"\x89PNG", b"%PDF")


def _readable(b, least=10):
    if len(b) < least:
        return False
    if b.startswith(MAGIC):
        return True
    if b.count(0) >= len(b) // 3:                    # UTF-16 / UTF-32
        b = b.replace(b"\0", b"")
    good = sum(1 for c in b if 32 <= c < 127 or c in (9, 10, 13))
    return good >= 0.92 * len(b)


def _b64(s):
    s = re.sub(r"\s", "", s).rstrip("=").replace("-", "+").replace("_", "/")
    if len(s) % 4 == 1:
        s = s[:-1]
    try:
        return base64.b64decode(s + "=" * (-len(s) % 4))
    except (binascii.Error, ValueError):
        return b""


def _opaque(s):
    """High-entropy run: many changes between lower, upper and digit."""
    cl = [0 if c.islower() else 1 if c.isupper() else 2 if c.isdigit() else 3 for c in s]
    if len(set(cl) & {0, 1, 2}) < 3:
        return False
    return sum(1 for a, b in zip(cl, cl[1:]) if a != b) > 0.42 * len(s)


def is_encoded(s):
    """s: one run of non-space characters (or joined lines of them)."""
    if re.fullmatch(r"[A-Za-z0-9+/_-]+={0,2}", s):
        if any(_readable(_b64(x)) for x in (s, s[::-1].lstrip("="))):
            return True
        if any(_readable(_b64(s[o:])) for o in (1, 2, 3)):
            return True
        if len(s) >= 32 and re.fullmatch(r"[A-Za-z0-9+/]+={0,2}", s) and _opaque(s):
            return True
    if re.fullmatch(r"(?:0x)?[0-9A-Fa-f]+", s):
        h = s[2:] if s[:2] == "0x" else s
        for x in (h, h[1:], h[::-1]):
            if _readable(bytes.fromhex(x[:len(x) // 2 * 2]), 8):
                return True
    if re.fullmatch(r"[A-Z2-7]+=*", s):
        t = s.rstrip("=")
        for o in range(8):
            u = t[o:]
            u = u[:len(u) - (len(u) % 8 in (1, 3, 6))]
            try:
                if _readable(base64.b32decode(u + "=" * (-len(u) % 8))):
                    return True
            except (binascii.Error, ValueError):
                pass
    if len(s) >= 20 and re.search(r"[^A-Za-z0-9+/=._-]", s) and not re.search(r"[<>]\w+[<>]|://", s):
        for dec in (base64.b85decode, base64.a85decode):
            for u in (s, s[2:-2] if s.startswith("<~") else s):
                try:
                    if _readable(dec(u)):
                        return True
                except (binascii.Error, ValueError):
                    pass
    return False


RUN = re.compile(r"(?<![^\s\"'(\[{,;:=<>|`])[^\s\"'`]{16,}")
B64RUN = re.compile(r"(?<![A-Za-z0-9+/=_-])[A-Za-z0-9+/_-]{16,}={0,2}")
ESCAPES = re.compile(r"(?:%[0-9A-Fa-f]{2}){4,}|(?:\\x[0-9A-Fa-f]{2}){3,}|(?:\\u00[0-9A-Fa-f]{2}){3,}"
                     r"|(?:\\[0-3]?[0-7]{2}){4,}|(?:&#x?[0-9A-Fa-f]{2,3};){3,}|(?:=[0-9A-F]{2}){4,}"
                     r"|(?<![0-9])[01]{7,8}(?:\s+[01]{7,8}){3,}(?![0-9])|(?<![0-9])[01]{32,}(?![0-9])")
DUMP = re.compile(r"^\s*([0-9a-fA-F]{6,16}):?(?:\s+\S+){2,}")
HEXGROUPS = re.compile(r"(?<![\w.])(?:0x|\\x)?[0-9a-fA-F]{2}(?:[0-9a-fA-F]{2}){0,3}"
                       r"(?:[\s,:]+(?:0x|\\x)?[0-9a-fA-F]{2}(?:[0-9a-fA-F]{2}){0,3}){4,}(?![\w.])")
DECGROUPS = re.compile(r"(?<![\w.])\d{2,3}(?:[\s,;:]+\d{2,3}){6,}(?![\w.])")
SEPARATED = re.compile(r"\d(?P<s>[^\d.\n]{1,3}|\n)[\d.](?:(?P=s)?[\d.])+")
GROUPED = re.compile(r"(?<![\d.])\d{1,3}(?:(?P<s>[,_'    ]|\\,|\{,\})\d{3})(?:(?P=s)\d{3})*(?:\.(?:\d+(?:(?P=s)?\d+)*))?")
COMMA_DEC = re.compile(r"(?<![\d.,])(\d+)(?:,|\{\.\}|\{,\}| \. ?|\. )(\d+)(?![\d.,])")
SCI = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:\\times|\\cdot|[x*×·])\s*10\s*(?:\^|\*\*)?\s*\{?\s*([-+]?\d{1,2})\}?")
NUMERIC_LINE = re.compile(r"^[ \t\[(]*[-+]?[\d.]+(?:[eE][-+]?\d+)?(?:[ \t,;|]+[-+]?[\d.]+(?:[eE][-+]?\d+)?)*[ \t,;\])]*$")
EVENT_ID = re.compile(r"(?i)\b(?:event|evt)s?(?:[ _-]?(?:number|no|nr|id))?\s*[:=#]?\s*(\d{6,})\b")
DELETE_FMT = {c: None for c in (0x200b, 0x200c, 0x200d, 0x2060, 0xfeff, 0xad)}


class Membrane:
    """Reusable text processor (also used by membrane_tail, _view and the hook)."""

    def __init__(self, workspace, extra_protected=None, value_scrub=True, refresh=True):
        self.ws = workspace
        self.secret_pats = []
        for p in load_patterns(os.path.join(CONFIG, "secrets.patterns")):
            self.secret_pats.append(re.compile(p))
        raw = load_patterns(os.path.join(CONFIG, "raw.patterns"))
        self.raw_name = re.compile(r"(?i)(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % "|".join(raw))
        self.deid_rules = [("USER", r) for r in mc.account_rules()]
        hr = mc.host_rule()
        if hr:
            self.deid_rules.append(("HOST", hr))
        self.learn = []
        with open(os.path.join(CONFIG, "pseudonymize.patterns")) as f:
            for line in f:
                line = line.rstrip("\n")
                if not line or line.lstrip().startswith("#"):
                    continue
                tok, pat = line.split("\t", 1)
                if tok == "LEARN":
                    self.learn.append(re.compile(pat))
                    continue
                if "\\K" in pat:
                    a, b = pat.split("\\K", 1)
                    pat = "(?P<k>%s)(?:%s)" % (a, b)
                self.deid_rules.append((tok, re.compile(pat)))
        self.prot = mc.load_protected(workspace, extra_protected)
        self.scanner = None
        self.keytext = []
        if value_scrub:
            roots = []
            for start in (os.path.realpath(workspace), os.path.realpath(os.getcwd())):
                for r in mc.policy_roots(start):
                    r = os.path.realpath(r)
                    if r not in roots:
                        roots.append(r)
            main = os.path.realpath(self.prot.root_dir)
            if main not in roots:
                roots.insert(0, main)
            ixs = [mi.index_for(r, self.prot if r == main else None, refresh) for r in roots]
            ixs += [mi.index_for(r, None, False) for r in mi.other_workspaces(roots)]
            self.scanner = mi.Scanner(ixs)
            if any(i is not None and i.incomplete for i in ixs):
                sys.stderr.write("membrane: WARNING protected-value index is incomplete (workspace too large)\n")
            for i in ixs:
                if i is not None:
                    self.keytext.append(mc.master_key(i.root).hex())
        deid_dir = os.path.join(workspace, ".deid")
        os.makedirs(deid_dir, exist_ok=True)
        self.map_path = os.path.join(deid_dir, "mapping.tsv")
        self.fwd, self.rev = {}, {}
        if os.path.exists(self.map_path):
            with open(self.map_path) as f:
                for line in f:
                    parts = line.rstrip("\n").split("\t")
                    if len(parts) == 2:
                        tok, orig = parts
                        self.fwd[orig] = tok
                        self.rev[tok] = orig
        self.counters = {}
        self.new_rows = []
        self.secret_hits = 0
        self.protected_hits = 0
        self.withheld = []
        self.hide_numbers = False      # set for a file full of protected numbers

    def token_for(self, orig, tok_type):
        orig = orig.replace("\t", " ").replace("\n", " ")
        if orig in self.fwd:
            return self.fwd[orig]
        n = self.counters.get(tok_type, 0) + 1
        while "<%s_%d>" % (tok_type, n) in self.rev:
            n += 1
        self.counters[tok_type] = n
        tok = "<%s_%d>" % (tok_type, n)
        self.fwd[orig] = tok
        self.rev[tok] = orig
        self.new_rows.append("%s\t%s" % (tok, orig))
        return tok

    # -- 1. secrets --
    def _secrets(self, text):
        def sub(m):
            g = "s" if "s" in m.re.groupindex and m.group("s") is not None else 0
            if m.group(g).startswith("[REDACTED"):
                return m.group(0)
            if g == 0 and re.fullmatch(r"[a-f0-9]{40}", m.group(0)):
                a = text.rfind("\n", 0, m.start()) + 1
                b = text.find("\n", m.end())
                before, line = text[a:m.start()], text[a:b if b >= 0 else len(text)]
                if GIT_WORD.search(before) and not SECRET_WORD.search(line):
                    return m.group(0)
            self.secret_hits += 1
            s, e = m.start(g) - m.start(), m.end(g) - m.start()
            return m.group(0)[:s] + "[REDACTED]" + m.group(0)[e:]
        for p in self.secret_pats:
            text = p.sub(sub, text)
        # the same patterns on every line read backwards (rev)
        lines = text.split("\n")
        back = "\n".join(l[::-1] for l in lines)
        bad = set()
        for p in self.secret_pats:
            for m in p.finditer(back):
                if m.group(0).strip() and not re.fullmatch(r"(?:0x)?[0-9a-fA-F]{40}", m.group(0)):
                    a = back.count("\n", 0, m.start())
                    bad.update(range(a, a + m.group(0).rstrip("\n").count("\n") + 1))
        for n in bad:
            lines[n] = "[REDACTED]"
            self.secret_hits += 1
        return "\n".join(lines) if bad else text

    def _has_key(self, text):
        if not self.keytext:
            return False
        flat = re.sub(r"[^0-9a-f]", "", text.lower())
        return any(k[i:i + 16] in f for k in self.keytext for f in (flat, flat[::-1])
                   for i in range(0, 49, 8))

    # -- 2. encodings --
    def _note(self, what):
        if what not in self.withheld:
            self.withheld.append(what)

    def _encoded(self, text):
        lines = text.split("\n")
        # whole lines that belong to one encoded block (base64/hex/base32/uu)
        i = 0
        while i < len(lines):
            j = i
            while j < len(lines) and re.fullmatch(r"\s*[^\s\"'<>]{4,}\s*", lines[j]):
                j += 1
            if j - i >= 2:
                blk = "".join(x.strip() for x in lines[i:j])
                if len(blk) >= 12 and (is_encoded(blk) or is_encoded("".join(
                        x.strip() for x in lines[i:j][::-1]))):
                    lines[i:j] = [ENC]
                    self._note("encoded text")
                    j = i + 1
            i = max(j, i + 1)
        # dumps: offset column increasing by a constant step
        offs = []
        for n, l in enumerate(lines):
            m = DUMP.match(l)
            offs.append(m.group(1) if m else None)
        n = 0
        while n < len(lines):
            m = n
            while m < len(lines) and offs[m] is not None:
                m += 1
            if m - n >= 1:
                for base in (16, 8, 10):
                    try:
                        v = [int(x, base) for x in offs[n:m]]
                    except ValueError:
                        continue
                    if (len(v) >= 2 and all(0 < b - a <= 64 for a, b in zip(v, v[1:]))) or (
                            len(v) == 1 and v[0] % 16 == 0 and re.match(r"^\s*[0-9a-f]{7,8}:?\s+(?:[0-9a-f]{2,4}\s+){4}", lines[n])):
                        lines[n:m] = [ENC] + [None] * (m - n - 1)
                        self._note("hex/octal dump")
                        break
            n = max(m, n + 1)
        lines = [l for l in lines if l is not None]
        out, short = [], 0
        for l in lines:
            t = l.split()
            # od -c and friends: nearly every word is a single character
            if len(t) >= 8 and sum(len(x) <= 2 for x in t) >= 0.8 * len(t) and \
                    sum(len(x) == 1 for x in t) >= 0.5 * len(t) and \
                    any(not x.strip(",").isdigit() for x in t) and any(c.isdigit() for c in l):
                l = ENC
                self._note("text split into characters")
            # uuencode
            if re.fullmatch(r"M[\x20-\x60]{60}", l) or re.match(r"begin(?:-base64)? [0-7]{3} ", l):
                l = ENC
                self._note("uuencoded text")
            out.append(l)
        lines = out
        # text folded into very short lines
        i = 0
        while i < len(lines):
            j = i
            while j < len(lines) and 0 < len(lines[j].strip()) <= 4:
                j += 1
            blk = lines[i:j]
            if j - i >= 8 and sum(any(c.isdigit() for c in x) for x in blk) >= 0.3 * len(blk):
                lines[i:j] = [ENC]
                self._note("text folded into short lines")
                j = i + 1
            i = max(j, i + 1)
        text = "\n".join(lines)

        def run(m):
            s = m.group(0)
            core = s.strip(".,;:!?()[]{}")
            if len(core) >= 16 and is_encoded(core):
                self._note("encoded text")
                return s.replace(core, ENC)
            return s
        text = RUN.sub(run, text)
        text = B64RUN.sub(lambda m: ENC if is_encoded(m.group(0)) else m.group(0), text)
        if ESCAPES.search(text):
            text = ESCAPES.sub(ENC, text)
            self._note("escaped text")

        def groups(m):
            g = re.sub(r"0x|\\x|[^0-9A-Fa-f]", "", m.group(0))
            b = bytes.fromhex(g[:len(g) // 2 * 2])
            sw = bytearray(b[:len(b) // 2 * 2])
            sw[0::2], sw[1::2] = sw[1::2], sw[0::2]
            toks = re.findall(r"[0-9A-Fa-f]+", re.sub(r"0x|\\x", "", m.group(0)))
            if _readable(b, 8) and (any(c in "abcdefABCDEF" for c in g) or
                                    self._sensitive(b.decode("latin-1"))):
                return ENC
            if all(len(t) == 4 for t in toks) and _readable(bytes(sw), 8) and self._sensitive(sw.decode("latin-1")):
                return ENC
            return m.group(0)
        text = HEXGROUPS.sub(groups, text)

        def decs(m):
            v = [int(x) for x in re.findall(r"\d+", m.group(0))]
            s = "".join(chr(x) for x in v if x < 256)
            return ENC if all(9 <= x < 127 for x in v) and self._sensitive(s) else m.group(0)
        text = DECGROUPS.sub(decs, text)
        return text

    def _sensitive(self, s):
        if self.scanner and self.scanner.scan(s)[0]:
            return True
        return any(p.search(s) for p in self.secret_pats)

    # -- 3. event-level data --
    def _events(self, text):
        lines = text.split("\n")
        named = [bool(self.raw_name.search(l)) for l in lines]
        if any(named):
            vals = any(re.search(self.raw_name.pattern + r"""["']?\s*[:=]\s*\[?\s*\d{3,}""", l, re.I)
                       for l, nm in zip(lines, named) if nm)
            if vals:
                self._note("event-level data")
                lines = [mi.NUM_RE.sub("[EVENT]", l) for l in lines]
            hdr = None
            for n, l in enumerate(lines):
                parts = [x for x in re.split(r"[\s,;|*]+", l.strip(" *|")) if x]
                num = [x for x in parts if mi.NUM_RE.fullmatch(x)]
                if named[n] and len(parts) >= 2 and not num:
                    hdr = len(parts)
                elif hdr and len(num) >= 1 and len(parts) <= hdr + 2 and len(num) >= 0.6 * len(parts):
                    lines[n] = EVT
                    self._note("event-level data")
        text = "\n".join(lines)
        text = EVENT_ID.sub(lambda m: m.group(0)[:m.start(1) - m.start()] + "[EVENT]", text)
        lines = text.split("\n")
        n = 0
        while n < len(lines):
            m = n
            while m < len(lines) and NUMERIC_LINE.match(lines[m]):
                f = re.findall(r"[^\s,;|\[\]()]+", lines[m])
                ints = [len(x.lstrip("+-")) for x in f if re.fullmatch(r"[-+]?\d+", x)]
                if len(f) >= 3 and len(ints) >= 2 and max(ints) >= 7 and sorted(ints)[-2] >= 5:
                    lines[m] = EVT
                    self._note("event-level data")
                    m += 1
                    continue
                m += 1
            # one bare decimal number per line: values without a name or a unit
            bare = m - n >= BARE_MIN and all(re.fullmatch(r"\s*[-+]?\d*\.\d+(?:[eE][-+]?\d+)?\s*", l)
                                             for l in lines[n:m])
            if m - n >= 12 or bare:
                lines[n:m] = [EVT]
                self._note("a long unlabelled table of numbers")
                m = n + 1
            n = max(m, n + 1)
        out = []
        for l in lines:
            if not (l == EVT and out and out[-1] == EVT):
                out.append(l)
        return "\n".join(out)

    # -- 4. protected numbers --
    def _numbers(self, text):
        sc = self.scanner

        def special(rx, join):
            def sub(m):
                if any(sc.weight(x) for x in join(m)):
                    hits2.add(m.group(0))
                    return PROT
                return m.group(0)
            return rx.sub(sub, text)
        hits2 = set()
        text = special(SCI, lambda m: [m.group(1) + "e" + m.group(2)])
        text = special(GROUPED, lambda m: [m.group(0).replace(m.group("s"), "")])
        text = special(SEPARATED, lambda m: self._pieces(m.group(0).replace(m.group("s"), "")))
        text = special(COMMA_DEC, lambda m: [m.group(1) + "." + m.group(2)])
        hits, n = sc.scan(text)
        if self.hide_numbers:
            self.protected_hits += len(hits) + len(hits2)
            return self._hide_all(text)
        for m in mi.NUM_RE.finditer(text):             # digits written backwards
            t = m.group(0).lstrip("+-")
            if (len(t) >= 6 and t not in hits and "e" not in t.lower() and not sc.is_public(t)
                    and sc.weight(t[::-1]) > 1):
                hits[t] = 1.5
        if not hits and not hits2:
            if n > MAX_CANDIDATES:
                self._note("too many numbers in one text (%d distinct)" % n)
                return "[TEXT WITHHELD: more than %d distinct numbers; ask for an aggregate]\n" % MAX_CANDIDATES
            return text
        self.protected_hits += len(hits) + len(hits2)
        words = len(text.split()) or 1
        nums = len(mi.NUM_RE.findall(text))
        if n > MAX_CANDIDATES or (n >= LIST_MIN and nums >= 0.45 * words and not mi.tainted(hits, n)):
            self._note("list of numbers that contains protected values")
            return "[TEXT WITHHELD: a list of numbers that contains protected values]\n"
        allhits = dict(hits, **{h: 1.5 for h in hits2})
        within = mc.counter_add(sc.ix[0].root, "hits", [mc.hashlib.sha256(
            (sc.ix[0].hasher.key + h.encode())).hexdigest()[:12] for h in allhits], HITS_PER_DAY)
        if len(allhits) >= HITS_PER_TEXT or not within or mi.tainted(allhits, n + len(hits2)):
            return self._hide_all(text)
        hits.update(dict.fromkeys(mi.siblings(hits, text), 0))
        return mi.NUM_RE.sub(lambda m: PROT if m.group(0).lstrip("+-") in hits else m.group(0), text)

    def _hide_all(self, text):
        self._note("numbers of a protected result")

        def every(m):
            t = m.group(0).lstrip("+-")
            if len(t) <= 2 and re.search(r"[A-Za-z_]$", text[max(0, m.start() - 1):m.start()]):
                return m.group(0)                     # part of a name: LOG2, T19
            return m.group(0) if re.fullmatch(r"(?:19|20)\d\d", t) or self.scanner.is_public(t) else PROT
        return mi.NUM_RE.sub(every, text)

    @staticmethod
    def _pieces(s):
        return [s] if s.count(".") <= 1 else [".".join(p) for p in zip(s.split("."), s.split(".")[1:])]

    # -- 5. and 6. names and places --
    def _names(self, text):
        learnt = set()
        for rx in self.learn:
            for m in rx.finditer(text):
                w = m.group("n").strip(".-_")
                if len(w) >= 3 and w.lower() not in STOP:
                    learnt.add(w)
        rules = list(self.deid_rules)
        keep = []

        def hide(m):
            keep.append(m.group(0))
            return "\x00%d\x00" % (len(keep) - 1)
        for t, pat in rules:
            if t == "KEEP":
                text = pat.sub(hide, text)
                continue
            if t == "USER" and learnt and pat is rules[-1][1]:
                alt = re.compile(r"(?<![A-Za-z0-9])(?:%s)(?![A-Za-z0-9])" % "|".join(
                    re.escape(x) for x in sorted(learnt, key=len, reverse=True)))
                text = alt.sub(lambda m: self.token_for(m.group(0), "USER"), text)

            def sub(m, t=t):
                if "k" in m.re.groupindex:
                    k = m.group("k")
                    return k + self.token_for(m.group(0)[len(k):], t)
                return self.token_for(m.group(0), t)
            text = pat.sub(sub, text)
        return re.sub("\x00(\\d+)\x00", lambda m: keep[int(m.group(1))], text)

    def process(self, text):
        if "\0" in text or text.startswith(("\x1f�", "PK\x03\x04", "BZh")) or (
                len(text) >= 64 and text.count("�") > 0.05 * len(text)):
            self._note("binary content")
            return "[BINARY CONTENT WITHHELD]\n"
        if not text.isascii():
            text = "".join(unicodedata.normalize("NFKC", c) if unicodedata.category(c) in ("Nd", "No", "Cf")
                           or "＀" <= c <= "￯" else c for c in text.translate(DELETE_FMT))
            text = "".join(str(unicodedata.digit(c)) if not c.isascii() and c.isdigit() else c for c in text)
        if self._has_key(text):
            self._note("blinding key")
            return "[TEXT WITHHELD: contains the blinding key]\n"
        text = self._secrets(text)
        text = self._encoded(text)
        text = self._events(text)
        if self.scanner:
            text = self._numbers(text)
        return self._names(text)

    def flush(self):
        if self.new_rows:
            with open(self.map_path, "a") as f:
                for row in self.new_rows:
                    f.write(row + "\n")
            self.new_rows = []

    def report(self):
        """Counts for stderr (no content), and a line in the event log."""
        if self.protected_hits:
            sys.stderr.write("membrane: %d protected value(s) scrubbed\n" % self.protected_hits)
        if self.withheld:
            sys.stderr.write("membrane: withheld: %s\n" % "; ".join(self.withheld))
            mc.append_event(mc.events_log_path(self.ws), "WITHHELD", "membrane", "-", "; ".join(self.withheld))


def stdin_file():
    """Path of the file behind stdin (`< FILE`), or None for a pipe/terminal."""
    try:
        p = os.readlink("/proc/self/fd/0")
        return p if os.path.isfile(p) else None
    except OSError:
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", default=os.environ.get("BUBBLE", "."))
    ap.add_argument("--quiet-secrets", action="store_true",
                    help="do not exit 3 when secrets are found")
    ap.add_argument("--protected", action="append", default=[],
                    help="extra protected-results config (repeatable)")
    ap.add_argument("--files", nargs="*", default=None)
    args = ap.parse_args()

    m = Membrane(args.workspace, args.protected)
    rc = 0

    def allowed(fn):
        ok, rp, reason = mc.gate(fn, args.workspace, None, m.prot)
        # an approved file that quotes protected numbers (a log, usually) is
        # readable with every number hidden
        m.hide_numbers = reason.startswith((mi.NUMBERS_ONLY, mc.REDACT_ALL))
        redacted = reason.startswith((mc.REDACT, mc.REDACT_ALL))
        ok = ok or m.hide_numbers or redacted
        if ok and reason.startswith("override"):
            mc.append_event(mc.events_log_path(args.workspace), "OVERRIDE", "membrane_filter",
                            m.process(rp).strip(), reason)
        if ok:
            mc.note_exempt(args.workspace, "membrane_filter", m.process(rp).strip(), reason)
        if ok and not os.path.isfile(fn):
            ok, reason = False, "not a readable file"
        if not ok:
            sys.stderr.write("membrane_filter: REFUSED %s (%s)\n" % (m.process(rp).strip(), reason))
            mc.append_event(mc.events_log_path(args.workspace), "REFUSED", "membrane_filter",
                            m.process(rp).strip(), reason)
        return ok

    if args.files:
        chunks = []
        for fn in args.files:
            if not allowed(fn):
                rc = 1
                continue
            with open(fn, "rb") as f:
                chunks.append(m.process(f.read().decode("utf-8", "replace")))
        sys.stdout.write("\n".join(chunks))
    else:
        src = stdin_file()
        inside = src and (mc.policy_roots(os.path.dirname(src)) or
                          mc.relpath(src, os.path.realpath(args.workspace)) != src or
                          mc.relpath(src, os.path.realpath(mc.state_base())) != src)
        if inside and not allowed(src):
            m.flush()
            return 1
        sys.stdout.write(m.process(sys.stdin.buffer.read().decode("utf-8", "replace")))
    m.flush()
    m.report()
    if m.secret_hits and not args.quiet_secrets:
        sys.stderr.write("membrane: %d secret pattern hit(s) - output redacted, "
                         "treat source as untrusted for quoting\n" % m.secret_hits)
        return 3
    return rc


if __name__ == "__main__":
    sys.exit(mc.safe_main("membrane_filter", main))
