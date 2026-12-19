"""A tiny synthetic Snakemake analysis for the pipeline-walkthrough tests and demo (stdlib only).

The toy measures R = B_norm x (N_sig / N_norm) x (eps_norm / eps_sig). Four rules: select -> efficiency,
fit -> result, with JSON outputs and PNG plots (written with zlib, no matplotlib).

  python3 toy.py DIR [--run]    # write the workflow into DIR; --run also makes the outputs (no snakemake)
"""
import json
import os
import subprocess
import sys
from pathlib import Path

PNG = r'''
import struct, sys, zlib
def png(path, w=320, h=200, rgb=(40, 110, 180), bars=(0.3, 0.7, 0.5, 0.9, 0.6)):
    rows = []
    for y in range(h):
        row = bytearray([0])
        for x in range(w):
            b = int(x * len(bars) / w)
            on = (h - y) < bars[b] * h * 0.9 and (x % (w // len(bars))) > 6
            row += bytes(rgb if on else (245, 247, 250))
        rows.append(bytes(row))
    raw = zlib.compress(b"".join(rows))
    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xffffffff)
    with open(path, "wb") as f:
        f.write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
                + chunk(b"IDAT", raw) + chunk(b"IEND", b""))
'''

SNAKEFILE = '''# Toy analysis: R = B_norm x (N_sig / N_norm) x (eps_norm / eps_sig)
OUT = "out"
S = "scripts"
CHANNELS = ["sig", "norm"]


rule all:
    """Everything up to the result."""
    input: f"{OUT}/result.json"


rule select:
    """Step 1: select the candidates of both channels and draw the cutflow."""
    output: f"{OUT}/select/counts.json", f"{OUT}/select/cutflow.png"
    shell: "python3 {S}/select.py {OUT}/select"


rule efficiency:
    """Step 2: efficiency ratio eps_norm / eps_sig from the simulation."""
    input: f"{OUT}/select/counts.json"
    output: f"{OUT}/eff/eff.json", f"{OUT}/eff/eff.png"
    shell: "python3 {S}/efficiency.py {OUT}"


rule fit:
    """Step 3: mass fit of both channels; yields N_sig and N_norm."""
    input: f"{OUT}/select/counts.json"
    output: f"{OUT}/fit/yields.json", f"{OUT}/fit/gates.json", expand(f"{OUT}/fit/mass_{{ch}}.png", ch=CHANNELS)
    shell: "python3 {S}/fit.py {OUT}"


rule result:
    """Step 4: combine the factors into R."""
    input: f"{OUT}/eff/eff.json", f"{OUT}/fit/yields.json", "config/externals.json"
    output: f"{OUT}/result.json"
    script: "scripts/result.py"
'''

SCRIPTS = {
    "png.py": PNG,
    "select.py": PNG + '''
import json, os
d = sys.argv[1]; os.makedirs(d, exist_ok=True)
json.dump({"sig": 1520, "norm": 98000}, open(d + "/counts.json", "w"))
png(d + "/cutflow.png", bars=(1.0, 0.8, 0.5, 0.3, 0.2))
''',
    "efficiency.py": PNG + '''
import json, os
o = sys.argv[1]; os.makedirs(o + "/eff", exist_ok=True)
json.dump({"eps_norm_over_sig": 1.84, "eps_norm_over_sig_err": 0.05}, open(o + "/eff/eff.json", "w"))
png(o + "/eff/eff.png", rgb=(110, 60, 170))
''',
    "fit.py": PNG + '''
import json, os
o = sys.argv[1]; os.makedirs(o + "/fit", exist_ok=True)
n_sig, n_norm = 412.0, 30150.0
json.dump({"n_sig": [n_sig, 31.0], "n_norm": [n_norm, 250.0], "ratio": n_sig / n_norm,
           "ratio_err": n_sig / n_norm * ((31.0 / n_sig) ** 2 + (250.0 / n_norm) ** 2) ** 0.5},
          open(o + "/fit/yields.json", "w"))
json.dump({"fit converged": {"status": "pass"}, "covariance": {"status": "pass", "detail": "full, accurate"},
           "pull width": {"status": "warn", "detail": "1.12"}}, open(o + "/fit/gates.json", "w"))
for ch, c in (("sig", (30, 140, 80)), ("norm", (200, 120, 30))):
    png(o + "/fit/mass_%s.png" % ch, rgb=c, bars=(0.1, 0.4, 0.95, 0.4, 0.1))
''',
    "result.py": '''
import json
try:
    inp, out = snakemake.input, snakemake.output[0]          # noqa: F821 (run by snakemake)
except NameError:
    import sys
    inp, out = sys.argv[1:4], sys.argv[4]
eff, y, ext = (json.load(open(p)) for p in inp)
r = ext["b_norm"]["value"] * y["ratio"] * eff["eps_norm_over_sig"]
rel = ((ext["b_norm"]["error"] / ext["b_norm"]["value"]) ** 2 + (y["ratio_err"] / y["ratio"]) ** 2
       + (eff["eps_norm_over_sig_err"] / eff["eps_norm_over_sig"]) ** 2) ** 0.5
json.dump({"R": r, "R_err": r * rel, "stat": r * y["ratio_err"] / y["ratio"], "frozen_at": "2026-01-01T00:00:00Z"},
          open(out, "w"), indent=1)
''',
}

EXTERNALS = {"b_norm": {"value": 4.3e-5, "error": 0.2e-5, "source": "world average (toy)"}}


def make_toy(root, run=False, externals=None):
    root = Path(root)
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(exist_ok=True)
    (root / "Snakefile").write_text(SNAKEFILE)
    for n, t in SCRIPTS.items():
        (root / "scripts" / n).write_text(t)
    (root / "config" / "externals.json").write_text(json.dumps(externals or EXTERNALS))
    (root / "OPEN_ITEMS.md").write_text("# Open items\n\n- [x] Selection frozen\n- [~] Fit-model variants running\n"
                                        "- [ ] Second efficiency method\n- [?] Which external average to use\n")
    (root / "agent.md").write_text("---\nname: toy-runner\ndescription: Runs the toy pipeline from scratch and validates "
                                   "every step.\ntools: Bash, Read\n---\n\nYou run `snakemake --cores 1` and check each output.\n")
    if run:
        run_toy(root)
    return root


def run_toy(root):
    """Make the outputs without snakemake (same commands as the rules)."""
    root = Path(root)
    py = sys.executable
    for cmd in (["scripts/select.py", "out/select"], ["scripts/efficiency.py", "out"], ["scripts/fit.py", "out"],
                ["scripts/result.py", "out/eff/eff.json", "out/fit/yields.json", "config/externals.json", "out/result.json"]):
        subprocess.run([py, *cmd], cwd=root, check=True)


if __name__ == "__main__":
    make_toy(sys.argv[1], run="--run" in sys.argv)
    print("toy workflow in", os.path.abspath(sys.argv[1]))
