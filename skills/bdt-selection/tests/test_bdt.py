#!/usr/bin/env python3
"""Tests for bdt_tools.py on made-up toys (numpy + scipy only; the scikit-learn test is skipped if absent).

Run:  python3 skills/bdt-selection/tests/test_bdt.py
"""
import importlib.util
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import bdt_tools as bt  # noqa: E402


class Folds(unittest.TestCase):
    def test_assignment_is_deterministic(self):
        en = np.array([10, 11, 12, 13, 2**40 + 1])
        self.assertEqual(bt.assign_folds(en, 2).tolist(), [0, 1, 0, 1, 1])
        self.assertEqual(bt.assign_folds(en, 5).tolist(), bt.assign_folds(en.copy(), 5).tolist())

    def test_kfold_never_scores_own_training(self):
        X, y, en = bt.toy()
        b = bt.train_kfold(X, y, en, 4, bt.Fisher)
        s, mi = bt.score_kfold(b, X, en)
        self.assertTrue(bt.check_no_self_scoring(b, en, mi))
        bad = dict(b, train_folds=[[0, 1, 2, 3]] * 4)        # a model that saw everything
        self.assertFalse(bt.check_no_self_scoring(bad, en, mi))
        self.assertGreater(s[y == 1].mean(), s[y == 0].mean())

    def test_rescore_reproducible(self):
        X, y, en = bt.toy()
        b = bt.train_kfold(X, y, en, 2, bt.Fisher)
        s1, _ = bt.score_kfold(b, X, en)
        s2, _ = bt.score_kfold(b, X, en)
        self.assertTrue(bt.rescore_check(s1, s2)["pass"])
        self.assertFalse(bt.rescore_check(s1, s1 + 1e-3)["pass"])
        self.assertFalse(bt.rescore_check(s1, s1[:-1])["pass"])

    @unittest.skipUnless(importlib.util.find_spec("sklearn"), "scikit-learn not installed")
    def test_sklearn_bdt(self):
        X, y, en = bt.toy(n=1000)
        b = bt.train_kfold(X, y, en, 2, lambda: bt.sklearn_bdt(max_iter=20))
        s, _ = bt.score_kfold(b, X, en)
        self.assertGreater(s[y == 1].mean(), s[y == 0].mean())


class Inputs(unittest.TestCase):
    def test_flags_mismodelled_variable(self):
        rng = np.random.default_rng(1)
        data = {"pt": rng.normal(0, 1, 5000), "eta": rng.normal(0.3, 1, 5000)}
        mc = {"pt": rng.normal(0, 1, 5000), "eta": rng.normal(0, 1, 5000)}
        r = bt.compare_inputs(data, mc)
        self.assertEqual(r["flagged"], ["eta"])

    def test_weights_can_fix_it(self):
        rng = np.random.default_rng(2)
        mc = rng.normal(0, 1, 20000)
        data = rng.normal(0.3, 1, 20000)
        w = np.exp(0.3 * mc - 0.045)                     # Gaussian reweighting 0 -> 0.3
        self.assertGreater(bt.weighted_ks(data, mc), bt.weighted_ks(data, mc, None, w) * 3)


class WorkingPoint(unittest.TestCase):
    def test_punzi_and_ssb(self):
        X, y, en = bt.toy()
        b = bt.train_kfold(X, y, en, 3, bt.Fisher)
        s, _ = bt.score_kfold(b, X, en)
        p = bt.optimise_wp(s[y == 1], s[y == 0], fom="punzi", a=3, b_scale=0.1)
        q = bt.optimise_wp(s[y == 1], s[y == 0], fom="s_sqrt_sb", s_scale=500, b_scale=0.1)
        self.assertTrue(0 < p["cut"] < 1 and 0 < q["cut"] < 1)
        self.assertEqual(p["fom"], "punzi")
        with self.assertRaises(ValueError):
            bt.optimise_wp(s, s, fom="made_up")


class Efficiency(unittest.TestCase):
    def test_weighted_efficiency(self):
        s = np.array([0.9, 0.8, 0.1, 0.2])
        e = bt.mc_efficiency(s, 0.5, weights=[1, 1, 1, 1], weight_names=["pid"])
        self.assertAlmostEqual(e["eff"], 0.5)
        self.assertAlmostEqual(e["err"], 0.25)
        self.assertEqual(e["weights"], ["pid"])
        self.assertEqual(bt.mc_efficiency(s, 0.5)["weights"], ["none"])

    def test_control_channel_preferred(self):
        pf = bt.passfail_efficiency(80, 10, 20, 6)
        c = bt.choose_correction(control=(0.60, 0.02, 0.65, 0.01), passfail=pf, eff_mc=0.8)
        self.assertEqual(c["method"], "control-channel double ratio")
        self.assertAlmostEqual(c["factor"], 0.60 / 0.65)

    def test_passfail_fallback_and_usable_flag(self):
        good = bt.passfail_efficiency(80, 10, 20, 6)
        self.assertTrue(good["usable"])
        c = bt.choose_correction(passfail=good, eff_mc=0.85, err_mc=0.01)
        self.assertTrue(c["apply"])
        self.assertIn("fallback", c["method"])
        poor = bt.passfail_efficiency(5, 9, 3, 8)              # relative error >= 100 %
        self.assertFalse(poor["usable"])
        c2 = bt.choose_correction(passfail=poor, eff_mc=0.85)
        self.assertFalse(c2["apply"])
        self.assertEqual(c2["systematic"], "pending")
        self.assertFalse(bt.passfail_efficiency(80, 10, 20, 6, converged=False)["usable"])
        self.assertFalse(bt.passfail_efficiency(80, 10, 20, 6, in_range=False)["usable"])
        self.assertEqual(bt.choose_correction()["systematic"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=1)
