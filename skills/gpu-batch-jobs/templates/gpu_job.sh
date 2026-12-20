#!/bin/bash
# GPU job wrapper: records the GPU, runs the command on local scratch, invalidates runs on a busy GPU.
set -euo pipefail
cd "${_CONDOR_SCRATCH_DIR:-$PWD}"
python3 - <<'PY' > gpu_info.json
import json, subprocess, socket, datetime
q = subprocess.run(["nvidia-smi", "--query-gpu=name,driver_version,memory.total,clocks.max.sm",
                    "--format=csv,noheader"], capture_output=True, text=True).stdout.strip()
cuda = subprocess.run(["bash", "-c", "nvcc --version 2>/dev/null | tail -1"], capture_output=True, text=True).stdout.strip()
print(json.dumps({"gpu": q, "cuda": cuda, "host": socket.gethostname(),
                  "date": datetime.datetime.now().isoformat(timespec="seconds")}, indent=1))
PY
others=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader | wc -l)
echo "other GPU processes before run: $others" | tee gpu_busy.txt
[ "$others" -eq 0 ] || echo "WARNING: GPU not idle; timings from this job are invalid" | tee -a gpu_busy.txt
bash -c "$*"
