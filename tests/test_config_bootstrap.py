"""Tests for cross-platform env configuration, data bootstrap, POSIX paths, and demo isolation."""

from __future__ import annotations

import http.client
import json
import os
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import pytest

from personal_copilot import cli, config
from personal_copilot.agents import web_audit
from personal_copilot.agents.orchestrator import MultiAgentCopilotOrchestrator
from personal_copilot.dag import get_recent_git_commits, run_daily_knowledge_dag
from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse
from personal_copilot.server.live_server import LiveDashboardHandler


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
    (tmp_path / "seed").mkdir()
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


def test_cli_demo_survives_locked_file_during_tempdir_cleanup(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    demo_tmp_root = tmp_path / "demo_tmp"
    demo_tmp_root.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(demo_tmp_root))
    monkeypatch.delenv("COPILOT_GIT_SCAN_ROOT", raising=False)

    real_unlink = os.unlink

    def locked_unlink(path: str | bytes | os.PathLike[Any], *args: Any, **kwargs: Any) -> None:
        if Path(os.fsdecode(path)).name == "knowledge_vault.json":
            raise PermissionError(13, "Simulated Windows file lock", os.fsdecode(path))
        real_unlink(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", locked_unlink)

    cli.main(["--demo"])
    out = capsys.readouterr().out
    assert "Demo completed with 100% assertions passed!" in out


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


def test_import_config_survives_non_numeric_port(monkeypatch: pytest.MonkeyPatch) -> None:
    env = os.environ.copy()
    env["COPILOT_PORT"] = "not-a-number"
    src_dir = str(config.PACKAGE_ROOT.parent)
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}{os.pathsep}{existing_py_path}" if existing_py_path else src_dir

    proc = subprocess.run(
        [sys.executable, "-c", "import personal_copilot.config"],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr

    monkeypatch.setenv("COPILOT_PORT", "not-a-number")
    with pytest.raises(ValueError):
        config.get_port()


def _init_git_repo(repo_dir: Path, message: str) -> None:
    repo_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "config", "user.name", "Test Author"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["git", "config", "user.email", "test@example.com"],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )
    (repo_dir / "README.md").write_text(f"# {repo_dir.name}\n", encoding="utf-8")
    subprocess.run(["git", "add", "README.md"], cwd=repo_dir, check=True, capture_output=True)
    subprocess.run(
        ["git", "commit", "-m", message],
        cwd=repo_dir,
        check=True,
        capture_output=True,
    )


def test_get_recent_git_commits_single_and_multi_repo_roots(tmp_path: Path) -> None:
    single_repo = tmp_path / "solo_repo"
    _init_git_repo(single_repo, "feat: initial solo commit")

    single_commits = get_recent_git_commits(max_commits=5, scan_root=single_repo)
    assert len(single_commits) == 1
    assert single_commits[0]["project"] == "solo_repo"
    assert single_commits[0]["message"] == "feat: initial solo commit"

    workspace = tmp_path / "workspace"
    _init_git_repo(workspace / "alpha_repo", "feat: alpha commit")
    _init_git_repo(workspace / "beta_repo", "fix: beta commit")
    (workspace / "plain_dir").mkdir(parents=True, exist_ok=True)

    multi_commits = get_recent_git_commits(max_commits=5, scan_root=workspace)
    assert [c["project"] for c in multi_commits] == ["alpha_repo", "beta_repo"]
    assert [c["message"] for c in multi_commits] == ["feat: alpha commit", "fix: beta commit"]

    not_a_dir = tmp_path / "file.txt"
    not_a_dir.write_text("hello", encoding="utf-8")
    assert get_recent_git_commits(scan_root=not_a_dir) == []


def test_live_server_enforces_cors_and_path_containment(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    secret_env = tmp_path / ".env"
    secret_env.write_text("SECRET_TOKEN=do-not-leak\n", encoding="utf-8")

    data_dir = tmp_path / "data"
    snap_file = data_dir / "snapshots" / "proj" / "my snap.png"
    snap_file.parent.mkdir(parents=True, exist_ok=True)
    snap_bytes = b"\x89PNG\r\n\x1a\nfake"
    snap_file.write_bytes(snap_bytes)

    dist_dir = tmp_path / "dist"
    asset_file = dist_dir / "assets" / "app.js"
    asset_file.parent.mkdir(parents=True, exist_ok=True)
    asset_bytes = b"console.log('ok');"
    asset_file.write_bytes(asset_bytes)
    (dist_dir / "index.html").write_text("<html><body>OK</body></html>", encoding="utf-8")

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("COPILOT_DATA_DIR", str(data_dir))
    monkeypatch.setenv("COPILOT_FRONTEND_DIST", str(dist_dir))
    monkeypatch.setenv("COPILOT_ALLOWED_ORIGINS", "http://allowed.local:5173")

    httpd = socketserver.TCPServer(("127.0.0.1", 0), LiveDashboardHandler)
    port = int(httpd.server_address[1])
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()

    def request(
        method: str,
        path: str,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.request(method, path, headers=headers or {})
            resp = conn.getresponse()
            body = resp.read()
            resp_headers = {k.lower(): v for k, v in resp.getheaders()}
            return resp.status, resp_headers, body
        finally:
            conn.close()

    try:
        status, headers, _ = request("GET", "/api/data", {"Origin": "http://allowed.local:5173"})
        assert status == 200
        assert headers.get("access-control-allow-origin") == "http://allowed.local:5173"
        assert "Origin" in headers.get("vary", "")

        status, headers, _ = request("GET", "/api/data", {"Origin": "http://evil.example"})
        assert status == 200
        assert "access-control-allow-origin" not in headers

        status, headers, _ = request("OPTIONS", "/api/sync", {"Origin": "http://evil.example"})
        assert status == 204
        assert "access-control-allow-origin" not in headers

        status, headers, _ = request(
            "OPTIONS",
            "/api/sync",
            {"Origin": "http://allowed.local:5173"},
        )
        assert status == 204
        assert headers.get("access-control-allow-origin") == "http://allowed.local:5173"

        status, _, body = request("GET", "/.env")
        assert status == 404
        assert b"SECRET_TOKEN" not in body

        status, _, _ = request("HEAD", "/.env")
        assert status == 501

        for traversal_path in (
            "/data/snapshots/../../.env",
            "/data/snapshots/%2e%2e/%2e%2e/.env",
            "/assets/../../.env",
            "/assets/../index.html",
        ):
            status, _, body = request("GET", traversal_path)
            assert status == 403, f"Expected 403 for {traversal_path}, got {status}"
            assert b"SECRET_TOKEN" not in body

        status, _, body = request("GET", "/data/snapshots/proj/my%20snap.png?v=1")
        assert status == 200
        assert body == snap_bytes

        status, _, body = request("GET", "/assets/app.js?v=1")
        assert status == 200
        assert body == asset_bytes

        status, _, _ = request("GET", "/data/snapshots/missing.png")
        assert status == 404

        status, _, _ = request("GET", "/assets/missing.js")
        assert status == 404

        monkeypatch.setenv("COPILOT_ALLOWED_ORIGINS", "*")
        status, headers, _ = request("GET", "/api/data", {"Origin": "http://any.example"})
        assert status == 200
        assert headers.get("access-control-allow-origin") == "*"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


def test_cli_serve_host_port_and_audit_web_frontend_dist(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    parser = cli._build_parser()

    top_then_sub = parser.parse_args(["--host", "0.0.0.0", "--port", "9000", "serve"])
    assert top_then_sub.command == "serve"
    assert top_then_sub.host == "0.0.0.0"
    assert top_then_sub.port == 9000

    sub_flags = parser.parse_args(["serve", "--host", "0.0.0.0", "--port", "9000"])
    assert sub_flags.host == "0.0.0.0"
    assert sub_flags.port == 9000

    sub_overrides_top = parser.parse_args(
        ["--host", "1.2.3.4", "--port", "8000", "serve", "--host", "0.0.0.0"]
    )
    assert sub_overrides_top.host == "0.0.0.0"
    assert sub_overrides_top.port == 8000

    default_serve = parser.parse_args(["serve"])
    assert default_serve.host is None
    assert default_serve.port is None

    custom_dist = tmp_path / "custom_dist"
    custom_dist.mkdir(parents=True, exist_ok=True)
    index_html = custom_dist / "index.html"
    index_html.write_text(
        "<html><head><style>body{border-radius:0;color:#0055A5;}</style></head>"
        '<body><div id="root">'
        '<div id="graph-box"></div><div id="tb-activities"></div>'
        '<div id="tb-chunks"></div><div id="m-nodes"></div>'
        '<div id="m-chunks"></div><div id="m-activities"></div>'
        "</div></body></html>",
        encoding="utf-8",
    )

    monkeypatch.setenv("COPILOT_DATA_DIR", str(tmp_path / "audit_data"))
    monkeypatch.setenv("COPILOT_FRONTEND_DIST", str(custom_dist))
    monkeypatch.setattr(web_audit, "_resolve_browser_executable", lambda: None)

    cli.main(["--audit-web"])
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is True
    assert Path(payload["target_file"]).resolve() == index_html.resolve()


def test_orchestrator_web_auditor_isolates_snapshots_dir(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    live_data = tmp_path / "live_data"
    isolated_data = tmp_path / "isolated_data"
    sample_html = tmp_path / "sample.html"
    sample_html.write_text('<html><body><div id="root">Hello</div></body></html>', encoding="utf-8")

    monkeypatch.setenv("COPILOT_DATA_DIR", str(live_data))
    monkeypatch.setattr(web_audit, "_resolve_browser_executable", lambda: Path("/fake/chromium"))

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        for arg in cmd:
            if arg.startswith("--screenshot="):
                out_file = Path(arg.removeprefix("--screenshot="))
                out_file.write_bytes(b"\x89PNGfake")
        return subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(web_audit.subprocess, "run", fake_run)

    orchestrator = MultiAgentCopilotOrchestrator(data_dir=isolated_data)
    result = orchestrator.execute_engineering_pipeline(
        task_id="EVT-AUDIT-ISO-01",
        project_name="isolated-proj",
        target_file="sample.html",
        task_spec="Verify isolated snapshot output",
        simulate_bug_first=False,
        audit_ui=True,
        html_path=str(sample_html),
    )

    audit_res = result["gate_3_audit"]
    assert audit_res is not None
    assert audit_res["passed"] is True
    snapshots = [Path(p) for p in audit_res["visual_snapshots"]]
    assert len(snapshots) >= 1
    expected_root = config.get_snapshots_dir(isolated_data).resolve()
    for snap in snapshots:
        assert snap.is_file()
        assert snap.resolve().is_relative_to(expected_root)
    assert not live_data.exists()
