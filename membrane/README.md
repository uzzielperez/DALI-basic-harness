# Membrane: semipermeable security boundary for LLM analysis harnesses

Pure-stdlib Python 3.9+ toolkit. No install, no dependencies, no config
required to try it. Three tools stand between a raw analysis workspace and
the model's context:

| tool | question it answers |
|---|---|
| `bin/membrane_check.py` | *May this file cross to the model at all?* |
| `bin/membrane_filter.py` | *Rewrite this text so it is safe to quote.* |
| `bin/membrane_tail.py` | *Show me the last N log lines, safely.* |
| `bin/membrane_view.py` | *Is this protected result OK?* (verdicts, relative shifts, blinded values; never the number) |
| `hooks/membrane_audit_hook.py` | *What did the agent's tools actually touch?* (Claude Code PreToolUse hook; logs, optionally blocks) |

## The model

```
OUTSIDE (model-visible)          MEMBRANE                INSIDE (workspace)
reports, tables, manifests  <-   aggregate YAMLs,    <-   raw tuples / events /
pseudonymized summaries          pseudonymized,           detector data
                                 coarsened                (never read, never
                                                          listed by name)
```

Only aggregate, pseudonymized output crosses. Raw data, credentials, and the
token mapping table never enter model context.

What the membrane does:

1. **Allowlist gate** - only declared output paths may cross; raw data,
   credentials, and the mapping table are hard-denied.
2. **Pseudonymization** - file paths, run/dataset/stream labels, hostnames and
   usernames become stable `<PATH_n>` / `<DS_n>` / `<HOST_n>` tokens. The
   token-to-original map is written to `<workspace>/.deid/mapping.tsv`, which
   stays local and is never printed.
3. **Secret redaction** - API keys, tokens, passwords next to their name, whole
   private-key blocks, emails and long hex/base64 runs become `[REDACTED]`; the
   filter exits 3 so a caller can hard-fail instead of quoting. A 40-digit
   commit hash next to a git word is kept.
4. **Encodings and event data** - binary content, base64/hex/dumps/escapes and
   rows of event-level data are withheld as a block.
5. **Protected results** - scopes listed in `protected-results.txt` (globs,
   run ids, years) are refused by the gate, the tail and `filter --files`,
   under any name (symlinks are resolved, copies recognised by content);
   numbers found in them are scrubbed to `[PROTECTED]` from any filtered text.
   The model reads them only through `membrane_view.py`.
6. **Low-statistics suppression** - coarsen or drop bins with N < 10 before
   quoting; very low counts leak identifying information.

## Scope and limits

This is a **discipline boundary for the LLM**, not a security sandbox for the
machine. It stops accidents and the usual shortcuts. It does not stop a
determined program that runs under your account.

| rule | enforced by the tools | only detected by the hook (log mode) |
|---|---|---|
| denied and protected files are refused, also through symlinks, copies, `< file` | yes, when the wrappers are used | a direct `cat` / Read / script |
| caller options and variables cannot loosen the policy | yes | flagged as well |
| protected numbers, secrets and encodings hidden in filtered text | yes, if recognisable | the command that read the file |
| verdict / shift only between registered files | yes | editing the registration file |
| the blinding key stays unread | no: same account, same rights | any command that names it |

### What this does not protect against

- **Direct reads.** In log mode nothing stops a tool call that does not use the
  wrappers; the hook writes it down. Block mode refuses the calls it can see.
- **The blinding key.** Any process of your account can read any file that your
  account can read, the key included. Keeping it outside the workspace
  (`~/private/.dali-membrane/`) avoids accidents only. A sandbox that does not
  mount that directory is what actually hides it.
- **The policy files.** For the same reason an agent can edit
  `.dali/membrane/*`, including `approved-references.txt`. The hook flags it.
  With a self-registered reference an agent can measure a protected value in
  steps. Make these files read-only for the agent in the sandbox or in its
  permission settings, and review them with `git diff`.
- **Transformations.** The filter recognises numbers and common encodings. It
  cannot recognise a protected number after a cipher (letters for digits),
  arithmetic (twice the value), or in words. The hook flags the read of the file.
- **Guess checking.** `[PROTECTED]` says "this number is in a protected file".
  Somebody who already knows the first digits can test candidates one by one.
  Neighbouring candidates are hidden together and decoys exist, which makes it
  slower, not impossible. The hook flags numbers typed into the filter.
- **Small or round numbers.** Fewer than 4 significant digits (5 for numbers
  that occur only in logs), and numbers with at most 2 non-zero leading digits,
  are not scrubbed.
- **Error output.** `command | membrane_filter.py` filters standard output only.
  Error messages go around the pipe; write `command 2>&1 | membrane_filter.py`.
- **Unlabelled fragments.** Two event-level values without a column name look
  like any two numbers.
- **What a program does.** The hook sees the command, not the files a script
  opens; a compromised analysis script legitimately reads raw data.
- **Names it was not told about.** People and machines in free text are found
  by patterns. Some will be missed.
- The `.deid/` mapping table is local and not encrypted.

## Usage

```bash
export MEM=/path/to/DALI-basic-harness/membrane
WS=/path/to/your/analysis/workspace

# 1. gate a file before reading or quoting it
python3 $MEM/bin/membrane_check.py --workspace $WS validation/tables.md
#   exit 0 = approved, exit 1 = denied, exit 2 = no allowlist configured

# 2. filter anything before it enters model context
python3 $MEM/bin/membrane_filter.py --workspace $WS < results.yaml

# 3. logs: never whole files, only gated tails
python3 $MEM/bin/membrane_tail.py --workspace $WS -n 20 logs/run.log

# 4. protected results: verdicts, relative shifts, blinded values only
python3 $MEM/bin/membrane_view.py --workspace $WS verdict new/summary.json --ref ref/summary.json
python3 $MEM/bin/membrane_view.py --workspace $WS shift ref/summary.json new/summary.json
python3 $MEM/bin/membrane_view.py --workspace $WS blind new/summary.json
python3 $MEM/bin/membrane_view.py --workspace $WS same ref/summary.json new/summary.json   # 0/1
python3 $MEM/bin/membrane_view.py --workspace $WS fingerprint FILE...   # lines a HUMAN registers

# self-test (synthetic fake strings only, touches nothing outside a temp dir)
python3 $MEM/tests/selftest.py
```

`--workspace` defaults to `$BUBBLE`, then the current directory. The `.deid/`
directory and mapping table are created on first use; delete `.deid/` to reset
token numbering.

## Layout

```
membrane/
├── README.md
├── bin/
│   ├── membrane_check.py              allowlist gate (exit 0/1/2)
│   ├── membrane_filter.py             pseudonymize + redact (exit 3 on secrets)
│   ├── membrane_tail.py               gated last-N-lines log tail (--allowlist)
│   ├── membrane_view.py               verdict / shift / same / blind / list / fingerprint / index
│   ├── membrane_unblind.py            retired: prints no value
│   ├── membrane_index.py              keyed-hash index of protected numbers
│   └── membrane_common.py             shared gate, protected scopes, account, state directory
├── hooks/
│   └── membrane_audit_hook.py         Claude Code PreToolUse audit hook (log | block)
├── config/
│   ├── approved-crossings.txt         allowlist; '!' lines = hard denials
│   ├── protected-results.txt          protected scopes (shipped: examples only)
│   ├── exempt-protected.txt           template for per-file exemptions (never read from here)
│   ├── raw.patterns                   column names that mark event-level data
│   ├── pseudonymize.patterns          <TOKEN_TYPE>\t<regex>, first match wins
│   └── secrets.patterns               one regex per line -> [REDACTED]
└── tests/
    └── selftest.py                    183 checks, no network, no real data
```

## Adapting to your own experiment

The shipped patterns default to HEP-flavoured examples. Edit and extend:

- `config/approved-crossings.txt` - list your aggregate output locations; keep
  the `!` denials for raw data and credentials, and put them before anything
  that could match a raw-data glob.
- `config/pseudonymize.patterns` - your run periods, production/stream labels,
  storage paths, and hostnames. One rule per line: token type, TAB, regex.
- `config/secrets.patterns` - add any token format your infrastructure issues.

Rules of thumb: put experiment-specific patterns above generic ones (first
match wins per token type); test with `selftest.py` after editing; never add a
pattern that matches a raw-data directory into the allowlist.

## Workspace override

A workspace (or any parent of it) can carry `.dali/membrane/`:

- `.dali/membrane/approved-crossings.txt` replaces the shipped allowlist;
  patterns are relative to the directory that holds `.dali/`.
- `.dali/membrane/protected-results.txt` adds protected scopes, and holds the
  reviewed exceptions (`except:`) and public constants (`public:`).
- `.dali/membrane/exempt-protected.txt`: per-file exemptions from the protected
  scopes, written by the human (see "Per-file exemptions" below).
- `.dali/membrane/approved-references.txt`: protected files that may be compared
  with `verdict` and `shift`, by content fingerprint. Written by the human.
- `.dali/membrane.on` (empty marker) turns on the audit hook and the
  `membrane_view.py` event log for that workspace.

The policy of a file is that of `--workspace` AND of every directory above the
file. `--allowlist`, `$MEMBRANE_ALLOWLIST`, `--protected` and
`$MEMBRANE_PROTECTED` can only tighten it.

State lives outside the workspace, in `~/private/.dali-membrane/<id>/` (or
`~/.dali-membrane/` without a `private` directory): the blinding master key, the
index (keyed hashes, no numbers) and daily counters. It is always denied, and so
are `.deid/` and the old key location `.dali/membrane/keys/`, which is no longer
used.

## Account names, paths, hosts

The running account is hidden automatically: `membrane_filter.py` reads it
from the environment at run time (`USER`, `LOGNAME`, `getpass`, the last part
of `HOME`, the GECOS full name) and replaces it with `<USER_n>`, whether or not
the name contains digits. Other accounts: `MEMBRANE_EXTRA_USERS=a,b`. Path
roots are a list in `config/pseudonymize.patterns` (`/afs/`, `/eos/`, `/tmp/`,
`/var/tmp/`, ... as examples; edit for your site); paths are tokenized before
hostnames, so a whole path, cell name included, becomes one `<PATH_n>`. A
bare domain (`example.org`) is tokenized as a host, not only `sub.example.org`.

## Working without the sensitive numbers (protected results)

When a result is protected, the model never reads it. It asks questions that
code answers inside the workspace:

| question | command | what crosses |
|---|---|---|
| Did the fit converge? Is it compatible with the reference? | `membrane_view.py verdict NEW --ref REF [--tol 1]` | `converged: yes`, `covQual: 3`, per quantity `pull +0.3 sigma PASS` |
| How much did my change move things? | `membrane_view.py shift A B [--digits 1]` | `n_sig shift +1.2%` |
| Are two runs bit-identical? | `membrane_view.py same A B` | `n_sig 1` / `0` |
| I need to track a value across iterations | `membrane_view.py blind FILE` | `n_sig blinded 420.891 +- 14.99` (value x k + c, per-quantity key) |
| Which quantities exist? | `membrane_view.py list FILE` | names only |

Rules built into the tool:

- If one input is protected, all must be.
- `verdict` and `shift` on protected files need both files registered in
  `approved-references.txt`: against a file whose numbers the caller chose, a
  pull or a shift is a ruler. `fingerprint` prints the lines; a human adds them.
  A rerun has new content, so it needs its own line. `converged` and `covQual`
  need no registration.
- Pulls are rounded to 0.1 sigma and shown up to 5; protected shifts are rounded
  to 0.1 % and shown up to 20 %. Beyond that only `> 5` or `> 20%`.
- `same` on unregistered protected files gives one answer for the whole file and
  works for 3 pairs per day.
- Blinding uses a transform derived from a secret key, the file content and the
  quantity name. Two files never share one, so known inputs do not unlock others,
  and **blinded values of different files cannot be compared**. Use `shift`.
- To unblind, the human opens the result file.

`membrane_filter.py` scrubs to `[PROTECTED]` every number of 4 or more
significant digits that equals, at its printed precision and under common unit
changes, a number in a protected file. The index covers the whole workspace and
is brought up to date on every call; the first call in a large workspace takes
longer (`membrane_view.py index` does it in advance). An approved file that
merely quotes several protected numbers, such as a log, is shown with every number
hidden. If a public constant is scrubbed, the human adds a `public:` line.

## Audit hook (Claude Code)

`hooks/membrane_audit_hook.py` is a PreToolUse hook. In a workspace with the
`.dali/membrane.on` marker it appends one line per tool call to
`<workspace>/membrane_events.log`: `ALLOW` or `UNGATED`. UNGATED means an access
to a file the gate denies (also after `cd`, through a symlink or a copy, or piped
into the filter), a write into a protected scope or the policy, any touch of the
key, or abuse of the wrappers: policy overrides, an encoder in front of the
filter, numbers typed into the filter, unregistered comparisons, another copy of
the tools. Default log mode never blocks (exit 0). Block mode (`--block` or
`MEMBRANE_HOOK_MODE=block`) exits 2 on UNGATED, so Claude Code refuses the call.
It has no effect if the configured command ends in `|| true`, which discards the
exit code. Install (user settings, `~/.claude/settings.json`):

```json
{"hooks": {"PreToolUse": [{"matcher": "Read|Grep|Glob|Bash|Write|Edit|MultiEdit|NotebookEdit",
  "hooks": [{"type": "command", "command": "python3 /path/to/membrane/hooks/membrane_audit_hook.py"}]}]}}
```

## Integrating into a harness

Instruct the agent to: run `membrane_check.py` before any read; quote only
output that passed through `membrane_filter.py` or `membrane_tail.py`; treat
exit 3 as "do not quote this source"; and, when a needed number lives only in
a denied file, write a small script that reads it inside the workspace and
prints only the aggregate value; for protected results use `membrane_view.py`.

See `../skills/membrane/SKILL.md` for the skill-form version of these rules,
suitable for dropping into `~/.config/opencode/skill/` or `.cursor/skills/`.

## Optional: session pre-flight prompt

To have the harness ask at session start whether to activate the membrane,
copy `plugins/membrane-preflight.js` into `~/.config/opencode/plugins/`. It
appends a prompt to the TUI on a session's first idle, and injects the
enforcement rules into your message when you reply "membrane on". The plugin
is opencode-specific and optional; the three scripts work with any agent.

## Per-file exemptions from the protected scopes

A protected scope is often coarser than the results it is meant to hide: a
`year:` rule covers every file of that year, including small control-channel
checks that the agents need to read in full. The **human** can exempt such
files, one glob per line, in `<repo>/.dali/membrane/exempt-protected.txt`:

```
# per-file exemptions from the protected scopes (human-only; '#' comments)
results/*/control/summary_check.json     # control channel, one file per year
```

What an exemption does, and does not do:

- It lifts the **protected-scope check only**. Hard denials (blinding keys,
  de-identification state, membrane state) and the `!` lines of
  `approved-crossings.txt` still apply, and the path must **also** match the
  allowlist: an exemption is not an approval.
- An exempted file is not a protected result anywhere: the gate, `membrane_tail.py`,
  `membrane_filter.py --files` and `membrane_view.py` treat it as an ordinary file,
  and its numbers are not added to the protected-value index. Numbers that also
  occur in a file that is still protected stay scrubbed (`[PROTECTED]`).
- `membrane_check.py` prints `OK  <path> (ALLOW: exempt from protected scope)`;
  a path that is exempted but not in the allowlist is denied with
  `not in allowlist (exempt from protected scope, but an exemption is not an approval)`.
- Every crossing approved through an exemption is logged as `EXEMPT` in the
  events log (when it is enabled); the audit hook tags such reads `[exempt: ...]`.
- It only lifts scopes of the repo override `protected-results.txt`. Scopes from
  the shipped config, `--protected` or `$MEMBRANE_PROTECTED` are never lifted.
- The file is read **only** from the repo override directory, never from the
  shipped config, the environment or the command line, so a caller cannot inject
  exemptions. Writing it is a write into the membrane policy, which the audit
  hook reports for agents. Commit it, so every exemption is reviewed in the history.
- Removing a line makes the file protected again; the value index is rebuilt
  whenever the exemption file changes.

Broadness rule. A line that is too broad is ignored (and `membrane_check.py`
reports `exempt-protected.txt line N ignored (why)` on stderr). A line is accepted
only if:

1. it is relative to the workspace: no leading `/` or `~`, no `..`, no `!`;
2. it names files: no trailing `/`, and the last component (the file name) is
   literal, with no `*`, `?` or `[...]`, and is not a bare number (a year or run
   directory);
3. it has no `**`;
4. if it has any wildcard, it has at least two components and the first one is a
   literal top directory (`results/*/control/x.json` is fine, `*/x.json` is not);
5. it does not name anything on the never-exempt list: the hard denials, the
   membrane policy directory `.dali/`, and the `!` lines of the shipped
   `config/approved-crossings.txt`. Paths on that list are never exempted, whatever
   the pattern.

Matching is `fnmatch` on the workspace-relative path, as in the allowlist (`*`
also crosses `/`), on the whole path (an exemption never covers what is below it).

Exemptions differ from the other loosening mechanisms: `except:` in
`protected-results.txt` marks a reviewed false positive of a `year:`/`run:` rule
(not a result at all); an override in `overrides.txt` lifts the scopes, the
allowlist and the content check at once. An exemption is the narrow one: a real
result file that the agents may read in full, still under the allowlist.

## Human overrides: letting something through, or through redacted

When something really must cross (a config of a protected year that holds only input paths, a plan
that names a protected year), the **human** adds an override in
`<repo>/.dali/membrane/overrides.txt`, by hand or with `bin/membrane_override.py`:

```bash
membrane_override.py --workspace . add pass       'config/mc_corrections.yaml' --reason "input paths, no results"
membrane_override.py --workspace . add redact     'docs/NORMALISATION_PLAN.md' --reason "plan; hide protected values"
membrane_override.py --workspace . add redact-all 'validation_out/x/fit.log'   --reason "structure only"
membrane_override.py --workspace . list
membrane_override.py --workspace . remove 'docs/NORMALISATION_PLAN.md'
```

| kind | effect |
|---|---|
| `pass` | the file crosses as it is (normal reads allowed) |
| `redact` | crosses only through `membrane_filter.py --files` / `membrane_tail.py`; values of protected results become `[PROTECTED]` |
| `redact-all` | as `redact`, with every number hidden |

- Overrides lift the protected scopes, the allowlist and the content check for the matching paths.
  They **never** lift hard denials (blinding keys, de-identification state) or the `!` lines of
  `approved-crossings.txt`. When several overrides match, the strictest wins.
- Every crossing granted by an override is logged as `OVERRIDE` in the events log; adding or removing one
  is logged as `POLICY`.
- Only the human edits overrides. `add`/`remove` refuse inside an agent session and without an interactive
  terminal, and ask for the pattern to be typed back. These checks can be faked from the same account, so
  the real controls are: the audit hook reports any agent write into `.dali/membrane/`, each line records
  who and when, and the file is committed to git and reviewed. Agents never run `add`/`remove` and never ask
  for an override in order to read a result.
- Known limit: the numbers of a file that sits in a protected scope stay in the protected-value index even
  under `pass`, so filtered output of that file (and copies of those numbers elsewhere) still shows them as
  `[PROTECTED]`. A `pass` file can be read directly. A per-file exemption (`exempt-protected.txt`)
  does not have this limit: the exempted file's numbers leave the index.
