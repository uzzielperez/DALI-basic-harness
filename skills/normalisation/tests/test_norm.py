#!/usr/bin/env python3
"""Tests for norm.py with made-up numbers in a temporary toy workspace (numpy only).

Run:  python3 skills/normalisation/tests/test_norm.py
"""
import copy
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import norm  # noqa: E402

CFG = {
    "quantity": "B(sig)",
    "formula": "B(sig) = B(norm) * N(sig)/N(norm) * eps(norm)/eps(sig)",
    "factors": [
        {"name": "N_sig", "kind": "fit", "file": "out/{slice}/sig.json", "key": "n", "err_key": "e", "stat": True},
        {"name": "N_norm", "kind": "fit", "file": "out/{slice}/norm.json", "key": "n", "err_key": "e",
         "power": -1, "stat": True},
        {"name": "eff_ratio", "kind": "eff", "file": "out/{slice}/eff.json", "key": "ratio", "err_key": "err"},
        {"name": "B_norm", "kind": "ext", "value": 2.0e-5, "err": 0.2e-5, "correlated": True,
         "citation": "made-up reference value for the test"},
    ],
    "systematics": [{"name": "shape", "file": "out/{slice}/syst.json", "key": "shape"},
                    {"name": "tracking", "rel": 0.02, "correlated": True},
                    {"name": "pid correction", "pending": True}],
    "slices": ["a", "b"],
    "check": {"file": "out/{slice}/result.json", "key": "value", "rel_tol": 1e-9},
}
NUM = {"a": (100.0, 12.0, 10000.0, 110.0, 0.5, 0.01, 0.03), "b": (150.0, 15.0, 14000.0, 130.0, 0.52, 0.01, 0.03)}


def workspace(d, tamper=None):
    for s, (ns, es, nn, en, r, re_, sy) in NUM.items():
        o = Path(d) / "out" / s
        o.mkdir(parents=True)
        (o / "sig.json").write_text(json.dumps({"n": ns, "e": es}))
        (o / "norm.json").write_text(json.dumps({"n": nn, "e": en}))
        (o / "eff.json").write_text(json.dumps({"ratio": r, "err": re_}))
        (o / "syst.json").write_text(json.dumps({"shape": sy}))
        val = 2.0e-5 * ns / nn * r
        (o / "result.json").write_text(json.dumps({"value": val * (1.01 if tamper == s else 1.0)}))


class Norm(unittest.TestCase):
    def test_slice_values_and_breakdown(self):
        with tempfile.TemporaryDirectory() as d:
            workspace(d)
            r = norm.slice_result(CFG, d, "a")
            self.assertAlmostEqual(r["value"], 2.0e-5 * 100 / 10000 * 0.5)
            self.assertAlmostEqual(r["rel_stat"], math.hypot(0.12, 0.011))
            self.assertAlmostEqual(r["rel_uncorr"], math.hypot(0.02, 0.03))
            self.assertAlmostEqual(r["rel_corr"], math.hypot(0.1, 0.02))
            self.assertTrue(r["check"]["pass"])
            self.assertEqual(r["pending"], ["pid correction"])

    def test_combination_correlated(self):
        with tempfile.TemporaryDirectory() as d:
            workspace(d)
            res = [norm.slice_result(CFG, d, s) for s in ("a", "b")]
            c = norm.combine(res)
            self.assertAlmostEqual(sum(c["weights"].values()), 1.0)
            lo, hi = sorted(r["value"] for r in res)
            self.assertTrue(lo <= c["value"] <= hi)
            # the correlated part does not average down
            self.assertGreater(c["err_corr"], 0.9 * min(r["value"] * r["rel_corr"] for r in res))
            self.assertLess(c["err_uncorr"], min(r["value"] * math.hypot(r["rel_stat"], r["rel_uncorr"])
                                                 for r in res))

    def test_product_check_fails_on_mismatch(self):
        with tempfile.TemporaryDirectory() as d:
            workspace(d, tamper="b")
            p = Path(d) / "norm.json"
            p.write_text(json.dumps(CFG))
            self.assertEqual(norm.main(["--config", str(p), "--repo", d, "--out", str(Path(d) / "r.json")]), 4)
            self.assertTrue((Path(d) / "r.json").exists())

    def test_validation(self):
        c = copy.deepcopy(CFG)
        c["factors"][3].pop("citation")
        c["factors"][0]["value"] = 123.0
        errs = norm.validate(c)
        self.assertTrue(any("citation" in e for e in errs))
        self.assertTrue(any("not typed in" in e for e in errs))
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "n.json"
            p.write_text(json.dumps(c))
            self.assertEqual(norm.main(["--config", str(p), "--repo", d]), 3)

    def test_example_config_is_valid(self):
        ex = Path(__file__).resolve().parents[1] / "example_norm.json"
        self.assertEqual(norm.validate(json.loads(ex.read_text())), [])


if __name__ == "__main__":
    unittest.main(verbosity=1)
