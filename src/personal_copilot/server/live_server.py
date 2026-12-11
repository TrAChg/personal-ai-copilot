"""Real-Time Live Web Server serving the dashboard SPA and JSON endpoints."""

from __future__ import annotations

import argparse
import http.server
import json
import mimetypes
import socketserver

from personal_copilot.config import (
    bootstrap_data_dir,
    get_auto_seed,
    get_frontend_dist_dir,
    get_host,
    get_port,
    get_snapshots_dir,
)
from personal_copilot.lakehouse.data_extractor import extract_live_data


class LiveDashboardHandler(http.server.SimpleHTTPRequestHandler):
    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Cache-Control")

    def do_OPTIONS(self) -> None:
        self.send_response(204)
        self._send_cors_headers()
        self.end_headers()

    def do_GET(self) -> None:
        if self.path == "/api/data":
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

        if self.path.startswith("/data/snapshots/"):
            snapshots_dir = get_snapshots_dir()
            rel_snap = self.path.removeprefix("/data/snapshots/")
            snap_file = (snapshots_dir / rel_snap).resolve()
            if (
                snap_file.is_relative_to(snapshots_dir.resolve())
                and snap_file.exists()
                and snap_file.is_file()
            ):
                content = snap_file.read_bytes()
                mime = mimetypes.guess_type(str(snap_file))[0] or "image/png"
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                self.wfile.write(content)
                return

        frontend_dist = get_frontend_dist_dir()
        if self.path.startswith("/assets/") and frontend_dist.exists():
            asset_file = (frontend_dist / self.path.lstrip("/")).resolve()
            if (
                asset_file.is_relative_to(frontend_dist.resolve())
                and asset_file.exists()
                and asset_file.is_file()
            ):
                content = asset_file.read_bytes()
                mime = mimetypes.guess_type(str(asset_file))[0] or "application/octet-stream"
                self.send_response(200)
                self._send_cors_headers()
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(content)))
                self.send_header("Cache-Control", "public, max-age=31536000, immutable")
                self.end_headers()
                self.wfile.write(content)
                return

        if self.path == "/" or self.path.startswith("/index"):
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

        super().do_GET()

    def do_POST(self) -> None:
        if self.path == "/api/sync":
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

        self.send_response(404)
        self._send_cors_headers()
        self.end_headers()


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
