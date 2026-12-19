---
name: batch-jobs
description: Runs pipeline steps as batch jobs, HTCondor on CERN lxplus first and Slurm second - submit files with JobFlavour chosen from the expected wall time and request_cpus, a waiter job for "after" dependencies, every Snakemake submission restricted with --allowed-rules and preceded by a dry-run guard that exits nonzero if any other rule or another slice's output would run, committed code only, never --unlock while others run, never mtimes set backwards, an EOS circuit breaker, Kerberos/grid-proxy preflight and a job-status digest. Use for "submit to condor", "run this on the batch", "HTCondor", "Slurm", "job flavour", "waiter job", "held jobs", "job status", or before any long Snakemake run on a shared node.
---

# Batch jobs

How an agent runs pipeline steps on a batch system without damaging shared state: the wrong rule, another
slice's outputs, a lock taken from a running job, or a hanging EOS mount. HTCondor on lxplus is the main
backend; Slurm is described in section 5. Part of `analysis-chain`.

Files: `scripts/make_submit.py` (submit-file and job-script generator), `scripts/dryrun_guard.py` (the
guard), `scripts/job_digest.py` (status digest), `scripts/preflight.py` (credentials, committed code, locks,
EOS circuit breaker), `agent.md`, `tests/test_batch.py` (condor, slurm and EOS mocked). Stdlib only.

## 0. Hard rules

1. **Restrict every submission.** Every Snakemake job runs `--allowed-rules <the rules of this task>` and a
   target of its own slice. Before it runs, `dryrun_guard.py` dry-runs the same command and **exits nonzero
   if any job's rule is not allowed or any output belongs to another slice**. The generated job script
   does this for you; a hand-written one must too.
2. **Commit code before jobs use it.** Jobs on a shared tree run whatever is on disk when they start. The
   generator refuses a dirty tree and the job script refuses to run if HEAD moved or code changed since it
   was generated. Parallel agents commit shared code first, then submit.
3. **Never `--unlock` while others run.** A lock means another Snakemake may be writing. Check
   `condor_q` and `ps`; if anything of the same workflow runs, wait. Unlocking is for the human after
   checking. `--touch`, `--forceall` and `--cleanup-metadata` are never part of a batch job.
4. **Never set mtimes backwards** (`touch -d`, `touch -r`) to stop Snakemake re-running something. Fix the
   trigger instead (`--rerun-triggers mtime`, or a rule that is genuinely up to date), or ask.
5. **EOS circuit breaker.** If an EOS path does not answer, stop and report the path. Never retry it in
   parallel or from more processes. `preflight.py --probe PATH` stats once with a timeout; on a hang it
   writes `state/eos_breaker.json` and every later preflight refuses until a human deletes it.
6. **Credentials are the human's.** Kerberos (`klist -s`) for HTCondor and EOS; a VOMS proxy for grid
   access is created by the human in their own terminal. The agent checks, never creates or prints them.
7. **Output to large storage, logs small.** Job outputs go to project or EOS space, not the AFS home; log
   directories exist before submission (HTCondor does not create them).
8. **One task, one batch.** Do not resubmit or remove jobs that another task owns; name batches by task
   and slice (`batch_name`).

## 1. HTCondor on lxplus

```bash
python3 scripts/preflight.py --repo . --code-paths Snakefile rules scripts
python3 scripts/make_submit.py --name fit_2024a --repo . --target all_fit_2024a \
    --allowed-rules massfit fit_gate --slice 2024a --slices 2024a,2024b \
    --hours 3 --cpus 2 --memory 4000 --env env.sh --logdir logs/batch --outdir batch
mkdir -p logs/batch && condor_submit batch/fit_2024a.sub
```

- **JobFlavour** from the expected wall time times 1.5: `espresso` 20 min, `microcentury` 1 h, `longlunch`
  2 h, `workday` 8 h, `tomorrow` 1 d, `testmatch` 3 d, `nextweek` 1 week. Longer: split the job.
- **request_cpus** equals `--cores` of the Snakemake inside, and `OMP_NUM_THREADS` is set to it, so the
  job does not use more cores than it asked for. `request_memory` in MB.
- `getenv = False`: the job sources its own environment file (`--env`), it does not inherit the shell.

## 2. Waiter jobs (after-dependencies)

HTCondor has no simple "after job X"; use a **waiter**: a job that starts at once and waits.

- `--after-files F... --since EPOCH`: waits until every file exists and is newer than EPOCH (the time the
  upstream job was submitted), then `--settle` seconds for the upstream job to release its lock.
- `--after-cluster ID`: waits until cluster ID has left the queue.
- The waiter's own `--allowed-rules` exclude every upstream rule, so it can never overlap the upstream job.
- The flavour includes the waiting time. For long chains of many steps, DAGMan is the alternative.

## 3. Status digest

```bash
python3 scripts/job_digest.py --logs logs/batch            # condor_q -json for the current user
```

A markdown block: held jobs (with the hold reason) and nonzero `snakemake exit` lines first, then idle /
running / held per batch. Exit 1 when something needs a human. It never prints job arguments or
environment. Send it with the workspace's notifier; public channels carry public information only.

## 4. Before and after

- Before: `preflight.py` passes; the dry-run guard passes locally; the slice and rule list are those of the
  task on the board.
- After: the digest shows no held job; `snakemake exit 0` in the log; the step's gate file says pass.
  A failing job is diagnosed from its `.err` and log, fixed in code, committed, and resubmitted once.

## 5. Slurm

`make_submit.py --backend slurm` writes `<name>.sbatch` with `--cpus-per-task`, `--mem`, `--time` (expected
time times 1.5) and `--dependency=afterok:<jobid>` from `--after-job` (Slurm supports dependencies
natively, so no waiter is needed). The job body, the commit check, the dry-run guard and the
`--allowed-rules` restriction are the same. Status: `squeue -h -o "%i|%j|%T|%M|%r" > q.txt` then
`job_digest.py --slurm-text q.txt`.

## 6. Test

```bash
python3 skills/batch-jobs/tests/test_batch.py
BATCH_SNAKEMAKE="snakemake" python3 skills/batch-jobs/tests/test_batch.py   # also against a real snakemake
```

## 7. Report

Batch names, cluster or job ids, flavour, slices and allowed rules, the guard output, and the digest.
Never print tokens, proxies or job environments.
