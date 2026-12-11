"""Data Extractor Service."""

from __future__ import annotations

import contextlib
import datetime
import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any

from personal_copilot.config import (
    get_chroma_db_dir,
    get_documents_dir,
    get_lakehouse_db_path,
    get_snapshots_dir,
    get_vault_json_path,
)


def check_and_auto_sync_documents(data_dir: Path | None = None) -> bool:
    """Trigger DAG sync when documents are newer than knowledge_vault.json."""
    docs_dir = get_documents_dir(data_dir)
    vault_path = get_vault_json_path(data_dir)
    if not docs_dir.exists():
        return False
    try:
        doc_files = list(docs_dir.rglob("*.md")) + list(docs_dir.rglob("*.txt"))
        if not doc_files:
            return False

        vault_mtime = vault_path.stat().st_mtime if vault_path.exists() else 0.0
        needs_sync = any(f.stat().st_mtime > vault_mtime for f in doc_files)

        if needs_sync:
            from personal_copilot.dag import run_daily_knowledge_dag

            run_daily_knowledge_dag(data_dir=data_dir)
            return True
    except Exception:
        pass
    return False


def extract_live_data(data_dir: Path | None = None) -> dict[str, Any]:
    check_and_auto_sync_documents(data_dir=data_dir)
    vault_path = get_vault_json_path(data_dir)
    db_path = get_lakehouse_db_path(data_dir)
    chroma_dir = get_chroma_db_dir(data_dir)
    snapshots_dir = get_snapshots_dir(data_dir)

    vault_data: dict[str, Any] = {"chunks": [], "knowledge_graph": {}}
    if vault_path.exists():
        with contextlib.suppress(Exception):
            vault_data = json.loads(vault_path.read_text(encoding="utf-8"))

    chunks = vault_data.get("chunks", [])
    raw_graph = vault_data.get("knowledge_graph", {})

    node_set: set[str] = set(raw_graph.keys())
    forward_edges: list[dict[str, str]] = []
    for src, neighbors in raw_graph.items():
        for dst, rel, cid in neighbors:
            node_set.add(dst)
            if not rel.startswith("inverse_"):
                forward_edges.append(
                    {
                        "from": src,
                        "to": dst,
                        "label": rel,
                        "chunk_id": cid,
                    }
                )

    nodes: list[dict[str, Any]] = [
        {"id": node_id, "label": node_id.replace("_", " ")} for node_id in sorted(node_set)
    ]

    activities: list[dict[str, Any]] = []
    if db_path.exists():
        try:
            conn = sqlite3.connect(db_path)
            try:
                conn.row_factory = sqlite3.Row
                cur = conn.cursor()
                cur.execute(
                    """
                    SELECT event_id, event_date, project_name, activity_type,
                           target_file, issue_or_task, resolution_applied, tests_passed, status
                    FROM engineering_activity_logs
                    ORDER BY event_date DESC, rowid DESC
                    """
                )
                activities = [dict(row) for row in cur.fetchall()]
            finally:
                conn.close()
        except Exception:
            pass

    chroma_count = 0
    chroma_sqlite = chroma_dir / "chroma.sqlite3"
    if chroma_sqlite.exists():
        try:
            conn_c = sqlite3.connect(chroma_sqlite)
            try:
                cur_c = conn_c.cursor()
                cur_c.execute("SELECT COUNT(*) FROM embeddings")
                chroma_count = cur_c.fetchone()[0]
            finally:
                conn_c.close()
        except Exception:
            chroma_count = len(chunks)

    snapshots: list[dict[str, Any]] = []
    if snapshots_dir.exists():
        for f in sorted(snapshots_dir.rglob("*.png")):
            folder = f.parent.name if f.parent != snapshots_dir else "general"
            rel_path = f"data/snapshots/{f.relative_to(snapshots_dir).as_posix()}"
            snapshots.append(
                {
                    "name": f.name,
                    "folder": folder,
                    "rel_path": rel_path,
                    "size_kb": round(f.stat().st_size / 1024, 1),
                }
            )

    version_str = (
        f"{len(nodes)}_{len(forward_edges)}_{len(chunks)}_"
        f"{len(activities)}_{len(snapshots)}_{chroma_count}"
    )
    version_hash = hashlib.md5(version_str.encode("utf-8")).hexdigest()[:10]

    return {
        "version": version_hash,
        "updated_at": datetime.datetime.now().isoformat(),
        "nodes": nodes,
        "edges": forward_edges,
        "chunks": chunks,
        "activities": activities,
        "snapshots": snapshots,
        "stats": {
            "total_nodes": len(nodes),
            "total_edges": len(forward_edges),
            "total_chunks": len(chunks),
            "active_chunks": sum(1 for c in chunks if c.get("is_latest", True)),
            "total_activities": len(activities),
            "total_snapshots": len(snapshots),
            "chroma_vectors": chroma_count,
        },
    }
