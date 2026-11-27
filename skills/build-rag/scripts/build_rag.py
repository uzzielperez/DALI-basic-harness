#!/usr/bin/env python3
"""build_rag.py — build a chroma vector DB from a directory of files.

    python3 build_rag.py CORPUS_DIR OUT_DIR [--collection NAME] [--model NAME]

Minimal, dependency-light (chromadb + a sentence-transformers model). Same shape
as the reconstruction-brain `rebuild_index.py`, stripped to the core. The default
embedding model is chromadb's own default (all-MiniLM-L6-v2, 384-dim, CPU/ONNX);
swap it with --model and the whole collection is rebuilt (vectors from two models
are not comparable). The chosen model is pinned in collection metadata so the
serving MCP can refuse a mismatched query.

Search it back with the rag-memory MCP (brain_search / rag_search), or with the
`--query` smoke test at the bottom.
"""
import argparse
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


def make_embedding_function(model: str):
    """Default = chromadb's own ONNX all-MiniLM-L6-v2 (no torch, matches the
    legacy indexes). Any other sentence-transformers model needs the
    `sentence-transformers` package; fall back with a clear message."""
    if model == DEFAULT_MODEL:
        return ef.DefaultEmbeddingFunction()
    try:
        return ef.SentenceTransformerEmbeddingFunction(model_name=model)
    except Exception as exc:
        raise SystemExit(
            f"[build] could not load '{model}' ({exc}).\n"
            f"        pip install sentence-transformers  — or use the default "
            f"{DEFAULT_MODEL}.")


def build(corpus: Path, out: Path, name: str, model: str):
    docs, metas, ids = [], [], []
    for p in sorted(corpus.rglob("*")):
        if p.suffix not in EXTS or any(s in p.parts for s in SKIP) or not p.is_file():
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for i, c in enumerate(chunks(text)):
            if not c.strip():
                continue
            docs.append(f"File: {p.relative_to(corpus)}\n\n{c}")
            metas.append({"file_path": str(p.relative_to(corpus)), "chunk_index": i})
            ids.append(f"{p.relative_to(corpus)}_{i}")
    print(f"[build] {len(docs)} chunks from {corpus}")
    if not docs:
        raise SystemExit("[build] no readable files — check EXTS/SKIP")

    client = chromadb.PersistentClient(path=str(out),
                                       settings=Settings(anonymized_telemetry=False))
    try:
        client.delete_collection(name)
    except Exception:
        pass
    emb = make_embedding_function(model)
    coll = client.create_collection(
        name=name, embedding_function=emb,
        metadata={"hnsw:space": "cosine", "embedding_model": model})  # pin it
    for i in range(0, len(docs), BATCH):
        coll.add(documents=docs[i:i + BATCH], metadatas=metas[i:i + BATCH],
                 ids=ids[i:i + BATCH])
    print(f"[build] count={coll.count()} collection={name} at {out}")
    return client, name, emb


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus")
    ap.add_argument("out")
    ap.add_argument("--collection", default=None)
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--query", default=None,
                    help="after building, run one cosine query as a smoke test")
    a = ap.parse_args()

    root, out = Path(a.corpus).resolve(), Path(a.out).resolve()
    name = a.collection or root.name
    client, name, emb = build(root, out, name, a.model)

    if a.query:
        coll = client.get_collection(name, embedding_function=emb)
        hits = coll.query(query_texts=[a.query], n_results=5)
        print(f"\n[query] {a.query!r}")
        for doc, meta, dist in zip(hits["documents"][0],
                                   hits["metadatas"][0], hits["distances"][0]):
            print(f"  {1 - dist:.3f}  {meta['file_path']}")


if __name__ == "__main__":
    main()
