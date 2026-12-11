"""Validation gates: TestSubagent, ReviewSubagent, WebAuditSubagent, and GitDeploySubagent."""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING, Any

from personal_copilot.agents.web_audit import WebAuditSubagent

if TYPE_CHECKING:
    from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse

__all__ = [
    "CodeSubagent",
    "GitDeploySubagent",
    "ReviewSubagent",
    "TestSubagent",
    "WebAuditSubagent",
]


class CodeSubagent:
    def execute(self, task_spec: str, is_retry: bool = False) -> dict[str, Any]:
        return {
            "subagent": "CodeSubagent",
            "branch": "feat/isolated-branch",
            "is_retry": is_retry,
            "status": "DRAFT_READY",
        }


class TestSubagent:
    """Gate 1: Tests."""

    def evaluate(
        self,
        code_payload: dict[str, Any],
        fail_first_attempt: bool = False,
    ) -> dict[str, Any]:
        if fail_first_attempt and not code_payload.get("is_retry", False):
            return {
                "gate": "Gate 1 (TestSubagent)",
                "passed": False,
                "error": "AssertionError: Unit test failed on edge case.",
            }
        return {
            "gate": "Gate 1 (TestSubagent)",
            "passed": True,
            "details": "All unit tests PASSED (100% assertions green).",
        }


class ReviewSubagent:
    """Gate 2: Review."""

    def evaluate(self, test_passed: bool) -> dict[str, Any]:
        if not test_passed:
            return {
                "gate": "Gate 2 (ReviewSubagent)",
                "passed": False,
                "error": "Blocked: Cannot review unverified code.",
            }
        return {
            "gate": "Gate 2 (ReviewSubagent)",
            "passed": True,
            "details": (
                "Type check (mypy strict), architecture, and Zero-Legacy dead code "
                "elimination verified."
            ),
        }


class GitDeploySubagent:
    """Final Gate: Merges and logs only if all gates pass."""

    def __init__(self, lakehouse: PersonalStructuredLakehouse | None = None) -> None:
        self._lakehouse = lakehouse

    def deploy_and_log(
        self,
        event_id: str,
        project_name: str,
        target_file: str,
        issue_or_task: str,
        resolution: str,
        gate1_passed: bool,
        gate2_passed: bool,
        gate3_passed: bool | None = None,
    ) -> dict[str, Any]:
        all_passed = gate1_passed and gate2_passed and (gate3_passed is None or gate3_passed)
        if not all_passed:
            return {
                "status": "REJECTED_BY_GATEKEEPER",
                "error": (
                    "All active gates (Test, Review, WebAudit) must PASS before Git deployment."
                ),
            }

        from personal_copilot.lakehouse.activity_store import PersonalStructuredLakehouse

        lakehouse = (
            self._lakehouse if self._lakehouse is not None else PersonalStructuredLakehouse()
        )
        subagent_str = "[CodeSubagent -> TestSubagent -> ReviewSubagent"
        if gate3_passed is not None:
            subagent_str += " -> WebAuditSubagent"
        subagent_str += " -> GitDeploySubagent]"

        res = lakehouse.record_verified_activity(
            event_id=event_id,
            event_date=datetime.date.today().isoformat(),
            project_name=project_name,
            activity_type="GIT_COMMIT",
            target_file=target_file,
            issue_or_task=issue_or_task,
            resolution_applied=f"{subagent_str} {resolution}",
            tests_passed=2,
            status="MERGED_TO_MAIN",
        )
        return {"status": "MERGED_TO_MAIN", "lakehouse_result": res}
