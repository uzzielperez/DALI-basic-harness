---
name: gpu-batch-jobs
description: Runs GPU work (CUDA builds, model training, inference and throughput benchmarks) as HTCondor GPU jobs on CERN lxplus, following CERN batch docs - request_gpus with gpus_minimum/maximum_capability and gpus_minimum_memory (not device-name pinning), GPU flavours espresso/longlunch/nextweek, MIG slices excluded for timings, builds on local scratch, GPU, driver and CUDA recorded with every result, sources listed for updating. Use for "GPU job", "request_gpus", "run on an A100/H100/V100/T4", "benchmark on GPU", "throughput test on GPU", "lxplus-gpu", "condor_submit -interactive", or before any timing measurement that will be quoted. Builds on batch-jobs.
---

# GPU batch jobs

How an agent gets a GPU on CERN's HTCondor pool, uses it without wasting it, and produces timing numbers
that can be compared. Everything in `batch-jobs` still applies: Kerberos preflight, committed code only,
JobFlavour from the expected wall time, the waiter job, the status digest, and the EOS circuit breaker.
This skill adds only what is GPU-specific.

Files: `templates/gpu_job.sub` (submit file), `templates/gpu_job.sh` (job wrapper that records the GPU),
`scripts/gpu_pool.sh` (what GPUs exist right now).

## 1. Pick the right place to run

| Need | Where | Why |
|---|---|---|
| Compile, debug, a quick check | `condor_submit -interactive gpu_job.sub` (CERN-documented; a shell on a GPU node once one is free), or interactive `lxplus-gpu` if your account has it (not in CERN's batch docs) | lxplus-gpu GPUs are **shared** with other users, so timings are noisy |
| Numbers you will quote (baselines, on/off comparisons) | **HTCondor GPU job**, whole GPU | the GPU is yours for the job; results repeat |
| Numbers comparable with a collaboration's reference | that project's CI (e.g. a draft merge request) | same hardware and inputs as everyone else |

Never quote a timing from interactive lxplus-gpu without saying so.

## 2. See what GPUs exist (do this first, it changes)

```bash
scripts/gpu_pool.sh          # counts slots per GPU model, compute capability and memory
```
It runs `condor_status -constraint 'TotalGPUs > 0' -af GPUs_DeviceName GPUs_Capability GPUs_GlobalMemoryMb`.
CERN's own quick view is `condor_status -gpus -compact`; to list every GPU attribute:
`condor_status -const 'TotalGPUs > 0' -l | grep '^GPUs_' | grep -vi 'id ' | sort -u`.
On 20 Dec 2026 the pool had A100 40 GB (cap. 8.0), H100 NVL (9.0), H200 (9.0), V100/V100S 32 GB (7.0),
T4 (7.5), and **MIG slices** of H100 (names contain `MIG`). Use the attribute names this command shows;
older pools used `CUDADeviceName` / `CUDACapability`, which now read `undefined`.

## 3. The submit file

CERN's recommended form (batchdocs, see Sources): `request_gpus` plus the `gpus_*` property commands,
which HTCondor turns into a `require_gpus` expression. CERN advises **against** pinning a device name
(`regexp("A100", GPUs_DeviceName)`): it often means long waits.

```
executable              = gpu_job.sh
arguments               = $(cmd)
request_gpus            = 1
gpus_minimum_capability = 8.0
gpus_maximum_capability = 8.0
gpus_minimum_memory     = 12GB
request_cpus            = 4
request_memory          = 16 GB
+JobFlavour             = "longlunch"
output                  = logs/gpu.$(ClusterId).$(ProcId).out
error                   = logs/gpu.$(ClusterId).$(ProcId).err
log                     = logs/gpu.$(ClusterId).log
should_transfer_files   = YES
when_to_transfer_output = ON_EXIT
queue
```

Rules:
- **Flavour:** CERN's GPU nodes are grouped for `espresso`, `longlunch` and `nextweek` only; use the
  shortest that fits. (`workday` / `tomorrow` are not GPU subhostgroups.)
- **Same hardware for comparisons:** pin a *capability range*, not a name. With today's pool,
  min = max = 8.0 selects the A100s; 9.0 selects H100/H200; 7.0 V100; 7.5 T4. Re-check with
  `gpu_pool.sh` before relying on this: a new model with the same capability would join the range.
- **MIG slices** (H100 partitions, names contain `MIG`) report no capability, so a capability constraint
  already excludes them. CERN's pages do not mention MIG; excluding them for timings is our rule.
- CUDA architecture for the build: capability 8.0 → sm_80, 9.0 → sm_90, 7.0 → sm_70, 7.5 → sm_75.
- Do **not** mark a job as both a benchmark and a GPU job (`+BenchmarkJob`): CERN says such jobs are never scheduled.
- Some GPU nodes are restricted by accounting group: check `condor_status -compact -gpus -const
  '!isundefined(SCond_vo_filter)' -af:hr Machine SCond_vo_filter` and your groups with `haggis rights`.
- GPU slots are scarce: one GPU per job unless there is a reason; remove queued jobs you no longer need.
  See who else is waiting: `condor_q -global -all -const '(requestGPUs > 0)'`.

## 4. The job wrapper (what every GPU job must do)

`templates/gpu_job.sh`:
1. Write `gpu_info.json`: `nvidia-smi --query-gpu=name,driver_version,memory.total,clocks.max.sm --format=csv`,
   the CUDA version, the host name and the date.
2. Build on the job's **local scratch** (`$_CONDOR_SCRATCH_DIR`), never on AFS (quota) or EOS (slow, risky).
   Copy back only results, never the build tree.
3. Run the command. For benchmarks: one warm-up run, then N ≥ 3 repeats; keep every repeat, report the median
   and the spread.
4. Record which other processes use the GPU before each run (`nvidia-smi --query-compute-apps`); on a whole
   GPU this must be empty, and a non-empty list makes the run invalid.
5. Copy back `gpu_info.json`, the results and the logs.

## 5. Checks before quoting a number

- `gpu_info.json` exists, names a whole GPU (no MIG), and is the same model as the reference.
- Same inputs, same number of events, same software build for both sides of a comparison.
- At least 3 repeats; spread below 5 % (otherwise say so).
- State the GPU, driver, CUDA and date next to every number.

## 6. Failure recovery

| Symptom | Remedy |
|---|---|
| Job idle for hours | the requested capability is busy: check `gpu_pool.sh` and `condor_q -global -all -const '(requestGPUs > 0)'`; widen the range only if the comparison allows it; check the accounting-group restriction |
| `no CUDA-capable device` | the slot is not a GPU slot: check `request_GPUs`; check the job actually landed on a GPU host |
| Build fails with wrong architecture | match `CUDA_ARCH` to the GPU model (section 3) |
| Timing spread > 5 % | another process on the GPU, thermal throttling, or too few events; rerun, never cherry-pick |
| Job held: memory | raise `request_memory`; builds need more than runs |

## Rules

- A human approves the first GPU submission of a new study (GPU time is shared and scarce).
- Never run benchmarks on MIG slices or on interactive nodes and present them as dedicated-GPU numbers.
- Never put credentials or tokens in submit files or job arguments.
- Results files always carry the GPU model and the caveats of the measurement.

## Sources (and how to update this skill)

Where each instruction comes from, checked on 20 Dec 2026:
- **CERN batch docs, GPU page:** https://batchdocs.web.cern.ch/gpu/index.html ("Last update: July 15, 2026").
  `request_gpus`, the `gpus_minimum/maximum_capability`, `gpus_minimum_memory`, `gpus_minimum_runtime` commands,
  the advice against device-name pinning, the espresso/longlunch/nextweek GPU subhostgroups,
  `condor_submit -interactive`, the accounting-group check, and "Benchmark + GPU jobs are not scheduled".
  Examples: https://batchdocs.web.cern.ch/gpu/examples.html
- **HTCondor users manual, jobs that require GPUs:**
  https://htcondor.readthedocs.io/en/latest/users-manual/submitting-a-job.html#jobs-that-require-gpus
  (the `require_gpus` mechanism behind the `gpus_*` commands).
- **The live pool** (`scripts/gpu_pool.sh`, i.e. `condor_status`): the GPU models, capabilities, memory,
  the MIG slices and the attribute names (`GPUs_DeviceName`, `GPUs_Capability`; `CUDADeviceName` /
  `CUDACapability` read `undefined`). Snapshot in section 2.
- **Our own rules, not CERN's:** excluding MIG slices and interactive nodes from quoted timings, the
  wrapper's provenance file and busy-GPU check, at least 3 repeats and the 5 % spread limit.
- `lxplus-gpu` is not described in CERN's batch docs; treat anything about it here as experience, not policy.

To update:
1. Re-read the two CERN/HTCondor pages above; note their "Last update" date here.
2. Run `scripts/gpu_pool.sh` and refresh the snapshot in section 2 and the capability → model map in section 3.
3. Re-test `templates/gpu_job.sub` with one short `espresso` job (`nvidia-smi` only) before changing any template.
4. Record the date and what changed in this section.
