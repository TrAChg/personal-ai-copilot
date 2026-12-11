"""Generic Web & UI Audit Subagent for HTML/CSS/JS/React/Vue interfaces."""

from __future__ import annotations

import contextlib
import re
import shutil
import subprocess
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any

from personal_copilot.config import get_browser_bin, get_snapshots_dir


def _resolve_browser_executable() -> Path | None:
    configured = get_browser_bin()
    if configured is not None and configured.exists():
        return configured

    for binary in ("chromium", "chromium-browser", "google-chrome", "chrome", "msedge"):
        found = shutil.which(binary)
        if found:
            return Path(found)

    fallback_candidates = [
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ]
    return next((p for p in fallback_candidates if p.exists()), None)


class WebAuditSubagent:
    """Project-agnostic gatekeeper & inspector subagent for web interfaces and UI views."""

    def __init__(
        self,
        name: str = "WebAuditSubagent",
        snapshots_dir: Path | None = None,
    ) -> None:
        self.name = name
        self.snapshots_dir = snapshots_dir

    def audit_html_file(
        self,
        html_path: Path,
        project_name: str | None = None,
        views: list[tuple[str, str]] | None = None,
        required_containers: list[tuple[str, str]] | None = None,
        design_tokens: dict[str, str] | None = None,
        live_server_url: str | None = None,
        data_verifier: Callable[[], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Audit an HTML file for DOM integrity, design tokens, and optional data readiness."""
        if not html_path.exists():
            return {
                "gate": "WebAudit (UI Gate)",
                "passed": False,
                "error": f"Target HTML file does not exist: {html_path}",
                "metrics": {},
            }

        content = html_path.read_text(encoding="utf-8")

        proj_name = project_name
        if not proj_name:
            parts = html_path.resolve().parts
            if "Project" in parts:
                idx = parts.index("Project")
                if idx + 1 < len(parts):
                    proj_name = parts[idx + 1]
            if not proj_name:
                proj_name = html_path.stem

        bundle_text = content
        assets_dir = html_path.parent / "assets"
        if assets_dir.exists():
            for asset in assets_dir.glob("*.*"):
                with contextlib.suppress(Exception):
                    bundle_text += "\n" + asset.read_text(encoding="utf-8")

        issues: list[str] = []
        checks_passed: list[str] = []

        if not content.strip():
            issues.append("Critical: HTML file is completely empty")
        elif "<body" in content.lower():
            checks_passed.append("Valid HTML5 document structure with <body> present")

        has_mount_root = any(
            k in bundle_text for k in ['id="root"', 'id="app"', "<main", 'class="container"']
        )
        if has_mount_root:
            checks_passed.append("Application mount container (<main>, #root, or #app) present")

        if design_tokens:
            for token_name, token_val in design_tokens.items():
                if token_val in bundle_text:
                    checks_passed.append(f"Design token [{token_name}: {token_val}] verified")
                else:
                    issues.append(
                        f"Warning: Design token '{token_name}: {token_val}' not detected in styles"
                    )

        if required_containers:
            for elem_id, label in required_containers:
                if (
                    f'id="{elem_id}"' in bundle_text
                    or f"id='{elem_id}'" in bundle_text
                    or f'"{elem_id}"' in bundle_text
                ):
                    checks_passed.append(f"DOM Container [{elem_id}] ({label}) present")
                else:
                    issues.append(f"Critical DOM container missing: #{elem_id} ({label})")

        payload_stats: dict[str, Any] = {}
        if data_verifier and callable(data_verifier):
            try:
                payload_stats = data_verifier()
                checks_passed.append("External data layer verified successfully")
            except Exception as e:
                issues.append(f"Data layer verifier reported error: {e}")

        scroll_markers = [
            "overflow-y: auto",
            "overflow-y:auto",
            "overflow-x:auto",
            "overflow-x: auto",
            "overflow-auto",
        ]
        if ("<table" in bundle_text or "table" in bundle_text.lower()) and any(
            k in bundle_text for k in scroll_markers
        ):
            checks_passed.append("Scrollable container wrapper verified for tabular views")

        passed = len([i for i in issues if "Critical" in i]) == 0

        snapshots_captured = self.capture_all_view_snapshots(
            html_path=html_path,
            views=views,
            subfolder=proj_name,
            live_server_url=live_server_url,
        )
        for s in snapshots_captured:
            checks_passed.append(f"Visual UI snapshot captured: {s.name}")

        return {
            "gate": "WebAudit (UI Gate)",
            "passed": passed,
            "project": proj_name,
            "target_file": str(html_path),
            "file_size_kb": round(len(content.encode("utf-8")) / 1024, 2),
            "visual_snapshots": [str(s) for s in snapshots_captured],
            "checks_passed": checks_passed,
            "issues": issues,
            "state_snapshot": payload_stats,
        }

    def discover_views_from_bundle(
        self,
        html_path: Path,
        bundle_text: str,
    ) -> list[tuple[str, str]]:
        """Discover tab routes and hash anchors from HTML or JS bundle."""
        views: list[tuple[str, str]] = []
        stem = html_path.stem
        views.append((f"{stem}_overview.png", ""))

        discovered_hashes: set[str] = set()

        for match in re.findall(r'href=["\']#([a-zA-Z0-9_-]+)["\']', bundle_text):
            if match and len(match) > 1:
                discovered_hashes.add(match)

        for match in re.findall(
            r'window\.location\.hash\s*=\s*["\']#?([a-zA-Z0-9_-]+)["\']',
            bundle_text,
        ):
            if match and len(match) > 1:
                discovered_hashes.add(match)

        for match in re.findall(r'id:\s*["\']([a-zA-Z0-9_-]+)["\'],\s*label:', bundle_text):
            if match and len(match) > 1:
                discovered_hashes.add(match)

        for h in sorted(discovered_hashes):
            views.append((f"{stem}_view_{h}.png", f"#{h}"))

        return views

    def capture_all_view_snapshots(
        self,
        html_path: Path,
        views: list[tuple[str, str]] | None = None,
        subfolder: str | None = None,
        live_server_url: str | None = None,
    ) -> list[Path]:
        """Capture visual screenshots for all configured or discovered views."""
        if views is None:
            content = html_path.read_text(encoding="utf-8") if html_path.exists() else ""
            assets_dir = html_path.parent / "assets"
            if assets_dir.exists():
                for asset in assets_dir.glob("*.js"):
                    with contextlib.suppress(Exception):
                        content += "\n" + asset.read_text(encoding="utf-8")
            views = self.discover_views_from_bundle(html_path, content)

        results: list[Path] = []
        for filename, hash_suffix in views:
            res = self.capture_visual_screenshot(
                html_path,
                output_name=filename,
                hash_suffix=hash_suffix,
                subfolder=subfolder,
                live_server_url=live_server_url,
            )
            if res:
                results.append(res)
        return results

    def capture_visual_screenshot(
        self,
        html_path: Path,
        output_name: str | None = None,
        hash_suffix: str = "",
        subfolder: str | None = None,
        live_server_url: str | None = None,
    ) -> Path | None:
        """Capture a headless browser PNG screenshot into snapshots directory."""
        snapshots_dir = (
            self.snapshots_dir if self.snapshots_dir is not None else get_snapshots_dir()
        )
        folder_name = subfolder or html_path.stem
        target_dir = snapshots_dir / folder_name if folder_name else snapshots_dir
        target_dir.mkdir(parents=True, exist_ok=True)
        out_filename = output_name or f"{html_path.stem}_snapshot.png"
        out_path = target_dir / out_filename

        browser_exe = _resolve_browser_executable()
        if not browser_exe:
            return None

        target_url: str | None = None
        if live_server_url:
            try:
                with urllib.request.urlopen(live_server_url, timeout=0.8):
                    target_url = live_server_url.rstrip("/") + hash_suffix
            except Exception:
                pass

        if not target_url:
            target_url = html_path.resolve().as_uri() + hash_suffix

        try:
            cmd = [
                str(browser_exe),
                "--headless=new",
                "--disable-gpu",
                "--window-size=1280,800",
                "--virtual-time-budget=3000",
                f"--screenshot={out_path}",
                target_url,
            ]
            subprocess.run(cmd, capture_output=True, timeout=12, check=False)
            if out_path.exists() and out_path.stat().st_size > 0:
                return out_path
        except Exception:
            pass
        return None

    def capture_state_snapshot(
        self,
        component_name: str,
        state_dict: dict[str, Any],
    ) -> dict[str, Any]:
        """Summarize component state for debugging and lakehouse logging."""
        return {
            "subagent": self.name,
            "component": component_name,
            "state_keys": list(state_dict.keys()),
            "summary": {
                k: len(v) if isinstance(v, (list, dict)) else str(v)[:80]
                for k, v in state_dict.items()
            },
        }
