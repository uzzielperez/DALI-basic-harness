#!/usr/bin/env python3
"""Tests for massfit.py on made-up toys (numpy + scipy only). ROOT test skipped when ROOT is absent.

Run:  python3 skills/mass-fit/tests/test_massfit.py
"""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import massfit as mf  # noqa: E402


class Shapes(unittest.TestCase):
    def test_dscb_normalised_and_continuous(self):
        s = mf.dscb("s", 5000, 6000, "mu", "sg", "aL", "nL", "aR", "nR")
        p = {"mu": 5500, "sg": 40, "aL": 1.2, "nL": 2.5, "aR": 1.8, "nR": 5.0}
        g = np.linspace(5000, 6000, 20001)
        self.assertAlmostEqual(np.trapz(s.pdf(g, p), g), 1.0, places=4)
        for edge in (5500 - 1.2 * 40, 5500 + 1.8 * 40):     # continuous at both tail joins
            a, b = s.pdf(np.array([edge - 1e-6, edge + 1e-6]), p)
            self.assertAlmostEqual(a / b, 1.0, places=4)

    def test_template_from_mc(self):
        mc = np.random.default_rng(3).normal(5300, 60, 5000)
        t = mf.template("pr", 5000, 6000, mc)
        g = np.linspace(5000, 6000, 4001)
        self.assertAlmostEqual(np.trapz(t.pdf(g, {}), g), 1.0, places=3)

    def test_yield_range_from_sample_size(self):
        lo, hi = mf.yield_range(10000)
        self.assertEqual(lo, 0.0)
        self.assertGreater(hi, 10000)
        self.assertLess(mf.yield_range(10000, allow_negative=True)[0], 0)


class FitAndGates(unittest.TestCase):
    def setUp(self):
        self.x = mf.toy()

    def test_fit_recovers_yield_and_passes(self):
        m = mf.demo_model(self.x)
        r = mf.fit(m, self.x)
        self.assertEqual((r.status, r.cov_qual), (0, 3))
        self.assertLess(abs(r.values["n_sig"] - 800) / r.errors["n_sig"], 3)
        g = mf.gate(r, m.params, n_events=len(self.x))
        self.assertTrue(g["pass"], g)

    def test_hard_coded_cap_fails_even_with_good_status(self):
        m = mf.demo_model(self.x, cap=300)
        r = mf.fit(m, self.x)
        self.assertEqual((r.status, r.cov_qual), (0, 3))       # the fit itself looks fine ...
        g = mf.gate(r, m.params, n_events=len(self.x))
        self.assertFalse(g["pass"])                             # ... but the yield sits at the cap
        names = [c["name"] for c in g["checks"] if not c["ok"]]
        self.assertIn("at_limit:n_sig", names)
        self.assertIn("range:n_sig", names)

    def test_background_at_physical_zero_passes_with_note(self):
        x = mf.toy(n_sig=1000, n_bkg=0, seed=5)
        m = mf.demo_model(x)
        r = mf.fit(m, x)
        g = mf.gate(r, m.params)
        self.assertTrue(g["pass"], g)
        self.assertTrue(any("n_bkg" in n for n in g["notes"]))

    def test_other_parameter_at_limit_fails(self):
        r = {"status": 0, "cov_qual": 3, "floating": ["sigma", "n_bkg"],
             "values": {"sigma": 5.0, "n_bkg": 50.0}, "errors": {"sigma": 1.0, "n_bkg": 9.0}}
        ps = {"sigma": mf.Param("sigma", 5, 5, 150), "n_bkg": mf.Param("n_bkg", 50, 0, 3000, kind="bkg_yield")}
        g = mf.gate(r, ps)
        self.assertFalse(g["pass"])
        # signal yield at zero is not covered by the boundary rule
        r2 = {"status": 0, "cov_qual": 3, "floating": ["n_sig"], "values": {"n_sig": 0.0}, "errors": {"n_sig": 5.0}}
        self.assertFalse(mf.gate(r2, {"n_sig": mf.Param("n_sig", 0, 0, 3000, kind="yield")})["pass"])
        # background at zero but status != 0 fails
        r3 = dict(r2, status=4, floating=["n_bkg"], values={"n_bkg": 0.0}, errors={"n_bkg": 5.0})
        self.assertFalse(mf.gate(r3, {"n_bkg": mf.Param("n_bkg", 0, 0, 3000, kind="bkg_yield")})["pass"])

    def test_status_and_covqual_gate(self):
        r = {"status": 0, "cov_qual": 1, "floating": [], "values": {}, "errors": {}}
        self.assertFalse(mf.gate(r, {})["pass"])

    def test_fallback_start_values_recorded(self):
        m = mf.demo_model(self.x)
        m.params["sigma"].value = 149.0                         # a poor start
        r = mf.fit(m, self.x, starts=[("narrow", {"sigma": 30.0})])
        self.assertTrue(r.attempts)
        self.assertEqual(r.status, 0)


class ShapeSystematic(unittest.TestCase):
    def test_mc_tails_and_resampling(self):
        mc = mf.toy(n_sig=4000, n_bkg=0, seed=11)
        shp = mf.fit_shape_to_mc(mc, 5000.0, 6000.0)
        self.assertEqual((shp["status"], shp["cov_qual"]), (0, 3))
        self.assertEqual(len(shp["cov"]), len(shp["names"]))
        x = mf.toy()
        m = mf.demo_model(x)
        tails = ["aL", "nL", "aR", "nR"]
        idx = [shp["names"].index(t) for t in tails]
        cov = np.asarray(shp["cov"])[np.ix_(idx, idx)]
        s = mf.shape_systematic(m, x, tails, [shp["values"][t] for t in tails], cov, "n_sig", n=15, seed=2)
        self.assertEqual(s["n_used"] + s["n_failed"], 15)
        self.assertAlmostEqual(s["rel_syst"], max(abs(s["q16"]), abs(s["q84"])))
        self.assertLess(s["rel_syst"], 0.5)
        self.assertEqual(m.params["aL"].value, 1.5)            # fixed values restored afterwards

    def test_unphysical_draws_are_redrawn(self):
        x = mf.toy()
        m = mf.demo_model(x)
        s = mf.shape_systematic(m, x, ["nL"], [1.2], [[0.04]], "n_sig", n=5, seed=4)
        self.assertGreater(s["n_redrawn"], 0)


class RooFitAdapter(unittest.TestCase):
    def test_duck_typed_result(self):
        class V:
            def __init__(s, n, v, e, lo, hi): s.n, s.v, s.e, s.lo, s.hi = n, v, e, lo, hi
            def GetName(s): return s.n
            def getVal(s): return s.v
            def getError(s): return s.e
            def getMin(s): return s.lo
            def getMax(s): return s.hi

        class L:
            def __init__(s, vs): s.vs = vs
            def getSize(s): return len(s.vs)
            def at(s, i): return s.vs[i]

        class R:
            def status(s): return 0
            def covQual(s): return 3
            def floatParsFinal(s): return L([V("nsig", 5000.0, 70.0, 0.0, 5000.0)])

        self.assertFalse(mf.gate_from_roofit(R(), {"nsig": "yield"})["pass"])

    @unittest.skipUnless(__import__("importlib").util.find_spec("ROOT"), "ROOT not installed")
    def test_real_roofit_importable(self):
        import ROOT  # noqa: F401
        self.assertTrue(hasattr(ROOT, "RooFitResult"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
