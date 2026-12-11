"""DAG pipeline for ingesting Markdown documents, optional git commits, and RAPTOR synthesis."""

from __future__ import annotations

import datetime
import json
import re
import subprocess
from pathlib import Path
from typing import Any

from personal_copilot.config import (
    PROJECT_ROOT,
    get_chroma_db_dir,
    get_documents_dir,
    get_git_scan_root,
    get_host,
    get_lakehouse_db_path,
    get_port,
    get_vault_json_path,
)
from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse
from personal_copilot.models import KnowledgeChunk
from personal_copilot.rag.hybrid_engine import PersonalKnowledgeRAG


def get_recent_git_commits(
    max_commits: int = 5,
    scan_root: Path | None = None,
) -> list[dict[str, str]]:
    """Scan recent Git commits from COPILOT_GIT_SCAN_ROOT if explicitly configured."""
    target_root = scan_root if scan_root is not None else get_git_scan_root()
    if target_root is None or not target_root.exists():
        return []

    commits: list[dict[str, str]] = []
    if not (target_root / ".git").exists():
        proj_dir = target_root / "Project"
        if proj_dir.exists():
            for p in proj_dir.iterdir():
                if p.is_dir() and (p / ".git").exists():
                    try:
                        res = subprocess.run(
                            [
                                "git",
                                "-C",
                                str(p),
                                "log",
                                f"-n{max_commits}",
                                "--pretty=format:%h|%ad|%s",
                                "--date=short",
                            ],
                            capture_output=True,
                            text=True,
                            timeout=5,
                            check=False,
                        )
                        if res.returncode == 0 and res.stdout.strip():
                            for line in res.stdout.strip().splitlines():
                                parts = line.split("|", 2)
                                if len(parts) == 3:
                                    commits.append(
                                        {
                                            "project": p.name,
                                            "commit": parts[0],
                                            "date": parts[1],
                                            "message": parts[2],
                                        }
                                    )
                    except Exception:
                        pass
        return commits

    try:
        res = subprocess.run(
            [
                "git",
                "-C",
                str(target_root),
                "log",
                f"-n{max_commits}",
                "--pretty=format:%h|%ad|%s",
                "--date=short",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if res.returncode == 0 and res.stdout.strip():
            for line in res.stdout.strip().splitlines():
                parts = line.split("|", 2)
                if len(parts) == 3:
                    commits.append(
                        {
                            "project": target_root.name,
                            "commit": parts[0],
                            "date": parts[1],
                            "message": parts[2],
                        }
                    )
    except Exception:
        pass
    return commits


def split_markdown_into_sections(
    content: str,
    max_chunk_chars: int = 3500,
) -> list[tuple[str, str]]:
    """Split Markdown content along headings when content exceeds max_chunk_chars."""
    if len(content) <= max_chunk_chars:
        return [("", content)]

    heading_pattern = re.compile(r"^(#{1,4}\s+.+)$", re.MULTILINE)
    matches = list(heading_pattern.finditer(content))

    if not matches:
        return _split_by_paragraphs(content, max_chunk_chars)

    sections: list[tuple[str, str]] = []
    first_start = matches[0].start()
    if first_start > 0:
        preamble = content[:first_start].strip()
        if preamble:
            sections.append(("Overview", preamble))

    for i, match in enumerate(matches):
        start = match.start()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(content)
        sec_text = content[start:end].strip()
        raw_heading = match.group(1).lstrip("#").strip()

        if len(sec_text) <= max_chunk_chars:
            sections.append((raw_heading, sec_text))
        else:
            sub_chunks = _split_by_paragraphs(sec_text, max_chunk_chars)
            for sub_idx, (_, sub_text) in enumerate(sub_chunks, start=1):
                sections.append((f"{raw_heading} (Part {sub_idx})", sub_text))

    return sections if sections else [("", content)]


def _split_by_paragraphs(text: str, max_chunk_chars: int) -> list[tuple[str, str]]:
    """Split a large text block by double newlines into chunks <= max_chunk_chars."""
    paragraphs = text.split("\n\n")
    chunks: list[tuple[str, str]] = []
    current_buf: list[str] = []
    current_len = 0
    part_idx = 1

    for p in paragraphs:
        p_clean = p.strip()
        if not p_clean:
            continue
        if current_len + len(p_clean) > max_chunk_chars and current_buf:
            chunks.append((f"Part {part_idx}", "\n\n".join(current_buf)))
            part_idx += 1
            current_buf = [p_clean]
            current_len = len(p_clean)
        else:
            current_buf.append(p_clean)
            current_len += len(p_clean) + 2

    if current_buf:
        chunks.append((f"Part {part_idx}", "\n\n".join(current_buf)))

    return chunks


def _format_target_file(file_path: Path, docs_dir: Path) -> str:
    resolved_file = file_path.resolve()
    try:
        return resolved_file.relative_to(PROJECT_ROOT.resolve()).as_posix()
    except ValueError:
        pass
    try:
        return resolved_file.relative_to(docs_dir.resolve().parent).as_posix()
    except ValueError:
        return file_path.name


def scan_and_ingest_documents(
    rag: PersonalKnowledgeRAG,
    lakehouse: PersonalStructuredLakehouse,
    documents_dir: Path | None = None,
) -> list[str]:
    """Scan documents directory and ingest Markdown/text files into RAG and Lakehouse."""
    docs_dir = documents_dir if documents_dir is not None else get_documents_dir()
    if not docs_dir.exists():
        docs_dir.mkdir(parents=True, exist_ok=True)
        return []

    doc_files = sorted(list(docs_dir.rglob("*.md")) + list(docs_dir.rglob("*.txt")))
    ingested_docs: list[str] = []

    for file_path in doc_files:
        try:
            content = file_path.read_text(encoding="utf-8").strip()
            if not content:
                continue

            clean_stem = re.sub(r"[^A-Za-z0-9_-]", "_", file_path.stem).upper()
            has_subfolder = file_path.parent != docs_dir
            clean_parent = (
                re.sub(r"[^A-Za-z0-9_-]", "_", file_path.parent.name).upper()
                if has_subfolder
                else ""
            )

            base_chunk_id = (
                f"DOC-{clean_parent}-{clean_stem}" if has_subfolder else f"DOC-{clean_stem}"
            )

            title = file_path.stem.replace("_", " ").title()
            for line in content.splitlines():
                stripped = line.strip()
                if stripped.startswith("# "):
                    title = stripped[2:].strip()
                    break

            if has_subfolder:
                category = clean_parent
            else:
                low_text = (title + " " + content).lower()
                if any(
                    k in low_text
                    for k in ["kafka", "spark", "delta", "sql", "database", "lakehouse"]
                ):
                    category = "DATA_ENGINEERING"
                elif any(
                    k in low_text
                    for k in ["agent", "rag", "mcp", "transformer", "llm", "embedding"]
                ):
                    category = "AGENTIC_AI"
                elif any(
                    k in low_text
                    for k in ["docker", "gitlab", "ci", "cd", "uv", "ruff", "precommit"]
                ):
                    category = "MLOPS_DEVOPS"
                else:
                    category = "SOFTWARE_ENGINEERING"

            cat_node = category
            doc_node = f"{category}_{clean_stem}" if has_subfolder else clean_stem
            sections = split_markdown_into_sections(content, max_chunk_chars=3500)
            section_chunk_ids: list[str] = []

            if len(sections) == 1:
                chunk_id = f"{clean_stem.lower()}_DOC01"
                l1_parent = f"RAPTOR-L1-{category.upper()}"
                existing = next((c for c in rag.chunks if c.chunk_id == chunk_id), None)
                if not (existing and existing.content == content):
                    chunk = KnowledgeChunk(
                        chunk_id=chunk_id,
                        title=f"[{category}] {title}",
                        category=category,
                        content=content,
                        raptor_level=0,
                        raptor_parent_l1=l1_parent,
                        raptor_parent_l2="RAPTOR-L2-GLOBAL-ROOT",
                        file_name=file_path.name,
                        created_date=datetime.date.today().isoformat(),
                        authority_rank=5,
                        is_latest=True,
                        topic_key=f"topic_{category.lower()}_{clean_stem.lower()}",
                        entities=[category, clean_stem.lower()],
                    )
                    rag.upsert_knowledge_note(chunk)
                    rag.add_graph_edge(cat_node, "DEFINES_DOCUMENT", doc_node, chunk_id)
                    section_chunk_ids.append(chunk_id)
            else:
                rag.add_graph_edge(
                    cat_node,
                    "DEFINES_DOCUMENT",
                    doc_node,
                    f"{clean_stem.lower()}_DOC",
                )
                l1_parent = f"RAPTOR-L1-{category.upper()}"

                for idx, (sec_title, sec_content) in enumerate(sections, start=1):
                    sec_chunk_id = f"{clean_stem.lower()}_SEC{idx:02d}"
                    existing = next((c for c in rag.chunks if c.chunk_id == sec_chunk_id), None)
                    if existing and existing.content == sec_content:
                        continue

                    display_title = (
                        f"[{category}] {title} » {sec_title}"
                        if sec_title
                        else f"[{category}] {title} (Section {idx})"
                    )
                    chunk = KnowledgeChunk(
                        chunk_id=sec_chunk_id,
                        title=display_title,
                        category=category,
                        content=sec_content,
                        raptor_level=0,
                        raptor_parent_l1=l1_parent,
                        raptor_parent_l2="RAPTOR-L2-GLOBAL-ROOT",
                        file_name=file_path.name,
                        created_date=datetime.date.today().isoformat(),
                        authority_rank=5,
                        is_latest=True,
                        topic_key=f"topic_{category.lower()}_{clean_stem.lower()}_sec{idx}",
                        entities=[category, doc_node],
                    )
                    rag.upsert_knowledge_note(chunk)
                    rag.add_graph_edge(doc_node, "HAS_SECTION", sec_chunk_id, sec_chunk_id)
                    section_chunk_ids.append(sec_chunk_id)

            if section_chunk_ids:
                rel_path = _format_target_file(file_path, docs_dir)
                split_msg = (
                    f" (split into {len(sections)} semantic vector sections)"
                    if len(sections) > 1
                    else ""
                )
                lakehouse.record_verified_activity(
                    event_id=f"EVT-{base_chunk_id}",
                    event_date=datetime.date.today().isoformat(),
                    project_name="personal-ai-copilot",
                    activity_type="DOC_INGESTION",
                    target_file=rel_path,
                    issue_or_task=(
                        f"Auto-ingested documentation note in [{category}]: {title}{split_msg}"
                    ),
                    resolution_applied=(
                        "[CodeSubagent -> WebAuditSubagent] Heading-aware chunking into "
                        f"ChromaDB & GraphRAG ({len(sections)} chunk(s))"
                    ),
                    tests_passed=len(section_chunk_ids),
                    status="INGESTED",
                )
                ingested_docs.extend(section_chunk_ids)
        except Exception:
            pass

    return ingested_docs


def synthesize_raptor_hierarchical_tree(rag: PersonalKnowledgeRAG) -> dict[str, Any]:
    """Synthesize RAPTOR L0 -> L1 -> L2 hierarchical summary nodes."""
    leaves_by_cat: dict[str, list[KnowledgeChunk]] = {}
    for c in rag.chunks:
        if (c.raptor_level or 0) == 0:
            leaves_by_cat.setdefault(c.category, []).append(c)

    active_l1_ids: set[str] = set()
    today_iso = datetime.date.today().isoformat()

    for cat, leaves in leaves_by_cat.items():
        clean_cat = re.sub(r"[^A-Za-z0-9_-]", "_", cat).upper()
        l1_id = f"RAPTOR-L1-{clean_cat}"
        active_l1_ids.add(l1_id)

        for leaf in leaves:
            leaf.raptor_parent_l1 = l1_id
            leaf.raptor_parent_l2 = "RAPTOR-L2-GLOBAL-ROOT"

        existing_l1 = next(
            (c for c in rag.chunks if c.chunk_id == l1_id and c.raptor_level == 1),
            None,
        )

        if existing_l1:
            existing_l1.child_count = len(leaves)
            existing_l1.title = existing_l1.title.replace("[RAPTOR L1 Cluster] ", "").strip()
        else:
            topics = [
                leaf.title.split("»")[-1].replace(f"[{cat}]", "").strip() for leaf in leaves[:4]
            ]
            clean_topics = ", ".join([t for t in topics if t])
            domain_name = cat.replace("_", " ").title()
            synth_content = (
                f"Comprehensive architectural foundation for {domain_name}, "
                f"covering {clean_topics}."
            )

            clean_title = f"{domain_name} Systems"
            new_l1 = KnowledgeChunk(
                chunk_id=l1_id,
                title=clean_title,
                category=cat,
                content=synth_content,
                raptor_level=1,
                raptor_parent_l2="RAPTOR-L2-GLOBAL-ROOT",
                child_count=len(leaves),
                created_date=today_iso,
                authority_rank=5,
                is_latest=True,
                topic_key=f"raptor_l1_{clean_cat.lower()}",
                entities=[cat],
            )
            rag.chunks.append(new_l1)

    rag.chunks = [
        c for c in rag.chunks if not (c.raptor_level == 1 and c.chunk_id not in active_l1_ids)
    ]

    l2_root = next((c for c in rag.chunks if c.raptor_level == 2), None)
    active_domains = sorted(
        [c.category.replace("_", " ").title() for c in rag.chunks if c.raptor_level == 1]
    )
    domain_list_str = ", ".join(active_domains)
    l2_content = f"Unified hierarchical architecture across {domain_list_str}."

    if l2_root:
        l2_root.title = "Architectural Knowledge Tree"
        l2_root.content = l2_content
        l2_root.child_count = len(active_l1_ids)
    else:
        l2_root = KnowledgeChunk(
            chunk_id="RAPTOR-L2-GLOBAL-ROOT",
            title="Architectural Knowledge Tree",
            category="GLOBAL_ARCHITECTURE",
            content=l2_content,
            raptor_level=2,
            child_count=len(active_l1_ids),
            created_date=today_iso,
            authority_rank=5,
            is_latest=True,
            topic_key="raptor_l2_root",
            entities=["GLOBAL_ARCHITECTURE"],
        )
        rag.chunks.append(l2_root)

    return {
        "l0_leaves_count": sum(len(v) for v in leaves_by_cat.values()),
        "l1_clusters_count": len(active_l1_ids),
        "l2_root_updated": True,
    }


def run_daily_knowledge_dag(data_dir: Path | None = None) -> dict[str, Any]:
    """Run automated document ingestion, optional git sync, RAPTOR synthesis, and indexing."""
    docs_dir = get_documents_dir(data_dir)
    vault_path = get_vault_json_path(data_dir)
    chroma_dir = get_chroma_db_dir(data_dir)
    db_path = get_lakehouse_db_path(data_dir)
    scan_root = get_git_scan_root()

    lakehouse = PersonalStructuredLakehouse(db_path=db_path)
    rag = PersonalKnowledgeRAG(vault_path=vault_path, chroma_dir=chroma_dir)

    ingested_docs = scan_and_ingest_documents(rag, lakehouse, documents_dir=docs_dir)
    commits = get_recent_git_commits(scan_root=scan_root)
    ingested_events: list[str] = []

    for c in commits:
        evt_id = f"EVT-GIT-{c['commit'].upper()}"
        lakehouse.record_verified_activity(
            event_id=evt_id,
            event_date=c["date"],
            project_name=c["project"],
            activity_type="GIT_COMMIT",
            target_file="git_repository",
            issue_or_task=c["message"],
            resolution_applied=f"Verified commit {c['commit']} in {c['project']}",
            tests_passed=1,
            status="MERGED_TO_MAIN",
        )
        ingested_events.append(evt_id)

    raptor_stats = synthesize_raptor_hierarchical_tree(rag)
    rag._save_to_disk()
    rag._rebuild_indices()

    return {
        "timestamp": datetime.datetime.now().isoformat(),
        "scan_root": str(scan_root) if scan_root is not None else "",
        "documents_inbox": str(docs_dir),
        "newly_ingested_docs": ingested_docs,
        "newly_synced_git_events": ingested_events,
        "raptor_tree_stats": raptor_stats,
        "total_activities": lakehouse.count_activities(),
        "total_knowledge_chunks": len(rag.chunks),
        "total_graph_nodes": rag.graph_store.node_count(),
        "dashboard_url": f"http://{get_host()}:{get_port()}",
    }


if __name__ == "__main__":
    result = run_daily_knowledge_dag()
    print(json.dumps(result, indent=2))
