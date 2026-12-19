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


if __name__ == "__main__":
    unittest.main(verbosity=2)
