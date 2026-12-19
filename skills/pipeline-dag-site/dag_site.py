#!/usr/bin/env python3
"""dag_site.py: build a tabbed, clickable pipeline-DAG website from Snakemake workflows (DALI skill
pipeline-dag-site).

One tab per configuration (for example one per data-taking year plus a combination). Each tab shows:
  - the rule graph of its Snakefile as an inline SVG; every box links to a card for that rule, and is
    coloured by status (done / stale / missing / planned), read from `snakemake --summary`;
  - one card per rule: the rule's docstring, its outputs with their status, and its plots inline;
  - a results table read from JSON outputs. Values named in `blinding.hidden_keys` are NEVER READ for a
    blind tab: the page shows "blinded" and the value does not pass through this script;
  - optionally an embedded, hand-written page (an existing report for that tab);
  - the blinding status and the unblinding conditions (trigger + preconditions).

The script is meant to run as a step of the pipeline itself (no AI in the loop), so that results of a
blind analysis go from the outputs into the page without an agent seeing them.

usage: dag_site.py --config site.yaml --out DIR [--repo ROOT] [--format html|markdown] [--snakemake CMD]
  --format html      (default) DIR/index.html, one tab per configuration (needs graphviz `dot`)
  --format markdown  DIR/README.md + DIR/<tab>.md: a Mermaid DAG, a results table, one section per
                     rule with its outputs and its plots linked by relative path into the repository
                     (images are not copied). Same blinding rule: hidden values are never read.
  --snakemake CMD    the snakemake to query (default: `snakemake` on PATH, else `python3 -m snakemake`);
                     use the same one that runs the pipeline.
Protected files: paths matched by <repo>/.dali/membrane/protected-results.txt (glob:, year:, run:,
except:) or listed under `protected_files:` in site.yaml are never listed, linked, copied or opened.
Config format: see SKILL.md next to this file (and the example in example_site.yaml).
Needs: python3 with PyYAML, snakemake 7 or 8; graphviz `dot` for html only.
"""
from __future__ import annotations

import argparse
import datetime as dt
import fnmatch
import html
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

try:
    import yaml
except ImportError:  # only main() needs it; pipeline-walkthrough imports this module without PyYAML
    yaml = None

E = html.escape
STATUS_COLOUR = {"done": "#2e7d32", "stale": "#ef6c00", "missing": "#c62828", "planned": "#78909c",
                 "partial": "#f9a825"}
STATUS_FILL = {"done": "#e8f5e9", "stale": "#fff3e0", "missing": "#ffebee", "planned": "#eceff1",
               "partial": "#fffde7"}


SNAKEMAKE = None   # argv prefix, set by main() / set_snakemake()


def set_snakemake(cmd=None):
    """The snakemake to query: CMD, else `snakemake` on PATH, else `python3 -m snakemake`."""
    global SNAKEMAKE
    if cmd:
        SNAKEMAKE = shlex.split(cmd)
    elif shutil.which("snakemake"):
        SNAKEMAKE = [shutil.which("snakemake")]
    else:
        SNAKEMAKE = [sys.executable, "-m", "snakemake"]
    return SNAKEMAKE


def run(cmd, cwd, timeout=600):
    p = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, timeout=timeout)
    return p.returncode, p.stdout, p.stderr


def rule_graph(repo, snakefile, targets, extra):
    cmd = [*(SNAKEMAKE or set_snakemake()), "-s", snakefile, "--rulegraph", "--forceall", *extra, *targets]
    rc, out, err = run(cmd, repo)
    if rc != 0:
        raise SystemExit(f"rulegraph failed for {snakefile}:\n{err[-2000:]}")
    nodes = dict(re.findall(r'^\s*(\d+)\[label = "([^"]+)"', out, re.M))
    edges = [(nodes[a], nodes[b]) for a, b in re.findall(r"^\s*(\d+) -> (\d+)", out, re.M)
             if a in nodes and b in nodes]
    return list(nodes.values()), edges


def summary(repo, snakefile, targets, extra):
    """rule -> list of (output, status) from `snakemake --summary` (a dry run, nothing executed)."""
    cmd = [*(SNAKEMAKE or set_snakemake()), "-s", snakefile, "--summary", *extra, *targets]
    rc, out, err = run(cmd, repo)
    if rc != 0:
        raise SystemExit(f"summary failed for {snakefile}:\n{err[-2000:]}")
    return parse_summary(out)


def parse_summary(text):
    """Parse `snakemake --summary` by its header (snakemake 7 has a version column, 8 does not)."""
    lines = [l for l in text.splitlines() if l.strip()]
    head = next((i for i, l in enumerate(lines) if l.split("\t")[0].strip() == "output_file"), None)
    if head is None:
        raise SystemExit("snakemake --summary: no header line (output_file ...) found")
    cols = [c.strip() for c in lines[head].split("\t")]
    try:
        ix = {k: cols.index(k) for k in ("output_file", "rule", "status", "plan")}
    except ValueError as exc:
        raise SystemExit(f"snakemake --summary: unexpected header {cols}: {exc}")
    per = {}
    for line in lines[head + 1:]:
        f = line.split("\t")
        if len(f) < len(cols):
            f += [""] * (len(cols) - len(f))
        path, rule = f[ix["output_file"]], f[ix["rule"]]
        status, plan = f[ix["status"]].strip().lower(), f[ix["plan"]].strip().lower()
        if "missing" in status:
            st = "missing"
        elif plan not in ("", "no update", "-"):
            st = "stale"
        else:
            st = "done"
        per.setdefault(rule, []).append((path, st))
    return per


def dag_status(nodes, edges, per, planned):
    """Status per rule. A rule without outputs (e.g. `all`) takes the worst status of its inputs."""
    if planned:
        return {n: "planned" for n in nodes}
    status = {n: rule_status(per[n]) for n in nodes if per.get(n)}
    rank = {"missing": 4, "stale": 3, "partial": 2, "done": 1, "planned": 0}
    preds = {}
    for a, b in edges:
        preds.setdefault(b, []).append(a)

    def get(n, seen=()):
        if n in status:
            return status[n]
        ups = [get(u, seen + (n,)) for u in preds.get(n, []) if u not in seen]
        st = max(ups, key=lambda x: rank[x]) if ups else "done"
        status[n] = st
        return st
    for n in nodes:
        get(n)
    return status


# ------------------------------------------------------------------ protected files
class Protected:
    """Paths the page must never list, link, copy or open.

    Sources: <repo>/.dali/membrane/protected-results.txt (glob:/plain globs, year:, run:, except:;
    root: and public: are not scopes) and `protected_files:` in site.yaml (globs)."""

    def __init__(self, repo, extra=()):
        self.globs, self.years, self.runs, self.excepts = list(extra), [], [], []
        f = Path(repo) / ".dali" / "membrane" / "protected-results.txt"
        if f.exists():
            for raw in f.read_text().splitlines():
                line = raw.split("#", 1)[0].strip()
                if not line:
                    continue
                kind, _, val = line.partition(":")
                kind, val = kind.strip().lower(), val.strip()
                if kind in ("glob", "year", "run", "except", "public", "root") and val:
                    {"glob": self.globs, "year": self.years, "run": self.runs,
                     "except": self.excepts}.get(kind, []).append(val)
                elif ":" not in line:
                    self.globs.append(line)

    def __bool__(self):
        return bool(self.globs or self.years or self.runs)

    def match(self, rel):
        rel = str(rel).replace("\\", "/")
        while rel.startswith("./"):
            rel = rel[2:]
        for g in self.globs:
            g = g.rstrip("/")
            if fnmatch.fnmatch(rel, g) or rel.startswith(g + "/") or fnmatch.fnmatch(rel, g + "/*"):
                return True
        if any(fnmatch.fnmatch(rel, e) for e in self.excepts):
            return False
        if any(re.search(r"(?<!\d)%s(?!\d)" % re.escape(y), rel) for y in self.years):
            return True
        parts = rel.split("/")
        return any(fnmatch.fnmatch(p, "*%s*" % r) for r in self.runs for p in parts)


def filter_outputs(per, prot):
    """Drop protected outputs from the per-rule lists; return (per, hidden counts per rule)."""
    if not prot:
        return per, {}
    kept, hidden = {}, {}
    for rule, outs in per.items():
        k = [(p, st) for p, st in outs if not prot.match(p)]
        if len(k) != len(outs):
            hidden[rule] = len(outs) - len(k)
        kept[rule] = k
        if not k and outs:   # keep the status, not the path
            kept[rule] = [(None, rule_status(outs))]
    return kept, hidden

def rule_status(outs):
    if not outs:
        return "done"
    s = {st for _, st in outs}
    if s == {"done"}:
        return "done"
    if s == {"missing"}:
        return "missing"
    return "partial" if "done" in s else ("stale" if "stale" in s else "missing")


def rule_docs(snakefile_text):
    docs = {}
    for m in re.finditer(r'^rule (\w+):\s*\n\s+(?:"""(.*?)"""|"([^"\n]*)")', snakefile_text, re.M | re.S):
        doc = (m.group(2) or m.group(3) or "").strip()
        docs[m.group(1)] = " ".join(doc.split())
    return docs


def svg_for(nodes, edges, status, tab_id):
    lines = ["digraph G {", 'graph [rankdir=TB, bgcolor="transparent", nodesep=0.25, ranksep=0.35];',
             'node [shape=box, style="rounded,filled", fontname="Helvetica", fontsize=10, penwidth=1.6];',
             'edge [color="#90a4ae", arrowsize=0.6];']
    for n in nodes:
        st = status.get(n, "planned")
        lines.append(f'"{n}" [color="{STATUS_COLOUR[st]}", fillcolor="{STATUS_FILL[st]}", '
                     f'URL="#{tab_id}-rule-{n}", target="_self", tooltip="{n}: {st}"];')
    lines += [f'"{a}" -> "{b}";' for a, b in edges]
    lines.append("}")
    p = subprocess.run(["dot", "-Tsvg"], input="\n".join(lines), capture_output=True, text=True, timeout=120)
    if p.returncode != 0:
        raise SystemExit("graphviz dot failed: " + p.stderr[-1000:])
    svg = p.stdout
    return svg[svg.find("<svg"):]


def get_key(d, dotted):
    for k in dotted.split("."):
        if isinstance(d, list):
            d = d[int(k)]
        else:
            d = d[k]
    return d


def fmt(v, digits):
    if isinstance(v, (int, float)):
        return f"{v:.{digits}g}" if digits else f"{v}"
    return E(str(v))


CSS = """
body{font-family:-apple-system,Segoe UI,Helvetica,Arial,sans-serif;margin:0;color:#1d2b36;background:#f6f8fa}
header{background:#12324a;color:#fff;padding:1rem 1.5rem}header h1{margin:0;font-size:1.35rem}
header p{margin:.3rem 0 0;opacity:.85;font-size:.9rem}
nav{display:flex;gap:.3rem;padding:.6rem 1.5rem 0;background:#12324a;flex-wrap:wrap}
nav label{padding:.5rem 1rem;border-radius:8px 8px 0 0;background:#2a4d68;color:#dfe9f1;cursor:pointer;font-size:.95rem}
.tabr{position:absolute;opacity:0;pointer-events:none}.lnk{color:#0b63b6;text-decoration:underline;cursor:pointer}
main{padding:1rem 1.5rem;max-width:1250px}
section.tab{display:none}
.card{background:#fff;border:1px solid #d8dde6;border-radius:10px;padding:.8rem 1rem;margin:.8rem 0}
.card h3{margin:.1rem 0 .4rem;font-size:1.02rem}
.badge{display:inline-block;padding:.05rem .5rem;border-radius:9px;font-size:.78rem;color:#fff;margin-left:.4rem}
.dag{overflow:auto;background:#fff;border:1px solid #d8dde6;border-radius:10px;padding:.5rem;max-height:80vh}
.dag svg{max-width:100%;height:auto}
table{border-collapse:collapse;font-size:.9rem}td,th{border:1px solid #d8dde6;padding:.3rem .6rem;text-align:left}
th{background:#eef2f6}.blinded{color:#6a1b9a;font-weight:600}
code{background:#eef2f6;padding:0 .25rem;border-radius:4px;font-size:.85em}
.outs{font-size:.82rem;color:#4b5e6d;margin:.3rem 0 0;padding-left:1.1rem}
img.plot{max-width:100%;border:1px solid #e1e5ea;border-radius:6px;margin:.3rem 0}
.legend span{margin-right:.8rem;font-size:.85rem}.note{background:#fff8e1;border-left:4px solid #f9a825;padding:.5rem .8rem;border-radius:6px;margin:.6rem 0}
.blind{background:#f3e5f5;border-left:4px solid #6a1b9a;padding:.6rem .9rem;border-radius:6px;margin:.6rem 0}
iframe{width:100%;height:80vh;border:1px solid #d8dde6;border-radius:10px;background:#fff}
ul.pre{list-style:none;padding-left:.2rem}ul.pre li{margin:.25rem 0}
"""

JS = """
function show(id){var r=document.getElementById('r-'+id);if(r){r.checked=true;}}
window.addEventListener('DOMContentLoaded',function(){var h=location.hash.slice(1);var t=h.split('-rule-')[0];
if(document.getElementById(t))show(t);if(h.indexOf('-rule-')>0){var e=document.getElementById(h);if(e)e.scrollIntoView();}});
document.addEventListener('click',function(e){var a=e.target.closest('a');if(!a)return;
var h=a.getAttribute('href')||a.getAttribute('xlink:href')||'';if(h.charAt(0)==='#'&&h.indexOf('-rule-')>0){show(h.slice(1).split('-rule-')[0]);}});
"""


def build(cfg, repo, out):
    out.mkdir(parents=True, exist_ok=True)
    prot = Protected(repo, cfg.get("protected_files", []))
    blinding = cfg.get("blinding", {})
    hidden = set(blinding.get("hidden_keys", []))
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    commit = run(["git", "rev-parse", "--short=10", "HEAD"], repo)[1].strip()
    nav, body, tabids = [], [], []
    for tab in cfg["tabs"]:
        tid = str(tab["id"]).replace(" ", "_")
        nav.append(f"<label for='r-t{tid}' data-t='t{tid}'>{E(tab['label'])}</label>")
        tabids.append(f"t{tid}")
        blind = bool(tab.get("blind", False))
        planned = bool(tab.get("planned", False))
        s = [f"<section class='tab' id='t{tid}'>"]
        if tab.get("intro"):
            s.append(f"<div class='card'>{tab['intro']}</div>")
        if blind:
            s.append("<div class='blind'><strong>Blinded.</strong> " + E(blinding.get("blind_text", "")) +
                     " Hidden quantities: " + ", ".join(f"<code>{E(k)}</code>" for k in sorted(hidden)) +
                     ". <label class='lnk' for='r-tunblinding'>Unblinding conditions</label>.</div>")
        # results table
        res = tab.get("results", [])
        if res:
            rows = []
            for r in res:
                state, txt = result_value(r, repo, blind, hidden, prot)
                val = (f"<span class='blinded'>{E(txt)}</span>" if state in ("blinded", "protected")
                       else E(txt) if state == "value" else f"<em>{E(txt)}</em>")
                src = "(protected)" if state == "protected" else r.get("file", "")
                rows.append(f"<tr><td>{E(r['label'])}</td><td>{val}</td><td><code>{E(src)}</code></td></tr>")
            s.append("<div class='card'><h3>Results</h3><table><tr><th>quantity</th><th>value</th><th>from</th></tr>"
                     + "".join(rows) + "</table></div>")
        if tab.get("embed") and not prot.match(tab["embed"]):
            src = repo / tab["embed"]
            dst = out / tid
            if src.is_dir():
                shutil.copytree(src, dst, dirs_exist_ok=True)
                s.append(f"<div class='card'><h3>{E(tab.get('embed_title', 'Detailed report'))}</h3>"
                         f"<p><a href='{tid}/index.html' target='_blank'>Open full page</a></p>"
                         f"<iframe src='{tid}/index.html' loading='lazy'></iframe></div>")
        if tab.get("snakefile"):
            sf = tab["snakefile"]
            targets = tab.get("targets", ["all"])
            extra = tab.get("snakemake_args", [])
            nodes, edges = rule_graph(repo, sf, targets, extra)
            docs = rule_docs((repo / sf).read_text())
            per = {} if planned else summary(repo, sf, targets, extra)
            status = dag_status(nodes, edges, per, planned)
            per, nhidden = filter_outputs(per, prot)
            counts = {k: sum(1 for v in status.values() if v == k) for k in STATUS_COLOUR}
            legend = "".join(f"<span style='color:{STATUS_COLOUR[k]}'>■ {k} ({counts[k]})</span>"
                             for k in STATUS_COLOUR if counts[k])
            title = tab.get("dag_title", "Pipeline DAG")
            s.append(f"<div class='card'><h3>{E(title)}</h3><p class='legend'>{legend}</p>"
                     f"<p style='font-size:.85rem;color:#4b5e6d'>Rule graph of <code>{E(sf)}</code>"
                     f" (targets: {E(' '.join(targets))}). Click a box for its card.</p>"
                     f"<div class='dag'>{svg_for(nodes, edges, status, 't' + tid)}</div></div>")
            plots = tab.get("plots", {})
            for n in nodes:
                st = status[n]
                outs = per.get(n, [])
                ol = "".join(f"<li><code>{E(p)}</code> <span style='color:{STATUS_COLOUR[o]}'>{o}</span></li>"
                             for p, o in outs[:12] if p is not None)
                if nhidden.get(n):
                    ol += f"<li><em>{nhidden[n]} protected output(s), not listed</em></li>"
                more = f"<li>… {len(outs) - 12} more</li>" if len(outs) > 12 else ""
                imgs = ""
                for pth in plots.get(n, []):
                    src = repo / pth
                    if prot.match(pth):
                        imgs += "<p><em>plot protected, not shown</em></p>"
                    elif src.exists():
                        dst = out / "plots" / tid / src.name
                        dst.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(src, dst)
                        imgs += f"<img class='plot' src='plots/{tid}/{E(src.name)}' alt='{E(src.name)}'>"
                s.append(f"<div class='card' id='t{tid}-rule-{n}'><h3><code>{E(n)}</code>"
                         f"<span class='badge' style='background:{STATUS_COLOUR[st]}'>{st}</span></h3>"
                         f"<div>{E(docs.get(n, ''))}</div>"
                         + (f"<ul class='outs'>{ol}{more}</ul>" if ol else "") + imgs + "</div>")
        for note in tab.get("notes", []):
            s.append(f"<div class='note'>{note}</div>")
        s.append("</section>")
        body.append("\n".join(s))
    # unblinding tab
    ub = blinding.get("unblinding")
    if ub:
        nav.append("<label for='r-tunblinding' data-t='tunblinding'>Unblinding</label>")
        tabids.append("tunblinding")
        badge = {"done": "#2e7d32", "open": "#c62828", "advisory": "#1565c0", "partial": "#f9a825"}
        items = "".join(
            f"<li><span class='badge' style='background:{badge.get(p.get('status', 'open'), '#78909c')}'>"
            f"{E(p.get('status', 'open'))}</span> <strong>{E(p['name'])}</strong>: {E(p['text'])}"
            + (f"<br><span style='font-size:.85rem;color:#4b5e6d'>{E(p['note'])}</span>" if p.get("note") else "")
            + "</li>" for p in ub.get("preconditions", []))
        body.append("<section class='tab' id='tunblinding'><div class='card'><h3>When may we unblind? The trigger</h3>"
                    f"<p>{E(ub.get('trigger', ''))}</p></div><div class='card'><h3>Preconditions</h3>"
                    f"<ul class='pre'>{items}</ul></div>"
                    + "".join(f"<div class='note'>{n}</div>" for n in ub.get("notes", [])) + "</section>")
    radios = "".join(f"<input type='radio' name='tabs' class='tabr' id='r-{t}'{' checked' if i == 0 else ''}>"
                     for i, t in enumerate(tabids))
    tabcss = "".join(f"#r-{t}:checked~main #{t}{{display:block}}#r-{t}:checked~nav label[for='r-{t}']"
                     f"{{background:#f6f8fa;color:#12324a;font-weight:600}}" for t in tabids)
    page = (f"<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>"
            f"<title>{E(cfg['title'])}</title><style>{CSS}{tabcss}</style><script>{JS}</script></head><body>"
            f"<header><h1>{E(cfg['title'])}</h1><p>{E(cfg.get('subtitle', ''))}</p>"
            f"<p>Built {now} from commit <code style='color:#12324a'>{E(commit)}</code> by dag_site.py "
            f"(no AI in the loop). {E(cfg.get('access_note', ''))}</p></header>"
            f"{radios}<nav>{''.join(nav)}</nav><main>{''.join(body)}</main></body></html>")
    (out / "index.html").write_text(page)
    return out / "index.html"


def result_value(r, repo, blind, hidden, prot=None):
    """(state, text) for one results row; state in protected | blinded | not_produced | missing | value.
    Protected and blinded rows are decided before the file is opened, so their values never pass
    through this script."""
    key = r["key"]
    if prot is not None and r.get("file") and prot.match(r["file"]):
        return "protected", "protected"
    if blind and (key in hidden or r.get("blind")):
        return "blinded", "blinded"
    f = repo / r["file"] if r.get("file") else None
    if f is None or not f.exists():
        return "not_produced", "not yet produced"
    d = json.loads(f.read_text())
    try:
        txt = fmt(get_key(d, key), r.get("digits", 4))
        if r.get("err"):
            txt += " ± " + fmt(get_key(d, r["err"]), r.get("digits", 4))
    except (KeyError, IndexError, ValueError, TypeError):
        return "missing", "missing in output"
    return "value", html.unescape(txt)


def _md(text):
    return str(text).replace("|", "\\|").replace("\n", " ")


def _mermaid_id(n):
    return re.sub(r"\W", "_", n)


def build_markdown(cfg, repo, out):
    """docs/pipeline/<tab>.md per tab + README.md index. Plots are linked, not copied."""
    out.mkdir(parents=True, exist_ok=True)
    prot = Protected(repo, cfg.get("protected_files", []))
    blinding = cfg.get("blinding", {})
    hidden = set(blinding.get("hidden_keys", []))
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    commit = run(["git", "rev-parse", "--short=10", "HEAD"], repo)[1].strip()
    stamp = f"_Built {now} from commit `{commit}` by dag_site.py (no AI in the loop). {cfg.get('access_note', '')}_"
    index = [f"# {cfg['title']}", "", cfg.get("subtitle", ""), "", stamp, "", "| Tab | Blind | Status |", "|---|---|---|"]
    written = []
    for tab in cfg["tabs"]:
        tid = str(tab["id"]).replace(" ", "_")
        blind = bool(tab.get("blind", False))
        planned = bool(tab.get("planned", False))
        md = [f"# {cfg['title']}: {tab['label']}", "", stamp, "", "[All tabs](README.md)", ""]
        if blind:
            md += [f"> **Blinded.** {blinding.get('blind_text', '')} Hidden quantities: "
                   + ", ".join(f"`{k}`" for k in sorted(hidden)) + ". See [unblinding](unblinding.md).", ""]
        res = tab.get("results", [])
        if res:
            md += ["## Results", "", "| quantity | value | from |", "|---|---|---|"]
            for r in res:
                state, txt = result_value(r, repo, blind, hidden, prot)
                txt = f"**{txt}**" if state in ("blinded", "protected") else (txt if state == "value" else f"_{txt}_")
                src = "(protected)" if state == "protected" else r.get("file", "")
                md.append(f"| {_md(r['label'])} | {_md(txt)} | `{_md(src)}` |")
            md.append("")
        counts = {}
        if tab.get("snakefile"):
            sf = tab["snakefile"]
            targets = tab.get("targets", ["all"])
            extra = tab.get("snakemake_args", [])
            nodes, edges = rule_graph(repo, sf, targets, extra)
            docs = rule_docs((repo / sf).read_text())
            per = {} if planned else summary(repo, sf, targets, extra)
            status = dag_status(nodes, edges, per, planned)
            per, nhidden = filter_outputs(per, prot)
            counts = {k: sum(1 for v in status.values() if v == k) for k in STATUS_COLOUR}
            md += [f"## {tab.get('dag_title', 'Pipeline DAG')}", "",
                   f"Rule graph of `{sf}` (targets: {' '.join(targets)}). "
                   + ", ".join(f"{k}: {counts[k]}" for k in STATUS_COLOUR if counts[k]) + ".", "",
                   "```mermaid", "flowchart TB"]
            for n in nodes:
                md.append(f'  {_mermaid_id(n)}["{n} ({status[n]})"]')
            for a, b in edges:
                md.append(f"  {_mermaid_id(a)} --> {_mermaid_id(b)}")
            for k, c in STATUS_COLOUR.items():
                md.append(f"  classDef {k} stroke:{c},fill:{STATUS_FILL[k]}")
            for n in nodes:
                md.append(f"  class {_mermaid_id(n)} {status[n]}")
            md += ["```", "", "## Rules", ""]
            plots = tab.get("plots", {})
            for n in nodes:
                md += [f"### `{n}` ({status[n]})", ""]
                if docs.get(n):
                    md += [docs[n], ""]
                outs = per.get(n, [])
                listed = [(pth, st) for pth, st in outs if pth is not None]
                for pth, st in listed[:12]:
                    md.append(f"- `{pth}`: {st}")
                if len(listed) > 12:
                    md.append(f"- ... {len(listed) - 12} more")
                if nhidden.get(n):
                    md.append(f"- _{nhidden[n]} protected output(s), not listed_")
                if listed or nhidden.get(n):
                    md.append("")
                for pth in plots.get(n, []):
                    if prot.match(pth):
                        md += ["_plot protected, not shown_", ""]
                        continue
                    src = repo / pth
                    rel = Path(os.path.relpath(src, out.resolve())).as_posix()
                    md += ([f"![{src.name}]({rel})", ""] if src.exists() else [f"_plot not yet produced: `{pth}`_", ""])
        for note in tab.get("notes", []):
            md += [f"> {note}", ""]
        (out / f"{tid}.md").write_text("\n".join(md) + "\n")
        written.append(out / f"{tid}.md")
        summ = ", ".join(f"{k} {counts[k]}" for k in STATUS_COLOUR if counts.get(k)) or "-"
        index.append(f"| [{tab['label']}]({tid}.md) | {'yes' if blind else 'no'} | {summ} |")
    ub = blinding.get("unblinding")
    if ub:
        md = ["# When may we unblind?", "", "[All tabs](README.md)", "", "## Trigger", "", ub.get("trigger", ""), "",
              "## Preconditions", ""]
        for p in ub.get("preconditions", []):
            md.append(f"- **{p['name']}** ({p.get('status', 'open')}): {p['text']}"
                      + (f" _{p['note']}_" if p.get("note") else ""))
        (out / "unblinding.md").write_text("\n".join(md) + "\n")
        written.append(out / "unblinding.md")
        index += ["", "[Unblinding conditions](unblinding.md)"]
    (out / "README.md").write_text("\n".join(index) + "\n")
    return [out / "README.md"] + written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--config", required=True, type=Path)
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--repo", type=Path, default=Path("."))
    ap.add_argument("--format", choices=("html", "markdown"), default="html",
                    help="html: tabbed site (index.html); markdown: README.md + <tab>.md with linked plots")
    ap.add_argument("--snakemake", metavar="CMD",
                    help="snakemake command to query (default: `snakemake` on PATH, else python3 -m snakemake)")
    a = ap.parse_args(argv)
    set_snakemake(a.snakemake)
    if yaml is None:
        raise SystemExit("dag_site.py needs PyYAML (pip install pyyaml)")
    cfg = yaml.safe_load(a.config.read_text())
    if a.format == "markdown":
        for p in build_markdown(cfg, a.repo.resolve(), a.out):
            print(f"wrote {p}")  # never prints result values
    else:
        p = build(cfg, a.repo.resolve(), a.out)
        print(f"wrote {p}")  # never prints result values


if __name__ == "__main__":
    main()
