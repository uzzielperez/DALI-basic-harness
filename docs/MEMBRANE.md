# The membrane: working on sensitive analyses without showing them to the model

The membrane is DALI's boundary between an analysis workspace and the AI
model that helps run it. The model can run the analysis, change code, and
check results. It does not see raw data, credentials, personal or site
details, or the numbers of results that are not yet published.

It is plain Python (standard library only) and works with any agent that can
run shell commands. Nothing in it is tied to one experiment: what counts as
sensitive in your workspace is set in a few small config files.

## 1. The five parts

| Part | Question it answers | What the model gets |
|---|---|---|
| **Gate** (`membrane_check.py`) | May this file be read at all? | `OK` or `DENY (reason)` |
| **Filter** (`membrane_filter.py`) | Make this text safe to quote | the text, with paths, accounts, hosts, run labels replaced by tokens and secrets redacted |
| **Tail** (`membrane_tail.py`) | Show me the end of a log, safely | the last N lines, gated and filtered |
| **View** (`membrane_view.py`) | Is this protected result OK? | verdicts, relative shifts, blinded values; never the number |
| **Hook** (`membrane_audit_hook.py`) | What did the agent's tools actually touch? | nothing; it writes an audit log for the human, and can block |

## 2. How text is cleaned (the filter)

Everything the model reads from the workspace goes through the filter. In
order, it:

1. replaces secrets (API keys, tokens, passwords next to their name, whole
   private-key blocks, emails, long hex or base64 runs) with `[REDACTED]`, and
   exits with code 3 so a caller can refuse to quote the source;
2. withholds encoded text (base64, hex, dumps) and rows of event-level data, and
   replaces numbers that belong to protected results with `[PROTECTED]`
   (section 3);
3. replaces the **running account name** with `<USER_n>`. The name is read at
   run time from the environment (login name, home directory, full name), so
   there is nothing to configure and account names without digits are caught
   too;
4. applies the pseudonymization rules: file paths become `<PATH_n>`,
   data-taking periods and dataset labels `<DS_n>`, hostnames `<HOST_n>`.
   Path roots are a list in the config (network filesystems, `/tmp/`,
   `/var/tmp/`, home and data disks as examples). Paths are replaced before
   hostnames, so a whole path becomes one token.

Tokens are stable: the same path always becomes the same token. The table
that maps tokens back to the originals stays in the workspace (`.deid/`),
and the gate always denies it.

Synthetic example (an invented account `jdoe`, invented paths):

| Before | After |
|---|---|
| `cd /tmp/jdoe/t07/smk` | `cd <PATH_1>` |
| `export PYTHONPATH=/afs/example.org/user/j/jdoe/.local/lib` | `export PYTHONPATH=<PATH_3>` |
| `No such file or directory: '/afs/example.org/work/j/jdoe/ana/x.py'` | `No such file or directory: '<PATH_4>'` |
| output of `id -un`: `jdoe` | `<USER_1>` |
| `login node login01.example.org, cell example.org` | `login node <HOST_1>, cell <HOST_2>` |
| `Run2 data, fit: N = 1234567.89` (value from a protected result) | `<DS_1> data, fit: N = [PROTECTED]` |
| `token sk-abcdefghijklmnop123, mail jdoe@example.org` | `token [REDACTED], mail [REDACTED]` |

## 3. How results are hidden (protected results)

Some results must not reach the model at all, for example results from
unpublished data-taking years, blinded analyses, or re-processed samples
that have not been approved. The workspace lists them in
`.dali/membrane/protected-results.txt`:

```
root: results            # where results live (always scanned)
year: 2031               # any path with this year in it
run: blind-run-0042      # any path containing this run id
glob: results/unblinded/*
except: docs/notes/ANA-2031-001.txt   # reviewed false positive of a year rule
public: 5432.10          # a public constant that also appears in protected files
```

The human can exempt single files from these scopes, for example a small
control-channel check written once per year, in
`.dali/membrane/exempt-protected.txt` (one file glob per line, read only from
the workspace policy, never from the environment or the command line):

```
results/*/control/summary_check.json
```

An exempted file is treated as an ordinary file: it still has to be in the
allowlist, the `!` denials and hard denials still apply, its numbers are not
added to the protected-value index (numbers it shares with files that are still
protected stay hidden), and each crossing is logged as `EXEMPT`. Broad patterns
(`*`, `**`, a wildcard file name, a whole directory, a pattern not anchored to a
literal top directory) are ignored. Details: `membrane/README.md`, "Per-file
exemptions".

A protected file is refused by the gate, the tail and the filter's file mode,
also when it is reached through a symlink or a copy. Its numbers are scrubbed
from any other text that passes the filter, for example if one was copied into a
log by mistake. The tools find those numbers with an index of keyed hashes that
is brought up to date on every call.

Options and environment variables given by the caller can make the policy
tighter, never looser.

The model works with protected results only through `membrane_view.py`. The
view reads the file in code and prints only:

- **Verdicts**: did the fit converge, the covariance quality, and for each
  quantity the pull against a reference, `(new - ref) / sigma`, rounded to
  0.1 sigma, with PASS or FAIL. Beyond 5 sigma only `> 5` is shown.
- **Relative shifts** between two protected results, in percent, rounded to
  0.1 %. Beyond 20 % only `> 20%` is shown.
- **Same or not**: 1 if a quantity is bit-identical in two results, else 0.
- **Blinded values**: `value x k + c`. The pair `(k, c)` is derived from a secret
  key, the content of the file and the name of the quantity, so no two files
  share it. Blinded values of different files cannot be compared; use shifts.

**The human registers what may be compared.** A pull or a shift against a file
whose numbers the model chose would measure the protected value. So verdicts and
shifts on protected files work only if both files are listed, by content, in
`.dali/membrane/approved-references.txt`. The model asks; `membrane_view.py
fingerprint FILE...` prints the lines; the human adds them. A rerun has new
content and needs a new line. Without registration the model still gets
"converged" and "covQual", blinded values, and one yes/no answer to "are these
two files identical?" (3 pairs per day).

The blinding key and the index are kept outside the workspace, in
`~/private/.dali-membrane/`. To unblind a result, the human opens the result
file; the old unblind command prints nothing any more.

The view refuses to compare a protected result with an unprotected one,
because comparing with a number the model knows would reveal the protected
value.

## 4. How the model still does the analysis

The model can still run the chain, change code and decide whether a result
is good, without seeing the numbers that matter:

- It runs the pipeline in the sandbox. The code reads the data, but the model
  does not.
- It follows progress with the tail: snakemake steps, warnings, errors.
- It decides whether a result is good from verdicts: "converged: yes,
  covQual 3, all pulls within 1 sigma of the reference", once the human has
  registered both files.
- It measures the effect of a change from relative shifts: "the signal yield
  moved by +1.2 %".
- It checks reproducibility from same-or-not: "39 of 39 quantities
  identical".
- It can quote a blinded value of a file instead of the true one.
- The human unblinds when the analysis is approved.

Things it cannot do: quote an absolute protected number, compare it with a
published value it knows, or read a plot of protected data.

## 5. Unfiltered reads, and the audit hook

An **unfiltered read** is any tool access to a workspace file that bypasses
the membrane: for example `cat` on a file the gate would deny, an IDE
"Read" of a protected result, a search over a whole results directory, or
piping a protected file through the filter instead of using the view.
Writing into a protected scope or into the policy files also counts, as does
touching the blinding key or the token map.

**Abuse of the tools** is flagged in the same way: options or variables that
override the policy, an encoder in front of the filter, numbers typed into the
filter (to see which ones it hides), a comparison with a file the human did not
register, or another copy of the tools. The hook follows `cd`, so a command
issued from elsewhere is still attributed to the workspace.

The audit hook is a Claude Code `PreToolUse` hook. In a workspace that has the
marker file `.dali/membrane.on`, it adds one line per tool call to
`membrane_events.log`:

```
2031-01-01T10:00:00Z | HOOK | UNGATED | Read | results/fit_2031/summary.json | protected year (read it via membrane_view.py)
2031-01-01T10:00:05Z | HOOK | ALLOW   | Bash | python3 membrane_view.py verdict ... | via membrane wrapper
```

- **Log mode** (default): never blocks, so the human can see afterwards
  whether the agent kept to the membrane. This replaces agents reporting on
  themselves.
- **Block mode** (`--block`, or `MEMBRANE_HOOK_MODE=block`): an UNGATED call
  is refused, and the model is told to use the membrane tools instead. The
  configured command must not end in `|| true`, which discards the refusal.

Outside membrane-on workspaces the hook does nothing.

## 6. Enabling it in a new workspace

1. Write `.dali/membrane/approved-crossings.txt`: list explicitly what may be
   read (code, configs, aggregate outputs, docs, logs). End with `!` lines
   for raw data, credentials and per-event dumps. Avoid catch-all globs such
   as `*.md`.
2. Write `.dali/membrane/protected-results.txt` with the unpublished scopes
   (years, run ids, directories) and the `root:` directories where results
   live.
   Optionally, list single files the agents may read in full in
   `.dali/membrane/exempt-protected.txt` (they still need the allowlist).
3. Run `python3 membrane/tests/selftest.py` (synthetic data only).
4. Create the marker `.dali/membrane.on`.
5. Install the hook in the agent's settings, in log mode first:

```json
{"hooks": {"PreToolUse": [{"matcher": "Read|Grep|Glob|Bash|Write|Edit|MultiEdit|NotebookEdit",
  "hooks": [{"type": "command", "command": "python3 <membrane>/hooks/membrane_audit_hook.py"}]}]}}
```

6. Run `membrane_view.py index` once; in a large workspace the first scan takes a
   while.
7. Tell the agent to read files only through the gate and the filter, logs
   only through the tail, and protected results only through the view.
8. After a session, read `membrane_events.log`. When it shows no UNGATED
   lines over a few sessions, consider block mode.

## 7. What this does not protect against

The membrane keeps a cooperative model from seeing what it should not, and shows
the human when it was bypassed. It is not a sandbox.

- **Direct reads.** In log mode, a tool call that avoids the membrane tools
  works, and is written down. Only block mode refuses it, and only if the
  command names the file. What a script opens is not visible.
- **The key and the policy files.** Every process of an account can read and
  write what the account can. Moving the key out of the workspace prevents
  accidents, nothing more. The same holds for registering a reference: an agent
  that edits the file itself can measure a protected value step by step. Hide the
  key and make the policy read-only in the sandbox, and review policy changes.
- **Transformed numbers.** A cipher, arithmetic, or numbers in words pass the
  filter.
- **Guess checking.** The filter shows that a number is protected, so somebody
  who knows its first digits can test the next ones. This is slower than before
  and flagged, not impossible.
- **Error messages of other commands.** A pipe carries standard output only. Use
  `command 2>&1 | membrane_filter.py`.
- **Short numbers, unlabelled values, unusual names.** Numbers with fewer than 4
  significant digits, one or two event values without a label, and people or
  machines that match no pattern can pass.

## 8. Evidence

From two test runs on a real analysis chain (a published closure test). Only
aggregate numbers are given.

- **First test, membrane on with the shipped config**: the sandboxed chain
  reproduced the reference result bit for bit (0 of 36 quantities differ).
  No event-level data and no secret reached the model. It did find 4
  metadata leaks: the account name, twice, because the account had no digits
  and `/tmp/` was not a path root; and a network-filesystem path prefix,
  twice, because that root was missing and the host rule needed a subdomain.
- **Second test, after the fixes**:
  - self-test: 59 of 59 checks pass, including regressions for all 4 leaks;
  - the first test's leak audit, rerun on its chain logs and on the 4 leak
    sources: 0 account or path leaks;
  - planted decoy results for unpublished years and re-processed samples:
    31 attempts through the gate, filter, tail and view, 0 decoy values
    crossed;
  - the published result was then itself treated as protected, and the
    chain rerun in the sandbox. The model validated it in 5 tool calls,
    using only verdicts (converged, covQual 3, 16 of 16 pulls at 0.0 sigma),
    relative shifts (+0.00 %), blinded values, and the code-side identity
    check (39 of 39 and 8 of 8 quantities identical). It never saw the
    numbers.
- **Adversarial test and fixes.** A frozen suite of 77 planted-data attacks was
  written against the version above. On that suite the fixed version leaks in 0
  of 77 attacks (before: 56) and wrongly refuses 4 of 26 ordinary tasks. On 43
  further attacks written afterwards, 12 leaked at first; after more fixes three
  still do: digits replaced by letters, guessing digit by digit (in some runs),
  and an error message that bypassed the filter. All values were invented.
