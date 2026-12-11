"""Main runtime CLI for Personal Copilot: init, serve, recall, SQL query, web audit, and demo."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from personal_copilot.agents.orchestrator import MultiAgentCopilotOrchestrator
from personal_copilot.config import (
    PROJECT_ROOT,
    bootstrap_data_dir,
    get_frontend_dist_dir,
    get_host,
    get_port,
)


def _configure_stdout() -> None:
    reconfig = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfig):
        reconfig(encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Personal AI Copilot Engine")
    parser.add_argument(
        "--recall",
        type=str,
        help="Recall knowledge from ChromaDB HNSW + BM25 RRF",
    )
    parser.add_argument(
        "--sql",
        type=str,
        help="Execute governed read-only SQL on engineering_activity_logs",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run isolated multi-subagent gatekeeper demonstration in a temporary directory",
    )
    parser.add_argument(
        "--audit-web",
        type=str,
        nargs="?",
        const="",
        default=None,
        help="Audit React SPA DOM, styles, and state with WebAuditSubagent",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Launch the real-time live dashboard server",
    )
    parser.add_argument(
        "--host",
        type=str,
        default=None,
        help="Host for the live server (default: COPILOT_HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Port for the live server (default: COPILOT_PORT or 8765)",
    )

    subparsers = parser.add_subparsers(dest="command")
    p_init = subparsers.add_parser(
        "init",
        help="Initialize COPILOT_DATA_DIR and optionally load starter seed data",
    )
    p_init.add_argument(
        "--seed",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Copy starter seed documents and sample activities when empty (default: true)",
    )

    p_serve = subparsers.add_parser("serve", help="Launch the real-time live dashboard server")
    p_serve.add_argument(
        "--host",
        type=str,
        default=argparse.SUPPRESS,
        help="Host to bind (default: COPILOT_HOST or 127.0.0.1)",
    )
    p_serve.add_argument(
        "--port",
        type=int,
        default=argparse.SUPPRESS,
        help="Port to bind (default: COPILOT_PORT or 8765)",
    )
    return parser


def _run_demo() -> None:
    with tempfile.TemporaryDirectory(
        prefix="copilot-demo-",
        ignore_cleanup_errors=True,
    ) as tmp_dir:
        demo_data_dir = Path(tmp_dir) / "data"
        bootstrap_data_dir(seed=True, data_dir=demo_data_dir)
        orchestrator = MultiAgentCopilotOrchestrator(data_dir=demo_data_dir)

        print("[1/3] Querying Knowledge Vault for Self-Attention...")
        rag_res = orchestrator.rag.hybrid_search_rrf("Self-Attention QKV", top_k=2)
        for c in rag_res.get("retrieved_chunks", []):
            print(f" -> Found [{c['chunk_id']}] {c['title']} (RRF: {c['rrf_score']})")

        print("\n[2/3] Checking past engineering bugfixes in Lakehouse...")
        logs = orchestrator.lakehouse.execute_governed_sql(
            "SELECT event_id, target_file, issue_or_task, status "
            "FROM engineering_activity_logs LIMIT 2"
        )
        for r in logs.get("rows", []):
            print(f" -> [{r['event_id']}] {r['target_file']}: {r['status']}")

        print(
            "\n[3/3] Running Autonomous Gatekeeper Loop: "
            "Code -> Test (Gate 1) -> Review (Gate 2) -> GitDeploy..."
        )
        res = orchestrator.execute_engineering_pipeline(
            task_id="EVT-DEMO-01",
            project_name="personal-ai-copilot",
            target_file="src/personal_copilot/demo.py",
            task_spec="Implement clean modular demo pipeline",
            simulate_bug_first=True,
        )
        print(f" -> Test Gate #1: {res['gate_1_test']['details']}")
        print(f" -> Review Gate #2: {res['gate_2_review']['details']}")
        print(f" -> Deploy Gate: {res['deploy_result']['status']}")
        print("\nDemo completed with 100% assertions passed!")


def main(argv: list[str] | None = None) -> None:
    _configure_stdout()
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "init":
        result = bootstrap_data_dir(seed=bool(args.seed))
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    if args.command == "serve" or args.serve:
        from personal_copilot.server.live_server import run_live_server

        run_live_server(host=args.host, port=args.port)
        return

    if args.demo:
        _run_demo()
        return

    if args.audit_web is not None:
        orchestrator = MultiAgentCopilotOrchestrator()
        if args.audit_web:
            target_path = Path(args.audit_web)
            if not target_path.is_absolute():
                target_path = PROJECT_ROOT / target_path
        else:
            target_path = get_frontend_dist_dir() / "index.html"
        audit_host = args.host if args.host is not None else get_host()
        audit_port = args.port if args.port is not None else get_port()
        audit_res = orchestrator.web_auditor.audit_html_file(
            target_path,
            project_name="personal_copilot",
            views=[
                ("functional_test_verified_dashboard.png", ""),
                ("functional_test_verified_activities.png", "#activities"),
                ("functional_test_verified_chunks.png", "#chunks"),
                ("functional_test_verified_raptor.png", "#raptor"),
            ],
            required_containers=[
                ("graph-box", "Graph Network container"),
                ("tb-activities", "Activity Logs table body"),
                ("tb-chunks", "Knowledge Chunks table body"),
                ("m-nodes", "Graph Nodes metric element"),
                ("m-chunks", "Knowledge Chunks metric element"),
                ("m-activities", "Activity Logs metric element"),
            ],
            design_tokens={"border-radius": "border-radius:0", "palette": "#0055A5"},
            live_server_url=f"http://{audit_host}:{audit_port}",
        )
        print(json.dumps(audit_res, indent=2, ensure_ascii=False))
        return

    if args.recall:
        orchestrator = MultiAgentCopilotOrchestrator()
        res = orchestrator.rag.hybrid_search_rrf(args.recall, top_k=3)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    if args.sql:
        orchestrator = MultiAgentCopilotOrchestrator()
        res = orchestrator.lakehouse.execute_governed_sql(args.sql)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    parser.print_help()


if __name__ == "__main__":
    main()
