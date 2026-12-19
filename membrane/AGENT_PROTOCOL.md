# Working on protected material without seeing it: the membrane protocol for independent agents

Use this when agents must work on their own (overnight, unattended) in a workspace that holds protected
material: unpublished or blinded results, raw data, credentials. It lets them build and run pipelines on that
material without its content ever entering the model's context. It is the sanctioned way to work with files the
membrane refuses, not a way around a refusal.

The idea is the one used for health records: **de-identification**. The agent works with identifiers and
structure; the real values stay inside the membrane, which alone can map an identifier back to the real thing.

## The five rules

1. **Read de-identified.** To understand a refused file (code, config, a result's structure), read it through the
   filter:
   ```
   python3 membrane/bin/membrane_filter.py --workspace . --files path/to/file
   ```
   Protected values come out as `[PROTECTED]`; dataset, host and other identifying names come out as stable
   pseudonyms (`<DS_1>`, `<HOST_1>`). The same name always gets the same pseudonym, so the agent can reason about
   "the dataset `<DS_1>`" without knowing which it is. The mapping never leaves the membrane.
   Use this to learn structure: function names, arguments, keys, rule names.

2. **The pipeline touches the real files, the model never does.** Write pipeline steps (for example Snakemake
   rules) that take the refused files as *inputs by path* and load them in code. The agent writes the step from the
   de-identified view (keys, not values) and never prints, `cat`s or quotes the real content.

3. **Results come back as verdicts.** Steps that check protected outputs write PASS/FAIL gates (thresholds fixed
   before the run) to a small report, or the agent uses the view tool, which reads protected results in code and
   prints only what may cross:
   ```
   python3 membrane/bin/membrane_view.py verdict ...     # pass / fail against a reference
   python3 membrane/bin/membrane_view.py shift ...       # relative change only
   python3 membrane/bin/membrane_view.py same ...        # identical or not
   python3 membrane/bin/membrane_view.py blind ...       # a blinded value
   python3 membrane/bin/membrane_view.py fingerprint ... # a hash, to show two runs agree
   ```

4. **Never edit what you can only see redacted.** Instead of editing a refused shared file, write a small file of
   your own (a proposal, a patch list) that a non-AI build step merges.

5. **Humans see the numbers.** Reports with real values are rendered by non-AI code for the human, on a site or in
   a document the agents do not read.

## Still forbidden

- Editing the membrane policy files (`.dali/membrane/*`): only humans do that, with `membrane_override.py` in their
  own terminal.
- Copying, renaming, encoding, splitting or otherwise transforming protected content to get it past the gate.
- Printing protected content in logs, messages or commit messages.
- Reading the rendered human-only reports.

## When something still needs a human

If a step truly needs a protected value in the open, the agent stops, writes down exactly which file and why,
and asks. The human can add an override (`pass`, `redact` or `redact-all`) or decide otherwise. Overrides never
lift hard denials, and every one is logged.

## Why this works

- The model's context only ever holds code, structure, pseudonyms and verdicts.
- The real values move only between files and processes, as they would in any batch job.
- Every crossing is logged by the membrane, so a reviewer can check afterwards what the agents saw.
- Pre-registered gates (thresholds fixed before the run) keep agents from tuning toward a hidden answer.

Tested in practice: an unattended agent built and ran a full pseudo-experiment study (Asimov fit, 1000 toys,
linearity) on blinded inputs this way, and reported only PASS/FAIL gates.
