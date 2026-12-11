"""Real-Time Live Web Server serving the dashboard SPA and JSON endpoints."""

from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import socketserver
from pathlib import Path
from urllib.parse import unquote, urlsplit

from personal_copilot.config import (
    bootstrap_data_dir,
    get_allowed_origins,
    get_auto_seed,
    get_frontend_dist_dir,
    get_host,
    get_port,
    get_snapshots_dir,
)
from personal_copilot.lakehouse.data_extractor import extract_live_data


class LiveDashboardHandler(http.server.BaseHTTPRequestHandler):
    def _normalized_path(self) -> str:
        return unquote(urlsplit(self.path).path)

    def _send_cors_headers(self) -> None:
        allowed_origins = get_allowed_origins()
        origin: str | None = self.headers.get("Origin")
        if "*" in allowed_origins:
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Cache-Control")
        elif origin and origin in allowed_origins:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, Cache-Control")
        else:
            self.send_header("Vary", "Origin")

    def _send_empty_status(self, status: int) -> None:
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _serve_contained_file(
        self,
        root_dir: Path,
        rel_path: str,
        default_mime: str,
        cache_control: str | None = None,
    ) -> None:
        if "\x00" in rel_path:
            self._send_empty_status(403)
            return
        resolved_root = root_dir.resolve()
        try:
            candidate = (resolved_root / rel_path).resolve()
        except ValueError:
            self._send_empty_status(403)
            return
        if not candidate.is_relative_to(resolved_root):
            self._send_empty_status(403)
            return
        if not candidate.is_file():
            self._send_empty_status(404)
            return

        content = candidate.read_bytes()
        mime = mimetypes.guess_type(str(candidate))[0] or default_mime
        self.send_response(200)
        self._send_cors_headers()
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        if cache_control is not None:
            self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(content)

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        req_path = self._normalized_path()

        if req_path == "/api/data":
            data = extract_live_data()
            payload = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.end_headers()
            self.wfile.write(payload)
            return

        if req_path.startswith("/data/snapshots/"):
            rel_snap = req_path.removeprefix("/data/snapshots/")
            self._serve_contained_file(
                root_dir=get_snapshots_dir(),
                rel_path=rel_snap,
                default_mime="image/png",
            )
            return

        frontend_dist = get_frontend_dist_dir()
        if req_path.startswith("/assets/"):
            rel_asset = req_path.removeprefix("/assets/")
            self._serve_contained_file(
                root_dir=frontend_dist / "assets",
                rel_path=rel_asset,
                default_mime="application/octet-stream",
                cache_control="public, max-age=31536000, immutable",
            )
            return

        if req_path == "/" or req_path.startswith("/index"):
            react_index = frontend_dist / "index.html"
            if react_index.exists():
                encoded = react_index.read_bytes()
            else:
                encoded = (
                    b"<h1>React SPA not built yet.</h1>"
                    b"<p>Run <code>cd frontend && npm run build</code> to compile the frontend.</p>"
                )

            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(encoded)))
            self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
            self.end_headers()
            self.wfile.write(encoded)
            return

        self._send_empty_status(404)

    def do_POST(self) -> None:
        req_path = self._normalized_path()
        if req_path == "/api/sync":
            from personal_copilot.dag import run_daily_knowledge_dag

            res = run_daily_knowledge_dag()
            payload = json.dumps(res, ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self._send_cors_headers()
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(payload)
            return

        self._send_empty_status(404)


def run_live_server(host: str | None = None, port: int | None = None) -> None:
    bind_host = host if host is not None else get_host()
    bind_port = port if port is not None else get_port()
    if get_auto_seed():
        bootstrap_data_dir(seed=True)

    frontend_dist = get_frontend_dist_dir()
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer((bind_host, bind_port), LiveDashboardHandler) as httpd:
        has_react = (frontend_dist / "index.html").exists()
        mode_str = "React SPA (Vite Production Build)" if has_react else "Minimalist Server HTML"
        print(f"Personal Copilot Live Server running at: http://{bind_host}:{bind_port}")
        print(f"Mode: {mode_str}")
        print("Press Ctrl+C to stop.")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\nShutting down server.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run Live Dashboard Web Server")
    parser.add_argument(
        "--host",
        type=str,
        default=None,
        help="Bind host (default: COPILOT_HOST or 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="Server port (default: COPILOT_PORT or 8765)",
    )
    args = parser.parse_args()
    run_live_server(host=args.host, port=args.port)
