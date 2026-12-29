from __future__ import annotations

import json
import os
import subprocess
import tempfile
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
        self.assertNotIn("concurrency", workflow)
        self.assertEqual(jobs["evidence"]["name"], "Validate evidence")
        self.assertEqual(jobs["evidence"]["needs"], ["tests", "hve-review"])
        self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", str(jobs["tests"]))
        self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", str(jobs["hve-review"]))
        self.assertNotIn("HVE_AUDIT_ARCHIVE_TOKEN", str(jobs["tests"]))
        self.assertNotIn("HVE_AUDIT_ARCHIVE_TOKEN", str(jobs["hve-review"]))
        for job_name in ("tests", "hve-review", "evidence"):
            checkout = next(
                step
                for step in jobs[job_name]["steps"]
                if step["name"] == "Check out the exact required workflow repository revision"
            )
            self.assertEqual(checkout["with"]["repository"], "ORGANIZATION/GOVERNANCE")
            self.assertEqual(checkout["with"]["ref"], "${{ github.workflow_sha }}")
            self.assertFalse(checkout["with"]["persist-credentials"])
        for job_name in ("tests", "hve-review"):
            step = jobs[job_name]["steps"][0]
            self.assertEqual(step["if"], "github.event_name == 'merge_group'")
            self.assertIn("exit 1", step["run"])
        self.assertNotIn("commits/$HEAD_SHA/pulls", str(jobs["evidence"]))
        self.assertIn("HVE_AUDIT_POLICY_TOKEN", str(jobs["tests"]))
        self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", str(jobs["hve-review"]))
        self.assertIn("HVE_AUDIT_ARCHIVE_TOKEN", str(jobs["evidence"]))

    def test_templates_install_locked_dependencies_and_use_separate_credentials(self) -> None:
        root = Path(__file__).resolve().parents[1] / "templates"
        templates = {
            "merge-guard.yml": "HVE_AUDIT_ARCHIVE_TOKEN",
            "organization-onboarding.yml": "HVE_AUDIT_ONBOARD_TOKEN",
            "recovery-reconcile.yml": "HVE_AUDIT_RECOVERY_ARCHIVE_TOKEN",
            "retention-sweep.yml": "HVE_AUDIT_RETENTION_PREVIEW_TOKEN",
            "post-merge-archive.yml": "HVE_AUDIT_FINAL_ARCHIVE_TOKEN",
        }
        for filename, token in templates.items():
            with self.subTest(template=filename):
                text = (root / filename).read_text(encoding="utf-8")
                self.assertIn("--locked --no-dev", text)
                self.assertIn(token, text)
                self.assertNotIn("HVE_AUDIT_GITHUB_TOKEN", text)

    def test_post_merge_workflow_validates_inputs_and_separates_credentials(self) -> None:
        template = Path(__file__).resolve().parents[1] / "templates" / "post-merge-archive.yml"
        workflow = yaml.safe_load(template.read_text(encoding="utf-8"))
        events = workflow.get("on", workflow.get(True))
        jobs = workflow["jobs"]
        self.assertIn("workflow_dispatch", events)
        self.assertEqual(events["repository_dispatch"]["types"], ["hve_audit_merged"])
        self.assertNotIn("pull_request_target", events)
        self.assertEqual(jobs["archive"]["needs"], ["resolve", "tests", "review"])
        for job in ("tests", "review"):
            self.assertNotIn("HVE_AUDIT_FINAL_ARCHIVE_TOKEN", str(jobs[job]))
        for job in ("resolve", "tests", "review"):
            self.assertEqual(jobs[job]["environment"], "hve-audit-final-source")
        self.assertEqual(jobs["archive"]["environment"], "hve-audit-final-archive")
        for job in ("tests", "review", "archive"):
            source = jobs[job]["steps"][0]
            self.assertFalse(source["with"]["persist-credentials"])
            self.assertIn("refs/pull/", source["with"]["ref"])
        self.assertIn("post-merge-archive", str(jobs["archive"]))
        for job in jobs.values():
            for step in job["steps"]:
                if "run" in step:
                    check = subprocess.run(
                        ["bash", "-n"],  # noqa: S607
                        input=step["run"].encode(),
                        capture_output=True,
                        check=False,
                    )
                    self.assertEqual(check.returncode, 0, check.stderr.decode())

        script = jobs["resolve"]["steps"][0]["run"]
        payload = {
            "number": 7,
            "state": "closed",
            "merged": True,
            "head": {"sha": "a" * 40},
            "base": {"sha": "b" * 40},
        }
        cases = [
            ("valid", "example/app", "7", payload, True),
            ("different owner", "other/app", "7", payload, False),
            ("bad number", "example/app", "7;exit", payload, False),
            ("wrong number", "example/app", "8", payload, False),
            ("unmerged", "example/app", "7", {**payload, "merged": False}, False),
            ("open", "example/app", "7", {**payload, "state": "open"}, False),
            ("invalid head", "example/app", "7", {**payload, "head": {"sha": "x"}}, False),
        ]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            executable = root / "gh"
            executable.write_text('#!/bin/sh\nprintf "%s" "$MOCK_PR"\n', encoding="utf-8")
            executable.chmod(0o700)
            for name, repository, number, item, expected in cases:
                with self.subTest(case=name):
                    output = root / "outputs"
                    output.write_text("", encoding="utf-8")
                    env = {
                        "PATH": f"{root}:{os.defpath}",
                        "GH_TOKEN": "test-token",
                        "GITHUB_REPOSITORY_OWNER": "example",
                        "GITHUB_REF": "refs/heads/main",
                        "DEFAULT_BRANCH": "main",
                        "REPOSITORY": repository,
                        "PULL_REQUEST": number,
                        "GITHUB_OUTPUT": str(output),
                        "MOCK_PR": json.dumps(item),
                    }
                    result = subprocess.run(  # noqa: S603 - fixed shell and controlled test data.
                        ["bash", "-c", script],  # noqa: S607
                        env=env,
                        capture_output=True,
                        check=False,
                    )
                    self.assertEqual(result.returncode == 0, expected)
                    if expected:
                        self.assertIn(f"head={'a' * 40}\n", output.read_text(encoding="utf-8"))
                    else:
                        self.assertEqual(output.read_text(encoding="utf-8"), "")

    def test_retention_workflow_never_applies_deletions(self) -> None:
        template = Path(__file__).resolve().parents[1] / "templates" / "retention-sweep.yml"
        workflow = yaml.safe_load(template.read_text(encoding="utf-8"))
        steps = workflow["jobs"]["retention"]["steps"]
        sweep = next(
            step for step in steps if step.get("name") == "Preview expired audit partitions"
        )
        self.assertNotIn("--apply", sweep["run"])
        self.assertNotIn("APPLY_RETENTION", sweep["env"])
        events = workflow.get("on", workflow.get(True))
        self.assertIsNone(events["workflow_dispatch"])


if __name__ == "__main__":
    unittest.main()
