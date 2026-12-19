"""Toy selection step (fixture)."""
import os
import numpy as np
from pkg.util import load_cuts
import ROOT


def main():
    cuts = load_cuts()
    f = ROOT.TFile.Open("data/input.root")
    out = ROOT.TFile("out/selected.root", "RECREATE")
    with open("out/summary.txt", "w") as fh:  # writes
        fh.write(str(cuts))


if __name__ == "__main__":
    main()
