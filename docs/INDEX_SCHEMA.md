# Code graph format (`index` stage) — schema 1.0

Written by `index_code.py` (`.dali/bin/index_code.py` in an installed
workspace; source `skills/dali/scripts/index_code.py`; `dali-index-code` in
`rag-ai-scientist >= 0.2.8`). JSON Schema:
`skills/dali/schemas/code_graph.schema.json` (installed to
`.dali/schemas/`). Validate with `index_code.py check <file>...`.

The same layout is used by all three documents, so they can be merged:

| `document` | Written by | Default path |
|---|---|---|
| `code_graph` | `index_code.py [scan] ROOT... -o FILE` | `state/code_graph.json` |
| `trace_edges` | `index_code.py trace STRACE_LOG... -o FILE` | `state/trace_edges.json` |
| `merged` | `index_code.py merge GRAPH... -o FILE` | (choose) |

## Top level

| Field | Type | Meaning |
|---|---|---|
| `schema_version` | string | `"1.0"`. A new major number means a breaking change; readers ignore unknown fields. |
| `document` | string | `code_graph` \| `trace_edges` \| `merged` |
| `generator` | object | `name`, `version`, `args` (roots, excludes, size limit) |
| `generated_at` | string | UTC ISO-8601 |
| `roots` | [string] | code roots (workspace-relative) or strace log names |
| `node_count`, `edge_count` | int | lengths of `nodes`, `edges` |
| `edges_by_kind` | {kind: int} | edge counts per `kind` |
| `edges_by_tag` | {static, traced, inferred: int} | the provenance split `report` quotes |
| `stats` | {name: int} | `files_scanned`, `dirs_pruned`, `skipped_large`, `symlinks_out_of_roots`, `symlinked_dirs_not_followed`, `system_paths_dropped`, `failed_opens`, ... |
| `nodes` | [node] | sorted by `id` |
| `edges` | [edge] | sorted by source, target, kind |

## Node

| Field | Meaning |
|---|---|
| `id` | unique. Files: workspace-relative POSIX path. Otherwise prefixed: `rule:<name>`, `artifact:<pattern>`, `module:<name>`, `proc:<pid>` |
| `path` | file path when there is one (for a rule: the Snakefile defining it; for an artifact: the pattern), else `null` |
| `kind` | `source` (indexed code file), `rule` (Snakemake rule/checkpoint), `artifact` (Snakemake input/output/log pattern), `module` (unresolved import), `external` (referenced file outside the roots), `data` (referenced data product), `process` (traced pid), `file` (other traced path) |
| `lang` | `python`, `cpp`, `shell`, `yaml`, `toml`, `config`, `gaudi-opts`, `cmake`, `make`, `snakemake`, `script` |
| `pattern` | artifacts only: the path has `{wildcards}` |
| `metrics` | open object: `bytes`, `lines`, `functions`, `classes`, `includes`, `entrypoint`, `parse_error`, `rules`; rules: `line`, `type`, `n_input`, `n_output`; processes: `pid`, `exe`, `argv` |

`external` and `data` nodes are references by name only: the indexer never
opens or stats them.

## Edge

| Field | Meaning |
|---|---|
| `source`, `target` | node ids; the edge is directed source -> target |
| `kind` | see below |
| `edge` | provenance tag: `static` (literal reference resolved to an exact file), `inferred` (heuristic: basename match, Snakemake wildcard pattern, output-to-input pattern match), `traced` (seen at run time) |
| `evidence` | static/inferred: `file`, `line`, `text`, plus `reason` for inferred; traced: `file` (log name), `line`, `pid`, `syscall`, `flags` |

Edge kinds. Static scan: `import`, `include`, `reads`, `writes`, `exec`,
`source`, `references`, `config_ref`, `cmake_subdir`, `cmake_include`,
`builds`, `defines_rule` (Snakefile -> rule), `snakemake_include`,
`rule_input` (artifact -> rule), `rule_output` (rule -> artifact),
`rule_script`, `rule_shell`, `rule_dep` (producer rule -> consumer rule),
`matches_pattern` (artifact pattern -> concrete path referenced in code).
Trace: `execve`, `runs_script`, `spawns`, `reads`, `writes`.

## Compatibility with the pre-1.0 demo indexer

The earlier demo script wrote `src`/`dst`/`type` and `external` text on edges.
1.0 uses `source`/`target` and `kind`, and gives every referenced path its own
node. The `edge` tag field and its values are unchanged.
