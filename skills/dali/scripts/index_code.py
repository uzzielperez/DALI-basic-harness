#!/usr/bin/env python3
"""DALI code indexer: build a file/rule graph of a workspace's *source code*.

Reads source code only, never data. Standard library only (Python >= 3.8).

Subcommands
-----------
  index_code.py [scan] ROOT [ROOT ...] [-o state/code_graph.json]
      Static scan of one or more code roots. A ROOT may be a directory
      (src/, include/, macros/, workflow/, scripts/, analysis/ ...) or a single
      file (Snakefile, *.smk, a script). With no ROOT, the conventional roots
      that exist in the current directory are used (see DEFAULT_ROOTS).
      Snakefiles and *.smk are parsed for rules and their input / output /
      script / shell / include edges.

  index_code.py trace STRACE_LOG [STRACE_LOG ...] [-o state/trace_edges.json]
      Parse an `strace -f -e trace=open,openat,execve,clone,clone3,fork,vfork`
      log of a small run; every edge is tagged "traced".

  index_code.py merge GRAPH [GRAPH ...] -o state/code_graph.merged.json
      Union of several graph documents (e.g. code graph + trace edges).

  index_code.py upstream GRAPH TARGET [TARGET ...] [--depth N] [--json]
      Files and Snakemake artifacts upstream of TARGET (the inputs of the rule
      or script that writes it, transitively): candidates that carry the same
      numbers as a blind output. Used to propose membrane entries.

  index_code.py check GRAPH [GRAPH ...]
      Structural validation against schema version SCHEMA_VERSION
      (no third-party dependency; exit 1 on the first invalid file).

Edge provenance tag (field "edge"):
  static   - a literal reference in the source resolved to an exact path
  inferred - resolved heuristically (basename match, Snakemake wildcard
             pattern, rule output -> input matching with wildcards)
  traced   - observed at run time in an strace log

Safety (shared filesystems such as AFS/EOS/CVMFS):
  * only files with a source-code extension/name are opened, never data files;
  * files larger than --max-file-bytes are skipped (not opened);
  * .git, build and cache directories are pruned;
  * symlinks are never followed out of the roots (os.walk followlinks=False,
    symlinked files are indexed only if they resolve inside a root);
  * references that point outside the roots are recorded as text only:
    they are never stat'ed or opened.

The output format is described by schemas/code_graph.schema.json
(next to this script in the dali skill, or shipped with the package).
"""
from __future__ import annotations

import argparse
import ast
import datetime as _dt
import fnmatch
import json
import os
import re
import sys
from collections import Counter, defaultdict

__version__ = "1.0.0"
SCHEMA_VERSION = "1.0"
EDGE_TAGS = ("static", "traced", "inferred")

DEFAULT_ROOTS = ("analysis", "src", "include", "macros", "workflow", "scripts",
                 "python", "options", "Snakefile")

SKIP_DIRS = {".git", ".hg", ".svn", "__pycache__", ".ipynb_checkpoints",
             ".snakemake", ".tox", ".venv", "venv", ".mypy_cache",
             ".pytest_cache", "node_modules", "build", "builds", "_build",
             "dist", "CMakeFiles", "InstallArea", ".dali", ".eggs"}
SKIP_DIR_GLOBS = ("*.egg-info", "build-*", "build.*", "cmake-build-*")

LANG_BY_EXT = {
    ".py": "python", ".C": "cpp", ".cpp": "cpp", ".cc": "cpp", ".cxx": "cpp",
    ".h": "cpp", ".hh": "cpp", ".hpp": "cpp", ".hxx": "cpp", ".icc": "cpp",
    ".ipp": "cpp", ".sh": "shell", ".bash": "shell", ".zsh": "shell",
    ".yaml": "yaml", ".yml": "yaml", ".toml": "toml", ".cfg": "config",
    ".ini": "config", ".opts": "gaudi-opts", ".cmake": "cmake",
    ".smk": "snakemake", ".mk": "make",
}
LANG_BY_NAME = {"Snakefile": "snakemake", "CMakeLists.txt": "cmake",
                "Makefile": "make", "makefile": "make", "GNUmakefile": "make"}
SNAKE_LANG = "snakemake"
DEFAULT_MAX_BYTES = 2_000_000

# Extensions that name data products. Recorded as reference text, never opened.
DATA_EXT = {".root", ".csv", ".h5", ".hdf5", ".parquet", ".pkl", ".pickle",
            ".npy", ".npz", ".json", ".txt", ".dat", ".dst", ".mdst", ".ldst",
            ".pdf", ".png", ".eps", ".svg", ".tex", ".log", ".xml"}
SCRIPT_EXT = (".py", ".sh", ".bash", ".C", ".cpp", ".cc", ".cxx", ".exe",
              ".smk", ".R", ".jl")
REF_EXT = tuple(sorted(set(LANG_BY_EXT) | DATA_EXT | set(SCRIPT_EXT)))

_REF_EXT_RE = "|".join(re.escape(e[1:]) for e in sorted(REF_EXT, key=len, reverse=True))
STR_LIT = re.compile(r"""(?P<q>["'])(?P<s>(?:\\.|(?!(?P=q)).)*?)(?P=q)""")
PATHLIKE = re.compile(r"^[\w.{}$/@+\-*~]+\.(?:%s)$" % _REF_EXT_RE)
TOKEN_PATH = re.compile(r"(?<![\w/.-])((?:\.{0,2}/)?[\w.{}$@+\-/]*[\w}]\.(?:%s))(?![\w])" % _REF_EXT_RE)

CPP_INCLUDE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.M)
CPP_TFILE = re.compile(r'\bTFile(?:::Open)?\s*\w*\s*[({]\s*"([^"]+)"(?:\s*,\s*"(\w+)")?')
CPP_STREAM = re.compile(r'\b(ifstream|ofstream|fopen)\s*\w*\s*\(\s*"([^"]+)"(?:\s*,\s*"(\w+)")?')
CPP_MAIN = re.compile(r"\bint\s+main\s*\(")
PY_ENTRY = re.compile(r"""^if\s+__name__\s*==\s*["']__main__["']""", re.M)
SH_SOURCE = re.compile(r"(?:^|[;&|]\s*|\s)(?:source|\.)\s+([^\s;&|]+)", re.M)
CMAKE_SUBDIR = re.compile(r"\badd_subdirectory\s*\(\s*([^\s)]+)", re.I)
CMAKE_INCLUDE = re.compile(r"\binclude\s*\(\s*([^\s)]+\.cmake)", re.I)
CMAKE_TARGET = re.compile(r"\badd_(?:executable|library)\s*\(([^)]*)\)", re.I | re.S)

SNAKE_RULE = re.compile(r"^(?P<ind>\s*)(?P<type>rule|checkpoint)\s+(?P<name>\w+)\s*:")
SNAKE_INCLUDE = re.compile(r"""^\s*include\s*:\s*["']([^"']+)["']""")
SNAKE_DIRECTIVE = re.compile(r"^(?P<ind>\s+)(?P<key>input|output|log|benchmark|script|shell|run|notebook|wrapper|params|conda|threads|resources|message|wildcard_constraints|group|priority|container|envmodules|cache|localrule|retries|default_target|handover|name)\s*:\s*(?P<rest>.*)$")
SNAKE_RULE_REF = re.compile(r"\brules\.(\w+)\.(input|output)\b")
WILDCARD = re.compile(r"{[^{}]*}")


# ------------------------------------------------------------------ helpers
def _posix(p):
    return p.replace(os.sep, "/")


def _norm(p):
    p = os.path.normpath(p)
    return _posix(p)


def _lang(name):
    if name in LANG_BY_NAME:
        return LANG_BY_NAME[name]
    if name.startswith("Snakefile"):
        return SNAKE_LANG
    return LANG_BY_EXT.get(os.path.splitext(name)[1])


def _skip_dir(name, extra):
    if name in SKIP_DIRS:
        return True
    return any(fnmatch.fnmatch(name, g) for g in SKIP_DIR_GLOBS + tuple(extra))


def _within(path, roots_real):
    rp = os.path.realpath(path)
    return any(rp == r or rp.startswith(r + os.sep) for r in roots_real)


def _lineno(text, pos):
    return text.count("\n", 0, pos) + 1


def _now():
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def _doc(document, roots, nodes, edges, stats, generator_args):
    nodes = sorted(nodes.values(), key=lambda n: n["id"])
    edges = sorted(edges, key=lambda e: (e["source"], e["target"], e["kind"], e["edge"],
                                         json.dumps(e.get("evidence", {}), sort_keys=True)))
    return {
        "schema_version": SCHEMA_VERSION,
        "document": document,
        "generator": {"name": "index_code.py", "version": __version__,
                      "args": generator_args},
        "generated_at": _now(),
        "roots": roots,
        "node_count": len(nodes),
        "edge_count": len(edges),
        "edges_by_kind": dict(sorted(Counter(e["kind"] for e in edges).items())),
        "edges_by_tag": {t: sum(1 for e in edges if e["edge"] == t) for t in EDGE_TAGS},
        "stats": stats,
        "nodes": nodes,
        "edges": edges,
    }


def _write(doc, out):
    d = os.path.dirname(out)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(doc, fh, indent=1, sort_keys=False)
        fh.write("\n")
    os.replace(tmp, out)


# ------------------------------------------------------------------ static scan
class Index:
    """Collect nodes/edges for the static scan."""

    def __init__(self, base, max_bytes, excludes):
        self.base = base                 # ids are paths relative to this dir
        self.max_bytes = max_bytes
        self.excludes = excludes
        self.nodes = {}
        self.edges = []
        self._seen = set()
        self.files = {}                  # id -> absolute path (source files)
        self.by_base = defaultdict(list) # basename -> [ids]
        self.roots_real = []
        self.stats = Counter()

    # ids ------------------------------------------------------------
    def rid(self, abspath):
        return _posix(os.path.relpath(abspath, self.base))

    def node(self, nid, kind, path=None, lang=None, metrics=None, **extra):
        n = self.nodes.get(nid)
        if n is None:
            n = {"id": nid, "path": path, "kind": kind}
            if lang:
                n["lang"] = lang
            n["metrics"] = dict(metrics or {})
            n.update(extra)
            self.nodes[nid] = n
        else:
            if metrics:
                n["metrics"].update(metrics)
            for k, v in extra.items():
                n.setdefault(k, v)
        return n

    def edge(self, src, dst, kind, tag, **evidence):
        key = (src, dst, kind, tag, evidence.get("file"), evidence.get("line"))
        if key in self._seen or src == dst:
            return
        self._seen.add(key)
        self.edges.append({"source": src, "target": dst, "kind": kind,
                           "edge": tag, "evidence": evidence})

    # discovery ------------------------------------------------------
    def add_roots(self, roots):
        listed = []
        for r in roots:
            ap = os.path.abspath(r)
            if not os.path.exists(ap):
                print(f"warning: root not found, skipped: {r}", file=sys.stderr)
                self.stats["missing_roots"] += 1
                continue
            self.roots_real.append(os.path.realpath(ap))
            listed.append(r)
        for r in listed:
            ap = os.path.abspath(r)
            if os.path.isfile(ap):
                self._consider(ap, explicit=True)
                continue
            for dirpath, dirnames, names in os.walk(ap, followlinks=False):
                keep = []
                for d in sorted(dirnames):
                    if _skip_dir(d, self.excludes):
                        self.stats["dirs_pruned"] += 1
                        continue
                    if os.path.islink(os.path.join(dirpath, d)):
                        self.stats["symlinked_dirs_not_followed"] += 1
                        continue
                    keep.append(d)
                dirnames[:] = keep
                for n in sorted(names):
                    self._consider(os.path.join(dirpath, n))
        return listed

    def _consider(self, path, explicit=False):
        name = os.path.basename(path)
        lang = _lang(name)
        if lang is None and explicit and os.path.splitext(name)[1] in SCRIPT_EXT:
            lang = "script"
        if lang is None:
            self.stats["files_not_source"] += 1
            return
        if any(fnmatch.fnmatch(self.rid(path), g) for g in self.excludes):
            self.stats["files_excluded"] += 1
            return
        if os.path.islink(path) and not _within(path, self.roots_real):
            self.stats["symlinks_out_of_roots"] += 1
            return
        try:
            size = os.path.getsize(path)
        except OSError:
            self.stats["unreadable"] += 1
            return
        if size > self.max_bytes:
            self.stats["skipped_large"] += 1
            return
        nid = self.rid(path)
        if nid in self.files:
            return
        self.files[nid] = path
        self.by_base[name].append(nid)
        self.node(nid, "source", path=nid, lang=lang, metrics={"bytes": size})

    # resolution -----------------------------------------------------
    def resolve(self, text, from_id, extra_dirs=()):
        """Map a textual reference to (node_id, tag) or (None, None)."""
        if not text or "$" in text or text.startswith(("http:", "https:", "root:", "/cvmfs")):
            return None, None
        here = os.path.dirname(self.files.get(from_id, os.path.join(self.base, from_id)))
        cands = []
        if os.path.isabs(text):
            cands.append(text)
        else:
            cands += [os.path.join(here, text)] + [os.path.join(d, text) for d in extra_dirs]
            cands += [os.path.join(self.base, text)]
            cands += [os.path.join(r, text) for r in self.roots_real]
        for c in cands:
            nid = self.rid(os.path.normpath(c))
            if nid in self.files:
                return nid, "static"
        base = os.path.basename(text)
        hits = self.by_base.get(base, [])
        if len(hits) == 1:
            return hits[0], "inferred"
        return None, None

    def ref(self, from_id, text, kind, line, snippet, ext_kind=None, extra_dirs=()):
        """Edge from a source file to a referenced file/module/artifact."""
        tgt, tag = self.resolve(text, from_id, extra_dirs)
        if tgt is None:
            tag = "static"
            ek = ext_kind or ("data" if os.path.splitext(text)[1] in DATA_EXT else "external")
            tgt = text if ek != "module" else "module:" + text
            self.node(tgt, ek, path=text if ek != "module" else None)
        ev = {"file": from_id, "line": line, "text": snippet.strip()[:200]}
        if tag == "inferred":
            ev["reason"] = "basename match"
        self.edge(from_id, tgt, kind, tag, **ev)

    # per-language scanners -----------------------------------------
    def scan_all(self):
        for nid in sorted(self.files):
            path = self.files[nid]
            n = self.nodes[nid]
            try:
                with open(path, "r", errors="replace") as fh:
                    text = fh.read()
            except OSError:
                self.stats["unreadable"] += 1
                continue
            self.stats["files_scanned"] += 1
            n["metrics"]["lines"] = text.count("\n") + (0 if text.endswith("\n") or not text else 1)
            lang = n.get("lang")
            fn = getattr(self, "scan_" + lang.replace("-", "_"), None)
            if fn:
                fn(nid, text)
            self.scan_generic_strings(nid, text, lang)

    def scan_python(self, nid, text):
        m = self.nodes[nid]["metrics"]
        m["entrypoint"] = bool(PY_ENTRY.search(text))
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            m["parse_error"] = True
            return
        m["classes"] = sum(isinstance(x, ast.ClassDef) for x in ast.walk(tree))
        m["functions"] = sum(isinstance(x, (ast.FunctionDef, ast.AsyncFunctionDef))
                             for x in ast.walk(tree))
        lines = text.splitlines()
        for node in ast.walk(tree):
            mods = []
            if isinstance(node, ast.Import):
                mods = [(a.name, 0) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                mods = [(base, node.level)]
                if node.level and not base:
                    mods = [(a.name, node.level) for a in node.names]
            for mod, level in mods:
                self._py_import(nid, mod, level, node.lineno, lines)
            if isinstance(node, ast.Call):
                self._py_call(nid, node, lines)

    def _py_import(self, nid, mod, level, line, lines):
        rel = mod.replace(".", "/")
        cands = [rel + ".py", rel + "/__init__.py"] if rel else []
        here = os.path.dirname(self.files[nid])
        if level:
            up = here
            for _ in range(level - 1):
                up = os.path.dirname(up)
            dirs = [up]
        else:
            dirs = [here, self.base] + self.roots_real
        for d in dirs:
            for c in cands:
                tid = self.rid(os.path.normpath(os.path.join(d, c)))
                if tid in self.files:
                    self.edge(nid, tid, "import", "static", file=nid, line=line,
                              text=lines[line - 1].strip()[:200])
                    return
        top = ("." * level) + mod if level else mod.split(".")[0]
        tid = "module:" + top
        self.node(tid, "module")
        self.edge(nid, tid, "import", "static", file=nid, line=line,
                  text=lines[line - 1].strip()[:200])

    def _py_call(self, nid, call, lines):
        fname = ""
        f = call.func
        if isinstance(f, ast.Name):
            fname = f.id
        elif isinstance(f, ast.Attribute):
            fname = f.attr
        if not call.args:
            return
        a0 = call.args[0]
        lit = a0.value if isinstance(a0, ast.Constant) and isinstance(a0.value, str) else None
        line = call.lineno
        snippet = lines[line - 1] if 0 < line <= len(lines) else ""
        if fname in ("open",) and lit:
            mode = "r"
            if len(call.args) > 1 and isinstance(call.args[1], ast.Constant):
                mode = str(call.args[1].value)
            for kw in call.keywords:
                if kw.arg == "mode" and isinstance(kw.value, ast.Constant):
                    mode = str(kw.value.value)
            self.ref(nid, lit, "writes" if set(mode) & set("wax+") else "reads", line, snippet)
        elif fname in ("Open", "TFile") and lit:
            opt = ""
            if len(call.args) > 1 and isinstance(call.args[1], ast.Constant):
                opt = str(call.args[1].value).upper()
            kind = "writes" if opt in ("RECREATE", "NEW", "CREATE", "UPDATE") else "reads"
            self.ref(nid, lit, kind, line, snippet)
        elif fname in ("run", "call", "check_call", "check_output", "Popen", "system"):
            cmd = None
            if isinstance(a0, (ast.List, ast.Tuple)):
                cmd = " ".join(e.value for e in a0.elts
                               if isinstance(e, ast.Constant) and isinstance(e.value, str))
            elif lit:
                cmd = lit
            if cmd:
                for m in TOKEN_PATH.finditer(cmd):
                    if m.group(1).endswith(SCRIPT_EXT):
                        self.ref(nid, m.group(1), "exec", line, snippet)

    def scan_cpp(self, nid, text):
        m = self.nodes[nid]["metrics"]
        m["entrypoint"] = bool(CPP_MAIN.search(text))
        incs = CPP_INCLUDE.findall(text)
        m["includes"] = len(incs)
        inc_dirs = [r for r in self.roots_real]
        for mm in CPP_INCLUDE.finditer(text):
            q, name = mm.group(1), mm.group(2)
            line = _lineno(text, mm.start())
            if q == "<":
                tgt, tag = self.resolve(name, nid, inc_dirs)
                if tgt:  # project header included with <>
                    self.edge(nid, tgt, "include", tag, file=nid, line=line, text=mm.group(0).strip())
                continue
            self.ref(nid, name, "include", line, mm.group(0), ext_kind="external", extra_dirs=inc_dirs)
        for mm in CPP_TFILE.finditer(text):
            opt = (mm.group(2) or "").upper()
            kind = "writes" if opt in ("RECREATE", "NEW", "CREATE", "UPDATE") else "reads"
            self.ref(nid, mm.group(1), kind, _lineno(text, mm.start()), mm.group(0))
        for mm in CPP_STREAM.finditer(text):
            fn, path, mode = mm.group(1), mm.group(2), (mm.group(3) or "")
            kind = "writes" if fn == "ofstream" or set(mode) & set("wa+") else "reads"
            self.ref(nid, path, kind, _lineno(text, mm.start()), mm.group(0))

    def scan_shell(self, nid, text):
        lines = text.splitlines()
        for i, ln in enumerate(lines, 1):
            s = ln.split("#", 1)[0] if not ln.lstrip().startswith("#!") else ""
            if not s.strip():
                continue
            sourced = set()
            for mm in SH_SOURCE.finditer(s):
                sourced.add(mm.group(1))
                self.ref(nid, mm.group(1), "source", i, ln)
            for mm in TOKEN_PATH.finditer(s):
                p = mm.group(1)
                if p in sourced:
                    continue
                if p.endswith(SCRIPT_EXT):
                    self.ref(nid, p, "exec", i, ln)
                elif os.path.splitext(p)[1] in DATA_EXT:
                    self.ref(nid, p, "references", i, ln)
        self.nodes[nid]["metrics"]["entrypoint"] = text.startswith("#!")

    def scan_cmake(self, nid, text):
        for mm in CMAKE_SUBDIR.finditer(text):
            self.ref(nid, mm.group(1).strip("\"'") + "/CMakeLists.txt", "cmake_subdir",
                     _lineno(text, mm.start()), mm.group(0))
        for mm in CMAKE_INCLUDE.finditer(text):
            self.ref(nid, mm.group(1).strip("\"'"), "cmake_include", _lineno(text, mm.start()), mm.group(0))
        for mm in CMAKE_TARGET.finditer(text):
            parts = mm.group(1).split()
            for p in parts[1:]:
                if os.path.splitext(p)[1] in LANG_BY_EXT:
                    self.ref(nid, p, "builds", _lineno(text, mm.start()), mm.group(0)[:120])

    def scan_generic_strings(self, nid, text, lang):
        """Config-like files: path-looking string literals become config_ref."""
        if lang not in ("yaml", "toml", "config", "gaudi-opts", "make"):
            return
        for i, ln in enumerate(text.splitlines(), 1):
            if ln.lstrip().startswith("#"):
                continue
            for mm in TOKEN_PATH.finditer(ln):
                p = mm.group(1)
                if os.path.basename(p) == os.path.basename(self.files[nid]):
                    continue
                self.ref(nid, p, "config_ref", i, ln)

    # snakemake ------------------------------------------------------
    def scan_snakemake(self, nid, text):
        rules = parse_snakefile(text)
        here = os.path.dirname(self.files[nid])
        self.nodes[nid]["metrics"]["rules"] = len(rules["rules"])
        for inc, line in rules["includes"]:
            self.ref(nid, inc, "snakemake_include", line, f'include: "{inc}"', extra_dirs=[here])
        for r in rules["rules"]:
            rid = "rule:" + r["name"]
            self.node(rid, "rule", path=nid, lang=SNAKE_LANG,
                      metrics={"line": r["line"], "type": r["type"],
                               "n_input": len(r["input"]), "n_output": len(r["output"])})
            self.edge(nid, rid, "defines_rule", "static", file=nid, line=r["line"],
                      text=f'{r["type"]} {r["name"]}:')
            for pat, line in r["input"]:
                aid = self._artifact(pat)
                self.edge(aid, rid, "rule_input", "inferred" if WILDCARD.search(pat) else "static",
                          file=nid, line=line, text=pat,
                          **({"reason": "wildcard pattern"} if WILDCARD.search(pat) else {}))
            for pat, line in r["output"] + r["log"]:
                aid = self._artifact(pat)
                self.edge(rid, aid, "rule_output", "inferred" if WILDCARD.search(pat) else "static",
                          file=nid, line=line, text=pat,
                          **({"reason": "wildcard pattern"} if WILDCARD.search(pat) else {}))
            for (other, what), line in r["rule_refs"]:
                self.node("rule:" + other, "rule")
                self.edge("rule:" + other, rid, "rule_dep", "static", file=nid, line=line,
                          text=f"rules.{other}.{what}")
            for s, line in r["script"]:
                self.ref(rid, s, "rule_script", line, f'script: "{s}"', extra_dirs=[here])
                self._fix_evidence_file(nid)
            for s, line in r["notebook"]:
                self.ref(rid, s, "rule_script", line, f'notebook: "{s}"', extra_dirs=[here])
                self._fix_evidence_file(nid)
            for cmd, line in r["shell"]:
                for mm in TOKEN_PATH.finditer(cmd):
                    p = mm.group(1)
                    if p.endswith(SCRIPT_EXT):
                        self.ref(rid, p, "rule_shell", line, cmd, extra_dirs=[here])
                        self._fix_evidence_file(nid)

    def _fix_evidence_file(self, nid):
        # ref() records the rule id as evidence file; point it at the Snakefile
        e = self.edges[-1]
        if e["evidence"].get("file", "").startswith("rule:"):
            e["evidence"]["file"] = nid

    def _artifact(self, pat):
        aid = "artifact:" + pat
        self.node(aid, "artifact", path=pat, pattern=bool(WILDCARD.search(pat)))
        return aid

    def link_rules(self):
        """Connect rules whose output pattern produces another rule's input."""
        outs = defaultdict(list)   # pattern -> producer rule ids
        ins = defaultdict(list)
        for e in self.edges:
            if e["kind"] == "rule_output":
                outs[e["target"][len("artifact:"):]].append(e["source"])
            elif e["kind"] == "rule_input":
                ins[e["source"][len("artifact:"):]].append(e["target"])
        regs = {p: _wild_regex(p) for p in outs}
        # concrete file references (from code) that a rule output pattern produces
        for n in list(self.nodes.values()):
            if n["kind"] not in ("data", "external"):
                continue
            for opat, rx in regs.items():
                if WILDCARD.search(opat) and rx.fullmatch(n["id"]):
                    self.edge("artifact:" + opat, n["id"], "matches_pattern", "inferred",
                              reason="path matches rule output pattern", text=opat)
        for ipat, consumers in ins.items():
            for opat, producers in outs.items():
                if ipat == opat:
                    tag, why = ("inferred", "wildcard pattern") if WILDCARD.search(ipat) else ("static", None)
                elif WILDCARD.search(opat) and regs[opat].fullmatch(WILDCARD.sub("X", ipat)):
                    tag, why = "inferred", "output pattern matches input"
                else:
                    continue
                for p in producers:
                    for c in consumers:
                        ev = {"text": f"{opat} -> {ipat}"}
                        if why:
                            ev["reason"] = why
                        self.edge(p, c, "rule_dep", tag, **ev)


def _wild_regex(pat):
    out, last = [], 0
    for m in WILDCARD.finditer(pat):
        out.append(re.escape(pat[last:m.start()]))
        out.append(r".+")
        last = m.end()
    out.append(re.escape(pat[last:]))
    return re.compile("".join(out))


def _strings(s):
    return [m.group("s") for m in STR_LIT.finditer(s)]


def _strip_comment(line):
    """Drop a trailing # comment that is not inside a string literal."""
    q = None
    i = 0
    while i < len(line):
        c = line[i]
        if q:
            if c == "\\":
                i += 1
            elif c == q:
                q = None
        elif c in "\"'":
            q = c
        elif c == "#":
            return line[:i].rstrip()
        i += 1
    return line


def parse_snakefile(text):
    """Small line-based Snakemake parser: rules, I/O strings, script, shell, includes.

    It does not execute the Snakefile. Python expressions (expand(), lambdas,
    config lookups) contribute only their literal strings; rules.X.output
    references become rule_dep edges.
    """
    lines = text.splitlines()
    res = {"rules": [], "includes": []}
    cur = None
    key = None
    key_ind = None
    rule_ind = None
    for i, raw in enumerate(lines, 1):
        ln = _strip_comment(raw)
        if not ln.strip():
            continue
        mi = SNAKE_INCLUDE.match(ln)
        if mi and (cur is None or len(ln) - len(ln.lstrip()) <= (rule_ind or 0)):
            res["includes"].append((mi.group(1), i))
            cur = None
            continue
        mr = SNAKE_RULE.match(ln)
        if mr:
            cur = {"name": mr.group("name"), "type": mr.group("type"), "line": i,
                   "input": [], "output": [], "log": [], "script": [], "notebook": [],
                   "shell": [], "rule_refs": []}
            res["rules"].append(cur)
            rule_ind = len(mr.group("ind"))
            key = None
            continue
        ind = len(ln) - len(ln.lstrip())
        if cur is not None and ind <= rule_ind:
            cur, key = None, None
            continue
        if cur is None:
            continue
        md = SNAKE_DIRECTIVE.match(ln)
        if md and (key is None or len(md.group("ind")) <= key_ind):
            key, key_ind = md.group("key"), len(md.group("ind"))
            payload = md.group("rest")
        elif key is not None and ind > key_ind:
            payload = ln
        else:
            key = None
            continue
        for rr in SNAKE_RULE_REF.finditer(payload):
            cur["rule_refs"].append(((rr.group(1), rr.group(2)), i))
        if key in ("input", "output", "log"):
            for s in _strings(payload):
                if s and ("/" in s or "." in s or "{" in s) and " " not in s:
                    cur[key].append((s, i))
        elif key in ("script", "notebook"):
            for s in _strings(payload):
                cur[key].append((s, i))
        elif key == "shell":
            for s in _strings(payload):
                cur["shell"].append((s, i))
    return res


def cmd_scan(args):
    base = os.path.abspath(args.base or os.getcwd())
    roots = list(args.roots)
    if not roots:
        roots = [r for r in DEFAULT_ROOTS if os.path.exists(os.path.join(base, r))]
        if not roots:
            print("error: no ROOT given and none of the default roots exist here: "
                  + " ".join(DEFAULT_ROOTS), file=sys.stderr)
            return 2
        roots = [os.path.join(base, r) if args.base else r for r in roots]
    idx = Index(base, args.max_file_bytes, args.exclude)
    listed = idx.add_roots(roots)
    if not listed:
        print("error: none of the roots exist", file=sys.stderr)
        return 2
    idx.scan_all()
    idx.link_rules()
    shown = [_posix(os.path.relpath(os.path.abspath(r), base)) for r in listed]
    doc = _doc("code_graph", shown, idx.nodes, idx.edges, dict(sorted(idx.stats.items())),
               {"roots": shown, "max_file_bytes": args.max_file_bytes,
                "exclude": list(args.exclude)})
    _write(doc, args.out)
    print(f"code_graph: roots={shown} nodes={doc['node_count']} edges={doc['edge_count']} "
          f"tags={doc['edges_by_tag']} -> {args.out}")
    return 0


# ------------------------------------------------------------------ trace
TRACE_LINE = re.compile(
    r"^(?:\[pid\s+(?P<pid1>\d+)\]\s+|(?P<pid2>\d+)\s+)?"
    r"(?:(?P<ts>\d+:\d+:\d+(?:\.\d+)?|\d+\.\d+)\s+)?"
    r"(?P<body>.*)$")
CALL = re.compile(r"^(?P<sc>\w+)\((?P<args>.*)\)\s*=\s*(?P<ret>-?\d+|\?|0x[0-9a-f]+)(?P<tail>.*)$")
UNFINISHED = re.compile(r"^(?P<sc>\w+)\((?P<args>.*)\s*<unfinished \.\.\.>\s*$")
RESUMED = re.compile(r"^<\.\.\.\s*(?P<sc>\w+)\s+resumed>\s*(?P<args>.*?)\)?\s*=\s*(?P<ret>-?\d+|\?)(?P<tail>.*)$")
STRACE_STR = re.compile(r'"((?:\\.|[^"\\])*)"(\.\.\.)?')
SYSTEM_PREFIXES = ("/usr/", "/lib/", "/lib64/", "/proc/", "/sys/", "/dev/", "/etc/",
                   "/run/", "/var/", "/cvmfs/", "/opt/", "/bin/", "/sbin/")
NOISE_EXT = (".so", ".pyc", ".pyo")


def _unescape(s):
    try:
        return bytes(s, "utf-8").decode("unicode_escape").encode("latin-1").decode("utf-8", "replace")
    except Exception:
        return s


def cmd_trace(args):
    base = os.path.abspath(args.base or os.getcwd())
    nodes, edges, seen = {}, [], set()
    stats = Counter()
    procs = {}     # pid -> node id
    parent = {}
    pending = {}   # (pid, syscall) -> args text

    def node(nid, kind, path=None, metrics=None):
        if nid not in nodes:
            nodes[nid] = {"id": nid, "path": path, "kind": kind, "metrics": dict(metrics or {})}
        elif metrics:
            nodes[nid]["metrics"].update(metrics)
        return nid

    def edge(s, t, kind, **ev):
        key = (s, t, kind)
        if key in seen:
            return
        seen.add(key)
        edges.append({"source": s, "target": t, "kind": kind, "edge": "traced", "evidence": ev})

    def pnode(pid):
        if pid not in procs:
            procs[pid] = node(f"proc:{pid}", "process", metrics={"pid": int(pid)})
        return procs[pid]

    def keep(path):
        if not path:
            return None
        if not os.path.isabs(path):
            path = os.path.normpath(os.path.join(base, path))
        if not args.include_system and (path.startswith(SYSTEM_PREFIXES) or path.endswith(NOISE_EXT)
                                        or "/__pycache__/" in path or "/site-packages/" in path):
            stats["system_paths_dropped"] += 1
            return None
        rp = os.path.relpath(path, base)
        return _posix(path) if rp.startswith("..") else _posix(rp)

    def file_node(p):
        ext = os.path.splitext(p)[1]
        kind = "source" if _lang(os.path.basename(p)) else ("data" if ext in DATA_EXT else "file")
        return node(p, kind, path=p)

    for logf in args.logs:
        with open(logf, "r", errors="replace") as fh:
            for lineno, raw in enumerate(fh, 1):
                raw = raw.rstrip("\n")
                m = TRACE_LINE.match(raw)
                if not m:
                    continue
                pid = m.group("pid1") or m.group("pid2") or "0"
                body = m.group("body")
                mu = UNFINISHED.match(body)
                if mu:
                    pending[(pid, mu.group("sc"))] = mu.group("args")
                    continue
                mr = RESUMED.match(body)
                if mr:
                    sc = mr.group("sc")
                    a = pending.pop((pid, sc), "") + mr.group("args")
                    ret, tail = mr.group("ret"), mr.group("tail")
                else:
                    mc = CALL.match(body)
                    if not mc:
                        continue
                    sc, a, ret, tail = mc.group("sc"), mc.group("args"), mc.group("ret"), mc.group("tail")
                stats["syscalls_seen"] += 1
                ok = ret not in ("?",) and not ret.startswith("-")
                ev = {"file": os.path.basename(logf), "line": lineno, "pid": int(pid), "syscall": sc}
                if sc in ("clone", "clone3", "fork", "vfork"):
                    if ok and ret.isdigit():
                        parent[ret] = pid
                        edge(pnode(pid), pnode(ret), "spawns", **ev)
                    continue
                strs = [_unescape(s) for s, _ in STRACE_STR.findall(a)]
                if sc == "execve":
                    if not ok or not strs:
                        continue
                    exe = strs[0]
                    argv = strs[1:]
                    pn = pnode(pid)
                    nodes[pn]["metrics"].update({"exe": exe, "argv": argv[:20]})
                    ep = keep(exe)
                    if ep:
                        edge(pn, file_node(ep), "execve", **ev)
                    for tok in argv[1:]:
                        if tok.startswith("-"):
                            continue
                        if tok.endswith(SCRIPT_EXT) or _lang(os.path.basename(tok)):
                            sp = keep(tok)
                            if sp:
                                edge(pn, file_node(sp), "runs_script", **ev)
                            break
                    continue
                if sc in ("open", "openat", "openat2", "creat"):
                    if not ok or not strs:
                        stats["failed_opens"] += 1 if not ok else 0
                        continue
                    path = strs[0]
                    flags = a.split(",")
                    flagtxt = ",".join(flags[1:]) if sc == "open" else ",".join(flags[2:])
                    if sc == "openat" and not a.lstrip().startswith(("AT_FDCWD", '"')) and not os.path.isabs(path):
                        stats["dirfd_relative_skipped"] += 1
                        continue
                    if "O_DIRECTORY" in flagtxt:
                        continue
                    p = keep(path)
                    if not p:
                        continue
                    write = sc == "creat" or any(f in flagtxt for f in ("O_WRONLY", "O_RDWR", "O_CREAT", "O_TRUNC", "O_APPEND"))
                    ev["flags"] = flagtxt.strip().split(",")[0].strip()[:80]
                    edge(pnode(pid), file_node(p), "writes" if write else "reads", **ev)
    shown = [os.path.basename(x) for x in args.logs]
    doc = _doc("trace_edges", shown, nodes, edges, dict(sorted(stats.items())),
               {"logs": shown, "include_system": args.include_system})
    _write(doc, args.out)
    print(f"trace_edges: nodes={doc['node_count']} edges={doc['edge_count']} -> {args.out}")
    return 0


# ------------------------------------------------------------------ merge / check
def cmd_merge(args):
    nodes, edges, seen, roots, stats = {}, [], set(), [], Counter()
    for g in args.graphs:
        with open(g) as fh:
            d = json.load(fh)
        errs = validate(d)
        if errs:
            print(f"error: {g} is not a valid graph: {errs[0]}", file=sys.stderr)
            return 1
        roots += [r for r in d.get("roots", []) if r not in roots]
        for n in d["nodes"]:
            if n["id"] in nodes:
                nodes[n["id"]]["metrics"].update(n.get("metrics", {}))
            else:
                nodes[n["id"]] = json.loads(json.dumps(n))
        for e in d["edges"]:
            key = (e["source"], e["target"], e["kind"], e["edge"])
            if key not in seen:
                seen.add(key)
                edges.append(e)
        stats.update({f"{d['document']}_{k}": v for k, v in d.get("stats", {}).items()})
    doc = _doc("merged", roots, nodes, edges, dict(sorted(stats.items())),
               {"inputs": [os.path.basename(g) for g in args.graphs]})
    _write(doc, args.out)
    print(f"merged: nodes={doc['node_count']} edges={doc['edge_count']} tags={doc['edges_by_tag']} -> {args.out}")
    return 0


NODE_KINDS = ("source", "rule", "artifact", "module", "external", "data", "process", "file")


def validate(d):
    """Return a list of problems (empty if the document matches schema 1.x)."""
    errs = []
    if not isinstance(d, dict):
        return ["top level is not an object"]
    for k in ("schema_version", "document", "nodes", "edges"):
        if k not in d:
            errs.append(f"missing top-level field {k!r}")
    if errs:
        return errs
    if not str(d["schema_version"]).startswith("1."):
        errs.append(f"unsupported schema_version {d['schema_version']!r}")
    if d["document"] not in ("code_graph", "trace_edges", "merged"):
        errs.append(f"bad document {d['document']!r}")
    ids = set()
    for i, n in enumerate(d["nodes"]):
        for k in ("id", "kind"):
            if k not in n:
                errs.append(f"nodes[{i}] missing {k!r}")
        if n.get("kind") not in NODE_KINDS:
            errs.append(f"nodes[{i}] bad kind {n.get('kind')!r}")
        if "metrics" in n and not isinstance(n["metrics"], dict):
            errs.append(f"nodes[{i}] metrics is not an object")
        ids.add(n.get("id"))
    for i, e in enumerate(d["edges"]):
        for k in ("source", "target", "kind", "edge"):
            if k not in e:
                errs.append(f"edges[{i}] missing {k!r}")
        if e.get("edge") not in EDGE_TAGS:
            errs.append(f"edges[{i}] bad edge tag {e.get('edge')!r}")
        for k in ("source", "target"):
            if e.get(k) not in ids:
                errs.append(f"edges[{i}] {k} {e.get(k)!r} is not a node id")
        if "evidence" in e and not isinstance(e["evidence"], dict):
            errs.append(f"edges[{i}] evidence is not an object")
    return errs[:50]


def upstream_of(doc, target, depth=0):
    """Paths upstream of TARGET that may carry the same numbers.

    Walks the graph backwards: a file or artifact <- the rule or script that
    writes it <- the files and artifacts that rule or script reads. Returns
    [(path, hops, via)] sorted by hops; depth 0 means no limit."""
    by_tgt = defaultdict(list)
    for e in doc["edges"]:
        by_tgt[e["target"]].append(e)
    nodes = {n["id"]: n for n in doc["nodes"]}

    def matches(n):
        if n["id"] == target or n.get("path") == target and n["kind"] in ("data", "external", "file"):
            return True
        if n["kind"] == "artifact":
            pat = n["id"][len("artifact:"):]
            return pat == target or (bool(WILDCARD.search(pat)) and bool(_wild_regex(pat).fullmatch(target)))
        return False

    start = [i for i, n in nodes.items() if matches(n)]
    seen = set(start)
    frontier = [(i, 0) for i in start]
    found = {}
    while frontier:
        nid, hops = frontier.pop(0)
        if depth and hops >= depth:
            continue
        for e in by_tgt.get(nid, []):
            if e["kind"] not in ("rule_output", "writes", "matches_pattern"):
                continue
            prod = e["source"]
            for e2 in by_tgt.get(prod, []):
                if e2["kind"] not in ("rule_input", "reads"):
                    continue
                if e2["kind"] == "rule_input" and e2["target"] != prod:
                    continue
                src = e2["source"]
                if src in seen:
                    continue
                n = nodes.get(src, {})
                if n.get("kind") not in ("data", "external", "artifact", "file"):
                    continue
                seen.add(src)
                path = src[len("artifact:"):] if src.startswith("artifact:") else src
                found.setdefault(path, (hops + 1, prod))
                frontier.append((src, hops + 1))
        # reads edges point from a script to the data it reads: follow scripts that write nid
        for e in by_tgt.get(nid, []):
            if e["kind"] == "writes":
                for e2 in doc["edges"]:
                    if e2["source"] == e["source"] and e2["kind"] == "reads" and e2["target"] not in seen:
                        n = nodes.get(e2["target"], {})
                        if n.get("kind") in ("data", "external", "file"):
                            seen.add(e2["target"])
                            found.setdefault(e2["target"], (hops + 1, e["source"]))
                            frontier.append((e2["target"], hops + 1))
    return sorted(((p, h, v) for p, (h, v) in found.items()), key=lambda x: (x[1], x[0]))


def cmd_upstream(args):
    with open(args.graph) as fh:
        doc = json.load(fh)
    errs = validate(doc)
    if errs:
        print(f"error: {args.graph}: {errs[0]}", file=sys.stderr)
        return 1
    rc = 0
    for t in args.targets:
        res = upstream_of(doc, t, args.depth)
        if args.json:
            print(json.dumps({"target": t, "upstream": [{"path": p, "hops": h, "via": v} for p, h, v in res]}))
            continue
        print(f"{t}:")
        if not res:
            print("  (nothing upstream in the graph)")
        for p, h, v in res:
            print(f"  {p}\t{h} hop(s), via {v}")
    return rc


def cmd_check(args):
    rc = 0
    for g in args.graphs:
        with open(g) as fh:
            errs = validate(json.load(fh))
        if errs:
            rc = 1
            print(f"INVALID {g}:")
            for e in errs:
                print(f"  - {e}")
        else:
            print(f"OK {g}")
    return rc


# ------------------------------------------------------------------ CLI
def build_parser():
    ap = argparse.ArgumentParser(prog="index_code.py", description=__doc__.split("\n")[0])
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__} (schema {SCHEMA_VERSION})")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("scan", help="static scan of code roots (default subcommand)")
    s.add_argument("roots", nargs="*", help="directories or files (Snakefile, *.smk)")
    s.add_argument("-o", "--out", default="state/code_graph.json")
    s.add_argument("--base", help="directory node ids are relative to (default: cwd)")
    s.add_argument("--exclude", action="append", default=[], metavar="GLOB",
                   help="skip directories/files matching GLOB (repeatable)")
    s.add_argument("--max-file-bytes", type=int, default=DEFAULT_MAX_BYTES)
    s.set_defaults(func=cmd_scan)
    t = sub.add_parser("trace", help="edges from an strace -f log (tagged traced)")
    t.add_argument("logs", nargs="+")
    t.add_argument("-o", "--out", default="state/trace_edges.json")
    t.add_argument("--base", help="paths under this dir become relative (default: cwd)")
    t.add_argument("--include-system", action="store_true",
                   help="keep /usr, /lib, /cvmfs, site-packages, .so, .pyc paths")
    t.set_defaults(func=cmd_trace)
    m = sub.add_parser("merge", help="union of several graph documents")
    m.add_argument("graphs", nargs="+")
    m.add_argument("-o", "--out", required=True)
    m.set_defaults(func=cmd_merge)
    u = sub.add_parser("upstream", help="files upstream of a target that may carry the same numbers")
    u.add_argument("graph", help="state/code_graph.json")
    u.add_argument("targets", nargs="+", help="workspace-relative output paths")
    u.add_argument("--depth", type=int, default=0, help="max hops (0 = no limit)")
    u.add_argument("--json", action="store_true")
    u.set_defaults(func=cmd_upstream)
    c = sub.add_parser("check", help="validate graph documents against the schema")
    c.add_argument("graphs", nargs="+")
    c.set_defaults(func=cmd_check)
    return ap


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0] not in ("scan", "trace", "merge", "check", "upstream", "-h", "--help", "--version")):
        argv = ["scan"] + argv
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
