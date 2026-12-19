#!/usr/bin/env python3
"""Tests for skills/dali/scripts/index_code.py on a tiny fixture (stdlib only).

Run:  python3 skills/dali/tests/test_index_code.py
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "scripts", "index_code.py")
SCHEMA = os.path.join(HERE, "..", "schemas", "code_graph.schema.json")
FIXTURE = os.path.join(HERE, "fixtures", "tiny")
STRACE = os.path.join(HERE, "fixtures", "strace_tiny.log")


def run(args, cwd):
    p = subprocess.run([sys.executable, SCRIPT] + args, cwd=cwd,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                       universal_newlines=True)
    if p.returncode != 0:
        raise AssertionError("rc=%d\n%s\n%s" % (p.returncode, p.stdout, p.stderr))
    return p


def edges(doc, kind=None, tag=None):
    return {(e["source"], e["target"]) for e in doc["edges"]
            if (kind is None or e["kind"] == kind) and (tag is None or e["edge"] == tag)}


class IndexCodeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="dali-index-test-")
        cls.ws = os.path.join(cls.tmp, "ws")
        shutil.copytree(FIXTURE, cls.ws)
        # a symlink leading out of the roots must not be followed
        outside = os.path.join(cls.tmp, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "secret.py"), "w") as fh:
            fh.write("import should_not_be_seen\n")
        os.symlink(outside, os.path.join(cls.ws, "src", "linked_dir"))
        os.symlink(os.path.join(outside, "secret.py"), os.path.join(cls.ws, "src", "linked.py"))
        cls.out = os.path.join(cls.ws, "state", "code_graph.json")
        run(["src/", "include/", "macros/", "scripts/", "workflow/", "config/",
             "-o", "state/code_graph.json"], cls.ws)
        with open(cls.out) as fh:
            cls.g = json.load(fh)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_header(self):
        g = self.g
        self.assertEqual(g["schema_version"], "1.0")
        self.assertEqual(g["document"], "code_graph")
        self.assertEqual(g["roots"], ["src", "include", "macros", "scripts", "workflow", "config"])
        self.assertEqual(g["node_count"], len(g["nodes"]))
        self.assertEqual(g["edge_count"], len(g["edges"]))
        self.assertEqual(sum(g["edges_by_tag"].values()), g["edge_count"])

    def test_multi_root_static_edges(self):
        g = self.g
        self.assertIn(("src/select.py", "src/pkg/util.py"), edges(g, "import", "static"))
        self.assertIn(("src/select.py", "module:numpy"), edges(g, "import"))
        self.assertIn(("macros/fit.C", "include/sel.h"), edges(g, "include", "static"))
        self.assertIn(("scripts/run.sh", "src/select.py"), edges(g, "exec"))
        self.assertIn(("scripts/run.sh", "scripts/env.sh"), edges(g, "source"))
        self.assertIn(("src/select.py", "out/selected.root"), edges(g, "writes"))
        self.assertIn(("src/select.py", "data/input.root"), edges(g, "reads"))
        self.assertIn(("macros/fit.C", "out/fit_2024.root"), edges(g, "writes"))

    def test_snakemake(self):
        g = self.g
        kinds = {n["id"]: n["kind"] for n in g["nodes"]}
        for r in ("rule:all", "rule:select", "rule:fit", "rule:report"):
            self.assertEqual(kinds.get(r), "rule", r)
        self.assertIn(("workflow/Snakefile", "workflow/rules/fit.smk"), edges(g, "snakemake_include"))
        self.assertIn(("rule:select", "src/select.py"), edges(g, "rule_script", "static"))
        self.assertIn(("rule:report", "scripts/make_report.py"), edges(g, "rule_shell"))
        self.assertIn(("rule:fit", "macros/fit.C"), edges(g, "rule_shell"))
        self.assertIn(("rule:select", "rule:fit"), edges(g, "rule_dep", "inferred"))
        self.assertIn(("rule:fit", "rule:report"), edges(g, "rule_dep", "static"))
        self.assertIn(("artifact:out/selected_{year}.root", "rule:fit"), edges(g, "rule_input", "inferred"))
        self.assertIn(("artifact:out/fit_{year}.root", "out/fit_2024.root"),
                      edges(g, "matches_pattern", "inferred"))

    def test_never_reads_data_or_leaves_roots(self):
        ids = {n["id"] for n in self.g["nodes"]}
        src = {n["id"] for n in self.g["nodes"] if n["kind"] == "source"}
        self.assertNotIn("data/input.root", src)          # referenced, never indexed
        self.assertNotIn("module:should_not_be_seen", ids)
        self.assertFalse(any("linked" in i for i in ids), ids)
        st = self.g["stats"]
        self.assertGreaterEqual(st.get("symlinked_dirs_not_followed", 0), 1)
        self.assertGreaterEqual(st.get("symlinks_out_of_roots", 0), 1)

    def test_prunes_build_dirs(self):
        out = os.path.join(self.tmp, "all.json")
        run([".", "-o", out], self.ws)
        with open(out) as fh:
            g = json.load(fh)
        ids = {n["id"] for n in g["nodes"]}
        self.assertNotIn("build/generated.py", ids)
        self.assertGreaterEqual(g["stats"]["dirs_pruned"], 1)

    def test_default_roots(self):
        out = os.path.join(self.tmp, "def.json")
        run(["-o", out], self.ws)
        with open(out) as fh:
            g = json.load(fh)
        self.assertEqual(g["roots"], ["src", "include", "macros", "workflow", "scripts"])

    def test_trace(self):
        out = os.path.join(self.tmp, "trace.json")
        run(["trace", STRACE, "-o", out], self.ws)
        with open(out) as fh:
            t = json.load(fh)
        self.assertEqual(t["document"], "trace_edges")
        self.assertTrue(all(e["edge"] == "traced" for e in t["edges"]))
        self.assertIn(("proc:100", "src/select.py"), edges(t, "runs_script"))
        self.assertIn(("proc:100", "data/input.root"), edges(t, "reads"))      # resumed call
        self.assertIn(("proc:100", "out/selected.root"), edges(t, "writes"))
        self.assertIn(("proc:100", "proc:102"), edges(t, "spawns"))
        self.assertIn(("proc:102", "macros/fit.C"), edges(t, "runs_script"))
        self.assertIn(("proc:102", "out/fit.root"), edges(t, "writes"))
        ids = {n["id"] for n in t["nodes"]}
        self.assertNotIn("missing.root", ids)                          # failed open
        self.assertFalse(any(i.startswith("/usr/") for i in ids))      # system noise dropped
        self.assertNotIn("out", ids)                                   # O_DIRECTORY

        merged = os.path.join(self.tmp, "merged.json")
        run(["merge", self.out, out, "-o", merged], self.ws)
        with open(merged) as fh:
            m = json.load(fh)
        self.assertGreater(m["edges_by_tag"]["traced"], 0)
        self.assertGreater(m["edges_by_tag"]["static"], 0)
        run(["check", self.out, out, merged], self.ws)

    def test_upstream_carriers(self):
        r = run(["upstream", self.out, "out/fit_2024.root", "--json"], self.ws)
        ups = {u["path"] for u in json.loads(r.stdout)["upstream"]}
        self.assertIn("out/selected_{year}.root", ups)   # rule input (Snakemake)
        self.assertIn("data/input_{year}.root", ups)     # two hops up
        self.assertIn("out/selected.root", ups)          # read by the macro that writes it
        self.assertNotIn("out/fit_2024.root", ups)

    def test_check_rejects_bad_tag(self):
        bad = dict(self.g)
        bad["edges"] = [dict(self.g["edges"][0], edge="guessed")]
        p = os.path.join(self.tmp, "bad.json")
        with open(p, "w") as fh:
            json.dump(bad, fh)
        r = subprocess.run([sys.executable, SCRIPT, "check", p], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True)
        self.assertEqual(r.returncode, 1)
        self.assertIn("bad edge tag", r.stdout)

    def test_json_schema(self):
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed (stdlib 'check' covers structure)")
        with open(SCHEMA) as fh:
            schema = json.load(fh)
        for doc in (self.g,):
            jsonschema.validate(doc, schema)


if __name__ == "__main__":
    unittest.main(verbosity=2)
