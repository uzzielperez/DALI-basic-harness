#!/usr/bin/env python3
"""Tests for slim.py and slim_plan.py on made-up .npz toys (numpy only). ROOT I/O test skipped without uproot.

Run:  python3 skills/ntuple-slimming/tests/test_slimming.py
"""
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import slim  # noqa: E402
import slim_plan as sp  # noqa: E402

SPEC = {"tree": "T", "branches": ["M", "PT"], "cut": "(PT > 2000) & (abs(ETA) < 4)"}


def toy_files(d, n_files=3, n=5000, seed=1):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n_files):
        f = Path(d) / f"in_{i}.npz"
        np.savez(f, **{"T/M": rng.normal(5300, 50, n), "T/PT": rng.exponential(3000, n),
                       "T/ETA": rng.uniform(-6, 6, n), "T/UNUSED": rng.random(n)})
        out.append(str(f))
    return out


class Cut(unittest.TestCase):
    def test_names_and_eval(self):
        self.assertEqual(slim.cut_names(SPEC["cut"]), {"PT", "ETA"})
        arr = {"PT": np.array([1000., 3000., 3000.]), "ETA": np.array([0., 0., 5.])}
        self.assertEqual(slim.eval_cut(SPEC["cut"], arr).tolist(), [False, True, False])

    def test_rejects_code(self):
        for bad in ("__import__('os').system('true')", "PT.real > 1", "(lambda: 1)()", "PT > 1 and ETA < 2",
                    "open('x')"):
            with self.assertRaises(ValueError):
                slim.cut_names(bad)


class Slim(unittest.TestCase):
    def test_slim_and_manifest(self):
        with tempfile.TemporaryDirectory() as d:
            files = toy_files(d)
            Path(d, "list.txt").write_text("\n".join(files) + "\n")
            Path(d, "spec.json").write_text(json.dumps(SPEC))
            out = str(Path(d) / "out" / "slim.npz")
            rc = slim.main(["--spec", str(Path(d, "spec.json")), "--inputs", str(Path(d, "list.txt")), "--out", out])
            self.assertEqual(rc, 0)
            o = np.load(out)
            self.assertEqual(sorted(o.files), ["T/M", "T/PT"])          # cut branch ETA read, not kept
            self.assertTrue(np.all(o["T/PT"] > 2000))
            man = json.loads(Path(out + ".manifest.json").read_text())
            self.assertEqual(man["inputs"], files)
            self.assertEqual(man["outputs"][0]["sha256"], slim.sha256_file(out))
            self.assertEqual(man["n_out"], len(o["T/M"]))
            self.assertEqual(man["spec_sha256"], slim.spec_sha(SPEC))

    def test_data_and_mc_must_share_the_spec(self):
        a = {"spec_sha256": slim.spec_sha(SPEC), "tree": "T", "cut": SPEC["cut"], "branches": SPEC["branches"]}
        self.assertEqual(sp.compare(a, dict(a)), [])
        other = dict(SPEC, cut="(PT > 2500) & (abs(ETA) < 4)")
        b = dict(a, spec_sha256=slim.spec_sha(other), cut=other["cut"])
        self.assertTrue(sp.compare(a, b))
        # branch order does not change the hash
        self.assertEqual(slim.spec_sha(SPEC), slim.spec_sha(dict(SPEC, branches=["PT", "M"])))

    @unittest.skipUnless(importlib.util.find_spec("uproot"), "uproot not installed")
    def test_root_roundtrip(self):
        import uproot
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "in.root"
            with uproot.recreate(f) as r:
                r["T"] = {"M": np.full(10, 5300.0), "PT": np.linspace(0, 5000, 10), "ETA": np.zeros(10)}
            out = Path(d) / "o.root"
            c = slim.slim([str(f)], SPEC, str(out))
            self.assertEqual(c["n_in"], 10)
            with uproot.open(out) as r:
                self.assertEqual(set(r["T"].keys()), {"M", "PT"})


class Plan(unittest.TestCase):
    def test_estimate_and_quota(self):
        sizes = [("a", 10_000_000_000)] * 10
        meas = {"in_bytes": 1000, "out_bytes": 50, "n_in": 100, "n_out": 5, "seconds": 36}
        r = sp.estimate(sizes, meas, free_bytes=10**13)
        self.assertEqual(r["estimate_bytes"], int(1e11 * 0.05 * 1.3))
        self.assertTrue(r["fits"])
        self.assertFalse(sp.estimate(sizes, meas, free_bytes=6 * 10**9)["fits"])
        with self.assertRaises(ValueError):
            sp.estimate([("root://x//f.root", None)], meas, None)

    def test_destination_not_home(self):
        self.assertIsNotNone(sp.bad_destination("~/slim"))
        self.assertIsNotNone(sp.bad_destination("/afs/example.org/user/x/someone/slim"))
        self.assertIsNone(sp.bad_destination("/eos/experiment/wg/slim"))

    def test_chunks(self):
        sizes = [(f"f{i}", 6 * 10**9) for i in range(7)]
        ch = sp.chunks(sizes, 20e9)
        self.assertEqual([len(c) for c in ch], [3, 3, 1])
        with tempfile.TemporaryDirectory() as d:
            lst = Path(d) / "all.txt"
            lst.write_text("".join(f"root://eos.example//f{i}.root {6 * 10**9}\n" for i in range(7)))
            rc = subprocess.run([sys.executable, str(SCRIPTS / "slim_plan.py"), "chunks", "--inputs", str(lst),
                                 "--out-dir", str(Path(d) / "ch")], capture_output=True).returncode
            self.assertEqual(rc, 0)
            self.assertEqual(len(list((Path(d) / "ch").glob("chunk_*.txt"))), 3)

    def test_cli_estimate_fails_on_home(self):
        with tempfile.TemporaryDirectory() as d:
            lst = Path(d) / "all.txt"
            lst.write_text(f"x 1000\n")
            m = Path(d) / "m.json"
            m.write_text(json.dumps({"in_bytes": 10, "out_bytes": 1, "n_in": 1, "n_out": 1}))
            rc = sp.main(["estimate", "--inputs", str(lst), "--measured", str(m), "--dest", "~/slim"])
            self.assertEqual(rc, 3)
            rc = sp.main(["estimate", "--inputs", str(lst), "--measured", str(m), "--dest", d,
                          "--free-bytes", str(10**9)])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
