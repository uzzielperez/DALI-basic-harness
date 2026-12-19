#!/usr/bin/env python3
"""Tests for chain_check.py (stdlib). A real `snakemake -n` of the scaffold runs when CHAIN_SNAKEMAKE is set.

Run:  python3 skills/analysis-chain/tests/test_chain.py
"""
import copy
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
import chain_check as cc  # noqa: E402

EX = json.loads((SKILL / "example_chain.json").read_text())


class Check(unittest.TestCase):
    def test_example_is_clean(self):
        self.assertEqual(cc.check(EX), [])

    def test_problems_found(self):
        c = copy.deepcopy(EX)
        c["steps"][3]["gate"] = ""                                   # massfit without gate
        c["steps"][1], c["steps"][2] = c["steps"][2], c["steps"][1]  # bdt before slim
        c["inputs"][2].pop("citation")                               # external without citation
        c["inputs"][0]["step"] = "nowhere"
        c["decisions"][0]["documents"] = []
        c["slices"][1].pop("config")
        p = "\n".join(cc.check(c))
        for s in ("no gate", "comes after", "without a citation", "not in the chain", "no source document",
                  "no config file"):
            self.assertIn(s, p)

    def test_gate_needs_slice_placeholder(self):
        c = copy.deepcopy(EX)
        c["steps"][0]["gate"] = "out/select/gate.json"
        self.assertTrue(any("{slice}" in p for p in cc.check(c)))

    def test_configs_exist_with_repo(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(any("does not exist" in p for p in cc.check(EX, d)))


class Scaffold(unittest.TestCase):
    def test_scaffold(self):
        with tempfile.TemporaryDirectory() as d:
            sf = cc.scaffold(EX, Path(d))
            t = sf.read_text()
            for st in EX["steps"]:
                self.assertIn(f"rule {st['name']}:", t)
            self.assertIn('SLICES = ["2024a", "2024b"]', t)
            self.assertIn("rule all_2024b:", t)
            self.assertIn('gate="out/{slice}/fit/gate.json"', t)          # next step reads the gate
            self.assertTrue((Path(d) / "config" / "2024a.yaml").exists())
            self.assertTrue((Path(d) / "scripts" / "chain_check.py").exists())
            sm = os.environ.get("CHAIN_SNAKEMAKE")
            if sm:
                p = subprocess.run(shlex.split(sm) + ["-n", "-d", d, "-s", str(sf), "all_2024a"],
                                   capture_output=True, text=True)
                self.assertEqual(p.returncode, 0, p.stdout + p.stderr)


class Gate(unittest.TestCase):
    def test_gate(self):
        with tempfile.TemporaryDirectory() as d:
            ok, bad = Path(d) / "ok.json", Path(d) / "bad.json"
            ok.write_text(json.dumps({"pass": True}))
            bad.write_text(json.dumps({"pass": False, "checks": []}))
            self.assertEqual(cc.main(["gate", str(ok)]), 0)
            self.assertEqual(cc.main(["gate", str(bad)]), 3)
            self.assertEqual(cc.main(["gate", str(Path(d) / "missing.json")]), 3)


if __name__ == "__main__":
    unittest.main(verbosity=1)
