from __future__ import annotations

import unittest

from hve_audit.enforcement import (
    DEFAULT_CHECK_CONTEXT,
    provision_ruleset,
    ruleset_payload,
)
from hve_audit.github import GitHubError


class FakeGitHubClient:
    def __init__(self) -> None:
        self.ruleset: dict[str, object] | None = None
        self.created_payload: dict[str, object] | None = None

    def get_repository(self, repository: str) -> dict[str, object]:
        return {"id": 42, "full_name": repository}

    def get_content(self, repository: str, path: str, *, ref: str) -> bytes:
        if ref != "a" * 40:
            raise AssertionError("workflow reference must be the pinned commit")
        return b"name: HVE Audit Merge Guard\n"

    def list_repository_rulesets(self, repository: str) -> list[dict[str, object]]:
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

    def get_repository_ruleset(self, repository: str, ruleset_id: int) -> dict[str, object]:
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
            ["required_status_checks", "workflows"],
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


if __name__ == "__main__":
    unittest.main()
