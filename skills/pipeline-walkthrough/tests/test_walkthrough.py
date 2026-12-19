#!/usr/bin/env python3
"""Tests for walkthrough.py on the tiny synthetic workflow in toy.py (stdlib; PyYAML optional).

Snakemake is stubbed in most tests. A real-snakemake test runs when WALKTHROUGH_SNAKEMAKE names a
snakemake command (e.g. WALKTHROUGH_SNAKEMAKE="python3 -m snakemake").

Run:  python3 skills/pipeline-walkthrough/tests/test_walkthrough.py
"""
import copy
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
sys.path.insert(0, str(HERE))
import walkthrough as wt  # noqa: E402
import toy  # noqa: E402

CFG = {
    "title": "R step by step", "subtitle": "toy",
    "about": "A toy **measurement**.",
    "repo": {"url": "https://gitlab.example.org/group/toy", "branch": "main"},
    "snakefiles": ["Snakefile"],
    "result": {"label": "R", "file": "out/result.json", "key": "R",
               "errors": [{"label": "stat", "key": "stat"}, {"label": "total", "key": "R_err", "headline": False}]},
    "run_info": [{"label": "frozen at", "file": "out/result.json", "key": "frozen_at"}],
    "factors": [
        {"label": "B(norm)", "file": "config/externals.json", "key": "b_norm.value", "error_key": "b_norm.error",
         "source_note": "World average.", "citation": "pdg"},
        {"label": "N ratio", "file": "out/fit/yields.json", "key": "ratio", "error_key": "ratio_err", "step": "fit"},
        {"label": "eff ratio", "file": "out/eff/eff.json", "key": "eps_norm_over_sig",
         "error_key": "eps_norm_over_sig_err", "step": "efficiency"},
    ],
    "formula": {"latex": r"R = \mathcal{B}_{norm} \times \frac{N_{sig}}{N_{norm}}", "combine": "product"},
    "steps": {"exclude": ["all"], "gates": {"fit": {"file": "out/fit/gates.json"}}},
    "run_commands": [{"label": "One command:", "cmd": "snakemake -s Snakefile --cores 1"}],
    "agent": {"name": "toy-runner", "file": "agent.md", "ask": "run it"},
    "open_items": "OPEN_ITEMS.md",
    "notes": ["A *known* limitation."],
    "citations": [{"id": "pdg", "text": "Review of Particle Physics.", "url": "https://pdg.lbl.gov"}],
    "what_changed": {"previous_dir": "out_prev", "current_dir": "out"},
}

RULEGRAPH = (["all", "result", "fit", "efficiency", "select"],
             [("select", "efficiency"), ("select", "fit"), ("efficiency", "result"), ("fit", "result"), ("result", "all")])


def summary_stub(repo):
    per = {}
    for rule, outs in (("select", ["out/select/counts.json", "out/select/cutflow.png"]),
                       ("efficiency", ["out/eff/eff.json", "out/eff/eff.png"]),
                       ("fit", ["out/fit/yields.json", "out/fit/gates.json", "out/fit/mass_sig.png", "out/fit/mass_norm.png"]),
                       ("result", ["out/result.json"])):
        per[rule] = [(o, "done" if (repo / o).exists() else "missing") for o in outs]
    return per


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.repo = Path(self.tmp.name) / "repo"
        toy.make_toy(self.repo, run=True)
        prev = self.repo / "out_prev"
        subprocess.run(["cp", "-r", str(self.repo / "out"), str(prev)], check=True)
        y = json.loads((prev / "fit/yields.json").read_text())
        y["ratio"] *= 0.5
        (prev / "fit/yields.json").write_text(json.dumps(y))
        self.cfg = copy.deepcopy(CFG)
        self._rg, self._sm = wt.ds.rule_graph, wt.ds.summary
        wt.ds.rule_graph = lambda repo, sf, t, x: RULEGRAPH
        wt.ds.summary = lambda repo, sf, t, x: summary_stub(Path(repo))

    def tearDown(self):
        wt.ds.rule_graph, wt.ds.summary = self._rg, self._sm
        self.tmp.cleanup()

    def html(self, cfg=None, sm=True):
        out = Path(self.tmp.name) / "site"
        wt.build(cfg or self.cfg, self.repo, out, "html", use_snakemake=sm)
        return (out / "index.html").read_text(), out


class PageTest(Base):
    def test_sections_and_numbers(self):
        page, out = self.html()
        for h in ("Result of this run", "Where each factor comes from", "From the factors to the result", "About",
                  "Run it from start to finish", "Pipeline: the Snakemake rules", "The agent", "Open items",
                  "Notes and known limitations", "Citations", "What changed in this run?"):
            self.assertIn(h, page, h)
        res = json.loads((self.repo / "out/result.json").read_text())
        self.assertIn("(1.081 ± 0.082) × 10⁻⁶", page)               # value ± stat, read from result.json
        self.assertIn("total ± 0.100 × 10⁻⁶", page)                # same power of ten as the headline
        self.assertIn("(4.30 ± 0.20) × 10⁻⁵", page)                # a factor, value ± error
        self.assertIn("0.0137 ± 0.0010", page)
        self.assertIn(f"{res['R']:.4e}", page)                       # worked product matches
        self.assertIn("agree.", page)
        self.assertIn("2026-01-01T00:00:00Z", page)
        self.assertIn("<span class='frac'>", page)
        self.assertIn("href='#cite-pdg'>[1]</a>", page)

    def test_steps_in_pipeline_order_with_plots_code_gates(self):
        page, out = self.html()
        titles = re.findall(r"Step (\d+)</span>(\w+)", page)
        self.assertEqual([t for _, t in titles], ["select", "efficiency", "fit", "result"])
        pos = [page.index(p) for p in ("cutflow.png", "eff.png", "mass_sig.png")]
        self.assertEqual(pos, sorted(pos))                           # plots in pipeline order
        self.assertEqual(len(list((out / "plots").rglob("*.png"))), 4)  # copied, not linked
        self.assertIn("/-/blob/", page)                              # code links to the repository
        self.assertIn("Snakefile#L", page)
        self.assertIn("scripts/fit.py", page)                        # script found in the shell: line
        self.assertIn("scripts/result.py", page)                     # script: directive
        self.assertIn("pull width", page)                            # gates from JSON
        self.assertIn(">warn<", page)
        self.assertIn("Step 3: mass fit of both channels", page)     # rule docstring

    def test_what_changed_and_open_items(self):
        page, _ = self.html()
        self.assertRegex(page, r"N ratio</td><td class='num'>0\.006[0-9]*</td><td class='num'>0\.0136")
        self.assertIn("+100 %", page)
        self.assertIn("needs the analyst", page)
        self.assertIn(">running<", page)

    def test_static_mode_without_snakemake(self):
        page, _ = self.html(sm=False)
        titles = re.findall(r"Step (\d+)</span>(\w+)", page)
        self.assertEqual([t for _, t in titles], ["select", "efficiency", "fit", "result"])
        self.assertIn("mass_norm.png", page)                         # {ch} wildcard globbed from expand()
        self.assertIn("read from the Snakefile text", page)

    def test_markdown(self):
        out = Path(self.tmp.name) / "md"
        files = wt.build(self.cfg, self.repo, out, "markdown")
        md = files[0].read_text()
        self.assertIn("## Where each factor comes from", md)
        self.assertIn("## Step 3: fit", md)
        self.assertIn("](../repo/out/fit/mass_sig.png)", md)          # relative link, nothing copied
        self.assertFalse((out / "plots").exists())
        self.assertIn("$$", md)

    def test_slices(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["slices"] = [{"id": "a", "label": "Slice A"}, {"id": "b", "label": "Slice B", "blind": True}]
        cfg["blinding"] = {"hidden_keys": ["R"], "blind_text": "R hidden."}
        out = Path(self.tmp.name) / "sl"
        files = wt.build(cfg, self.repo, out, "html")
        self.assertEqual(sorted(str(p.relative_to(out)) for p in files), ["a/index.html", "b/index.html", "index.html"])
        idx = (out / "index.html").read_text()
        self.assertIn("Slice A", idx)
        self.assertNotIn("1.081", (out / "b/index.html").read_text().split("Where each factor")[0])


class SafetyTest(Base):
    def test_blind_key_never_read(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["blinding"] = {"blind": True, "hidden_keys": ["R", "ratio"], "blind_text": "hidden"}
        M = wt.collect(cfg, self.repo.resolve(), True)
        opened = M["_reader"].opened
        self.assertNotIn(("out/result.json", "R"), opened)
        self.assertNotIn(("out/fit/yields.json", "ratio"), opened)
        page, _ = self.html(cfg)
        self.assertNotIn("1.081", page)
        self.assertNotIn("0.0137 ±", page)
        self.assertIn("blinded", page)

    def test_protected_never_listed_linked_copied_or_opened(self):
        (self.repo / ".dali/membrane").mkdir(parents=True)
        (self.repo / ".dali/membrane/protected-results.txt").write_text("root: out\nglob: out/fit/*\n")
        page, out = self.html()
        page = re.sub(r"<pre>.*?</pre>", "", page, flags=re.S)        # source code may name the path; no values
        self.assertNotIn("yields.json", page)
        self.assertNotIn("mass_sig.png", page)
        self.assertNotIn("0.0137", page)
        self.assertFalse(any("mass_" in p.name for p in out.rglob("*.png")))
        self.assertIn("protected output(s), not listed", page)
        self.assertIn("plot(s) protected, not shown", page)

    def test_typed_numbers_refused(self):
        cfg = copy.deepcopy(self.cfg)
        cfg["factors"][0]["value"] = 4.3e-5
        with self.assertRaises(SystemExit):
            wt.collect(cfg, self.repo, True)

    def test_reuses_dag_site(self):
        self.assertIs(wt.parse_summary, wt.ds.parse_summary)
        self.assertIs(wt.Protected, wt.ds.Protected)

    def test_json_config_without_pyyaml(self):
        p = Path(self.tmp.name) / "page.json"
        p.write_text(json.dumps(self.cfg))
        saved, wt.yaml = wt.yaml, None
        try:
            self.assertEqual(wt.load_config(p)["title"], "R step by step")
            out = Path(self.tmp.name) / "cli"
            wt.main(["--config", str(p), "--out", str(out), "--repo", str(self.repo), "--no-snakemake"])
            self.assertTrue((out / "index.html").exists())
        finally:
            wt.yaml = saved

    def test_snakemake_failure_falls_back(self):
        def boom(*a):
            raise SystemExit("rulegraph failed")
        wt.ds.rule_graph = boom
        page, _ = self.html()
        self.assertIn("could not be queried", page)


@unittest.skipUnless(os.environ.get("WALKTHROUGH_SNAKEMAKE"), "set WALKTHROUGH_SNAKEMAKE to run with a real snakemake")
class RealSnakemakeTest(unittest.TestCase):
    def test_real(self):
        with tempfile.TemporaryDirectory() as td:
            repo = toy.make_toy(Path(td) / "repo")
            sm = os.environ["WALKTHROUGH_SNAKEMAKE"].split()
            subprocess.run([*sm, "-s", "Snakefile", "--cores", "1", "-q"], cwd=repo, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            wt.ds.set_snakemake(os.environ["WALKTHROUGH_SNAKEMAKE"])
            out = Path(td) / "site"
            wt.build(copy.deepcopy(CFG), repo, out, "html", use_snakemake=True)
            page = (out / "index.html").read_text()
            self.assertEqual(re.findall(r"Step \d+</span>(\w+)", page), ["select", "efficiency", "fit", "result"])
            self.assertEqual(page.count("background:#1e7d43'>done<"), 4 + 1)            # four steps + one done open item
            self.assertNotIn("could not be queried", page)


if __name__ == "__main__":
    unittest.main(verbosity=2)
