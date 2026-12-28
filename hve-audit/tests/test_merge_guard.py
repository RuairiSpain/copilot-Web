from __future__ import annotations

import io
import json
import os
import subprocess
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

from hve_audit.archive import collect_exception_approval, finish_operation, start_operation
from hve_audit.cli import main
from hve_audit.git import GitRepository
from hve_audit.github import GitHubError
from hve_audit.models import (
    ApprovalRecord,
    PolicyDocument,
    PolicySettings,
    Profile,
    RepositoryRegistration,
)
from hve_audit.policy import PolicyEngine, load_policy
from hve_audit.recovery import retry_remote_archives
from hve_audit.storage import LocalArchive


class MergeGuardIntegrationTests(unittest.TestCase):
    def test_current_github_reviews_override_cached_approvals(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source"
            source.mkdir()
            env = {
                key: value for key, value in os.environ.items() if not key.startswith("GIT_CONFIG_")
            }
            env.update({"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"})

            def git(*args: str) -> str:
                result = subprocess.run(  # noqa: S603 - fixed Git executable and test inputs.
                    ["git", "-C", str(source), *args],  # noqa: S607
                    check=True,
                    capture_output=True,
                    text=True,
                    env=env,
                )
                return result.stdout.strip()

            git("init", "-q")
            git("config", "user.name", "Test")
            git("config", "user.email", "test@example.invalid")
            git("remote", "add", "origin", "https://github.com/example/app.git")
            (source / "app.txt").write_text("before\n")
            git("add", "app.txt")
            git("commit", "-qm", "base")
            base = git("rev-parse", "HEAD")
            (source / "app.txt").write_text("after\n")
            changes = source / ".copilot-tracking" / "changes"
            changes.mkdir(parents=True)
            (changes / "task-changes.md").write_text("# Changes\nImplemented the change.\n")
            state = source / ".copilot-tracking" / "rpi-sessions" / "2026-01-02" / "session"
            state.mkdir(parents=True)
            (state / "task-state.json").write_text(
                json.dumps(
                    {
                        "execution_metadata": {
                            "review_isolation": "fresh-subagent",
                            "subagent_runs": [
                                {
                                    "phase": "Review",
                                    "agent": "general-purpose",
                                    "model": "example-model",
                                    "reasoning_effort": "high",
                                    "isolated": True,
                                }
                            ],
                        }
                    }
                )
            )
            git("add", "app.txt", ".copilot-tracking")
            git("commit", "-qm", "change")
            head = git("rev-parse", "HEAD")
            merge_commit = git(
                "commit-tree", git("rev-parse", "HEAD^{tree}"), "-p", base, "-m", "merged"
            )
            organization = root / "policy.yaml"
            organization.write_text(
                "allowed_repo_overrides: [profile]\n"
                "hve_audit:\n"
                "  profile: minimal\n"
                "  require_human_pr_approval: true\n"
                "  approval_roles:\n"
                "    pr_reviewer: [reviewer]\n"
            )
            store_path = root / "store"
            store = LocalArchive(store_path)
            with patch.dict(os.environ, env, clear=True):
                tree_hash = GitRepository(source).source_tree_hash()
            store.save_approval(
                ApprovalRecord(
                    approver="reviewer",
                    role="pr_reviewer",
                    approved_at=datetime.now(UTC),
                    artifact_sha256=tree_hash,
                    source_commit_sha=head,
                    pull_request_number=7,
                    review_state="approved",
                    github_review_id=1,
                ),
                tenant="example",
                repository="example/app",
            )
            args = [
                "--store",
                str(store_path),
                "merge-guard",
                "--root",
                str(source),
                "--repository",
                "example/app",
                "--pull-request",
                "7",
                "--base-sha",
                base,
                "--head-sha",
                head,
                "--organization-policy",
                str(organization),
                "--work-item",
                "123",
            ]
            with (
                patch.dict(os.environ, env, clear=True),
                patch("hve_audit.cli.GitHubClient") as cls,
            ):
                client = cls.return_value
                client.get_repository.return_value = {}
                client.get_repository_topics.return_value = []
                client.get_pull_request.return_value = {
                    "state": "open",
                    "head": {"sha": head},
                    "base": {"sha": base},
                    "labels": [],
                    "user": {"login": "Copilot", "id": 198982749, "type": "Bot"},
                }
                client.list_pull_request_files.return_value = []
                client.list_pull_request_commits.return_value = [
                    {
                        "sha": head,
                        "files": [],
                        "commit": {
                            "message": (
                                "Implement change\n\n"
                                "Co-authored-by: copilot-swe-agent[bot] "
                                "<198982749+Copilot@users.noreply.github.com>"
                            )
                        },
                    }
                ]
                client.list_reviews.return_value = []
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main(args), 1)
                findings = json.loads(output.getvalue())["validation"]["findings"]
                self.assertIn("human_approval_missing", {item["code"] for item in findings})
                client.list_reviews.return_value = [
                    {
                        "id": 2,
                        "state": "APPROVED",
                        "user": {"login": "reviewer"},
                        "commit_id": head,
                        "submitted_at": datetime.now(UTC).isoformat(),
                    }
                ]
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main(args), 0)
                response = json.loads(output.getvalue())
                self.assertTrue(response["validation"]["valid"])
                self.assertIsNone(response["remote"])
                client.commit_files.assert_not_called()
                client.ensure_private_repository.assert_not_called()
                unmerged_snapshot_id = response["snapshot"]["snapshot_id"]
                provenance = json.loads(response["snapshot"]["metadata"]["hve_rpi_provenance"])
                self.assertEqual(provenance["status"], "declared")
                self.assertEqual(
                    provenance["sessions"][0]["subagent_runs"][0]["model"], "example-model"
                )
                self.assertTrue(provenance["sessions"][0]["subagent_runs"][0]["isolated"])
                github_provenance = json.loads(
                    response["snapshot"]["metadata"]["github_ai_provenance"]
                )
                self.assertEqual(
                    {item["source"] for item in github_provenance["observations"]},
                    {"commit_trailer", "github_pr_author"},
                )
                client.list_reviews.return_value[0]["state"] = "DISMISSED"
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(main(args), 1)
                findings = json.loads(output.getvalue())["validation"]["findings"]
                self.assertIn("human_approval_missing", {item["code"] for item in findings})
                post_merge_args = [*args]
                post_merge_args[2] = "post-merge-archive"
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(main(post_merge_args), 2)
                client.list_reviews.return_value[0]["state"] = "APPROVED"
                client.get_pull_request.return_value.update(
                    {"state": "closed", "merged": False, "merge_commit_sha": merge_commit}
                )
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(main(post_merge_args), 2)
                client.get_pull_request.return_value["merged"] = True
                client.get_pull_request.return_value["merge_commit_sha"] = None
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(main(post_merge_args), 2)
                client.get_pull_request.return_value["merge_commit_sha"] = merge_commit
                with redirect_stderr(io.StringIO()):
                    self.assertEqual(main(post_merge_args), 2)
                client.get_pull_request.return_value.update(
                    {"merge_commit_sha": merge_commit, "merged_at": datetime.now(UTC).isoformat()}
                )
                policy_error = io.StringIO()
                base_policy = PolicyDocument()
                parent_policy = PolicyDocument(hve_audit=PolicySettings(profile=Profile.STANDARD))
                self.assertEqual(base_policy, parent_policy)
                with (
                    patch(
                        "hve_audit.cli._repository_policy_at_revision",
                        side_effect=[base_policy, parent_policy],
                    ),
                    redirect_stderr(policy_error),
                ):
                    self.assertEqual(main(post_merge_args), 2)
                self.assertIn("effective repository policy", policy_error.getvalue())
                with (
                    patch(
                        "hve_audit.cli._repository_policy_at_revision",
                        side_effect=[PolicyDocument(), PolicyDocument(parent="shared")],
                    ),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main(post_merge_args), 0)
                store.register_repository(
                    RepositoryRegistration(
                        tenant="example",
                        repository="example/app",
                        audit_repository="example/custom-archive",
                        onboarded_at=datetime.now(UTC),
                    )
                )
                output = io.StringIO()
                with (
                    patch("hve_audit.cli.push_snapshot", return_value={"commit": "saved"}) as push,
                    patch(
                        "hve_audit.archive.collect_exception_approval",
                        wraps=collect_exception_approval,
                    ) as exception_approval,
                    redirect_stdout(output),
                ):
                    self.assertEqual(main([*post_merge_args, "--upload", "--partition", "none"]), 0)
                response = json.loads(output.getvalue())
                self.assertEqual(response["snapshot"]["category"], "merged")
                self.assertEqual(response["snapshot"]["metadata"]["merge_commit_sha"], merge_commit)
                self.assertEqual(
                    response["snapshot"]["metadata"]["merged_at"],
                    client.get_pull_request.return_value["merged_at"],
                )
                self.assertEqual(response["remote"]["commit"], "saved")
                push.assert_called_once()
                self.assertEqual(
                    push.call_args.kwargs["audit_repository"], "example/custom-archive"
                )
                self.assertTrue(exception_approval.call_args.kwargs["allow_merged"])
                client.list_reviews.return_value[0]["state"] = "DISMISSED"
                with (
                    patch("hve_audit.cli.push_snapshot") as push,
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main([*post_merge_args, "--upload"]), 1)
                push.assert_not_called()
                client.list_reviews.return_value[0]["state"] = "APPROVED"
                submitted_at = client.list_reviews.return_value[0]["submitted_at"]
                client.list_reviews.return_value[0]["submitted_at"] = datetime.now(UTC).isoformat()
                with (
                    patch("hve_audit.cli.push_snapshot") as push,
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(main([*post_merge_args, "--upload"]), 1)
                push.assert_not_called()
                client.list_reviews.return_value[0]["submitted_at"] = submitted_at
                with (
                    patch(
                        "hve_audit.cli.push_snapshot",
                        side_effect=GitHubError(503, "unavailable", "archive unavailable"),
                    ),
                    redirect_stderr(io.StringIO()),
                ):
                    self.assertEqual(main([*post_merge_args, "--upload", "--partition", "none"]), 2)
                incomplete = store.incomplete_operations(tenant="example", repository="example/app")
                self.assertEqual(incomplete[-1].snapshot_id, response["snapshot"]["snapshot_id"])
                self.assertEqual(incomplete[-1].error_code, "unavailable")
                self.assertEqual(incomplete[-1].audit_repository, "example/custom-archive")
                with patch("hve_audit.recovery.push_snapshot") as retry_push:
                    recovered = retry_remote_archives(
                        store,
                        client,
                        tenant="example",
                        repository="example/app",
                        partition="monthly",
                        root=source,
                        policy_resolver=lambda _: PolicyEngine().resolve(load_policy(organization)),
                    )
                self.assertEqual(recovered["completed_operations"], [incomplete[-1].operation_id])
                self.assertFalse(retry_push.call_args.kwargs["provision"])
                self.assertEqual(
                    retry_push.call_args.kwargs["audit_repository"], "example/custom-archive"
                )
                pending = start_operation(
                    store, tenant="example", repository="example/app", operation="archive"
                )
                finish_operation(
                    store,
                    pending,
                    state="failed",
                    snapshot_id=unmerged_snapshot_id,
                    error_code="unavailable",
                )
                client.list_reviews.return_value[0]["submitted_at"] = datetime.now(UTC).isoformat()
                with patch("hve_audit.recovery.push_snapshot") as retry_push:
                    recovered = retry_remote_archives(
                        store,
                        client,
                        tenant="example",
                        repository="example/app",
                        partition="none",
                        root=source,
                        policy_resolver=lambda _: PolicyEngine().resolve(load_policy(organization)),
                    )
                self.assertEqual(recovered["blocked_operations"], [pending.operation_id])
                retry_push.assert_not_called()
                (source / ".hve-audit.yaml").write_text(
                    "hve_audit:\n  profile: critical\n", encoding="utf-8"
                )
                resolved_profiles = []

                def check_recovery_policy(*unused: object, **kwargs: object) -> dict[str, object]:
                    snapshot = store.get_snapshot(
                        response["snapshot"]["snapshot_id"],
                        tenant="example",
                        repository="example/app",
                    )
                    resolved_profiles.append(kwargs["policy_resolver"](snapshot).profile.value)
                    return {
                        "completed_operations": [],
                        "blocked_operations": [],
                        "failed_operations": [],
                    }

                with (
                    patch("hve_audit.cli.retry_remote_archives", side_effect=check_recovery_policy),
                    redirect_stdout(io.StringIO()),
                ):
                    self.assertEqual(
                        main(
                            [
                                "--store",
                                str(store_path),
                                "reconcile",
                                "--root",
                                str(source),
                                "--retry-remote",
                                "--organization-policy",
                                str(organization),
                            ]
                        ),
                        0,
                    )
                self.assertEqual(resolved_profiles, ["minimal"])
