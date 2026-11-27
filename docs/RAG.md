# Building an optional RAG brain — embeddings, models, and a minimal example

> Website-ready page for dali-agent.web.cern.ch (`rag.html`). Companion to
> `docs/TOOLS_MCP.md` (the `rag-memory` MCP that *serves* an index) — this page
> is about *building* the index it serves.

## Is a RAG required? No — it is optional

The harness runs with zero RAG: gates, the membrane and the sandbox are stdlib
Python. A RAG brain is an **optional** retrieval layer you add when a task needs
to answer from a large corpus (a code repo, a stack of papers) without stuffing
it all into the context window. You already have the **pipeline** (Snakemake
stages, the gated loop); this is the knowledge index that pipeline can query.

## Is there a skill that builds one? Yes — `build-rag`

There is a dedicated **`build-rag`** skill in the catalogue. It builds a chroma
index over a corpus, pins the embedding model in collection metadata, verifies a
known-answer query plus a must-fail negative control, and registers the result
with the `rag-memory` MCP. Load it when dali reaches a retrieval step or you say
"build a RAG / index this repo / vector database".

Related pieces that predate it and still apply:

- **`research-hedge`** — builds a small chroma "brain" of fetched papers, but
  only as an optional phase of a literature sweep, not as a general tool.
- **`harness-tutorial`** — teaches the `ras index` command (corpus → chunks →
  BM25/citations), the conceptual walkthrough.
- **`rag-memory` MCP** (`rag_mcp_v2.py`) — *serves* an already-built index
  (`brain_search`, `rag_search`); it does not build one.
- **`tools/rebuild_index.py`** (reconstruction-brain repo) and
  **`tools/build_rag.py`** — the builder the `build-rag` skill wraps into a
  reusable recipe; the minimal example below is that same shape.

## The default embedding model

`rebuild_index.py` uses chromadb's `DefaultEmbeddingFunction` —
**`sentence-transformers/all-MiniLM-L6-v2`** (384-dim, ONNX, ~0.5 GB RAM). It is
the default because it is fast, CPU-only, and matches the legacy indexes the MCP
serves. Swap it for any sentence-transformers model — pick by hardware:

| Tier | Model | Size / RAM | Use when |
|---|---|---|---|
| small (default) | `sentence-transformers/all-MiniLM-L6-v2` | 22M / ~0.5 GB | code+docs baseline, laptops, CI |
| base | `BAAI/bge-base-en-v1.5` | 109M / ~1.5 GB | noticeably better retrieval, modern CPUs |
| large | `BAAI/bge-large-en-v1.5` | 335M / ~3 GB | best quality; many cores or GPU |

The `dali` onboarding gate (`dali_onboard.py`) offers exactly these three tiers
and recommends one from detected CPU/RAM. **Pin the model in the collection
metadata** — a search must use the *same* model that built the index, or scores
are meaningless.

## Minimal example — build a vector DB in ~20 lines

`pip install chromadb` (the default model ships as ONNX inside chromadb, so no
torch needed; a non-default sentence-transformers model pulls `sentence-transformers`).
This is the same shape as `rebuild_index.py`, stripped
to the core so you can see every step.

```python
#!/usr/bin/env python3
"""build_rag.py — build a chroma vector DB from a directory of files.
    python3 build_rag.py CORPUS_DIR OUT_DIR [--collection NAME] [--model NAME]
Search it back with the rag-memory MCP, or inline (bottom of this file)."""
import sys, argparse
from pathlib import Path
import chromadb
from chromadb.config import Settings
from chromadb.utils import embedding_functions as ef

EXTS = {".py", ".md", ".txt", ".rst", ".yaml", ".yml", ".toml", ".cpp", ".h"}
SKIP = {".git", "__pycache__", "venv", ".venv", "build", "node_modules", "data"}
CHUNK, OVERLAP, BATCH = 1000, 200, 64
DEFAULT_MODEL = "sentence-transformers/all-MiniLM-L6-v2"   # 384-dim, CPU, ONNX

def chunks(text):
    for i in range(0, len(text), CHUNK - OVERLAP):
        yield text[i:i + CHUNK]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus"); ap.add_argument("out")
    ap.add_argument("--collection", default=None)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    a = ap.parse_args()
    root, out = Path(a.corpus), Path(a.out)
    name = a.collection or root.name

    docs, metas, ids = [], [], []
    for p in sorted(root.rglob("*")):
        if p.suffix not in EXTS or any(s in p.parts for s in SKIP) or not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for i, c in enumerate(chunks(text)):
            if not c.strip():
                continue
            docs.append(f"File: {p.relative_to(root)}\n\n{c}")
            metas.append({"file_path": str(p.relative_to(root)), "chunk_index": i})
            ids.append(f"{p.relative_to(root)}_{i}")
    print(f"[build] {len(docs)} chunks from {root}")

    client = chromadb.PersistentClient(path=str(out),
                                       settings=Settings(anonymized_telemetry=False))
    try:
        client.delete_collection(name)
    except Exception:
        pass
    emb = (ef.DefaultEmbeddingFunction() if a.model == DEFAULT_MODEL
           else ef.SentenceTransformerEmbeddingFunction(model_name=a.model))
    coll = client.create_collection(
        name=name, embedding_function=emb,
        metadata={"hnsw:space": "cosine", "embedding_model": a.model})  # pin it
    for i in range(0, len(docs), BATCH):
        coll.add(documents=docs[i:i+BATCH], metadatas=metas[i:i+BATCH],
                 ids=ids[i:i+BATCH])
    print(f"[build] count={coll.count()} collection={name} at {out}")

if __name__ == "__main__":
    main()
```

Search it back (same model, same collection). Verified on a 2-file toy corpus:
the query *"which embedding model is the default?"* returns `embed.md` at
cosine **0.53** and `gates.md` at **0.03** — the right chunk wins.

```python
coll = client.get_collection(name, embedding_function=emb)
hits = coll.query(query_texts=["how does the gate decide pass?"], n_results=5)
for doc, meta, dist in zip(hits["documents"][0], hits["metadatas"][0], hits["distances"][0]):
    print(round(1 - dist, 3), meta["file_path"])   # cosine similarity, ~0.6+ = strong
```

## Swapping the embedding model

One flag, nothing else changes — but rebuild the whole collection when you
switch (vectors from two models are not comparable):

```bash
python3 build_rag.py ~/myrepo ./rag_db --model BAAI/bge-base-en-v1.5
```

The `--model` is written into `metadata["embedding_model"]`; the serving MCP
reads it and refuses to query a collection with a mismatched model.

## How it plugs into the pipeline

Once built, register the index with the `rag-memory` MCP (`rag_mcp_v2.py` →
`brain_list` / `brain_search`). The `dali` orchestrator then queries it at stage
start with `brain_search(query)`, gets ranked chunks with `doc_path` + cosine
score, and **cites the `doc_path`** — never trusting the hit beyond its own text,
and never inventing a reference the brain didn't return.

## Related

- `tools-mcp.html` — the `rag-memory` MCP that serves this index.
- `langgraph.html` — a `retrieve` node calling `brain_search`.
- `skill-harness-tutorial.html` — `ras index` and the gated retrieval loop.
- `skill-research-hedge.html` — the one skill that builds a small brain today.
