---
name: allen-build
description: Builds LHCb Allen (the GPU HLT1) from a branch, runs its throughput test and records per-algorithm timings, and prepares a draft merge request so the official Allen performance dashboard benchmarks it - standalone CUDA build on a GPU node's local scratch (CVMFS LCG toolchain, CUDA_ARCH matched to the GPU), the stack build when standalone is gone, the CI pp throughput options, sequence JSON generation, reference vs branch comparisons, and the known build pitfalls. Use for "build Allen", "Allen throughput", "HLT1 timing", "add an algorithm to Allen", "Allen sequence", "Allen MR dashboard", or before quoting any Allen events/s. GPU access itself is in gpu-batch-jobs.
---

# Allen build and throughput

How an agent builds Allen from a branch, measures it the way the Allen CI does, and gets comparable numbers.
GPU access (interactive, batch, which model) is in `gpu-batch-jobs`; everything there applies here.

## 1. Which build you can do

| Branch base | Build | Where |
|---|---|---|
| Allen before the standalone build was removed (late 2026) | **standalone**: `cmake -DSTANDALONE=ON` | any GPU node, minutes to ~1 h |
| current master or newer | **full stack**: `lb-stack-setup` (Allen inside the LHCb stack) or a nightly slot, run through the MooreOnline test bench | bigger: hours, plenty of disk |

Check first: `grep -n STANDALONE CMakeLists.txt` in the branch. If the option is gone, use the stack.
A draft merge request is built by the LHCb CI on top of current master, so a branch based on an old
master must be rebased before it can be benchmarked there.

## 2. Standalone CUDA build

Run on a GPU node, building on **node-local scratch** (`/tmp/$USER/...` interactively, `$_CONDOR_SCRATCH_DIR`
in a batch job). Never build on AFS (quota) or EOS.

```bash
source /cvmfs/lhcb.cern.ch/lib/LbEnv
TC=/cvmfs/lhcb.cern.ch/lib/lhcb/lcg-toolchains/<LCG_version>/<platform>.cmake   # e.g. LCG_108c, x86_64_v3-el9-gcc15+cuda13_3-opt
cmake -DSTANDALONE=ON -DCMAKE_TOOLCHAIN_FILE=$TC -DCUDA_ARCH=<arch> -DBUILD_TESTING=OFF <allen-source>
make -j24
```
- `CUDA_ARCH` follows the GPU: T4 75, V100 70, A100 80, H100/H200 90. Build per GPU model you run on.
- The source tree may stay on AFS (read-only use); the build tree and outputs must not.
- Record the toolchain file, the branch sha, and the external checkouts' dates with every result.

## 3. Inputs

- **Data:** the MDF that the Allen CI throughput test uses for the year (find it through Allen's CI test
  configuration and the LHCb TestFileDB; copy it to local scratch). Use the same file for every comparison.
- **Geometry:** `input/allen_geometries/<geometry-for-that-year>` in the source tree.
- **Parameter files:** `<build>/external/ParamFiles/`. If a sequence needs a model file that is not there
  (e.g. a JSON network), the run fails: a placeholder file is acceptable **for timing only**, must be
  documented next to the result, and must never be committed.
- **Sequences:** each sequence is a Python file in `configuration/python/AllenSequences/`; the build
  generates `<sequence>.json`. A new sequence must be added to the JSON generation in CMake.

## 4. Throughput run (same options as the CI pp throughput test)

```bash
cd <build>
./toolchain/wrapper ./Allen --params <ParamFiles> --sequence <seq>.json --mdf <file.mdf> -g <geometry> \
    -n 500 -m 500 -r <repetitions> -t 16
```
- Source of these options: `scripts/ci/test_config.yaml` (see Sources). Report the `events/s` line. Run each sequence at least 3 times; quote the median and the spread.
- Save with each run: date, host, `nvidia-smi` (model, driver, memory, clocks), the full command, the
  branch sha, the sequence, and the exit code.
- Per-algorithm times: Allen's timing/profiling output or `nsys profile`, for the "% of HLT1 time per
  algorithm" view the official dashboard shows.
- **Comparisons:** always reference vs change on the same GPU model, same build options, same input and same
  `-n/-m/-r/-t`. A change's cost = the difference in time per event with it on and off.
- Interactive lxplus-gpu numbers are indicative only (shared GPU); quoted numbers come from a whole-GPU
  batch job (`gpu-batch-jobs`) or the CI.

## 5. Adding an algorithm (pattern)

- Device code in `device/<area>/<algo>/` (`include/*.cuh`, `src/*.cu`): a `Parameters` struct of
  `DEVICE_INPUT/OUTPUT`, `HOST_INPUT/OUTPUT` and `MASK_INPUT`; an `<algo>_t : DeviceAlgorithm` with
  `set_arguments_size`, `operator()` and properties.
- Register it in the area's `CMakeLists.txt`; wire it in `configuration/python/AllenConf/` and a sequence in
  `AllenSequences/`; add the sequence to JSON generation.
- Small neural networks: reuse `Allen::MVAModels::MultiLayerFCNN` (JSON weights loaded in `update()`),
  and verify the exported weights against the training framework to float precision before timing.

## 6. The official numbers: a draft merge request

- The Allen CI benchmarks every merge request on the RTA test machines and shows per-algorithm timing against
  a master reference on the Allen performance dashboard.
- Opening an MR on the collaboration's repository is outward-facing and goes under the human's name: the agent
  prepares the branch (rebased on current master), the MR title ("Draft: [studies] ...") and description
  (purpose, dependencies, caveats), and the exact push command; **the human pushes or explicitly confirms**.
- Never mark it ready, never merge, never push to someone else's branch or to master.

## 7. Known pitfalls

| Symptom | Cause / remedy |
|---|---|
| CMake parse error after a merge | stray or duplicated line left by a merge in a `CMakeLists.txt`; fix and commit separately |
| External LHCb/Gaudi code fails to compile (missing macros such as `ODIN_WITHOUT_GAUDI`) | the externals moved on; pin their checkouts to a date matching the branch, record the date |
| `STANDALONE` option missing | branch is based on a master without the standalone build: use the stack (section 1) |
| Run fails: missing JSON/param file | a model file not in ParamFiles: placeholder for timing only, documented |
| Numbers jump between repeats | shared GPU or too few repetitions; move to a whole-GPU batch job |

## Sources (and how to update)

Checked on 20 Dec 2026 against the Allen repository (https://gitlab.cern.ch/lhcb/Allen), branch built:
graph-clustering study branch at `975038f702` (based on `dad45bb01f`, 14 Oct 2026). Paths are relative to the
Allen source tree; re-check them in the branch you build.

| What the skill says | Source |
|---|---|
| `STANDALONE` build option and toolchain handling (section 2) | `CMakeLists.txt` lines 14–16 and 40 (`if(STANDALONE)`) |
| Building, configuring sequences, adding algorithms and MVA models (sections 3, 5) | `doc/develop/add_algorithm.rst`, `doc/develop/configure_sequence.rst`, `doc/develop/add_mva_model.rst`, `doc/develop/tests.rst`, and `readme.md` |
| CI throughput options `-n 500 -m 500 -r 1000 -t 16` for pp, and the PbPb options (section 4) | `scripts/ci/test_config.yaml`, `target_args: throughput: pp: CUDA` (line 38); how CI uses it: `doc/ci/ci_configuration.rst` |
| CI reference input for pp: dataset `MEP_2025_pp_pD2_bu_321834_LHCb_ECEB01_BU_0`, geometry `geometry_run3_2025-v00.01`, sequence `hlt1_pp_default` (section 3) | `scripts/ci/test_config.yaml`, `minimal:` block (lines 46–51); the MDF itself is located through the LHCb TestFileDB |
| JSON-loaded MLP engine `Allen::MVAModels::MultiLayerFCNN` (section 5) | `device/utils/mva_models/include/MLP.cuh` |
| LCG toolchain (section 2) | `/cvmfs/lhcb.cern.ch/lib/lhcb/lcg-toolchains/LCG_108c/x86_64_v3-el9-gcc15+cuda13_3-opt.cmake` (exists on CVMFS, used for the T4 build) |
| Official per-algorithm dashboard (section 6) | https://lhcb-allenpr.web.cern.ch/ (e.g. `?build=lhcb-master-mr:<MR>&reference=lhcb-master:<build>&test=Allen_hlt1_pp_run4_data&mode=algorithms&metric=time_percent`) |
| Standalone build removed from newer master; MRs built on top of master (sections 1, 6) | observed on 20 Dec 2026: the collaborator branch rebased onto November 2026 master no longer has the standalone option; re-check with `grep -n STANDALONE CMakeLists.txt` |
| Pitfalls (section 7) | experience from the T4 build on 20 Dec 2026: a merge-leftover line in `device/calo/CMakeLists.txt`; LHCb/Gaudi externals pinned to 12 Oct 2026 because newer LHCb removed `ODIN_WITHOUT_GAUDI` |
| GPU access, models, flavours | the `gpu-batch-jobs` skill and its sources (CERN batch docs) |

To update:
1. Re-read `scripts/ci/test_config.yaml` and `doc/ci/ci_configuration.rst` in the branch you build; copy any
   changed options or inputs into section 4 and this table, with the date.
2. When a build fails for a new reason, add a row to section 7 and a source line here.
3. When the standalone/stack situation changes, update section 1 and the table.
