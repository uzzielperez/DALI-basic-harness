#!/bin/bash
source scripts/env.sh
python src/select.py --year 2024   # run the selection
root -l -b -q macros/fit.C
