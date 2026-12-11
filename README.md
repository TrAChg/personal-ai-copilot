# Personal AI Copilot & Second Brain Lakehouse

[![Python](https://img.shields.io/badge/Python-3.11+-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![React](https://img.shields.io/badge/React-18+-61DAFB?style=for-the-badge&logo=react&logoColor=black)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.0+-3178C6?style=for-the-badge&logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![Vite](https://img.shields.io/badge/Vite-6.0+-646CFF?style=for-the-badge&logo=vite&logoColor=white)](https://vitejs.dev/)
[![TailwindCSS](https://img.shields.io/badge/TailwindCSS-3.4+-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white)](https://tailwindcss.com/)
[![ChromaDB](https://img.shields.io/badge/ChromaDB-Vector_Store-FF6F00?style=for-the-badge)](https://www.trychroma.com/)
[![SQLite](https://img.shields.io/badge/SQLite-Lakehouse-003B57?style=for-the-badge&logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json&style=for-the-badge)](https://github.com/astral-sh/ruff)
[![Mypy Strict](https://img.shields.io/badge/Mypy-Strict-blue?style=for-the-badge)](https://mypy-lang.org/)
[![Tests](https://img.shields.io/badge/Tests-100%25_Passed-success?style=for-the-badge&logo=pytest&logoColor=white)](https://docs.pytest.org/)

A production-grade, enterprise-architected Second Brain combining **ChromaDB HNSW Vector Storage**, **GraphRAG Adjacency Networks**, **RAPTOR Hierarchical Trees**, and an **Autonomous Engineering Lakehouse**.

---

## 1. Architectural Highlights

1. **Modern Dual-Mode React SPA**:
   - **Tab 1: Knowledge Graph (GraphRAG)**: Interactive 2D canvas visualizing multi-hop conceptual relationships between architectures, algorithms, and models.
   - **Tab 2: Engineering Activity Lakehouse**: SQLite-backed activity timeline featuring an **interactive accordion breakdown** displaying the multi-subagent execution lifecycle (`CodeSubagent` → `TestSubagent` → `ReviewSubagent` → `WebAuditSubagent` → `GitDeploySubagent`).
   - **Tab 3: Technical Knowledge Chunks**: High-density knowledge cards featuring folder-level titles, click-to-expand full Markdown rendering, and ChromaDB vector indexing indicators.
   - **Tab 4: RAPTOR Hierarchical Trees**: Stanford-paper abstractive multi-scale trees rolling up leaf chunks (Level 0) into domain syntheses (Level 1) and an executive repository root (Level 2).
   - **Project Snapshots Explorer**: Visual regression and UI verification screenshots organized by individual project folders.

2. **Automated Semantic Heading-Aware Chunking**:
   - `dag.py` scans `data/documents/` (or `COPILOT_DATA_DIR/documents/`, bootstrapped from `seed/documents/`) and intelligently splits large Markdown files (up to 2 MB+) by heading boundaries (`#`, `##`, `###`) to ensure **0% truncation** in ChromaDB.
   - Automatically synthesizes Level-1 RAPTOR summary nodes for multi-section documents.

3. **Governed Lakehouse Engine**:
   - SQLite persistence strictly recording verified engineering milestones, unit test metrics, and gatekeeper approvals.

---

## 2. Directory Layout

```text
personal-ai-copilot/
├── pyproject.toml                         # Python package & CLI entrypoints (copilot, copilot-log, copilot-mcp)
├── README.md                              # System architecture and user guide
├── .env.example                           # Authoritative environment variable reference (COPILOT_*)
├── .gitignore                             # Excludes mutable data/*, frontend/dist/, and caches
├── log_activity.py                        # Backwards-compatible wrapper for copilot-log
├── run_copilot.py                         # Backwards-compatible wrapper for copilot
├── seed/                                  # Immutable starter seed data (bundled in wheel)
│   ├── documents/                         # Starter Markdown knowledge notes
│   └── sample_activities.json             # Starter lakehouse activity records
├── data/                                  # Gitignored mutable runtime directory (initialized on demand)
│   └── .gitkeep                           # Populated at runtime with documents/, chroma_db/, snapshots/, vault & SQLite DB
├── frontend/                              # Reactive Vite + React + Tailwind SPA
│   └── src/
│       ├── components/                    # ActivitiesTable, ChunksTable, RaptorTreeViewer, SnapshotsModal
│       ├── hooks/                         # useLakehouseData (REST polling & state)
│       └── types/                         # TypeScript interfaces
├── src/
│   └── personal_copilot/
│       ├── config.py                      # Cross-platform env configuration & idempotent bootstrap_data_dir()
│       ├── cli.py                         # Main CLI (copilot: init, serve, --demo, --audit-web, --recall, --sql)
│       ├── log_cli.py                     # Activity & note logger CLI (copilot-log: note, bugfix, sync)
│       ├── models.py                      # Strongly-typed dataclasses
│       ├── dag.py                         # Automated DAG scanner, optional git sync, & heading chunker
│       ├── rag/                           # ChromaDB vector store, GraphRAG, and Hybrid RRF engine
│       ├── lakehouse/                     # Governed SQL & activity store
│       ├── agents/                        # Autonomous gatekeeper & WebAuditSubagent
│       └── server/                        # Live HTTP server & stdio MCP server (copilot-mcp)
└── tests/                                 # Pytest suite (config, bootstrap, server security, CLI)
```

---

## 3. Quick-Start Guide

### A. Install, Configure & Build the Frontend

Install the Python package (which registers the `copilot`, `copilot-log`, and `copilot-mcp` CLIs; `python run_copilot.py` and `python log_activity.py` remain available as backwards-compatible wrappers) and compile the React SPA:

```bash
# Install Python package and dev dependencies
uv sync

# Build the React SPA (frontend/dist/ is gitignored)
cd frontend && npm install && npm run build && cd ..

# Initialize COPILOT_DATA_DIR with starter seed data (use --no-seed for an empty workspace)
copilot init
```

All runtime paths, server binding, CORS allowlist, and optional Git scanning are configured via `COPILOT_*` environment variables documented in [`.env.example`](.env.example). Variables are read directly from the process environment (`.env` files are not auto-loaded — export them in your shell or run with `uv run --env-file .env copilot ...`).

### B. Launch the Live React Dashboard
```bash
# Start the live web server (auto-seeds empty data dir when COPILOT_AUTO_SEED=1)
copilot serve --host 127.0.0.1 --port 8765
```
Open **http://127.0.0.1:8765** in your browser.

### C. Run Isolated Multi-Subagent Demo & WebAudit
```bash
# Run the gatekeeper demo in an isolated temporary directory (does not modify COPILOT_DATA_DIR)
copilot --demo

# Run WebAuditSubagent against COPILOT_FRONTEND_DIST/index.html (or pass an explicit HTML path)
copilot --audit-web
```

### D. Log an Activity or Trigger Daily DAG Sync
```bash
# Log a verified engineering bugfix / code commit into the Lakehouse
copilot-log bugfix --id "EVT-10" --project "personal-ai-copilot" --type "CODE_IMPL" --file "src/personal_copilot/config.py" --issue "Modular refactor" --fix "Built decoupled package structure" --tests 5 --status "RESOLVED"

# Trigger daily automated DAG sync across COPILOT_DATA_DIR/documents (and optional COPILOT_GIT_SCAN_ROOT)
copilot-log sync
```

### E. Recall Knowledge, Run Governed SQL & MCP Server
```bash
# Query knowledge from ChromaDB HNSW + BM25 RRF
copilot --recall "Self-Attention QKV"

# Run governed read-only SQL on engineering_activity_logs
copilot --sql "SELECT event_id, event_date, project_name, status FROM engineering_activity_logs ORDER BY rowid DESC LIMIT 5"

# Start the JSON-RPC 2.0 MCP server over stdio
copilot-mcp
```
