def load_cuts(path="config/cuts.yaml"):
    with open(path) as fh:
        return fh.read()
