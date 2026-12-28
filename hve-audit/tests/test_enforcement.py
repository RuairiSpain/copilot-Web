from __future__ import annotations

import unittest
from pathlib import Path

import yaml

from hve_audit.enforcement import (
    DEFAULT_CHECK_CONTEXT,
    _has_required_check,
    provision_ruleset,
    ruleset_payload,
    verify_effective_check,
)
from hve_audit.github import GitHubClient, GitHubError


class FakeGitHubClient:
    def __init__(self) -> None:
        self.ruleset: dict[str, object] | None = None
        self.created_payload: dict[str, object] | None = None

    @staticmethod
    def _slug(repository: str) -> tuple[str, str]:
        return GitHubClient._slug(repository)

    def get_repository(self, repository: str) -> dict[str, object]:
        return {"id": 42, "full_name": repository}

    def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
        if ref != "a" * 40:
            raise AssertionError("workflow reference must be the pinned commit")
        return b"name: HVE Audit Merge Guard\n"

    def list_repository_rulesets(self, repository: str) -> list[dict[str, object]]:
        return [self.ruleset] if self.ruleset else []

    def list_organization_rulesets(self, organization: str) -> list[dict[str, object]]:
        return [self.ruleset] if self.ruleset else []

    def create_repository_ruleset(
        self, repository: str, payload: dict[str, object]
    ) -> dict[str, object]:
        self.created_payload = payload
        self.ruleset = {
            **payload,
            "id": 19,
            "source_type": "Repository",
        }
        return self.ruleset

    def create_organization_ruleset(
        self, organization: str, payload: dict[str, object]
    ) -> dict[str, object]:
        self.created_payload = payload
        self.ruleset = {
            **payload,
            "id": 19,
            "source_type": "Organization",
        }
        return self.ruleset

    def get_repository_ruleset(self, repository: str, ruleset_id: int) -> dict[str, object]:
        assert self.ruleset is not None
        return self.ruleset

    def get_organization_ruleset(self, organization: str, ruleset_id: int) -> dict[str, object]:
        assert self.ruleset is not None
        return self.ruleset


class EnforcementTests(unittest.TestCase):
    def test_ruleset_requires_strict_status_and_pinned_workflow(self) -> None:
        client = FakeGitHubClient()
        kwargs = {
            "branch": "main",
            "check_context": DEFAULT_CHECK_CONTEXT,
            "governance_repository": "example/governance",
            "governance_sha": "a" * 40,
        }

        first = provision_ruleset(client, "example/app", **kwargs)  # type: ignore[arg-type]
        second = provision_ruleset(client, "example/app", **kwargs)  # type: ignore[arg-type]

        self.assertTrue(first["created"])
        self.assertFalse(second["created"])
        assert client.created_payload is not None
        rules = client.created_payload["rules"]
        self.assertEqual(
            [rule["type"] for rule in rules],  # type: ignore[index]
            ["required_status_checks", "pull_request", "workflows"],
        )
        self.assertEqual(
            client.created_payload["conditions"]["repository_name"]["include"],  # type: ignore[index]
            ["app"],
        )

    def test_existing_ruleset_is_not_silently_weakened_or_replaced(self) -> None:
        client = FakeGitHubClient()
        provision_ruleset(
            client,  # type: ignore[arg-type]
            "example/app",
            branch="main",
            governance_repository="example/governance",
            governance_sha="a" * 40,
        )
        assert client.ruleset is not None
        client.ruleset = {
            **client.ruleset,
            "rules": [
                {
                    "type": "required_status_checks",
                    "parameters": {
                        "strict_required_status_checks_policy": False,
                        "required_status_checks": [{"context": DEFAULT_CHECK_CONTEXT}],
                    },
                }
            ],
        }

        with self.assertRaises(GitHubError) as error:
            provision_ruleset(
                client,  # type: ignore[arg-type]
                "example/app",
                branch="main",
                governance_repository="example/governance",
                governance_sha="a" * 40,
            )
        self.assertEqual(error.exception.code, "ruleset_conflict")

    def test_payload_rejects_unsafe_branch_names(self) -> None:
        with self.assertRaises(ValueError):
            ruleset_payload("../main", DEFAULT_CHECK_CONTEXT)

    def test_ruleset_approval_count_is_configurable_and_bounded(self) -> None:
        payload = ruleset_payload("main", DEFAULT_CHECK_CONTEXT, required_approvals=0)
        pull_request_rule = next(
            rule for rule in payload["rules"] if rule["type"] == "pull_request"
        )
        self.assertEqual(
            pull_request_rule["parameters"]["required_approving_review_count"],  # type: ignore[index]
            0,
        )
        self.assertFalse(
            pull_request_rule["parameters"]["require_last_push_approval"]  # type: ignore[index]
        )
        with self.assertRaises(ValueError):
            ruleset_payload("main", DEFAULT_CHECK_CONTEXT, required_approvals=7)
        with self.assertRaises(ValueError):
            ruleset_payload("main", DEFAULT_CHECK_CONTEXT, required_approvals=True)
        with self.assertRaises(ValueError):
            verify_effective_check(
                FakeGitHubClient(),  # type: ignore[arg-type]
                "example/app",
                branch="main",
                check_context=DEFAULT_CHECK_CONTEXT,
                required_approvals=-1,
            )

    def test_ruleset_pull_request_rule_requires_review_thread_resolution(self) -> None:
        payload = ruleset_payload("main", DEFAULT_CHECK_CONTEXT)
        pull_request_rule = next(
            rule for rule in payload["rules"] if rule["type"] == "pull_request"
        )
        self.assertIs(
            pull_request_rule["parameters"]["required_review_thread_resolution"],  # type: ignore[index]
            True,
        )

    def test_drift_detection_rejects_non_strict_status_checks(self) -> None:
        rules = [
            {
                "type": "required_status_checks",
                "parameters": {
                    "strict_required_status_checks_policy": False,
                    "required_status_checks": [{"context": DEFAULT_CHECK_CONTEXT}],
                },
            }
        ]
        self.assertFalse(_has_required_check(rules, DEFAULT_CHECK_CONTEXT, require_strict=True))

    def test_merge_guard_template_is_a_trusted_event_workflow(self) -> None:
        template = Path(__file__).resolve().parents[1] / "templates" / "merge-guard.yml"
        workflow = yaml.safe_load(template.read_text(encoding="utf-8"))
        events = workflow.get("on", workflow.get(True))
        jobs = workflow["jobs"]

        self.assertIn("pull_request", events)
        self.assertIn("merge_group", events)
        self.assertNotIn("workflow_call", events)
        self.assertNotIn("pull_request_review", events)
        self.assertEqual(jobs["evidence"]["name"], "Validate evidence")
        self.assertEqual(jobs["evidence"]["needs"], ["tests", "hve-review"])
        self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", str(jobs["tests"]))
        self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", str(jobs["hve-review"]))
        for job_name in ("tests", "hve-review", "evidence"):
            checkout = next(
                step
                for step in jobs[job_name]["steps"]
                if step["name"] == "Check out the exact required workflow repository revision"
            )
            self.assertEqual(checkout["with"]["repository"], "ORGANIZATION/GOVERNANCE")
            self.assertEqual(checkout["with"]["ref"], "${{ github.workflow_sha }}")
            self.assertFalse(checkout["with"]["persist-credentials"])
        self.assertIn("HVE_AUDIT_POLICY_TOKEN", str(jobs["tests"]))
        self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", str(jobs["hve-review"]))


if __name__ == "__main__":
    unittest.main()
