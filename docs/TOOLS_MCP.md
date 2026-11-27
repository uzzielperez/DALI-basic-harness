# Tools & MCP — what is already wired into DALI

> Website-ready page for dali-agent.web.cern.ch (`tools-mcp.html`).

## What MCP gives you

The **Model Context Protocol (MCP)** is a small standard for handing an agent
*tools* and *resources* that live outside its own process: a vector database, a
Git host, a document server. The agent sees a list of named tools with JSON
schemas; the server runs wherever it likes (a local Python process, a remote URL)
and answers calls.

Why it matters for DALI: an MCP server is how the orchestrator reaches a **RAG
brain**, **Overleaf**, or **GitLab** without any of that living in the model's
context window. The model calls `brain_search(...)`, gets back ranked chunks with
`doc_path`s, and cites them. The index, the embeddings, the credentials all stay
on the server side.

Two transport shapes:

- **local** — a command the harness spawns (`python .../rag_mcp_v2.py`). Good for
  a vector store on disk.
- **remote** — a URL (`https://gitlab.cern.ch/api/v4/mcp`). Good for hosted APIs.

## Inventory (what ships / what is configured here)

| Server | Kind | Backs | Key tools |
|---|---|---|---|
| `rag-memory` | local (`rag_mcp_v2.py`) | rebuilt chroma RAG indexes over the reconstruction brains | `rag_status`, `rag_search`, `rag_document`, `brain_list`, `brain_search` |
| `rag-ai-scientist` | local (`mcp_server.py`) | the `ras` corpus index + Overleaf bridge | `query_analysis_knowledge`, `search_papers`, `search_claims`, `retrieve_documents`, `get_skill`, `harness_run`, `overleaf_*` |
| `overleaf` | local (node `overleaf-mcp-server.js`) | Overleaf projects over Git | `overleaf_list_projects`, `overleaf_status`, `overleaf_list_files`, `overleaf_read_file`, `overleaf_sync_bundle` |
| `gitlab-cern` | remote (`gitlab.cern.ch/api/v4/mcp`) | CERN GitLab repos, MRs | repo/MR tools (Bearer `${GITLAB_TOKEN}`) |
| `lbap-app` | remote (`lbap.app.cern.ch/mcp`) | LHCb Analysis Productions | job/production tools |
| `handback` | local (`handback_mcp.py`) | encrypted agent-to-agent handoff links | `stage_handoff`, `read_handoff`, `stage_contribution` |

### The RAG brain (the one that links the vector DB to DALI)

`rag-memory` is the bridge the `dali` skill queries at stage start. It opens the
rebuilt chroma collections (the *reconstruction brains* — `lb2lg`,
`bs2phigamma`, `dali-ecal-gnn`, …) and exposes:

- `brain_list()` — registered brains + index health.
- `brain_search(query, top_k, repos=None)` — cross-repo cosine merge; returns
  hits with `doc_path` + score (~0.6+ is a strong match).
- `rag_search(rag_db, query, top_k)` / `rag_document(rag_db, path_contains)` /
  `rag_status(rag_db)` — single-index search, doc fetch, embedding health.

Nothing returned is trusted beyond its own text — always cite the `doc_path` the
server gave back. This is the `retrieve` node a LangGraph workflow would call
(see `docs/LANGGRAPH.md`).

## How MCP fits the gated loop

MCP tools feed **PLAN** and **VALIDATE** (find the reference, check a claim
against the corpus). They do **not** bypass the membrane or the sandbox:

- anything an MCP returns that gets quoted to the model still passes
  `membrane_filter.py`;
- EXECUTE-phase code still runs confined through `sandbox_run.sh`;
- a reference number is still never invented — if the brain has no hit, the
  answer is "not in repo", not a guess.

## Registering a server (Cursor / opencode)

Cursor — `~/.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "my-analysis-rag": { "command": "/path/mcp_env/bin/python",
                         "args": ["/path/to/.cursor/mcp_server.py"] },
    "overleaf":       { "command": "node",
                         "args": ["/path/to/overleaf-mcp-server.js"] },
    "gitlab-cern":    { "url": "https://gitlab.cern.ch/api/v4/mcp",
                         "headers": { "Authorization": "Bearer ${env:GITLAB_TOKEN}" } },
    "lbap-app":       { "url": "https://lbap.app.cern.ch/mcp/" }
  }
}
```

opencode — `~/.config/opencode/opencode.jsonc` under `"mcp"`, each entry
`{ "type": "local"|"remote", "command": [...] | "url": "...", "enabled": true }`.
Reload: Cursor `Ctrl+Shift+P` → "MCP: Reload".

## Credentials

| Secret | Lives in | Protection |
|---|---|---|
| Overleaf Git token | `.local_packages/overleafMCP-rw/projects.json` | gitignored |
| GitLab token | `$GITLAB_TOKEN` env var | never committed |
| RAG vector DB | `.cursor/rag_db/` | local only, gitignored |

Secrets go in env vars or gitignored files, never in version control; the
membrane's `secrets.patterns` redacts anything that slips through.

## Related

- `langgraph.html` — a `retrieve` node calling the RAG brain.
- `docs/AGENTS.md` — agents vs skills vs harnesses vs LangGraph.
- `membrane.html` / `sandbox.html` — the gates MCP output still passes through.
- `skills/handback/` — the encrypted handoff MCP.
