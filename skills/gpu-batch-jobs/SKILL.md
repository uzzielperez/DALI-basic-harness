---
name: gpu-batch-jobs
description: Runs GPU work (CUDA builds, model training, inference and throughput benchmarks) as HTCondor GPU jobs on CERN lxplus - request_GPUs, choosing a GPU model by GPUs_DeviceName / GPUs_Capability, avoiding MIG slices for benchmarks, building on the job's local scratch, recording the GPU, driver and CUDA versions with every result, and knowing when interactive lxplus-gpu is enough. Use for "GPU job", "request_GPUs", "run on an A100/H100/V100/T4", "benchmark on GPU", "throughput test on GPU", "lxplus-gpu", or before any timing measurement that will be quoted. Builds on batch-jobs (same preflight, flavours, waiter, status digest).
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
| Compile, debug, a quick check | interactive `ssh lxplus-gpu.cern.ch` | no queue; the GPU is **shared** with other users, so timings are noisy |
| Numbers you will quote (baselines, on/off comparisons) | **HTCondor GPU job**, whole GPU | the GPU is yours for the job; results repeat |
| Numbers comparable with a collaboration's reference | that project's CI (e.g. a draft merge request) | same hardware and inputs as everyone else |

Never quote a timing from interactive lxplus-gpu without saying so.

## 2. See what GPUs exist (do this first, it changes)

```bash
scripts/gpu_pool.sh          # counts slots per GPU model, compute capability and memory
```
It runs `condor_status -constraint 'TotalGPUs > 0' -af GPUs_DeviceName GPUs_Capability GPUs_GlobalMemoryMb`.
On 20 Dec 2026 the pool had A100 40 GB (cap. 8.0), H100 NVL (9.0), H200 (9.0), V100/V100S 32 GB (7.0),
T4 (7.5), and **MIG slices** of H100 (names contain `MIG`). Use the attribute names this command shows;
older pools used `CUDADeviceName` / `CUDACapability`, which now read `undefined`.

## 3. The submit file

```
executable            = gpu_job.sh
arguments             = $(cmd)
request_GPUs          = 1
request_CPUs          = 4
request_memory        = 16 GB
+JobFlavour           = "workday"
requirements          = regexp("A100", GPUs_DeviceName) && !regexp("MIG", GPUs_DeviceName)
output                = logs/gpu.$(ClusterId).$(ProcId).out
error                 = logs/gpu.$(ClusterId).$(ProcId).err
log                   = logs/gpu.$(ClusterId).log
should_transfer_files = YES
when_to_transfer_output = ON_EXIT
queue
```

Rules:
- `request_GPUs = 1` gives one whole GPU unless the slot is a MIG slice; exclude MIG for any timing.
- Pin the GPU model with `requirements` when results must be compared across runs. Use the same model
  for a baseline and for every change measured against it. Leave it unpinned only for builds or training
  where speed does not matter.
- Pick the CUDA architecture to match: A100 → sm_80, H100/H200 → sm_90, V100 → sm_70, T4 → sm_75.
- Ask for CPUs and memory honestly: a CUDA build wants 4–8 cores; a benchmark needs few.
- GPU slots are scarce: never request more than one GPU per job without a reason, and never leave
  idle jobs queued for a GPU you no longer need.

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
| Job idle for hours | the requested model is busy: check `gpu_pool.sh`; relax `requirements` only if the comparison allows it |
| `no CUDA-capable device` | the slot is not a GPU slot: check `request_GPUs`; check the job actually landed on a GPU host |
| Build fails with wrong architecture | match `CUDA_ARCH` to the GPU model (section 3) |
| Timing spread > 5 % | another process on the GPU, thermal throttling, or too few events; rerun, never cherry-pick |
| Job held: memory | raise `request_memory`; builds need more than runs |

## Rules

- A human approves the first GPU submission of a new study (GPU time is shared and scarce).
- Never run benchmarks on MIG slices or on interactive nodes and present them as dedicated-GPU numbers.
- Never put credentials or tokens in submit files or job arguments.
- Results files always carry the GPU model and the caveats of the measurement.
