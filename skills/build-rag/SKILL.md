---
name: build-rag
description: Builds a chroma RAG vector database from a corpus (code repo, papers, notes) with a chosen open-source embedding model, then registers it with the rag-memory MCP for brain_search. Use when dali needs a retrieval index over a corpus too big for context, or the user says build a RAG / build a brain / index this repo / vector database / embed the corpus / set up rag-memory.
---

# Build-RAG — subtask skill for the DALI orchestrator

Builds a persistent chroma vector index over a corpus, pins the embedding model
in the collection metadata, and verifies the index answers a known query before
handing control back. RAG is **optional**: load this only when a task must answer
from a corpus too large for the context window. The harness runs with zero RAG.

## How this skill relates to the orchestrator

- **loaded on demand** when a pipeline step needs retrieval (matched by the
  trigger words above);
- **does one job** — build + verify one index — then hands control back; it does
  not schedule other steps or drive the pipeline;
- **reuses the orchestrator loop**: exposes a *run* command and a *check*
  contract; the orchestrator wraps them in execute → validate → correct (max 3
  attempts, then escalate);
- **registered** in `state/pipeline.yaml` so the orchestrator knows the step.

## Purpose

Turn a directory of files into a queryable chroma collection that the
`rag-memory` MCP can serve (`brain_search` / `rag_search`), with the embedding
model recorded so search and build never disagree.

## Preconditions

- `pip install chromadb` — the default model ships as ONNX inside chromadb (no
  torch). A non-default sentence-transformers model additionally needs
  `pip install sentence-transformers`.
- A corpus directory (code, markdown, txt, yaml…). The builder skips
  `.git`/`venv`/`build`/`node_modules`/`data` and only reads `EXTS`.
- **Membrane:** if the corpus contains raw data or unpublished results, gate
  every read with `.dali/membrane/bin/membrane_check.py` and quote only
  `membrane_filter.py` output. The builder reads text files; keep raw event data
  out of the corpus.
- Runs confined: wrap the build in `sandbox/bin/sandbox_run.sh`.

## Embedding models (pick by hardware)

| Tier | Model | Size / RAM | Use when |
|---|---|---|---|
| small (default) | `sentence-transformers/all-MiniLM-L6-v2` | 22M / ~0.5 GB | code+docs baseline, laptops, CI |
| base | `BAAI/bge-base-en-v1.5` | 109M / ~1.5 GB | better retrieval, modern CPUs |
| large | `BAAI/bge-large-en-v1.5` | 335M / ~3 GB | best quality; many cores or GPU |

The model is written into `metadata["embedding_model"]`. **Rebuild the whole
collection when you switch models** — vectors from two models are not comparable,
and the serving MCP refuses a mismatched query.

## Steps

1. Build (default model):
   `sandbox/bin/sandbox_run.sh --workspace . -- python scripts/build_rag.py <CORPUS> <OUT>/rag_db --collection <name>`
2. Build with a chosen model:
   `… build_rag.py <CORPUS> <OUT>/rag_db --collection <name> --model BAAI/bge-base-en-v1.5`
3. Smoke-test the index answers a query you know the answer to:
   `… build_rag.py <CORPUS> <OUT>/rag_db --collection <name> --query "<a question whose answer is in the corpus>"`

### 🔗 LINK 1 — run command

`python scripts/build_rag.py <CORPUS> <OUT>/rag_db --collection <name> [--model M]`
Outputs: `<OUT>/rag_db/` (persistent chroma: `chroma.sqlite3` + vectors) and a
printed `count=<n> collection=<name>`. The orchestrator logs the attempt to
`state/log.jsonl`.

## Validation

### 🔗 LINK 2 — check contract

PASS iff **all** hold (the builder prints these; capture into a verdict file):
- `count >= 1` (the corpus produced chunks — empty means EXTS/SKIP mismatch);
- a known-answer query returns its expected `file_path` as the **top** hit with
  cosine similarity **≥ 0.4** (the default MiniLM baseline; tune per corpus);
- the collection metadata `embedding_model` equals the model requested.

Negative control (must FAIL): query a phrase deliberately absent from the corpus;
its top hit must be **< 0.4**. An index that scores a made-up match high is
grading nothing. Record the verdict in `state/rag_build.json`.

### 🔗 LINK 3 — register the step in `state/pipeline.yaml`

```yaml
- step: build_rag
  skill: build-rag
  needs: [index]              # upstream: corpus must be staged first
  run: "python scripts/build_rag.py docs/references state/rag_db --collection brain --model sentence-transformers/all-MiniLM-L6-v2"
  check:
    type: negative_control    # top-hit on a known query + a must-fail absent query
    file: state/rag_build.json
    key: top_hit_ok
    bound: 0.4
  outputs:
    - state/rag_db
    - state/rag_build.json
```

### 🔗 LINK 4 — capability-skill needs

| Need | Skill / server |
|---|---|
| Reads any data/results | `membrane` (always, before any read) |
| Serve the built index | `rag-memory` MCP (`brain_list` / `brain_search`) |
| Recall across existing brains first | `rag-memory` MCP `brain_search` — check one already covers it before building |

## Registering with the rag-memory MCP

After a PASS, point the `rag-memory` MCP (`rag_mcp_v2.py`) at `<OUT>/rag_db` so
`brain_list` shows it and `brain_search(query)` returns chunks with `doc_path` +
cosine score. The orchestrator then cites the returned `doc_path` — never trusting
the hit beyond its own text, never inventing a reference the brain didn't return.

## Failure Recovery

- `count=0` / "no readable files": corpus path wrong, or extensions excluded —
  fix `EXTS`/the path, do not lower the check.
- `could not load '<model>'`: `sentence-transformers` not installed, or offline —
  `pip install sentence-transformers`, or fall back to the default MiniLM. Report;
  do not silently downgrade the model.
- top-hit below bound on a query you expect to hit: corpus genuinely lacks the
  fact, or chunking split it — add the source file, or adjust `CHUNK`/`OVERLAP`.
  Never edit the verdict to pass.
- **Escalate to the human after 3 failed attempts** — change the input or the
  config, never the output or the reference.

## Definition of done

- [ ] `build_rag.py` produced `<OUT>/rag_db` with `count >= 1`
- [ ] known-answer query returns the expected file as top hit ≥ bound
- [ ] negative-control (absent phrase) top hit < bound
- [ ] `metadata.embedding_model` == requested model
- [ ] index registered with `rag-memory` MCP; `brain_list` shows it
- [ ] `state/pipeline.yaml` entry present and DAG-consistent
- [ ] attempt logged to `state/log.jsonl`
