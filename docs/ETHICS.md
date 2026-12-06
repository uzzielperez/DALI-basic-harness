# Ethics — using a powerful tool well

> Website-ready page for dali-agent.web.cern.ch (`ethics.html`).

DALI gives an AI agent real reach into an analysis: it reads your code, runs your
jobs, walks the pipeline and writes documents. That is a lot of leverage over
months of other people's work, and it comes with obligations that no gate in this
harness can enforce for you. This page states them plainly.

## Power and responsibility

The tool is powerful. Let it not corrupt you. Use it wisely — and that includes
knowing when to **stop** using it.

- **Take breaks from it.** A long session in which every answer arrives instantly
  is a session in which you stop noticing when an answer is wrong. Step away
  periodically; come back and read the output as a stranger would.
- **Keep your own judgment in the loop.** The gated harness will tell you a step
  *passed*. That is a statement about the checks that exist, not about whether
  the result is physically sensible. You are the one who knows what the
  distribution should look like. The gate is not a substitute for your judgment,
  and on a disagreement the human decides — escalate rather than push through.
- **Do not let convenience set your thresholds.** It is always easier to relax a
  selection, widen a window or drop a control than to explain why the result
  moved. The harness deliberately makes that a *declared* change in config, not a
  quiet edit to an output.

## Intellectual honesty and credit

The tool can technically reverse-engineer other people's work and analyses: hand
it a paper, some options files and a legacy macro and it will reconstruct a
pipeline that reproduces the numbers. **Reproducing is not the same as
understanding, and neither is authoring.**

- **Do not take credit for things you have not done yourself.** If an agent
  reconstructed someone's selection, your contribution is the reconstruction and
  whatever you verified — not the original analysis.
- **If you are building on someone else's work, communicate with them directly**,
  or at the very least cite their work. A note or a conference slide built on
  someone's conference note without a word to them is not made acceptable by the
  tool having done the assembly.
- **Never invent a reference.** This is a hard rule in the harness itself: an
  agent must not fabricate a citation, a conference note number or an analysis
  name. If a number has no source, it stays blank and gets escalated to the
  human — it does not get filled in with something plausible.
- **Never edit an output to satisfy a gate.** Change the input or the config, and
  let the journal show what you did. A gate exists to make failure visible;
  editing the artefact to get past it destroys exactly the record you and your
  collaborators depend on. After three failed attempts, stop and escalate.

## What the harness already enforces

Some of this ethics is mechanical, and worth knowing so you do not duplicate it
or, worse, assume it covers more than it does.

| Concern | What the harness does | What it cannot do |
|---|---|---|
| Raw data exposure | Every file read goes through the **membrane**; pseudonyms and redaction are applied to anything quoted into model context | Stop you from pasting a number into a chat you control |
| Untrusted code | EXECUTE-phase code runs **confined** in the sandbox | Judge whether the physics in that code is sound |
| Reproducibility | Every attempt is journaled in `runs/<id>/`; gates have exit codes and declared remedies | Tell you the gate you wrote is the right gate |
| Fabrication | Gates reject invented references and unexplained blank-vs-number mismatches | Know what a real reference is |

## In short

Use the tool to do more, not to claim more. Take breaks, keep your judgment
yours, credit what you did not build, and let the journal show your work.

---

*This page is part of the beta documentation. It is guidance, not a licence or a
policy document, and it does not override your institution's or collaboration's
own rules.*
