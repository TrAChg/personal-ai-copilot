"""Tests for cross-platform env configuration, data bootstrap, POSIX paths, and demo isolation."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from personal_copilot import cli, config
from personal_copilot.dag import get_recent_git_commits, run_daily_knowledge_dag
from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse


def test_env_driven_path_resolution(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    custom_data = tmp_path / "runtime_data"
    custom_seed = tmp_path / "custom_seed"
    custom_dist = tmp_path / "custom_dist"
    custom_browser = tmp_path / "bin" / "chromium"

    monkeypatch.setenv("COPILOT_DATA_DIR", str(custom_data))
    monkeypatch.setenv("COPILOT_SEED_DIR", str(custom_seed))
    monkeypatch.setenv("COPILOT_FRONTEND_DIST", str(custom_dist))
    monkeypatch.delenv("COPILOT_GIT_SCAN_ROOT", raising=False)
    monkeypatch.setenv("COPILOT_HOST", "127.0.0.1")
    monkeypatch.setenv("COPILOT_PORT", "9123")
    monkeypatch.setenv(
        "COPILOT_ALLOWED_ORIGINS",
        "http://localhost:9123, http://127.0.0.1:9123",
    )
    monkeypatch.setenv("COPILOT_AUTO_SEED", "0")
    monkeypatch.setenv("COPILOT_BROWSER_BIN", str(custom_browser))

    assert config.get_data_dir() == custom_data.resolve()
    assert config.get_seed_dir() == custom_seed.resolve()
    assert config.get_frontend_dist_dir() == custom_dist.resolve()
    assert config.get_documents_dir() == custom_data.resolve() / "documents"
    assert config.get_vault_json_path() == custom_data.resolve() / "knowledge_vault.json"
    assert config.get_chroma_db_dir() == custom_data.resolve() / "chroma_db"
    assert config.get_lakehouse_db_path() == custom_data.resolve() / "second_brain_lakehouse.db"
    assert config.get_snapshots_dir() == custom_data.resolve() / "snapshots"

    assert config.get_git_scan_root() is None
    assert get_recent_git_commits() == []
    assert config.get_host() == "127.0.0.1"
    assert config.get_port() == 9123
    assert config.get_allowed_origins() == [
        "http://localhost:9123",
        "http://127.0.0.1:9123",
    ]
    assert config.get_auto_seed() is False
    assert config.get_browser_bin() == custom_browser


def test_non_editable_wheel_default_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.delenv("COPILOT_DATA_DIR", raising=False)
    monkeypatch.delenv("COPILOT_SEED_DIR", raising=False)
    monkeypatch.delenv("COPILOT_FRONTEND_DIST", raising=False)
    monkeypatch.setattr(config, "SOURCE_ROOT", None)
    monkeypatch.chdir(tmp_path)

    assert config.get_data_dir() == tmp_path / "data"
    assert config.get_frontend_dist_dir() == tmp_path / "frontend" / "dist"
    assert config.get_seed_dir() == config.PACKAGE_ROOT / "seed"


def test_bootstrap_data_dir_populates_and_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    repo_data_dir = config.SOURCE_ROOT / "data" if config.SOURCE_ROOT is not None else None
    repo_entries_before = (
        sorted(p.name for p in repo_data_dir.iterdir())
        if repo_data_dir is not None and repo_data_dir.exists()
        else []
    )

    target_data = tmp_path / "isolated_data"
    monkeypatch.setenv("COPILOT_DATA_DIR", str(target_data))
    monkeypatch.delenv("COPILOT_GIT_SCAN_ROOT", raising=False)

    first = config.bootstrap_data_dir(seed=True)
    assert first["seeded_documents"] > 0
    assert first["seeded_activities"] >= 5
    assert first["dag_ran"] is True

    docs_dir = config.get_documents_dir(target_data)
    vault_path = config.get_vault_json_path(target_data)
    db_path = config.get_lakehouse_db_path(target_data)
    chroma_dir = config.get_chroma_db_dir(target_data)

    assert (docs_dir / "Algorithms" / "k_way_merge.md").is_file()
    assert vault_path.is_file()
    assert db_path.is_file()
    assert chroma_dir.is_dir()

    vault = json.loads(vault_path.read_text(encoding="utf-8"))
    assert len(vault["chunks"]) > 0
    assert len(vault["knowledge_graph"]) > 0

    lakehouse = PersonalStructuredLakehouse(db_path=db_path)
    activities_after_first = lakehouse.count_activities()
    assert activities_after_first >= first["seeded_activities"]

    custom_note = docs_dir / "Algorithms" / "k_way_merge.md"
    custom_note.write_text("# Custom Modified Title\nKept intact.\n", encoding="utf-8")

    second = config.bootstrap_data_dir(seed=True)
    assert second["seeded_documents"] == 0
    assert second["seeded_activities"] == 0
    assert second["dag_ran"] is False
    assert custom_note.read_text(encoding="utf-8") == "# Custom Modified Title\nKept intact.\n"
    assert lakehouse.count_activities() == activities_after_first

    if repo_data_dir is not None and repo_data_dir.exists():
        assert sorted(p.name for p in repo_data_dir.iterdir()) == repo_entries_before


def test_dag_records_posix_target_file_paths(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    target_data = tmp_path / "posix_data"
    nested_doc = target_data / "documents" / "System_Design" / "sample_note.md"
    nested_doc.parent.mkdir(parents=True, exist_ok=True)
    nested_doc.write_text(
        "# Sample Architecture\nContent for POSIX path verification.\n",
        encoding="utf-8",
    )

    monkeypatch.setenv("COPILOT_DATA_DIR", str(target_data))
    monkeypatch.delenv("COPILOT_GIT_SCAN_ROOT", raising=False)

    run_daily_knowledge_dag(data_dir=target_data)

    conn = sqlite3.connect(config.get_lakehouse_db_path(target_data))
    try:
        rows = conn.execute(
            "SELECT target_file FROM engineering_activity_logs "
            "WHERE activity_type = 'DOC_INGESTION'"
        ).fetchall()
    finally:
        conn.close()

    assert len(rows) == 1
    target_file = str(rows[0][0])
    assert "\\" not in target_file
    assert target_file.endswith("documents/System_Design/sample_note.md")


def test_cli_demo_does_not_write_to_copilot_data_dir(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    empty_data_dir = tmp_path / "unused_live_data"
    monkeypatch.setenv("COPILOT_DATA_DIR", str(empty_data_dir))
    monkeypatch.delenv("COPILOT_GIT_SCAN_ROOT", raising=False)

    cli.main(["--demo"])
    out = capsys.readouterr().out
    assert "Demo completed with 100% assertions passed!" in out
    assert not empty_data_dir.exists()

    populated_data_dir = tmp_path / "populated_live_data"
    monkeypatch.setenv("COPILOT_DATA_DIR", str(populated_data_dir))
    config.bootstrap_data_dir(seed=True, data_dir=populated_data_dir)
    lakehouse = PersonalStructuredLakehouse(
        db_path=config.get_lakehouse_db_path(populated_data_dir)
    )
    count_before = lakehouse.count_activities()

    cli.main(["--demo"])
    capsys.readouterr()

    assert lakehouse.count_activities() == count_before
    check = lakehouse.execute_governed_sql(
        "SELECT event_id FROM engineering_activity_logs WHERE event_id = 'EVT-DEMO-01'"
    )
    assert check["row_count"] == 0


def test_cli_init_subcommand(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    no_seed_dir = tmp_path / "init_no_seed"
    monkeypatch.setenv("COPILOT_DATA_DIR", str(no_seed_dir))
    monkeypatch.delenv("COPILOT_GIT_SCAN_ROOT", raising=False)

    cli.main(["init", "--no-seed"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["seeded_documents"] == 0
    assert payload["seeded_activities"] == 0
    assert config.get_vault_json_path(no_seed_dir).is_file()
    assert config.get_lakehouse_db_path(no_seed_dir).is_file()

    seeded_dir = tmp_path / "init_seeded"
    monkeypatch.setenv("COPILOT_DATA_DIR", str(seeded_dir))
    cli.main(["init", "--seed"])
    seeded_payload = json.loads(capsys.readouterr().out)
    assert seeded_payload["seeded_documents"] > 0
    assert seeded_payload["seeded_activities"] >= 5
