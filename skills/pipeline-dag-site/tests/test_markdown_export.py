#!/usr/bin/env python3
"""Tests for `dag_site.py --format markdown` (stdlib + PyYAML; Snakemake is stubbed).

Run:  python3 skills/pipeline-dag-site/tests/test_markdown_export.py
"""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import dag_site  # noqa: E402

PLANTED = 0.123456789  # must appear on the open tab only


class MarkdownExportTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        repo = self.repo = Path(self.tmp.name) / "repo"
        (repo / "workflow").mkdir(parents=True)
        (repo / "workflow" / "Snakefile").write_text(
            'rule select:\n    """Select candidates."""\n    output: "out/sel.root"\n'
            'rule fit:\n    """Fit the mass."""\n    input: "out/sel.root"\n    output: "out/fit.png"\n')
        for tab in ("2024", "open"):
            (repo / "out" / tab).mkdir(parents=True)
            (repo / "out" / tab / "result.json").write_text(json.dumps({"br": PLANTED, "n_norm": [1200, 35]}))
        (repo / "out" / "fit.png").write_bytes(b"\x89PNG fake")
        self.cfg = {
            "title": "Example pipeline", "subtitle": "test",
            "blinding": {"hidden_keys": ["br"], "blind_text": "BR hidden.",
                         "unblinding": {"trigger": "Review sign-off.",
                                        "preconditions": [{"name": "Frozen", "status": "open", "text": "tagged"}]}},
            "tabs": [
                {"id": "2024", "label": "2024", "blind": True, "snakefile": "workflow/Snakefile",
                 "results": [{"label": "BR", "file": "out/2024/result.json", "key": "br"},
                             {"label": "N_norm", "file": "out/2024/result.json", "key": "n_norm.0", "err": "n_norm.1"}],
                 "plots": {"fit": ["out/fit.png"]}},
                {"id": "open", "label": "Open", "blind": False, "snakefile": "workflow/Snakefile",
                 "results": [{"label": "BR", "file": "out/open/result.json", "key": "br", "digits": 9}]},
            ],
        }
        # stub Snakemake: no snakemake needed for the test
        self._rg, self._sm = dag_site.rule_graph, dag_site.summary
        dag_site.rule_graph = lambda repo, sf, t, x: (["select", "fit"], [("select", "fit")])
        dag_site.summary = lambda repo, sf, t, x: {"select": [("out/sel.root", "done")],
                                                   "fit": [("out/fit.png", "stale")]}

    def tearDown(self):
        dag_site.rule_graph, dag_site.summary = self._rg, self._sm
        self.tmp.cleanup()

    def test_markdown(self):
        out = self.repo / "docs" / "pipeline"
        files = dag_site.build_markdown(self.cfg, self.repo, out)
        names = sorted(p.name for p in files)
        self.assertEqual(names, ["2024.md", "README.md", "open.md", "unblinding.md"])
        blind = (out / "2024.md").read_text()
        opened = (out / "open.md").read_text()
        self.assertNotIn("0.123", blind)                       # blind value never written
        self.assertIn("**blinded**", blind)
        self.assertIn("1200 ± 35", blind)                      # non-hidden key still shown
        self.assertIn(str(PLANTED), opened)                    # open tab shows it
        self.assertIn("```mermaid", blind)
        self.assertIn("select --> fit", blind)
        self.assertIn("![fit.png](../../out/fit.png)", blind)  # relative link, not copied
        self.assertTrue((out / "../../out/fit.png").resolve().exists())
        self.assertFalse((out / "fit.png").exists())
        self.assertIn("### `fit` (stale)", blind)
        self.assertIn("[2024](2024.md)", (out / "README.md").read_text())
        self.assertIn("Review sign-off.", (out / "unblinding.md").read_text())

    def test_blind_file_not_opened(self):
        # a hidden key on a blind tab must be decided before the file is read
        state, txt = dag_site.result_value({"key": "br", "file": "does/not/exist.json"},
                                           self.repo, True, {"br"})
        self.assertEqual((state, txt), ("blinded", "blinded"))

    def test_cli_flag(self):
        cfgp = self.repo / "site.yaml"
        import yaml
        cfgp.write_text(yaml.safe_dump(self.cfg))
        out = self.repo / "md"
        dag_site.main(["--config", str(cfgp), "--out", str(out), "--repo", str(self.repo), "--format", "markdown"])
        self.assertTrue((out / "README.md").exists())


SUMMARY_7 = (
    "output_file\tdate\trule\tversion\tlog-file(s)\tstatus\tplan\n"
    "out/summary.md\tSat Dec 19 12:23:19 2026\tsummary\t-\t\tok\tno update\n"
    "out/sel.json\tSat Dec 19 12:23:19 2026\tselect\t-\t\tok\tupdate pending\n"
    "out/extra.json\t-\tselect\t-\t\tmissing\tupdate pending\n")
SUMMARY_8 = (
    "output_file\tdate\trule\tlog-file(s)\tstatus\tplan\n"
    "out/summary.md\t-\tsummary\t-\tmissing\tupdate pending\n"
    "out/sel.json\tSat Dec 19 12:23:19 2026\tselect\t\tok\tno update\n")


class SummaryAndProtectionTest(unittest.TestCase):
    def test_summary_snakemake7(self):
        per = dag_site.parse_summary(SUMMARY_7)
        self.assertEqual(per["summary"], [("out/summary.md", "done")])
        self.assertEqual(dict(per["select"]), {"out/sel.json": "stale", "out/extra.json": "missing"})

    def test_summary_snakemake8(self):
        per = dag_site.parse_summary("Building DAG of jobs...\n" + SUMMARY_8)
        self.assertEqual(per["summary"], [("out/summary.md", "missing")])   # not "done"
        self.assertEqual(per["select"], [("out/sel.json", "done")])
        st = dag_site.dag_status(["all", "summary", "select"], [("summary", "all"), ("select", "summary")],
                                 per, planned=False)
        self.assertEqual(st, {"all": "missing", "summary": "missing", "select": "done"})

    def test_snakemake_choice(self):
        self.assertEqual(dag_site.set_snakemake("/opt/sm/bin/snakemake --nolock"),
                         ["/opt/sm/bin/snakemake", "--nolock"])
        default = dag_site.set_snakemake(None)
        self.assertTrue(default[-1].endswith("snakemake"), default)

    def test_protected_never_listed_linked_or_opened(self):
        with tempfile.TemporaryDirectory() as td:
            repo = Path(td)
            (repo / ".dali/membrane").mkdir(parents=True)
            (repo / ".dali/membrane/protected-results.txt").write_text(
                "root: out\nglob: out/summary.md\nyear: 2031\nexcept: out/2031/style.json\n")
            (repo / "out/2031").mkdir(parents=True)
            (repo / "out/2031/fit.png").write_bytes(b"png")
            (repo / "out/sel.json").write_text(json.dumps({"n": 4242}))
            prot = dag_site.Protected(repo, ["out/sel.json"])
            for path, want in (("out/summary.md", True), ("./out/summary.md", True), ("out/2031/fit.png", True),
                               ("out/2031/style.json", False), ("out/other.json", False),
                               ("out/sel.json", True)):
                self.assertEqual(prot.match(path), want, path)
            cfg = {"title": "T", "protected_files": ["out/sel.json"],
                   "tabs": [{"id": "s", "label": "s", "blind": False, "snakefile": "Snakefile",
                             "results": [{"label": "n", "file": "out/sel.json", "key": "n"}],
                             "plots": {"fit": ["out/2031/fit.png"]}}]}
            (repo / "Snakefile").write_text("rule fit:\n    output: 'out/2031/fit.png'\n")
            rg, sm = dag_site.rule_graph, dag_site.summary
            dag_site.rule_graph = lambda *a: (["fit"], [])
            dag_site.summary = lambda *a: {"fit": [("out/2031/fit.png", "done"), ("out/summary.md", "done")]}
            try:
                dag_site.build_markdown(cfg, repo, repo / "docs/pipeline")
            finally:
                dag_site.rule_graph, dag_site.summary = rg, sm
            md = (repo / "docs/pipeline/s.md").read_text()
            self.assertNotIn("4242", md)
            self.assertNotIn("out/sel.json", md)
            self.assertNotIn("out/summary.md", md)
            self.assertNotIn("fit.png", md)
            self.assertIn("2 protected output(s), not listed", md)
            self.assertIn("plot protected, not shown", md)
            self.assertIn("### `fit` (done)", md)


if __name__ == "__main__":
    unittest.main(verbosity=2)
