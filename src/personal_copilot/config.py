"""Cross-platform environment-driven configuration and data bootstrap for personal_copilot."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any

APP_VERSION = "0.4.0"

PACKAGE_ROOT = Path(__file__).resolve().parent

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
DEFAULT_ALLOWED_ORIGINS = "http://localhost:8765,http://127.0.0.1:8765,http://localhost:5173"


def _detect_source_root() -> Path | None:
    candidate = PACKAGE_ROOT.parent.parent
    if PACKAGE_ROOT.parent.name == "src" and (candidate / "pyproject.toml").is_file():
        return candidate
    return None


SOURCE_ROOT: Path | None = _detect_source_root()
PROJECT_ROOT: Path = SOURCE_ROOT if SOURCE_ROOT is not None else Path.cwd()


def _env_path(name: str) -> Path | None:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return None
    return Path(raw).expanduser().resolve()


def get_data_dir() -> Path:
    override = _env_path("COPILOT_DATA_DIR")
    if override is not None:
        return override
    if SOURCE_ROOT is not None:
        return SOURCE_ROOT / "data"
    return Path.cwd() / "data"


def get_seed_dir() -> Path:
    override = _env_path("COPILOT_SEED_DIR")
    if override is not None:
        return override
    if SOURCE_ROOT is not None and (SOURCE_ROOT / "seed").exists():
        return SOURCE_ROOT / "seed"
    cwd_seed = Path.cwd() / "seed"
    if cwd_seed.exists():
        return cwd_seed
    return PACKAGE_ROOT / "seed"


def get_frontend_dist_dir() -> Path:
    override = _env_path("COPILOT_FRONTEND_DIST")
    if override is not None:
        return override
    if SOURCE_ROOT is not None:
        return SOURCE_ROOT / "frontend" / "dist"
    return Path.cwd() / "frontend" / "dist"


def get_git_scan_root() -> Path | None:
    return _env_path("COPILOT_GIT_SCAN_ROOT")


def get_host() -> str:
    raw = os.environ.get("COPILOT_HOST", DEFAULT_HOST).strip()
    return raw or DEFAULT_HOST


def get_port() -> int:
    raw = os.environ.get("COPILOT_PORT", "").strip()
    if not raw:
        return DEFAULT_PORT
    return int(raw)


def get_allowed_origins() -> list[str]:
    raw = os.environ.get("COPILOT_ALLOWED_ORIGINS", DEFAULT_ALLOWED_ORIGINS)
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def get_auto_seed() -> bool:
    raw = os.environ.get("COPILOT_AUTO_SEED", "1").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def get_browser_bin() -> Path | None:
    raw = os.environ.get("COPILOT_BROWSER_BIN", "").strip()
    if not raw:
        return None
    return Path(raw).expanduser()


def get_documents_dir(data_dir: Path | None = None) -> Path:
    return (data_dir if data_dir is not None else get_data_dir()) / "documents"


def get_vault_json_path(data_dir: Path | None = None) -> Path:
    return (data_dir if data_dir is not None else get_data_dir()) / "knowledge_vault.json"


def get_chroma_db_dir(data_dir: Path | None = None) -> Path:
    return (data_dir if data_dir is not None else get_data_dir()) / "chroma_db"


def get_lakehouse_db_path(data_dir: Path | None = None) -> Path:
    return (data_dir if data_dir is not None else get_data_dir()) / "second_brain_lakehouse.db"


def get_snapshots_dir(data_dir: Path | None = None) -> Path:
    return (data_dir if data_dir is not None else get_data_dir()) / "snapshots"


DATA_DIR = get_data_dir()
SEED_DIR = get_seed_dir()
FRONTEND_DIST_DIR = get_frontend_dist_dir()
GIT_SCAN_ROOT = get_git_scan_root()

DOCUMENTS_DIR = get_documents_dir(DATA_DIR)
VAULT_JSON_PATH = get_vault_json_path(DATA_DIR)
VAULT_PATH = VAULT_JSON_PATH
CHROMA_DB_DIR = get_chroma_db_dir(DATA_DIR)
CHROMA_DIR = CHROMA_DB_DIR
LAKEHOUSE_DB_PATH = get_lakehouse_db_path(DATA_DIR)
SNAPSHOTS_DIR = get_snapshots_dir(DATA_DIR)

COPILOT_HOST = get_host()
COPILOT_PORT = get_port()
COPILOT_ALLOWED_ORIGINS = get_allowed_origins()
COPILOT_AUTO_SEED = get_auto_seed()
COPILOT_BROWSER_BIN = get_browser_bin()

EMBEDDING_DIM = 128
CHROMA_COLLECTION_NAME = "second_brain_vault_128d"
BM25_K1 = 1.5
BM25_B = 0.75
RRF_K = 60


def bootstrap_data_dir(
    seed: bool = True,
    data_dir: Path | None = None,
    seed_dir: Path | None = None,
) -> dict[str, Any]:
    """Idempotently initialize runtime data directories, optional seed data, and indexes."""
    from personal_copilot.dag import run_daily_knowledge_dag
    from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse

    target_data_dir = (data_dir if data_dir is not None else get_data_dir()).resolve()
    source_seed_dir = (seed_dir if seed_dir is not None else get_seed_dir()).resolve()

    docs_dir = get_documents_dir(target_data_dir)
    snapshots_dir = get_snapshots_dir(target_data_dir)
    chroma_dir = get_chroma_db_dir(target_data_dir)
    vault_path = get_vault_json_path(target_data_dir)
    db_path = get_lakehouse_db_path(target_data_dir)

    docs_dir.mkdir(parents=True, exist_ok=True)
    snapshots_dir.mkdir(parents=True, exist_ok=True)
    chroma_dir.mkdir(parents=True, exist_ok=True)

    seeded_documents = 0
    existing_docs = list(docs_dir.rglob("*.md")) + list(docs_dir.rglob("*.txt"))
    if seed and not existing_docs:
        seed_docs_dir = source_seed_dir / "documents"
        if seed_docs_dir.exists():
            seed_files = sorted(
                list(seed_docs_dir.rglob("*.md")) + list(seed_docs_dir.rglob("*.txt"))
            )
            for src_file in seed_files:
                rel_path = src_file.relative_to(seed_docs_dir)
                dst_file = docs_dir / rel_path
                dst_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_file, dst_file)
                seeded_documents += 1

    lakehouse = PersonalStructuredLakehouse(db_path=db_path)
    seeded_activities = 0
    if seed and lakehouse.count_activities() == 0:
        sample_activities_path = source_seed_dir / "sample_activities.json"
        if sample_activities_path.is_file():
            rows = json.loads(sample_activities_path.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                for row in rows:
                    lakehouse.record_verified_activity(
                        event_id=str(row["event_id"]),
                        event_date=str(row["event_date"]),
                        project_name=str(row["project_name"]),
                        activity_type=str(row["activity_type"]),
                        target_file=str(row["target_file"]),
                        issue_or_task=str(row["issue_or_task"]),
                        resolution_applied=str(row["resolution_applied"]),
                        tests_passed=int(row.get("tests_passed", 1)),
                        status=str(row["status"]),
                    )
                    seeded_activities += 1

    dag_ran = False
    dag_result: dict[str, Any] | None = None
    if not vault_path.exists() or seeded_documents > 0:
        dag_result = run_daily_knowledge_dag(data_dir=target_data_dir)
        dag_ran = True

    return {
        "data_dir": str(target_data_dir),
        "seed_dir": str(source_seed_dir),
        "seeded_documents": seeded_documents,
        "seeded_activities": seeded_activities,
        "dag_ran": dag_ran,
        "dag_result": dag_result,
    }
