# doc-diff-gate

Keeps a document honest against a source inventory (code, config, a generated
list of flags/numbers). Golden checks: each quantity the doc quotes must appear
in `source/`. Negative control: a flag the source never sets must NOT be
"found". When it starts passing, the doc has drifted from the source.
