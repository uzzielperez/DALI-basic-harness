#!/usr/bin/env python3
"""Tests for the batch-jobs scripts. No condor, slurm or EOS needed: their output is mocked.

Run:  python3 skills/batch-jobs/tests/test_batch.py
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
import dryrun_guard as dg  # noqa: E402
import job_digest as jd  # noqa: E402
import make_submit as ms  # noqa: E402
import preflight as pf  # noqa: E402

DRYRUN = """Building DAG of jobs...
Job stats:
job          count
---------  -------
select           1
slim             1
total            2

[Mon Jan  1 10:00:00 2024]
rule select:
    input: in/2024a/data.list
    output: out/2024a/sel/data.root
    jobid: 2
    wildcards: slice=2024a
    resources: tmpdir=/tmp

[Mon Jan  1 10:00:00 2024]
localrule slim:
    input: out/2024a/sel/data.root
    output: out/2024a/slim/data.root, out/2024a/slim/manifest.json
    jobid: 1

This was a dry-run (flag -n). The order of jobs does not reflect the order of execution.
"""


class Guard(unittest.TestCase):
    def test_parse(self):
        jobs = dg.parse_dryrun(DRYRUN)
        self.assertEqual([j["rule"] for j in jobs], ["select", "slim"])
        self.assertEqual(jobs[1]["outputs"], ["out/2024a/slim/data.root", "out/2024a/slim/manifest.json"])

    def test_ok(self):
        self.assertEqual(dg.check(dg.parse_dryrun(DRYRUN), ["select", "slim"], "2024a", ["2024a", "2024b"]), [])

    def test_forbidden_rule(self):
        p = dg.check(dg.parse_dryrun(DRYRUN), ["slim"], "2024a", ["2024a"])
        self.assertTrue(any("select" in x for x in p))

    def test_other_slice_output(self):
        text = DRYRUN.replace("out/2024a/slim/manifest.json", "out/2024b/slim/manifest.json")
        p = dg.check(dg.parse_dryrun(text), ["select", "slim"], "2024a", ["2024a", "2024b"])
        self.assertTrue(any("2024b" in x for x in p))
        # a token that merely contains the slice name is not a match
        text2 = DRYRUN.replace("out/2024a/slim/manifest.json", "out/2024a/slim/x2024bx.json")
        self.assertEqual(dg.check(dg.parse_dryrun(text2), ["select", "slim"], "2024a", ["2024a", "2024b"]), [])

    def test_cli_exit_codes(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "dry.log"
            f.write_text(DRYRUN)
            g = str(SCRIPTS / "dryrun_guard.py")
            ok = subprocess.run([sys.executable, g, "--from-file", str(f), "--allowed-rules", "select", "slim",
                                 "--slice", "2024a", "--slices", "2024a,2024b"], capture_output=True)
            bad = subprocess.run([sys.executable, g, "--from-file", str(f), "--allowed-rules", "slim"],
                                 capture_output=True)
            unl = subprocess.run([sys.executable, g, "--from-file", str(f), "--allowed-rules", "slim",
                                  "--extra=--unlock"], capture_output=True)
            self.assertEqual((ok.returncode, bad.returncode, unl.returncode), (0, 3, 3))

    def test_real_snakemake_if_available(self):
        sm = os.environ.get("BATCH_SNAKEMAKE")
        if not sm:
            self.skipTest("set BATCH_SNAKEMAKE to test against a real snakemake")
        with tempfile.TemporaryDirectory() as d:
            Path(d, "Snakefile").write_text(
                "rule all:\n    input: 'out/a/x.txt'\n"
                "rule x:\n    output: 'out/{s}/x.txt'\n    shell: 'touch {output}'\n")
            rc, text = dg.run_dryrun(f"{sm} -d {d} -s {d}/Snakefile", ["x", "all"], ["all"])
            self.assertEqual(rc, 0, text)
            self.assertIn("x", [j["rule"] for j in dg.parse_dryrun(text)])


class Submit(unittest.TestCase):
    def test_flavours(self):
        self.assertEqual(ms.flavour_for(0.1), "espresso")
        self.assertEqual(ms.flavour_for(1), "longlunch")      # 1.5 h with the margin
        self.assertEqual(ms.flavour_for(5), "workday")
        self.assertEqual(ms.flavour_for(10), "tomorrow")
        with self.assertRaises(ValueError):
            ms.flavour_for(200)
        self.assertEqual(ms.slurm_time(2), "0-03:00:00")

    def _repo(self, d):
        r = Path(d) / "repo"
        r.mkdir()
        for c in (["init", "-q"], ["config", "user.email", "t@example.org"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(r), *c], check=True)
        (r / "Snakefile").write_text("rule all:\n    input: []\n")
        subprocess.run(["git", "-C", str(r), "add", "."], check=True)
        subprocess.run(["git", "-C", str(r), "commit", "-qm", "init"], check=True)
        return r

    def test_generate_condor_with_waiter(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._repo(d)
            out = Path(d) / "batch"
            rc = ms.main(["--name", "post_a", "--repo", str(r), "--target", "all_a", "--allowed-rules", "fit",
                          "norm", "--slice", "a", "--slices", "a,b", "--hours", "3", "--cpus", "2",
                          "--outdir", str(out), "--after-files", "out/a/sel/gate.json", "--since", "100"])
            self.assertEqual(rc, 0)
            sub = (out / "post_a.sub").read_text()
            sh = (out / "post_a.sh").read_text()
            self.assertIn("request_cpus   = 2", sub)
            self.assertIn('+JobFlavour    = "tomorrow"', sub)          # 3 h + 10 h waiting, with margin
            self.assertIn("--allowed-rules fit norm", sh)
            self.assertIn("dryrun_guard.py", sh)
            self.assertLess(sh.index("dryrun_guard.py"), sh.index("--cores"))
            self.assertIn("git rev-parse HEAD", sh)
            self.assertNotIn("--unlock", sh)
            self.assertNotIn("touch", sh)
            subprocess.run(["bash", "-n", str(out / "post_a.sh")], check=True)

    def test_refuses_dirty_tree_and_unlock(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._repo(d)
            (r / "Snakefile").write_text("# edited\n")
            args = ["--name", "x", "--repo", str(r), "--target", "all", "--allowed-rules", "all", "--hours", "1",
                    "--outdir", str(Path(d) / "b")]
            self.assertEqual(ms.main(args), 4)
            self.assertEqual(ms.main(args + ["--allow-dirty", "--extra=--unlock"]), 3)

    def test_slurm(self):
        with tempfile.TemporaryDirectory() as d:
            r = self._repo(d)
            out = Path(d) / "b"
            ms.main(["--name", "s", "--repo", str(r), "--target", "all", "--allowed-rules", "all", "--hours", "2",
                     "--backend", "slurm", "--after-job", "42", "--outdir", str(out)])
            t = (out / "s.sbatch").read_text()
            self.assertIn("#SBATCH --dependency=afterok:42", t)
            self.assertIn("#SBATCH --time=0-03:00:00", t)
            self.assertIn("--allowed-rules all", t)


class Digest(unittest.TestCase):
    ADS = [{"ClusterId": 11, "ProcId": 0, "JobStatus": 2, "JobBatchName": "sel_a"},
           {"ClusterId": 11, "ProcId": 1, "JobStatus": 1, "JobBatchName": "sel_a"},
           {"ClusterId": 12, "ProcId": 0, "JobStatus": 5, "JobBatchName": "fit_a",
            "HoldReason": "Job raised a signal 9. Memory usage exceeded request", "Args": "secret-ish"}]

    def test_condor_digest(self):
        with tempfile.TemporaryDirectory() as d:
            q = Path(d) / "q.json"
            q.write_text(json.dumps(self.ADS))
            logs = Path(d) / "logs"
            logs.mkdir()
            (logs / "sel_a.11.out").write_text("...\njob sel_a: snakemake exit 0\n")
            (logs / "fit_a.10.out").write_text("job fit_a: snakemake exit 1\n")
            jobs = jd.from_condor(json.loads(q.read_text()))
            text = jd.digest(jobs, jd.log_exits(logs))
            self.assertIn("held 12.0 (fit_a): Job raised a signal 9", text)
            self.assertIn("| sel_a | 1 | 1 | 0 | 0 |", text)
            self.assertIn("fit_a.10: snakemake exit 1", text)
            self.assertNotIn("secret-ish", text)
            rc = subprocess.run([sys.executable, str(SCRIPTS / "job_digest.py"), "--condor-json", str(q)],
                                capture_output=True).returncode
            self.assertEqual(rc, 1)                                 # held -> needs a human

    def test_slurm_digest(self):
        jobs = jd.from_slurm("1|a|RUNNING|0:10|None\n2|a|PENDING|0:00|Dependency\n")
        self.assertIn("| a | 1 | 1 | 0 | 0 |", jd.digest(jobs))

    def test_empty(self):
        self.assertIn("0 job(s)", jd.digest([]))


class Preflight(unittest.TestCase):
    def test_kerberos_and_proxy_mocked(self):
        self.assertTrue(pf.check_kerberos(lambda c, **k: (0, ""))[0])
        self.assertFalse(pf.check_kerberos(lambda c, **k: (1, ""))[0])
        self.assertFalse(pf.check_proxy(lambda c, **k: (1, ""))[0])

    def test_locks(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(pf.check_locks(d)[0])
            (Path(d) / ".snakemake" / "locks").mkdir(parents=True)
            (Path(d) / ".snakemake" / "locks" / "0.input.lock").write_text("")
            ok, msg = pf.check_locks(d)
            self.assertFalse(ok)
            self.assertIn("Do not --unlock", msg)

    def test_eos_circuit_breaker(self):
        with tempfile.TemporaryDirectory() as d:
            calls = []

            def hang(cmd, timeout=0):
                calls.append(cmd)
                return 124, "timeout"
            ok, msg = pf.check_eos(d, "/eos/example/area", 1, run=hang)
            self.assertFalse(ok)
            self.assertIn("breaker tripped", msg)
            self.assertTrue(pf.breaker_file(d).exists())
            ok2, msg2 = pf.check_eos(d, "/eos/example/area", 1, run=lambda c, timeout=0: (0, ""))
            self.assertFalse(ok2)                                   # stays open until a human resets it
            self.assertEqual(len(calls), 1)                         # and does not touch EOS again


if __name__ == "__main__":
    unittest.main(verbosity=1)
