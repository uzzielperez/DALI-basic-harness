#!/usr/bin/env python3
"""walkthrough.py: build a step-by-step result page for a Snakemake analysis (DALI skill pipeline-walkthrough).

The page tells the story of ONE result: the result itself, the factors of its final formula (each with
value ± error and the output file it is read from), the formula worked through with those values, how to
run the pipeline from start to finish, then one section per pipeline step in pipeline order (the rule's
docstring, its code linked to the repository, its outputs and every plot inline), the list of Snakemake
rules, the agent that runs it, open items, notes, a "what changed in this run" panel and citations.

Every number on the page is read from output files when the page is built; the config names files and
keys, never values. Blind keys are never read; protected files (.dali/membrane/protected-results.txt and
`protected_files:`) are never listed, linked, copied or opened. The page is meant to be built by the
pipeline itself (a Snakemake rule), with no AI in the loop.

usage: walkthrough.py --config page.yaml --out DIR [--repo ROOT] [--format html|markdown]
                      [--snakemake CMD | --no-snakemake] [--slice ID]
  --format html      (default) DIR/index.html, self-contained CSS, plots copied to DIR/plots/
                     (with slices: DIR/<slice>/index.html per slice plus DIR/index.html)
  --format markdown  DIR/README.md (or DIR/<slice>.md + DIR/README.md); plots linked by relative path
  --snakemake CMD    the snakemake to query for the rule order (--rulegraph) and outputs (--summary);
                     snakemake 7 and 8 are both read. Default: `snakemake` on PATH, else python3 -m snakemake;
                     if that fails the steps are read from the Snakefile text (a note says so on the page).
  --no-snakemake     never call snakemake: rule order, outputs and scripts are read from the Snakefile text.
Needs: python3 (stdlib). PyYAML only for a YAML config or YAML outputs (a JSON config works without it).
Shares its Snakemake parser and protected-file logic with ../pipeline-dag-site/dag_site.py.
Config format: SKILL.md next to this file; example_page.yaml.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import glob as globmod
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:          # optional: JSON configs and JSON outputs need only the stdlib
    yaml = None

HERE = Path(__file__).resolve().parent


def _import_dag_site():
    """Reuse dag_site.py (Snakemake --summary/--rulegraph parser, Protected) instead of duplicating it."""
    cands = [os.environ.get("DALI_DAG_SITE_DIR", ""), str(HERE), str(HERE.parent / "pipeline-dag-site")]
    for c in cands:
        if c and (Path(c) / "dag_site.py").exists():
            if c not in sys.path:
                sys.path.insert(0, c)
            import dag_site  # noqa: E402
            return dag_site
    raise SystemExit("walkthrough.py needs dag_site.py (skill pipeline-dag-site): put it next to this file, "
                     "keep the skills side by side, or set DALI_DAG_SITE_DIR")


ds = _import_dag_site()
Protected, parse_summary, rule_status, get_key = ds.Protected, ds.parse_summary, ds.rule_status, ds.get_key

E = html.escape
IMG = {".png", ".svg", ".jpg", ".jpeg", ".gif", ".webp"}
CODE_EXT = r"(?:py|sh|bash|C|cc|cpp|cxx|h|hpp|R|r|jl|ipynb|smk|yaml|yml|json|toml|cfg|ini|sql|m)"
SUP = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")
STATUS = {"done": "#1e7d43", "partial": "#b7791f", "stale": "#c05621", "missing": "#b42318", "planned": "#66788a",
          "pass": "#1e7d43", "fail": "#b42318", "warn": "#b7791f", "skip": "#66788a", "open": "#b42318",
          "running": "#2b6cb0", "needs the analyst": "#805ad5", "dropped": "#66788a"}


# ====================================================================== config
def load_config(path: Path) -> dict:
    text = path.read_text()
    if path.suffix == ".json":
        return json.loads(text)
    if yaml is None:
        try:
            return json.loads(text)
        except ValueError:
            raise SystemExit(f"{path}: a YAML config needs PyYAML (pip install pyyaml), or write it as JSON")
    return yaml.safe_load(text) or {}


def check_config(cfg: dict):
    """The config names files and keys; a typed-in number is refused."""
    if not cfg.get("title"):
        raise SystemExit("page config: `title` is required")
    specs = [("result", cfg.get("result") or {})] + [(f"factors[{i}]", f) for i, f in enumerate(cfg.get("factors", []))]
    for where, s in specs:
        for bad in ("value", "error", "val", "err_value"):
            if bad in s:
                raise SystemExit(f"page config {where}: `{bad}:` is not allowed. Every number is read from an output "
                                 "file: give `file:` and `key:` (and `error_key:`).")
        if s and not (s.get("file") and s.get("key")):
            raise SystemExit(f"page config {where}: needs `file:` and `key:`")


def substitute(obj, mapping):
    """Replace {name} for the names in mapping (slice variables) in every string; other braces are kept."""
    if isinstance(obj, str):
        for k, v in mapping.items():
            obj = obj.replace("{" + k + "}", str(v))
        return obj
    if isinstance(obj, list):
        return [substitute(x, mapping) for x in obj]
    if isinstance(obj, dict):
        return {k: substitute(v, mapping) for k, v in obj.items()}
    return obj


# ====================================================================== git and code links
def git(repo, *args):
    try:
        p = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return 1, ""
    return p.returncode, p.stdout


class Links:
    """URLs of repository files at the build commit (or the branch for files not committed yet)."""

    def __init__(self, repo, spec):
        self.repo = repo
        spec = spec or {}
        self.url = (spec.get("url") or "").rstrip("/")
        self.branch = spec.get("branch") or "main"
        self.github = "github.com" in self.url or spec.get("style") == "github"
        rc, out = git(repo, "rev-parse", "HEAD")
        self.head = out.strip() if rc == 0 else ""
        self._state = {}

    def state(self, rel):
        if rel not in self._state:
            if not self.head:
                self._state[rel] = ""
            elif git(self.repo, "cat-file", "-e", f"HEAD:./{rel}")[0] != 0:
                self._state[rel] = "new"
            elif git(self.repo, "diff", "--quiet", "HEAD", "--", rel)[0] != 0:
                self._state[rel] = "modified"
            else:
                self._state[rel] = ""
        return self._state[rel]

    def prefix(self):
        """Path of --repo inside the git work tree (links are relative to the git top level)."""
        rc, out = git(self.repo, "rev-parse", "--show-prefix")
        return out.strip() if rc == 0 else ""

    def file(self, rel, lines=None):
        if not self.url:
            return ""
        ref = self.branch if (self.state(rel) == "new" or not self.head) else self.head
        path = self.prefix() + rel
        if self.github:
            u = f"{self.url}/blob/{ref}/{path}"
            return u + (f"#L{lines[0]}-L{lines[1]}" if lines else "")
        u = f"{self.url}/-/blob/{ref}/{path}"
        return u + (f"#L{lines[0]}-{lines[1]}" if lines else "")

    def commit(self, sha):
        if not self.url or not sha:
            return ""
        return f"{self.url}/commit/{sha}" if self.github else f"{self.url}/-/commit/{sha}"


# ====================================================================== Snakefile, read as text
class Rule:
    def __init__(self, name, file, l0, l1, text, doc, outputs, scripts, order):
        self.name, self.file, self.l0, self.l1, self.text = name, file, l0, l1, text
        self.doc, self.outputs, self.scripts, self.order = doc, outputs, scripts, order


DIRECTIVES = r"(?:input|output|log|params|shell|script|run|notebook|wrapper|conda|threads|resources|benchmark|message|priority|localrule|group|envmodules|container|singularity|cache|handover|default_target|retries|wildcard_constraints|shadow|name)"


def top_vars(text):
    """NAME = "literal" (or f"...") assignments at the top level of a Snakefile."""
    out = {}
    for m in re.finditer(r'^([A-Z_][A-Za-z0-9_]*)\s*=\s*f?(["\'])([^"\'\n]*)\2\s*$', text, re.M):
        out[m.group(1)] = m.group(3)
    return out


def resolve(s, vars_):
    s = s.replace("{{", "\0").replace("}}", "\1")
    for _ in range(3):
        s = re.sub(r"\{(\w+)\}", lambda m: str(vars_[m.group(1)]) if m.group(1) in vars_ else m.group(0), s)
    return s.replace("\0", "{").replace("\1", "}")


def section(body, name):
    """Text of one directive of a rule body (until the next directive at the same or a lower indent)."""
    lines = body.splitlines()
    for i, ln in enumerate(lines):
        m = re.match(rf"^([ \t]+){name}:(.*)$", ln)
        if not m:
            continue
        ind, got = len(m.group(1).expandtabs()), [m.group(2)]
        for nxt in lines[i + 1:]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip()) <= ind and re.match(rf"^\s*{DIRECTIVES}:", nxt):
                break
            got.append(nxt)
        return "\n".join(got)
    return ""


def parse_snakefile(repo, snakefile, vars_, _seen=None, _order=None):
    """[Rule] in file order, following include: directives. Pure text: nothing is executed."""
    _seen = _seen if _seen is not None else set()
    _order = _order if _order is not None else [0]
    path = (repo / snakefile).resolve()
    if path in _seen or not path.exists():
        return []
    _seen.add(path)
    text = path.read_text()
    v = {**top_vars(text), **vars_}
    rel = os.path.relpath(path, repo)
    rules = []
    pos = 0
    pat = re.compile(r"^([ \t]*)(?:rule (\w+):|include:\s*(.+))[ \t]*$", re.M)
    for m in pat.finditer(text):
        if m.start() < pos:
            continue
        if m.group(3):
            inc = re.findall(r'["\']([^"\']+)["\']', m.group(3))
            if inc:
                incp = resolve(inc[0], v)
                incp = os.path.relpath((path.parent / incp).resolve(), repo)
                rules += parse_snakefile(repo, incp, vars_, _seen, _order)
            continue
        ind, name = m.group(1), m.group(2)
        bm = re.compile(rf"(?:\n(?:{re.escape(ind)}[ \t]+.*|[ \t]*(?=\n)))*").match(text, m.end())
        end = bm.end() if bm else m.end()
        body = text[m.start():end].rstrip() + "\n"
        pos = end
        l0 = text[:m.start()].count("\n") + 1
        l1 = l0 + body.rstrip("\n").count("\n")
        dm = re.match(r'[^\n]*\n\s*(?:"""(.*?)"""|\'\'\'(.*?)\'\'\'|"([^"\n]*)")', body, re.S)
        doc = " ".join((dm.group(1) or dm.group(2) or dm.group(3) or "").split()) if dm else ""
        outs = []
        for lit in re.findall(r'f?(["\'])(.*?)\1', section(body, "output")):
            p = resolve(lit[1], v)
            if p and ("/" in p or "." in p):
                outs.append(p)
        scripts = []
        for d in ("script", "notebook"):
            for lit in re.findall(r'f?["\']([^"\']+)["\']', section(body, d)):
                p = resolve(lit, v)
                cand = os.path.relpath((path.parent / p).resolve(), repo)
                scripts.append(cand if (repo / cand).exists() else p)
        sh = section(body, "shell")
        for tok in re.findall(rf"[\w{{}}./-]+\.{CODE_EXT}\b", sh):
            p = resolve(tok, v)
            if "{" in p:
                continue
            for cand in (p, os.path.relpath((path.parent / p).resolve(), repo)):
                if (repo / cand).is_file():
                    scripts.append(cand)
                    break
        seen = set()
        scripts = [s for s in scripts if not (s in seen or seen.add(s))]
        rules.append(Rule(name, rel, l0, l1, body, doc, outs, scripts, _order[0]))
        _order[0] += 1
    return rules


def topo_order(nodes, edges, file_order):
    """Pipeline order: producers before consumers, ties broken by the order of rules in the Snakefile."""
    preds = {n: set() for n in nodes}
    for a, b in edges:
        if a in preds and b in preds:
            preds[b].add(a)
    done, out = set(), []
    while len(out) < len(nodes):
        ready = [n for n in nodes if n not in done and preds[n] <= done]
        if not ready:                                 # a cycle (should not happen): keep file order
            ready = [n for n in nodes if n not in done]
        n = min(ready, key=lambda r: (file_order.get(r, 1e9), r))
        done.add(n)
        out.append(n)
    return out


# ====================================================================== reading numbers
class Reader:
    """Reads (file, key) pairs from JSON (or YAML) outputs. Blind and protected entries are decided BEFORE
    any file is opened, so their values never pass through this script."""

    def __init__(self, repo, prot, hidden, blind):
        self.repo, self.prot, self.hidden, self.blind = repo, prot, set(hidden), blind
        self._cache = {}
        self.opened = []                       # (file, key) actually read, for tests and audits

    def decide(self, file, key, spec=None):
        if file and self.prot.match(file):
            return "protected"
        if self.blind and (key in self.hidden or (spec or {}).get("blind")):
            return "blinded"
        return ""

    def load(self, file, prev=None):
        ck = (file, prev and tuple(sorted(prev.items())))
        if ck in self._cache:
            return self._cache[ck]
        text = None
        if prev and prev.get("git_ref"):
            rc, out = git(self.repo, "show", f"{prev['git_ref']}:./{file}")
            text = out if rc == 0 else None
        else:
            f = file
            if prev and prev.get("previous_dir"):
                cur = prev.get("current_dir", "").rstrip("/")
                if cur and not (f == cur or f.startswith(cur + "/")):
                    self._cache[ck] = "outside"
                    return "outside"
                f = prev["previous_dir"].rstrip("/") + f[len(cur):] if cur else str(Path(prev["previous_dir"]) / f)
            p = self.repo / f
            text = p.read_text() if p.is_file() else None
        data = None
        if text is not None:
            if file.endswith((".yaml", ".yml")):
                if yaml is None:
                    raise SystemExit(f"{file}: reading a YAML output needs PyYAML")
                data = yaml.safe_load(text)
            else:
                data = json.loads(text)
        self._cache[ck] = data
        return data

    def get(self, file, key, spec=None, prev=None):
        """(state, value): state in protected | blinded | not_produced | missing | value."""
        st = self.decide(file, key, spec)
        if st:
            return st, None
        d = self.load(file, prev)
        if d is None:
            return "not_produced", None
        if isinstance(d, str) and d == "outside":
            return "not_in_the_run_folder", None
        self.opened.append((file, key))
        try:
            v = get_key(d, str(key))
        except (KeyError, IndexError, ValueError, TypeError):
            return "missing", None
        return "value", v


# ====================================================================== number formatting
def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def fmt_one(v, spec):
    if not _num(v):
        return E(str(v))
    if spec.get("format"):
        return format(v, spec["format"])
    return f"{v:.{spec.get('digits', 4)}g}"


def _exp10(vals):
    big = max([abs(x) for x in vals if _num(x)] or [0])
    return math.floor(math.log10(big)) if big and (big >= 1e5 or big < 1e-3) else 0


def fmt_pm(v, errs, spec):
    """value ± e1 ± e2 ... with a common power of ten; errors rounded to two significant figures."""
    if not _num(v):
        return E(str(v)) if v is not None else "—"
    errs = [e for e in errs if _num(e)]
    if spec.get("format"):
        return " ± ".join(format(x, spec["format"]) for x in [v] + errs)
    scale_exp = _exp10([v] + errs)
    s = 10.0 ** scale_exp
    vs, es = v / s, [e / s for e in errs]
    pos = [e for e in es if e > 0]
    if spec.get("digits") is not None and not pos:
        body = f"{vs:.{spec['digits']}g}"
    elif pos:
        dec = max(0, min(10, 1 - math.floor(math.log10(min(pos)))))
        body = " ± ".join(f"{x:.{dec}f}" for x in [vs] + es)
    else:
        body = f"{vs:.4g}"
    if scale_exp:
        return (f"({body}) × 10{str(scale_exp).translate(SUP)}" if errs else f"{body} × 10{str(scale_exp).translate(SUP)}")
    return body


# ====================================================================== tiny markdown and LaTeX
def md_inline(s):
    s = E(s, quote=False)
    s = re.sub(r"`([^`]+)`", r"<code>\1</code>", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", s)
    s = re.sub(r"(?<![\w*])\*([^*\s][^*]*)\*(?!\w)", r"<em>\1</em>", s)
    s = re.sub(r"\[([^\]]+)\]\(([^)\s]+)\)", r"<a href='\2'>\1</a>", s)
    s = re.sub(r"(?<!['\">=])(https?://[^\s<)]+)", r"<a href='\1'>\1</a>", s)
    s = re.sub(r"(?<![/\w])arXiv:(\d{4}\.\d{4,5})", r"<a href='https://arxiv.org/abs/\1'>arXiv:\1</a>", s)
    return s


def md_block(text, h_offset=2):
    out, para, lst = [], [], None
    lines = (text or "").splitlines()

    def flush():
        nonlocal lst
        if para:
            out.append("<p>" + md_inline(" ".join(para)) + "</p>")
            para.clear()
        if lst:
            out.append(f"</{lst}>")
            lst = None
    i = 0
    while i < len(lines):
        ln = lines[i]
        if ln.strip().startswith("```"):
            flush()
            j = i + 1
            while j < len(lines) and not lines[j].strip().startswith("```"):
                j += 1
            out.append("<pre>" + E("\n".join(lines[i + 1:j])) + "</pre>")
            i = j + 1
            continue
        h = re.match(r"^(#{1,6})\s+(.*)", ln)
        li = re.match(r"^\s*([-*]|\d+\.)\s+(.*)", ln)
        if not ln.strip():
            flush()
        elif h:
            flush()
            lv = min(6, len(h.group(1)) + h_offset)
            out.append(f"<h{lv}>{md_inline(h.group(2))}</h{lv}>")
        elif ln.lstrip().startswith("|"):
            flush()
            rows = []
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                if not re.match(r"^\s*\|[-:| ]+\|\s*$", lines[i]):
                    rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            if rows:
                out.append("<div class='tw'><table><tr>" + "".join(f"<th>{md_inline(c)}</th>" for c in rows[0]) + "</tr>"
                           + "".join("<tr>" + "".join(f"<td>{md_inline(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
                           + "</table></div>")
            continue
        elif li:
            if para:
                out.append("<p>" + md_inline(" ".join(para)) + "</p>")
                para.clear()
            kind = "ol" if li.group(1)[0].isdigit() else "ul"
            if lst != kind:
                if lst:
                    out.append(f"</{lst}>")
                out.append(f"<{kind}>")
                lst = kind
            out.append(f"<li>{md_inline(li.group(2))}</li>")
        elif lst and ln.startswith("  "):
            out[-1] = out[-1][:-5] + " " + md_inline(ln.strip()) + "</li>"
        else:
            if lst:
                out.append(f"</{lst}>")
                lst = None
            para.append(ln.strip())
        i += 1
    flush()
    return "\n".join(out)


GREEK = {"alpha": "α", "beta": "β", "gamma": "γ", "delta": "δ", "epsilon": "ε", "varepsilon": "ε", "zeta": "ζ",
         "eta": "η", "theta": "θ", "kappa": "κ", "lambda": "λ", "mu": "μ", "nu": "ν", "xi": "ξ", "pi": "π", "rho": "ρ",
         "sigma": "σ", "tau": "τ", "phi": "φ", "chi": "χ", "psi": "ψ", "omega": "ω", "Gamma": "Γ", "Delta": "Δ",
         "Theta": "Θ", "Lambda": "Λ", "Xi": "Ξ", "Pi": "Π", "Sigma": "Σ", "Phi": "Φ", "Psi": "Ψ", "Omega": "Ω",
         "times": "×", "cdot": "·", "pm": "±", "to": "→", "rightarrow": "→", "approx": "≈", "le": "≤", "ge": "≥",
         "leq": "≤", "geq": "≥", "neq": "≠", "infty": "∞", "sqrt": "√", "ell": "ℓ", "prime": "′", ",": " ", ";": " ",
         "quad": " ", "left": "", "right": "", "mathrm": "", "text": "", "mathit": "", "mathbf": ""}


def latex_html(tex):
    """Enough LaTeX for a formula line: \\frac, _{}, ^{}, Greek letters, \\mathcal{B}, \\times."""
    s = E(tex, quote=False)
    s = re.sub(r"\\mathcal\{B\}", "ℬ", s)
    s = re.sub(r"\\(mathrm|text|mathit|mathbf|operatorname)\{([^{}]*)\}", r"\2", s)
    s = re.sub(r"_\{([^{}]*)\}", r"<sub>\1</sub>", s)
    s = re.sub(r"\^\{([^{}]*)\}", r"<sup>\1</sup>", s)
    for _ in range(4):
        s = re.sub(r"\\frac\{([^{}]*)\}\{([^{}]*)\}", r"<span class='frac'><span>\1</span><span>\2</span></span>", s)
    s = re.sub(r"\\([A-Za-z]+|[,;])", lambda m: GREEK.get(m.group(1), m.group(1)), s)
    s = re.sub(r"_(\w|\*)", r"<sub>\1</sub>", s)
    s = re.sub(r"\^(\w|\*|[+−-])", r"<sup>\1</sup>", s)
    return s.replace("{", "").replace("}", "")


def strip_tags(s):
    return re.sub(r"<[^>]+>", "", s or "")


# ====================================================================== the page model
def gates_of(reader, spec, repo):
    """[(name, status, detail)] for a step. spec: {file: gates.json} and/or [{label, file, key, min, max}]."""
    out = []
    if not spec:
        return out
    items = spec if isinstance(spec, list) else [spec]
    for g in items:
        if g.get("key") is not None:
            st, v = reader.get(g["file"], g["key"], g)
            if st != "value":
                out.append((g.get("label", g["key"]), "skip", st.replace("_", " ")))
                continue
            ok = True
            if g.get("min") is not None and _num(v):
                ok = ok and v >= g["min"]
            if g.get("max") is not None and _num(v):
                ok = ok and v <= g["max"]
            if "expect" in g:
                ok = ok and v == g["expect"]
            rng = " ".join(x for x in (f"≥ {g['min']}" if g.get("min") is not None else "",
                                       f"≤ {g['max']}" if g.get("max") is not None else "",
                                       f"= {g['expect']}" if "expect" in g else "") if x)
            out.append((g.get("label", g["key"]), "pass" if ok else "fail", f"{fmt_one(v, g)} {rng}".strip()))
            continue
        f = g.get("file")
        if not f:
            continue
        if reader.prot.match(f):
            out.append((f, "skip", "protected"))
            continue
        d = reader.load(f)
        if d is None:
            out.append((g.get("label", f), "skip", "not yet produced"))
            continue
        if g.get("path"):
            d = get_key(d, g["path"])
        entries = d.items() if isinstance(d, dict) else [(x.get("name", x.get("gate", "?")), x) for x in d]
        for name, x in entries:
            if isinstance(x, dict):
                raw = x.get("status", x.get("pass", x.get("ok", "")))
                detail = x.get("detail", x.get("message", ""))
                if "value" in x and not (reader.blind and name in reader.hidden):
                    detail = (detail + " " if detail else "") + f"({fmt_one(x['value'], {})})"
            else:
                raw, detail = x, ""
            raw = str(raw).lower()
            st = ("pass" if raw in ("pass", "passed", "ok", "true", "yes") else
                  "fail" if raw in ("fail", "failed", "false", "no", "error") else
                  "warn" if raw.startswith("warn") else "skip")
            out.append((str(name), st, str(detail)))
    return out


def collect(cfg, repo, use_snakemake=True):
    """Everything the page shows, with every number read from the outputs (blind/protected never read)."""
    check_config(cfg)
    prot = Protected(repo, cfg.get("protected_files", []))
    bl = cfg.get("blinding") or {}
    reader = Reader(repo, prot, bl.get("hidden_keys", []), bool(bl.get("blind", False)))
    links = Links(repo, cfg.get("repo"))
    warnings, M = [], {}
    M["title"], M["subtitle"] = cfg["title"], cfg.get("subtitle", "")
    M["about"] = cfg.get("about", "")
    M["built"] = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    M["commit"], M["commit_url"] = links.head[:10], links.commit(links.head)
    M["blind"], M["blind_text"] = reader.blind, bl.get("blind_text", "")
    M["repo_url"], M["branch"] = links.url, links.branch

    # ---- result
    r = cfg.get("result")
    if r:
        st, v = reader.get(r["file"], r["key"], r)
        errs, parts, pvals = [], [], []
        for e in ([{"label": "", "key": r["error_key"]}] if r.get("error_key") else []) + r.get("errors", []):
            est, ev = reader.get(e.get("file", r["file"]), e["key"], {**r, **e})
            if est == "value":
                if e.get("headline", True):
                    errs.append(ev)
                if e.get("label"):
                    pvals.append((e["label"], ev, e.get("note", "")))
        # the parts are shown with the same power of ten as the headline value
        exp = _exp10([v] + errs) if st == "value" and _num(v) else 0
        pos = [abs(e) / 10.0 ** exp for e in errs if _num(e) and e]
        dec = max(0, min(10, 1 - math.floor(math.log10(min(pos))))) if pos else 3
        for lab, ev, note in pvals:
            t = format(ev, r["format"]) if r.get("format") else (f"{ev / 10.0 ** exp:.{dec}f}" if _num(ev) else str(ev))
            parts.append((lab, t + (f" × 10{str(exp).translate(SUP)}" if exp else ""), note))
        text = fmt_pm(v, errs, r) if st == "value" else st.replace("_", " ")
        M["result"] = {"label": r.get("label", r["key"]), "unit": r.get("unit", ""), "text": text, "state": st,
                       "value": v if st == "value" else None, "parts": parts, "file": r["file"],
                       "url": links.file(r["file"]) if st != "protected" else "", "note": r.get("note", "")}
    info = []
    for it in cfg.get("run_info", []):
        st, v = reader.get(it["file"], it["key"], it)
        info.append((it.get("label", it["key"]), fmt_one(v, it) if st == "value" else st.replace("_", " ")))
    M["run_info"] = info

    # ---- citations
    cites = cfg.get("citations", [])
    cnum = {c["id"]: i + 1 for i, c in enumerate(cites)}
    M["citations"] = [{"id": c["id"], "n": cnum[c["id"]], "text": c.get("text", ""), "url": c.get("url", "")}
                      for c in cites]

    # ---- steps (rule order), needed for factor anchors
    steps, rules_all, sm_note = build_steps(cfg, repo, prot, reader, links, use_snakemake, warnings)
    M["steps"], M["rules"], M["sm_note"] = steps, rules_all, sm_note
    anchor_of = {s["rule"]: s["anchor"] for s in steps if s.get("rule")}

    # ---- factors
    facs = []
    for f in cfg.get("factors", []):
        st, v = reader.get(f["file"], f["key"], f)
        est, ev = (reader.get(f["file"], f["error_key"], f) if f.get("error_key") else ("", None))
        if f.get("error_key") and st == "value" and est != "value":
            ev = None
        cids = f.get("citation") or []
        cids = [cids] if isinstance(cids, str) else cids
        rel = abs(ev / v) * 100 if (st == "value" and _num(v) and _num(ev) and v) else None
        facs.append({"label": f.get("label", f["key"]), "symbol": f.get("symbol", f.get("label", f["key"])),
                     "state": st, "value": v if st == "value" else None, "error": ev,
                     "text": fmt_pm(v, [ev] if ev is not None else [], f) if st == "value" else st.replace("_", " "),
                     "rel": rel, "file": f["file"] if st != "protected" else "(protected)",
                     "url": links.file(f["file"]) if st != "protected" else "", "note": f.get("source_note", ""),
                     "kind": f.get("kind", ""), "power": f.get("power", 1),
                     "cites": [(c, cnum.get(c)) for c in cids],
                     "step": anchor_of.get(f.get("step")) or (f"#{f['anchor']}" if f.get("anchor") else "")})
    M["factors"] = facs

    # ---- formula
    fm = cfg.get("formula") or {}
    if fm or facs:
        rows, run, ok_all = [], 1.0, True
        for f in facs:
            if f["value"] is None or not _num(f["value"]):
                ok_all = False
                rows.append((f, "—"))
                continue
            run = run * (f["value"] ** f["power"])
            rows.append((f, f"{run:.4e}"))
        combine = fm.get("combine", "product")
        compare = None
        if combine == "product" and ok_all and facs:
            tgt = fm.get("compare_to") or (r if r else None)
            if tgt:
                st, tv = reader.get(tgt["file"], tgt["key"], tgt)
                if st == "value" and _num(tv) and tv:
                    rd = run / tv - 1
                    tol = fm.get("tolerance", 1e-6)
                    compare = (f"{run:.6e}", f"{tv:.6e}", abs(rd) <= tol, rd)
                    if abs(rd) > tol:
                        warnings.append(f"The product of the factors ({run:.6e}) differs from {tgt['file']}:{tgt['key']} "
                                        f"({tv:.6e}) by {100 * rd:+.3g} %.")
                else:
                    compare = ("", st.replace("_", " "), None, None)
        relq = math.sqrt(sum(f["rel"] ** 2 for f in facs if f["rel"] is not None)) if facs else None
        M["formula"] = {"html": fm.get("html") or (latex_html(fm["latex"]) if fm.get("latex") else E(fm.get("text", ""))),
                        "latex": fm.get("latex", ""), "text": fm.get("text", "") or strip_tags(fm.get("html", "")),
                        "explain": fm.get("explain", ""), "rows": rows, "product": run if ok_all and facs else None,
                        "combine": combine, "compare": compare, "relq": relq}

    # ---- run, agent, open items, notes
    rc = []
    for c in cfg.get("run_commands", []):
        rc.append((c.get("label", ""), c["cmd"]) if isinstance(c, dict) else ("", str(c)))
    M["run_commands"] = rc
    M["agent"] = agent_info(cfg.get("agent"), repo, prot, links)
    M["open_items"] = open_items(cfg.get("open_items"), repo, prot)
    M["notes"] = cfg.get("notes", [])
    M["changed"] = what_changed(cfg, reader, M, repo, links)
    M["warnings"] = warnings
    M["_reader"] = reader
    return M


def build_steps(cfg, repo, prot, reader, links, use_snakemake, warnings):
    sp = cfg.get("steps", "auto")
    auto = sp == "auto" or isinstance(sp, dict)
    opts = sp if isinstance(sp, dict) else {}
    vars_ = cfg.get("vars", {})
    sfs = cfg.get("snakefiles") or ([cfg["snakefile"]] if cfg.get("snakefile") else [])
    targets, extra = cfg.get("targets", ["all"]), cfg.get("snakemake_args", [])
    parsed, order_all, per, note = {}, [], {}, ""
    for sf in sfs:
        rs = parse_snakefile(repo, sf, vars_)
        if not rs:
            warnings.append(f"Snakefile {sf} not found or has no rules.")
        for r in rs:
            parsed.setdefault(r.name, r)
        file_order = {r.name: r.order for r in rs}
        nodes, edges = [r.name for r in rs], []
        if use_snakemake:
            try:
                nodes, edges = ds.rule_graph(repo, sf, targets, extra)
                per.update(ds.summary(repo, sf, targets, extra))
            except (SystemExit, OSError, subprocess.TimeoutExpired) as exc:
                note = ("Snakemake could not be queried, so the rule order, outputs and scripts are read from the "
                        "Snakefile text and output status is not shown.")
                print(f"walkthrough: snakemake query failed for {sf}, using the Snakefile text: "
                      f"{str(exc).strip().splitlines()[0][:200] if str(exc).strip() else exc}", file=sys.stderr)
                nodes, edges = [r.name for r in rs], []
        else:
            note = "Rule order, outputs and scripts read from the Snakefile text (snakemake not queried)."
        order_all += [n for n in topo_order(nodes, edges, file_order) if n not in order_all]
    exclude = set(opts.get("exclude", ["all"]))
    titles, plotmap, gatemap = opts.get("titles", {}), opts.get("plots", {}), opts.get("gates", {})
    textmap = opts.get("text", {})
    if auto:
        specs = [{"rule": n, "title": titles.get(n), "plots": plotmap.get(n, []), "gates": gatemap.get(n),
                  "text": textmap.get(n, "")} for n in order_all if n not in exclude]
    else:
        specs = list(sp)
    claimed, steps = set(), []
    for i, s in enumerate(specs):
        rule = parsed.get(s.get("rule")) if s.get("rule") else None
        name = s.get("rule") or f"step{i + 1}"
        outs_st = per.get(name)
        if outs_st is None:
            outs_st = []
            pats = list(s.get("outputs", [])) + (rule.outputs if rule and not s.get("outputs") else [])
            for p in pats:
                if prot.match(p):
                    outs_st.append((p, "done"))
                    continue
                g = re.sub(r"\{[^{}]*\}", "*", p)
                hits = sorted(globmod.glob(str(repo / g)))[:500] if any(c in g for c in "*?[") else (
                    [str(repo / g)] if (repo / g).exists() else [])
                if hits:
                    outs_st += [(os.path.relpath(h, repo), "done") for h in hits]
                else:
                    outs_st.append((p, "missing" if use_snakemake else "planned"))
        status = rule_status(outs_st) if (outs_st and per.get(name) is not None) else ("" if not outs_st else
                 ("missing" if all(st == "missing" for _, st in outs_st) else ""))
        listed = [(p, st) for p, st in outs_st if not prot.match(p)]
        hidden_n = len(outs_st) - len(listed)
        # plots: image outputs of the rule, images inside directory outputs, then the configured globs
        plots = []
        for p, _ in listed:
            fp = repo / p
            if fp.suffix.lower() in IMG and fp.is_file():
                plots.append(p)
            elif fp.is_dir():
                plots += sorted(os.path.relpath(x, repo) for x in fp.rglob("*") if x.suffix.lower() in IMG)[:200]
        for g in s.get("plots", []) or []:
            plots += sorted(os.path.relpath(h, repo) for h in globmod.glob(str(repo / g))
                            if Path(h).suffix.lower() in IMG)
        nprot_plots = sum(1 for p in plots if prot.match(p)) + sum(
            1 for p, _ in outs_st if prot.match(p) and Path(p).suffix.lower() in IMG)
        plots = [p for p in dict.fromkeys(plots) if not prot.match(p) and p not in claimed]
        claimed.update(plots)
        code = []
        if rule:
            prot_rule = prot.match(rule.file)
            code.append({"label": f"{rule.file}, rule {rule.name}", "url": "" if prot_rule else links.file(rule.file, (rule.l0, rule.l1)),
                         "text": "" if prot_rule else rule.text, "meta": f"lines {rule.l0}–{rule.l1}",
                         "badge": links.state(rule.file), "open": True})
        maxl = cfg.get("max_code_lines", 400)
        for c in list(s.get("code", [])) + (rule.scripts if rule else []):
            if prot.match(c) or any(x["label"] == c for x in code):
                continue
            fp = repo / c
            txt = fp.read_text(errors="replace") if fp.is_file() else ""
            n = txt.count("\n") + (0 if txt.endswith("\n") or not txt else 1)
            code.append({"label": c, "url": links.file(c), "text": txt if 0 < n <= maxl else "",
                         "meta": f"{n} lines" if txt else "not found", "badge": links.state(c) if txt else "", "open": False})
        steps.append({"n": i + 1, "rule": s.get("rule"), "anchor": f"step-{re.sub(r'[^A-Za-z0-9_-]', '-', name)}",
                      "title": s.get("title") or name, "doc": (rule.doc if rule else ""), "text": s.get("text", ""),
                      "status": status, "outputs": listed, "hidden_n": hidden_n, "plots": plots,
                      "nprot_plots": nprot_plots, "code": code, "gates": gates_of(reader, s.get("gates"), repo)})
    on_page = {s["rule"]: s["anchor"] for s in steps if s.get("rule")}
    rules_all = [(r.name, r.doc, on_page.get(r.name, "")) for r in sorted(parsed.values(), key=lambda r: r.order)]
    return steps, rules_all, note


def agent_info(spec, repo, prot, links):
    if not spec:
        return None
    a = {"name": spec.get("name", ""), "ask": spec.get("ask", ""), "text": spec.get("text", ""),
         "file": spec.get("file", ""), "url": "", "front": {}, "body": ""}
    f = spec.get("file")
    if f and not prot.match(f) and (repo / f).is_file():
        raw = (repo / f).read_text()
        m = re.match(r"^---\n(.*?)\n---\n", raw, re.S)
        if m:
            for ln in m.group(1).splitlines():
                if ":" in ln and not ln.startswith(" "):
                    k, v = ln.split(":", 1)
                    a["front"][k.strip()] = v.strip()
            raw = raw[m.end():]
        a["body"] = raw
        a["url"] = links.file(f)
        a["name"] = a["name"] or a["front"].get("name", "")
    return a


def open_items(path, repo, prot):
    if not path or prot.match(path) or not (repo / path).is_file():
        return None
    text = (repo / path).read_text()
    mark = {"[x]": "done", "[X]": "done", "[~]": "running", "[?]": "needs the analyst", "[ ]": "open", "[-]": "dropped"}
    items = []
    for ln in text.splitlines():
        m = re.match(r"^\s*[-*]\s+(\[[ xX~?-]\])\s+(.*)", ln)
        if m:
            items.append((mark[m.group(1)], m.group(2)))
    return {"file": path, "items": items, "md": "" if items else text}


def what_changed(cfg, reader, M, repo, links):
    wc = cfg.get("what_changed")
    if not wc:
        return None
    prev = {k: wc[k] for k in ("git_ref", "previous_dir", "current_dir") if wc.get(k)}
    if not prev:
        return None
    specs = []
    if cfg.get("result"):
        r = cfg["result"]
        specs.append((r.get("label", r["key"]), r["file"], r["key"], r))
        for e in ([{"label": "error", "key": r["error_key"]}] if r.get("error_key") else []) + r.get("errors", []):
            specs.append((f"{r.get('label', r['key'])}: {e.get('label') or 'error'}", e.get("file", r["file"]), e["key"], {**r, **e}))
    for f in cfg.get("factors", []):
        specs.append((f.get("label", f["key"]), f["file"], f["key"], f))
        if f.get("error_key"):
            specs.append((f"{f.get('label', f['key'])}: error", f["file"], f["error_key"], f))
    for x in wc.get("extra", []):
        specs.append((x.get("label", x["key"]), x["file"], x["key"], x))
    rows, n_changed = [], 0
    for label, file, key, spec in specs:
        st, now = reader.get(file, key, spec)
        if st in ("blinded", "protected"):
            rows.append((label, st, st, "", False))
            continue
        pst, before = reader.get(file, key, spec, prev=prev)
        if st != "value" or pst != "value":
            rows.append((label, fmt_one(before, spec) if pst == "value" else pst.replace("_", " "),
                         fmt_one(now, spec) if st == "value" else st.replace("_", " "), "", False))
            continue
        if _num(now) and _num(before):
            d = now - before
            changed = d != 0
            delta = (f"{d:+.4g}" + (f" ({100 * d / before:+.3g} %)" if before else "")) if changed else "unchanged"
        else:
            changed = now != before
            delta = "changed" if changed else "unchanged"
        n_changed += changed
        rows.append((label, fmt_one(before, spec), fmt_one(now, spec), delta, changed))
    commits = []
    if wc.get("git_ref"):
        paths = wc.get("code_paths") or (cfg.get("snakefiles") or [cfg.get("snakefile", ".")])
        paths = [str(Path(p).parent) if Path(p).suffix or Path(p).name.lower() == "snakefile" else p for p in paths]
        rc, out = git(repo, "log", "--format=%H %s", "-n", "30", f"{wc['git_ref']}..HEAD", "--", *paths)
        if rc == 0:
            commits = [(ln.split(" ", 1)[0], ln.split(" ", 1)[1] if " " in ln else "", links.commit(ln.split(" ", 1)[0]))
                       for ln in out.strip().splitlines() if ln.strip()]
    against = f"git {wc['git_ref']}" if wc.get("git_ref") else wc.get("previous_dir")
    return {"label": wc.get("label", "What changed in this run?"), "against": against, "rows": rows,
            "n_changed": n_changed, "commits": commits, "note": wc.get("note", "")}


# ====================================================================== HTML
CSS = """
:root{--ink:#1b2733;--muted:#566573;--line:#dde3ea;--bg:#f6f8fa;--card:#fff;--accent:#124d7c;--link:#0b63c5;--ok:#1e7d43;--okbg:#eaf7ef;
--warnbg:#fff8e6;--mono:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}
*{box-sizing:border-box}html{scroll-behavior:smooth;scroll-padding-top:1rem}
body{font-family:system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;margin:0;color:var(--ink);background:var(--bg);line-height:1.5}
a{color:var(--link)}
.top{background:var(--card);border-bottom:1px solid var(--line);padding:.8rem 1.5rem;display:flex;gap:1rem;align-items:center;flex-wrap:wrap}
.top .site{font-weight:600;color:var(--muted)}.top .sp{flex:1}
.layout{display:grid;grid-template-columns:15rem minmax(0,1fr);gap:2rem;max-width:86rem;margin:0 auto;padding:1.2rem 1.5rem 4rem}
.toc{position:sticky;top:1rem;align-self:start;max-height:calc(100vh - 2rem);overflow:auto;font-size:.88rem}
.toc h2{font-size:.72rem;letter-spacing:.08em;text-transform:uppercase;color:var(--muted);margin:1rem 0 .3rem}
.toc a{display:block;padding:.2rem .6rem;color:var(--ink);text-decoration:none;border-left:3px solid transparent;border-radius:0 6px 6px 0}
.toc a:hover{background:#e9eef4}.toc .n{display:inline-block;min-width:1.6rem;color:var(--muted)}
main{min-width:0}main>h1{font-size:1.55rem;line-height:1.25;margin:.2rem 0 .3rem}.lead{color:var(--muted);margin:0 0 1rem;max-width:56rem}
section{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:1.1rem 1.4rem 1.3rem;margin:1.2rem 0}
section>h2{font-size:1.2rem;margin:0 0 .6rem;color:var(--accent);display:flex;align-items:baseline;gap:.6rem;flex-wrap:wrap}
.step{font-size:.72rem;letter-spacing:.06em;text-transform:uppercase;background:var(--accent);color:#fff;border-radius:999px;padding:.12rem .6rem;font-weight:600}
h3{font-size:1.02rem;margin:1.2rem 0 .4rem}h4{font-size:.92rem;margin:0 0 .3rem;color:var(--muted)}p,li{max-width:62rem}
code{font-family:var(--mono);font-size:.88em;overflow-wrap:anywhere;background:#eef1f4;padding:.05em .3em;border-radius:4px}
pre{font-family:var(--mono);font-size:.82rem;line-height:1.45;background:#f3f5f8;border:1px solid var(--line);border-radius:8px;padding:.7rem .9rem;overflow-x:auto;margin:.6rem 0}
pre.cmd{background:#17212b;color:#e6edf3;border-color:#17212b;white-space:pre-wrap}
.tw{overflow-x:auto;margin:.6rem 0}table{border-collapse:collapse;font-size:.88rem}
th,td{border-bottom:1px solid var(--line);padding:.38rem .7rem;text-align:left;vertical-align:top}th{background:#f1f4f8}
td.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}tr.total td{border-top:2px solid var(--ink);font-weight:600}
.muted{color:var(--muted);font-size:.9rem}
.hero{display:grid;grid-template-columns:minmax(0,1.05fr) minmax(0,1fr);gap:1rem;margin:1rem 0}.hero>div{border-radius:12px;padding:1rem 1.3rem}
.result{background:var(--okbg);border:2px solid #2e9d5b}.result .big{font-size:1.4rem;font-weight:650;margin:.3rem 0;line-height:1.3}
.pill{display:inline-block;border-radius:999px;padding:.1rem .65rem;font-size:.82rem;background:#fff;border:1px solid var(--line);margin:.15rem .3rem 0 0}
.run{background:#eef6ff;border:2px solid #2b83c6}.run h2{margin:0 0 .4rem;font-size:1.02rem;color:var(--accent)}
.note{background:var(--warnbg);border-left:4px solid #e0a100;padding:.55rem .9rem;margin:.8rem 0;border-radius:0 8px 8px 0}
.blind{background:#f3e5f5;border-left:4px solid #6a1b9a;padding:.55rem .9rem;margin:.8rem 0;border-radius:0 8px 8px 0}
.badge{display:inline-block;font-size:.72rem;border-radius:999px;padding:.05rem .55rem;font-weight:600;color:#fff;vertical-align:middle}
.badge.warn{background:var(--warnbg);color:#9a6700;border:1px solid #e9c46a}
.frac{display:inline-flex;flex-direction:column;vertical-align:middle;text-align:center;margin:0 .15em}.frac>span:first-child{border-bottom:1px solid currentColor;padding:0 .2em}
.formula{font-size:1.15rem;background:#f3f6fa;border-radius:10px;padding:.7rem 1rem;overflow-x:auto}
.eq{display:flex;flex-wrap:wrap;gap:.5rem;margin:1rem 0 .4rem;align-items:stretch}.op{align-self:center;font-size:1.4rem;color:var(--muted)}
a.card{flex:1 1 10rem;min-width:10rem;display:flex;flex-direction:column;gap:.2rem;text-decoration:none;color:var(--ink);border:1px solid var(--line);
border-top:5px solid var(--accent);background:#f4f8fc;border-radius:10px;padding:.6rem .8rem}
a.card.k-fit{border-top-color:#1f6fb2;background:#eaf3fb}a.card.k-sim{border-top-color:#6741b8;background:#f1ecfb}
a.card.k-ext{border-top-color:#a25d00;background:#fdf4e3}.kind{font-size:.68rem;letter-spacing:.07em;text-transform:uppercase;font-weight:700;color:var(--muted)}
a.card:hover{box-shadow:0 6px 18px rgba(20,40,70,.16)}a.card.res{border-top-color:var(--ok);background:var(--okbg);flex:1 1 100%}
.card .sym{font-weight:600}.card .val{font-size:1.1rem;font-weight:650;font-variant-numeric:tabular-nums}.card .how{font-size:.8rem;color:var(--muted)}
.grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(22rem,1fr));gap:.9rem;margin:.8rem 0}
figure{margin:0;border:1px solid var(--line);border-radius:10px;overflow:hidden;background:#fff}figure img{display:block;width:100%;height:auto;cursor:zoom-in}
figcaption{font-size:.82rem;color:var(--muted);padding:.4rem .7rem;border-top:1px solid var(--line);background:#fafbfc;overflow-wrap:anywhere}
details.code{border:1px solid var(--line);border-radius:8px;margin:.45rem 0;background:#fff}
details.code>summary{cursor:pointer;padding:.45rem .8rem;font-size:.88rem;background:#f6f8fa;border-radius:8px;display:flex;gap:.7rem;flex-wrap:wrap;align-items:center}
details.code .fn{font-family:var(--mono);font-weight:600;overflow-wrap:anywhere}details.code .gl{margin-left:auto;font-size:.82rem}
details.code pre{margin:0;border:0;border-radius:0 0 8px 8px;max-height:30rem;overflow:auto;background:#fbfcfd}
.outs{font-size:.84rem;color:var(--muted);columns:2 26rem;margin:.3rem 0}
details.changed{display:inline-block}details.changed>summary{list-style:none;cursor:pointer;background:var(--accent);color:#fff;border-radius:999px;padding:.35rem .9rem;font-weight:600;font-size:.9rem}
details.changed>summary::-webkit-details-marker{display:none}
details.changed[open]>.panel{position:absolute;right:1.5rem;z-index:30;background:#fff;border:1px solid var(--line);border-radius:12px;box-shadow:0 12px 32px rgba(20,40,70,.22);padding:1rem 1.2rem;max-width:52rem;max-height:75vh;overflow:auto}
tr.chg td{background:#fff8e6}
footer{color:var(--muted);font-size:.84rem;margin-top:1.5rem}
#lb{position:fixed;inset:0;background:rgba(10,16,24,.88);display:none;align-items:center;justify-content:center;z-index:50;cursor:zoom-out;padding:1.5rem;flex-direction:column;gap:.6rem}
#lb.on{display:flex}#lb img{max-width:100%;max-height:calc(100% - 4rem);background:#fff;border-radius:6px}#lb span{color:#dfe7ef;font-size:.9rem}
@media (max-width:1000px){.layout{grid-template-columns:minmax(0,1fr)}.toc{display:none}.hero{grid-template-columns:minmax(0,1fr)}}
@media print{.toc,#lb{display:none}.layout{display:block}}
"""

JS = """(function(){var lb=document.getElementById('lb');if(!lb)return;var im=lb.querySelector('img'),cap=lb.querySelector('span');
var zs=Array.prototype.slice.call(document.querySelectorAll('a.zoom')),cur=-1;
function show(i){cur=(i+zs.length)%zs.length;im.src=zs[cur].href;cap.textContent=zs[cur].dataset.cap||'';lb.classList.add('on');}
zs.forEach(function(a,i){a.addEventListener('click',function(e){e.preventDefault();show(i);});});
function close(){lb.classList.remove('on');im.removeAttribute('src');}lb.addEventListener('click',close);
document.addEventListener('keydown',function(e){if(e.key==='Escape')close();else if(lb.classList.contains('on')&&e.key==='ArrowRight')show(cur+1);
else if(lb.classList.contains('on')&&e.key==='ArrowLeft')show(cur-1);});})();"""


KIND = {"fit": "fit to data", "sim": "simulation", "ext": "other measurement", "": ""}


def badge(st):
    return f"<span class='badge' style='background:{STATUS.get(st, '#66788a')}'>{E(st)}</span>" if st else ""


def code_block(c):
    st = {"new": "not committed when this page was built", "modified": "changed after the build commit"}.get(c.get("badge"), "")
    head = (f"<summary><span class='fn'>{E(c['label'])}</span><span class='muted'>{E(c['meta'])}</span>"
            + (f"<span class='badge warn'>{st}</span>" if st else "")
            + (f"<a class='gl' href='{E(c['url'])}'>open in the repository ↗</a>" if c["url"] else "") + "</summary>")
    if not c["text"]:
        return (f"<p class='muted'><code>{E(c['label'])}</code> ({E(c['meta'])})"
                + (f" · <a href='{E(c['url'])}'>open in the repository ↗</a>" if c["url"] else "") + "</p>")
    return f"<details class='code'{' open' if c.get('open') else ''}>{head}<pre>{E(c['text'])}</pre></details>"


def cite_html(cites):
    return "".join(f"<sup><a href='#cite-{E(c)}'>[{n}]</a></sup>" for c, n in cites if n)


def render_html(M, out: Path, repo: Path, nav=""):
    out.mkdir(parents=True, exist_ok=True)
    H = []
    w = H.append
    res, facs, fm = M.get("result"), M["factors"], M.get("formula")
    ch = M.get("changed")
    w("<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
      f"<meta name='build-commit' content='{E(M['commit'])}'><title>{E(M['title'])}</title><style>{CSS}</style></head><body>")
    w(f"<div class='top'><span class='site'>{E(M['subtitle'] or 'Pipeline walkthrough')}</span>{nav}<span class='sp'></span>")
    if ch:
        rows = "".join(f"<tr class='{'chg' if c else ''}'><td>{E(l)}</td><td class='num'>{E(a)}</td><td class='num'>{E(b)}</td>"
                       f"<td class='num'>{E(d)}</td></tr>" for l, a, b, d, c in ch["rows"])
        cm = "".join(f"<li>" + (f"<a href='{E(u)}'><code>{E(h[:8])}</code></a>" if u else f"<code>{E(h[:8])}</code>")
                     + f" {E(s)}</li>" for h, s, u in ch["commits"])
        w(f"<details class='changed' id='what-changed'><summary>{E(ch['label'])} ({ch['n_changed']})</summary><div class='panel'>"
          f"<h3 style='margin-top:0'>{E(ch['label'])}</h3><p class='muted'>Values of this run against <code>{E(str(ch['against']))}</code>, "
          "read from the same output files and keys.</p>"
          f"<div class='tw'><table><tr><th>quantity</th><th>before</th><th>now</th><th>change</th></tr>{rows}</table></div>"
          + (f"<h4>Commits since then</h4><ul>{cm}</ul>" if cm else "")
          + (f"<div class='md'>{md_block(ch['note'])}</div>" if ch["note"] else "") + "</div></details>")
    w("</div><div class='layout'><nav class='toc' aria-label='On this page'><h2>Result</h2><a href='#top'>Result and how to run</a>")
    if facs:
        w("<a href='#factors'>Where each factor comes from</a>")
    if fm:
        w("<a href='#formula'>From the factors to the result</a>")
    if M["about"]:
        w("<a href='#about'>About</a>")
    if M["steps"]:
        w("<h2>Pipeline steps</h2>" + "".join(f"<a href='#{s['anchor']}'><span class='n'>{s['n']}</span>{E(s['title'])}</a>"
                                              for s in M["steps"]))
    w("<h2>More</h2><a href='#rules'>Snakemake rules</a>" + ("<a href='#agent'>The agent</a>" if M["agent"] else "")
      + ("<a href='#open-items'>Open items</a>" if M["open_items"] else "") + ("<a href='#notes'>Notes and limitations</a>" if M["notes"] else "")
      + ("<a href='#citations'>Citations</a>" if M["citations"] else "") + "</nav><main>")
    # ---- result header
    w(f"<h1 id='top'>{E(M['title'])}</h1>")
    for msg in M["warnings"]:
        w(f"<div class='note'><strong>Check:</strong> {E(msg)}</div>")
    if M["blind"]:
        w(f"<div class='blind'><strong>Blinded.</strong> {E(M['blind_text'])} Blinded values are not read by the builder.</div>")
    w("<div class='hero'>")
    if res:
        parts = "".join(f"<span class='pill' title='{E(n)}'>{E(l)} ± {E(t)}</span>" for l, t, n in res["parts"])
        info = " · ".join(f"{E(l)}: <code>{E(v)}</code>" for l, v in M["run_info"])
        w(f"<div class='result'><strong>Result of this run</strong><div class='big'>{E(res['label'])} = {E(res['text'])} {E(res['unit'])}</div>"
          f"<div>{parts}</div><p class='muted' style='margin:.5rem 0 0'>Read from "
          + (f"<a href='{E(res['url'])}'><code>{E(res['file'])}</code></a>" if res["url"] else f"<code>{E(res['file'] if res['state'] != 'protected' else '(protected)')}</code>")
          + (f". {info}" if info else "") + (f". {md_inline(res['note'].rstrip('.'))}" if res["note"] else "")
          + ". <a href='#formula'>How it is built ↓</a></p></div>")
    if M["run_commands"] or M["agent"]:
        w("<div class='run'><h2>Run it from start to finish</h2>")
        for label, cmd in M["run_commands"]:
            w((f"<p>{md_inline(label)}</p>" if label else "") + f"<pre class='cmd'>{E(cmd)}</pre>")
        a = M["agent"]
        if a:
            w(f"<p><strong>With the agent</strong> <a href='#agent'><code>{E(a['name'])}</code></a>"
              + (f": ask <em>“{E(a['ask'])}”</em>" if a["ask"] else "") + ". It runs the same Snakefile and validates every step.</p>")
        w("</div>")
    w("</div>")
    w(f"<p class='muted'>Built {E(M['built'])}"
      + (f" from commit <a href='{E(M['commit_url'])}'><code>{E(M['commit'])}</code></a>" if M["commit_url"] else
         f" from commit <code>{E(M['commit'])}</code>" if M["commit"] else "")
      + (f", branch <code>{E(M['branch'])}</code>" if M["repo_url"] else "")
      + " by walkthrough.py (no AI in the loop). Every number is read from the output files of the run.</p>")
    # ---- factors
    if facs:
        w("<section id='factors'><h2>Where each factor comes from</h2><p>Each factor of the result, with its value, its "
          "uncertainty and the output file it is read from. Click a factor's step for the plots and the code that made it.</p>")
        w("<div class='tw'><table><tr><th>factor</th><th class='num'>value</th><th class='num'>rel. unc.</th><th>read from</th><th>source</th><th>step</th></tr>")
        for f in facs:
            src = (f"<a href='{E(f['url'])}'><code>{E(f['file'])}</code></a>" if f["url"] else f"<code>{E(f['file'])}</code>")
            w(f"<tr><td>{f['symbol']}</td><td class='num'>{E(f['text'])}</td><td class='num'>"
              + (f"{f['rel']:.2f} %" if f["rel"] is not None else "") + f"</td><td>{src}</td><td>{md_inline(f['note'])}{cite_html(f['cites'])}</td>"
              f"<td>" + (f"<a href='{E(f['step'] if f['step'].startswith('#') else '#' + f['step'])}'>details ↓</a>" if f["step"] else "") + "</td></tr>")
        w("</table></div></section>")
    # ---- formula
    if fm:
        w("<section id='formula'><h2>From the factors to the result</h2>")
        if fm["html"]:
            w(f"<div class='formula'>{fm['html']}</div>")
        if fm["explain"]:
            w(md_block(fm["explain"]))
        if facs and fm["combine"] == "product":
            w("<div class='eq'>")
            for i, f in enumerate(facs):
                op = "÷" if f["power"] == -1 else "×"
                if i or f["power"] == -1:
                    w(f"<span class='op'>{op}</span>")
                pw = f"<sup>{f['power']}</sup>" if f["power"] not in (1, -1) else ""
                kn = KIND.get(f["kind"], f["kind"])
                w(f"<a class='card k-{E(f['kind'])}' href='{E(f['step'] if f['step'].startswith('#') else ('#' + f['step'] if f['step'] else '#factors'))}'>"
                  + (f"<span class='kind'>{E(kn)}</span>" if kn else "") + f"<span class='sym'>{f['symbol']}{pw}</span><span class='val'>{E(f['text'])}</span>"
                  f"<span class='how'>{md_inline(f['note'])}</span></a>")
            if fm["product"] is not None:
                w(f"</div><div class='eq'><span class='op'>=</span><a class='card res' href='#top'><span class='kind'>result</span>"
                  f"<span class='sym'>product of the factors</span><span class='val'>{fmt_pm(fm['product'], [], {})}</span>"
                  "<span class='how'>Compared below with the pipeline's own result.</span></a>")
            w("</div>")
            w("<h3>The multiplication, line by line</h3><div class='tw'><table><tr><th>factor</th><th class='num'>value</th>"
              "<th>enters as</th><th class='num'>running product</th><th class='num'>rel. unc.</th></tr>")
            for f, run in fm["rows"]:
                ent = {1: "×", -1: "÷"}.get(f["power"], f"^{f['power']}")
                w(f"<tr><td>{f['symbol']}</td><td class='num'>{E(f['text'])}</td><td>{ent}</td><td class='num'>{run}</td>"
                  f"<td class='num'>" + (f"{f['rel']:.2f} %" if f["rel"] is not None else "") + "</td></tr>")
            cmp_ = fm["compare"]
            tot = (f"{fm['product']:.4e}" if fm["product"] is not None else "—")
            w(f"<tr class='total'><td>product</td><td></td><td></td><td class='num'>{tot}</td><td class='num'>"
              + (f"{fm['relq']:.2f} % (factors in quadrature)" if fm["relq"] else "") + "</td></tr></table></div>")
            if cmp_ and cmp_[2] is not None:
                w(("<p class='muted'>" if cmp_[2] else "<div class='note'>") + f"The product {cmp_[0]} and the pipeline's own result "
                  f"{cmp_[1]} " + ("agree." if cmp_[2] else f"differ by {100 * cmp_[3]:+.3g} %.") + ("</p>" if cmp_[2] else "</div>"))
            w("<p class='muted'>The quadrature sum treats the factors as independent; the pipeline's own uncertainty "
              "budget (in its outputs) is the reference.</p>")
        w("</section>")
    if M["about"]:
        w(f"<section id='about'><h2>About</h2>{md_block(M['about'])}</section>")
    # ---- steps
    if M["sm_note"]:
        w(f"<p class='muted'>{E(M['sm_note'])}</p>")
    shown = 0
    for s in M["steps"]:
        w(f"<section id='{s['anchor']}'><h2><span class='step'>Step {s['n']}</span>{E(s['title'])}{badge(s['status'])}</h2>")
        if s["rule"] and s["title"] != s["rule"]:
            w(f"<p class='muted'>Snakemake rule <code>{E(s['rule'])}</code></p>")
        if s["doc"]:
            w(f"<p>{md_inline(s['doc'])}</p>")
        if s["text"]:
            w(md_block(s["text"]))
        if s["gates"]:
            w("<h4>Gates</h4><div class='tw'><table>" + "".join(f"<tr><td>{badge(st)}</td><td>{E(n)}</td><td class='muted'>{E(d)}</td></tr>"
                                                               for n, st, d in s["gates"]) + "</table></div>")
        if s["plots"]:
            figs = []
            for p in s["plots"]:
                shown += 1
                dst = out / "plots" / f"{s['n']:02d}-{re.sub(r'[^A-Za-z0-9_.-]', '_', s['rule'] or 'step')}" / p.replace("/", "__")
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(repo / p, dst)
                rel = dst.relative_to(out).as_posix()
                figs.append(f"<figure><a class='zoom' href='{E(rel)}' data-cap='{E(p)}'><img loading='lazy' src='{E(rel)}' alt='{E(Path(p).name)}'></a>"
                            f"<figcaption>{E(p)}</figcaption></figure>")
            w("<h4>Plots</h4><div class='grid'>" + "".join(figs) + "</div>")
        if s["nprot_plots"]:
            w(f"<p class='muted'>{s['nprot_plots']} plot(s) protected, not shown.</p>")
        if s["outputs"] or s["hidden_n"]:
            items = "".join(f"<li><code>{E(p)}</code> " + (f"<span style='color:{STATUS.get(st)}'>{E(st)}</span>" if st else "") + "</li>"
                            for p, st in s["outputs"][:40])
            more = f"<li>… {len(s['outputs']) - 40} more</li>" if len(s["outputs"]) > 40 else ""
            hid = f"<li><em>{s['hidden_n']} protected output(s), not listed</em></li>" if s["hidden_n"] else ""
            w(f"<details><summary class='muted'>Outputs ({len(s['outputs'])})</summary><ul class='outs'>{items}{more}{hid}</ul></details>")
        if s["code"]:
            w("<h4>Code</h4>" + "".join(code_block(c) for c in s["code"]))
        w("</section>")
    # ---- rules
    w("<section id='rules'><h2>Pipeline: the Snakemake rules</h2><p>Read from the Snakefile(s), in file order.</p><div class='tw'><table>"
      "<tr><th>rule</th><th>what it does</th><th>on this page</th></tr>"
      + "".join(f"<tr><td><code>{E(n)}</code></td><td>{md_inline(d)}</td><td>" + (f"<a href='#{a}'>step ↑</a>" if a else "") + "</td></tr>"
                for n, d, a in M["rules"]) + "</table></div></section>")
    a = M["agent"]
    if a:
        w(f"<section id='agent'><h2>The agent: <code>{E(a['name'])}</code></h2>")
        if a["text"]:
            w(md_block(a["text"]))
        if a["front"]:
            w("<div class='tw'><table>" + "".join(f"<tr><th>{E(k)}</th><td>{E(v)}</td></tr>" for k, v in a["front"].items()
                                                  if k in ("name", "description", "tools")) + "</table></div>")
        if a["body"]:
            w(f"<div class='md'>{md_block(a['body'])}</div>")
        if a["file"]:
            w(f"<p class='muted'>Definition file: " + (f"<a href='{E(a['url'])}'><code>{E(a['file'])}</code></a>" if a["url"] else f"<code>{E(a['file'])}</code>") + "</p>")
        w("</section>")
    oi = M["open_items"]
    if oi:
        w("<section id='open-items'><h2>Open items</h2>")
        if oi["items"]:
            w("<div class='tw'><table><tr><th>status</th><th>item</th></tr>" + "".join(
                f"<tr><td>{badge(st)}</td><td>{md_inline(t)}</td></tr>" for st, t in oi["items"]) + "</table></div>")
        else:
            w(md_block(oi["md"]))
        w(f"<p class='muted'>From <code>{E(oi['file'])}</code>.</p></section>")
    if M["notes"]:
        w("<section id='notes'><h2>Notes and known limitations</h2><ul>" + "".join(f"<li>{md_inline(n)}</li>" for n in M["notes"]) + "</ul></section>")
    if M["citations"]:
        w("<section id='citations'><h2>Citations</h2><ol>" + "".join(
            f"<li id='cite-{E(c['id'])}'>{md_inline(c['text'])}" + (f" <a href='{E(c['url'])}'>{E(c['url'])}</a>" if c["url"] else "") + "</li>"
            for c in M["citations"]) + "</ol></section>")
    w(f"<footer>Generated by walkthrough.py (DALI skill pipeline-walkthrough); {shown} plots shown in pipeline order.</footer>")
    w("</main></div><div id='lb' role='dialog' aria-label='Enlarged plot'><img alt=''><span></span></div>"
      f"<script>{JS}</script></body></html>")
    (out / "index.html").write_text("\n".join(H) + "\n")
    return out / "index.html"


# ====================================================================== markdown
def _mc(s):
    return strip_tags(str(s)).replace("|", "\\|").replace("\n", " ")


def render_markdown(M, out: Path, repo: Path, name="README.md", nav=""):
    out.mkdir(parents=True, exist_ok=True)
    md = [f"# {M['title']}", ""]
    if nav:
        md += [nav, ""]
    md += [f"_Built {M['built']} from commit `{M['commit']}` by walkthrough.py (no AI in the loop). "
           "Every number is read from the output files of the run._", ""]
    for msg in M["warnings"]:
        md += [f"> **Check:** {msg}", ""]
    if M["blind"]:
        md += [f"> **Blinded.** {M['blind_text']}", ""]
    res = M.get("result")
    if res:
        md += ["## Result", "", f"**{_mc(res['label'])} = {res['text']} {res['unit']}".rstrip() + "**", ""]
        if res["parts"]:
            md += [" · ".join(f"{l} ± {t}" for l, t, _ in res["parts"]), ""]
        md += [f"Read from `{res['file'] if res['state'] != 'protected' else '(protected)'}`."
               + "".join(f" {l}: `{v}`." for l, v in M["run_info"]), ""]
    ch = M.get("changed")
    if ch:
        md += [f"<details><summary>{ch['label']} ({ch['n_changed']})</summary>", "",
               f"Against `{ch['against']}`.", "", "| quantity | before | now | change |", "|---|---|---|---|"]
        md += [f"| {_mc(l)} | {_mc(a)} | {_mc(b)} | {_mc(d)} |" for l, a, b, d, _ in ch["rows"]]
        md += [""] + [f"- `{h[:8]}` {s}" for h, s, _ in ch["commits"]] + ["", "</details>", ""]
    if M["run_commands"]:
        md += ["## Run it from start to finish", ""]
        for label, cmd in M["run_commands"]:
            md += ([label, ""] if label else []) + ["```bash", cmd, "```", ""]
        if M["agent"]:
            md += [f"With the agent `{M['agent']['name']}`" + (f": ask “{M['agent']['ask']}”." if M["agent"]["ask"] else "."), ""]
    if M["factors"]:
        md += ["## Where each factor comes from", "", "| factor | value | rel. unc. | read from | source |", "|---|---|---|---|---|"]
        for f in M["factors"]:
            c = "".join(f" [{n}]" for _, n in f["cites"] if n)
            md.append(f"| {_mc(f['label'])} | {_mc(f['text'])} | {'' if f['rel'] is None else format(f['rel'], '.2f') + ' %'} | "
                      f"`{_mc(f['file'])}` | {_mc(f['note'])}{c} |")
        md.append("")
    fm = M.get("formula")
    if fm:
        md += ["## From the factors to the result", ""]
        if fm["latex"]:
            md += ["$$", fm["latex"], "$$", ""]
        elif fm["text"]:
            md += [f"`{fm['text']}`", ""]
        if fm["explain"]:
            md += [fm["explain"], ""]
        if M["factors"] and fm["combine"] == "product":
            md += ["| factor | value | enters as | running product |", "|---|---|---|---|"]
            md += [f"| {_mc(f['label'])} | {_mc(f['text'])} | {({1: '×', -1: '÷'}).get(f['power'], f['power'])} | {r} |"
                   for f, r in fm["rows"]]
            if fm["product"] is not None:
                md.append(f"| **product** | | | **{fm['product']:.4e}** |")
            md.append("")
            if fm["compare"] and fm["compare"][2] is not None:
                md += [f"The product {fm['compare'][0]} and the pipeline's own result {fm['compare'][1]} "
                       + ("agree." if fm["compare"][2] else f"differ by {100 * fm['compare'][3]:+.3g} %."), ""]
    if M["about"]:
        md += ["## About", "", M["about"], ""]
    if M["sm_note"]:
        md += [f"_{M['sm_note']}_", ""]
    for s in M["steps"]:
        md += [f"## Step {s['n']}: {s['title']}" + (f" ({s['status']})" if s["status"] else ""), ""]
        if s["rule"] and s["title"] != s["rule"]:
            md += [f"Snakemake rule `{s['rule']}`.", ""]
        if s["doc"]:
            md += [s["doc"], ""]
        if s["text"]:
            md += [s["text"], ""]
        if s["gates"]:
            md += ["| gate | status | detail |", "|---|---|---|"] + [f"| {_mc(n)} | {st} | {_mc(d)} |" for n, st, d in s["gates"]] + [""]
        for p in s["plots"]:
            rel = Path(os.path.relpath(repo / p, out.resolve())).as_posix()
            md += [f"![{Path(p).name}]({rel})", ""]
        if s["nprot_plots"]:
            md += [f"_{s['nprot_plots']} plot(s) protected, not shown._", ""]
        if s["outputs"] or s["hidden_n"]:
            md += [f"- `{p}`" + (f": {st}" if st else "") for p, st in s["outputs"][:40]]
            if s["hidden_n"]:
                md.append(f"- _{s['hidden_n']} protected output(s), not listed_")
            md.append("")
        for c in s["code"]:
            md.append(f"- code: [`{c['label']}`]({c['url']})" if c["url"] else f"- code: `{c['label']}`")
        if s["code"]:
            md.append("")
    md += ["## Pipeline: the Snakemake rules", "", "| rule | what it does |", "|---|---|"]
    md += [f"| `{n}` | {_mc(d)} |" for n, d, _ in M["rules"]] + [""]
    a = M["agent"]
    if a:
        md += [f"## The agent: `{a['name']}`", ""] + ([a["text"], ""] if a["text"] else []) \
            + ([a["front"].get("description", ""), ""] if a["front"] else []) + ([f"Definition: `{a['file']}`", ""] if a["file"] else [])
    oi = M["open_items"]
    if oi:
        md += ["## Open items", ""] + ([f"- **{st}**: {t}" for st, t in oi["items"]] if oi["items"] else [oi["md"]]) + [""]
    if M["notes"]:
        md += ["## Notes and known limitations", ""] + [f"- {n}" for n in M["notes"]] + [""]
    if M["citations"]:
        md += ["## Citations", ""] + [f"{c['n']}. {c['text']}" + (f" <{c['url']}>" if c["url"] else "") for c in M["citations"]] + [""]
    (out / name).write_text("\n".join(md) + "\n")
    return out / name


# ====================================================================== driver
def build(cfg, repo: Path, out: Path, fmt="html", use_snakemake=True, only=None):
    """Build the page(s). Returns the written files. Prints no result values."""
    repo = repo.resolve()
    slices = cfg.get("slices") or []
    if not slices:
        M = collect(cfg, repo, use_snakemake)
        return [render_markdown(M, out, repo) if fmt == "markdown" else render_html(M, out, repo)]
    written, rows = [], []
    for sl in slices:
        sid = str(sl["id"])
        if only and sid != only:
            continue
        mapping = {"slice": sid, **{k: v for k, v in (sl.get("vars") or {}).items()}}
        c = substitute(copy.deepcopy({k: v for k, v in cfg.items() if k != "slices"}), mapping)
        c["vars"] = {**c.get("vars", {}), **mapping}
        for k in ("title", "subtitle", "snakemake_args", "targets", "blinding"):
            if k in sl:
                c[k] = substitute(sl[k], mapping) if k != "blinding" else {**c.get("blinding", {}), **sl[k]}
        if "blind" in sl:
            c["blinding"] = {**c.get("blinding", {}), "blind": bool(sl["blind"])}
        M = collect(c, repo, use_snakemake)
        label = sl.get("label", sid)
        if fmt == "markdown":
            written.append(render_markdown(M, out, repo, name=f"{sid}.md", nav="[All slices](README.md)"))
        else:
            written.append(render_html(M, out / sid, repo, nav="<a href='../index.html'>all slices</a>"))
        r = M.get("result")
        rows.append((sid, label, (r["label"] + " = " + r["text"] + " " + r["unit"]) if r else "", M["blind"]))
    if only:
        return written
    if fmt == "markdown":
        idx = [f"# {cfg['title']}", "", "| slice | result | blind |", "|---|---|---|"] + [
            f"| [{l}]({s}.md) | {_mc(t)} | {'yes' if b else 'no'} |" for s, l, t, b in rows]
        (out / "README.md").write_text("\n".join(idx) + "\n")
        return [out / "README.md"] + written
    body = "".join(f"<tr><td><a href='{E(s)}/index.html'>{E(l)}</a></td><td>{E(t)}</td><td>{'yes' if b else 'no'}</td></tr>"
                   for s, l, t, b in rows)
    (out / "index.html").write_text(
        f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><title>{E(cfg['title'])}</title><style>{CSS}</style></head>"
        f"<body><div class='layout' style='display:block;max-width:60rem'><main><h1>{E(cfg['title'])}</h1>"
        f"<p class='lead'>{E(cfg.get('subtitle', ''))}</p><section><h2>Slices</h2><div class='tw'><table>"
        f"<tr><th>slice</th><th>result</th><th>blind</th></tr>{body}</table></div></section></main></div></body></html>\n")
    return [out / "index.html"] + written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--repo", type=Path, default=Path("."))
    ap.add_argument("--format", choices=("html", "markdown"), default="html")
    ap.add_argument("--snakemake", metavar="CMD", help="snakemake to query (default: `snakemake` on PATH, else python3 -m snakemake)")
    ap.add_argument("--no-snakemake", action="store_true", help="read rule order and outputs from the Snakefile text only")
    ap.add_argument("--slice", help="build only this slice")
    a = ap.parse_args(argv)
    ds.set_snakemake(a.snakemake)
    cfg = load_config(a.config)
    for p in build(cfg, a.repo, a.out, a.format, not a.no_snakemake, a.slice):
        print(f"wrote {p}")   # never prints result values


if __name__ == "__main__":
    main()
