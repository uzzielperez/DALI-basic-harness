#!/usr/bin/env python3
"""membrane_unblind: retired. It prints no value.

It used to turn blinded values back into true ones, "for humans only". Both
guards (an interactive terminal, no agent variables in the environment) can be
faked from any shell of the same account, so the command was a way around the
membrane. It is also not needed: each file is now blinded with its own
transform, so a blinded value belongs to one file, and the human who may see
the true value opens that file.
"""
import sys

if __name__ == "__main__":
    sys.exit("membrane_unblind: refused: this command no longer prints values. "
             "To unblind a result, the human opens the result file itself.")
