from __future__ import annotations

import hashlib
import json
import unittest
from unittest.mock import Mock

from hve_audit.git import GitError, GitRepository
from hve_audit.provenance import collect_declared_github_provenance, collect_declared_hve_provenance
from hve_audit.security import SanitizedFile


class ProvenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.path = ".copilot-tracking/rpi-sessions/2026-01-02/session/task-state.json"
        self.repository = Mock(spec=GitRepository)
        self.repository.changed_files.return_value = [self.path]
        self.commit = "a" * 40
        self.base = "b" * 40

    def collect(self, content: bytes) -> dict[str, object] | None:
        item = SanitizedFile(
            path=self.path,
            content=content,
            sha256=hashlib.sha256(content).hexdigest(),
            redactions=(),
        )
        result = collect_declared_hve_provenance(
            self.repository, [item], commit_sha=self.commit, base_sha=self.base
        )
        return json.loads(result) if result is not None else None

    def test_selects_allowlisted_declared_fields_only(self) -> None:
        content = json.dumps(
            {
                "session_name": "not exported",
                "confirmed_decisions": [{"decision": "not exported"}],
                "execution_metadata": {
                    "critique_isolation": "fresh-session",
                    "subagent_runs": [
                        {
                            "phase": "Plan Critique",
                            "agent": "general-purpose",
                            "model": "example-model",
                            "reasoning_effort": "high",
                            "context_tier": "default",
                            "isolated": True,
                            "note": "not exported",
                        }
                    ],
                },
            }
        ).encode()
        self.repository.file_content.return_value = content
        result = self.collect(content)
        self.assertEqual(result["status"], "declared")
        self.assertFalse(result["incomplete"])
        self.assertNotIn("not exported", json.dumps(result))
        self.assertNotIn("session/", json.dumps(result))
        self.assertEqual(result["sessions"][0]["critique_isolation"], "fresh-session")
        self.assertEqual(result["sessions"][0]["subagent_runs"][0]["reasoning_effort"], "high")

    def test_ignores_stale_uncommitted_and_unavailable_state(self) -> None:
        content = b'{"execution_metadata":{"review_isolation":"inline"}}'
        self.repository.file_content.return_value = content
        self.repository.changed_files.return_value = []
        self.assertIsNone(self.collect(content))
        self.repository.changed_files.return_value = [self.path]
        self.repository.file_content.return_value = b"{}"
        self.assertIsNone(self.collect(content))
        self.repository.file_content.side_effect = GitError("unavailable")
        self.assertIsNone(self.collect(content))

    def test_invalid_or_oversized_declarations_are_incomplete(self) -> None:
        for content in (
            b'{"execution_metadata":{"review_isolation":[]}}',
            json.dumps(
                {"execution_metadata": {"subagent_runs": [{"model": "a" * 80}] * 30}}
            ).encode(),
            b"{bad",
        ):
            with self.subTest(content=content[:20]):
                self.repository.file_content.return_value = content
                result = self.collect(content)
                self.assertTrue(result["incomplete"])

    def test_trailers_are_declared_and_must_match_current_pr_head(self) -> None:
        message = (
            "Changes\n\nCo-authored-by: copilot-swe-agent[bot] "
            "<198982749+Copilot@users.noreply.github.com>"
        )
        commits = [{"sha": self.commit, "commit": {"message": message}}]
        result = json.loads(
            collect_declared_github_provenance(
                commits, final_head_sha=self.commit, pull_request_author=None
            )
        )
        self.assertEqual(result["observations"][0]["source"], "commit_trailer")
        stale = json.loads(
            collect_declared_github_provenance(
                commits, final_head_sha=self.base, pull_request_author=None
            )
        )
        self.assertEqual(stale["status"], "unavailable")
        self.assertTrue(stale["incomplete"])
        self.assertEqual(stale["observations"], [])
        commits[0]["commit"]["message"] = f"{message}\n\nNot a trailer"
        self.assertIsNone(
            collect_declared_github_provenance(
                commits, final_head_sha=self.commit, pull_request_author=None
            )
        )

    def test_pr_author_uses_github_bot_identity_not_login_alone(self) -> None:
        author = {"login": "Copilot", "id": 198982749, "type": "Bot"}
        result = json.loads(
            collect_declared_github_provenance(
                [], final_head_sha=self.commit, pull_request_author=author
            )
        )
        self.assertEqual(result["observations"][0]["source"], "github_pr_author")
        author["id"] = 1
        self.assertIsNone(
            collect_declared_github_provenance(
                [], final_head_sha=self.commit, pull_request_author=author
            )
        )
