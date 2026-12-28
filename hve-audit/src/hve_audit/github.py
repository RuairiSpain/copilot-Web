"""Least-privilege GitHub REST API client and archive repository operations."""

from __future__ import annotations

import base64
import json
import os
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen


class GitHubError(RuntimeError):
    """A safe, sanitized error returned by GitHub API operations."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


class GitHubClient:
    """Small REST client; credentials are read from the environment, never persisted."""

    def __init__(
        self,
        token: str | None = None,
        *,
        api_url: str | None = None,
        timeout: float = 20,
        opener: Any = urlopen,
    ) -> None:
        self.token = token or os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
        if not self.token:
            raise GitHubError(401, "missing_token", "set GH_TOKEN or GITHUB_TOKEN")
        self.api_url = (
            api_url or os.environ.get("GITHUB_API_URL") or "https://api.github.com"
        ).rstrip("/")
        parsed = urlsplit(self.api_url)
        if parsed.scheme != "https" or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError("GitHub API URL must be an HTTPS origin")
        self.timeout = timeout
        self.opener = opener

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        allow_status: set[int] | None = None,
        retries: int = 2,
    ) -> tuple[int, Any]:
        if not path.startswith("/") or path.startswith("//") or "\r" in path or "\n" in path:
            raise ValueError("GitHub API path must be a safe absolute API path")
        body = (
            json.dumps(payload, separators=(",", ":"), ensure_ascii=True).encode()
            if payload is not None
            else None
        )
        retryable = method in {"GET", "PUT", "PATCH", "DELETE"}
        last_error: GitHubError | None = None
        for attempt in range(retries + 1):
            request = Request(  # noqa: S310 - api_url is validated as HTTPS in __init__.
                f"{self.api_url}{path}",
                data=body,
                method=method,
                headers={
                    "Accept": "application/vnd.github+json",
                    "Authorization": f"Bearer {self.token}",
                    "Content-Type": "application/json",
                    "User-Agent": "hve-audit/0.1",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
            try:
                with self.opener(request, timeout=self.timeout) as response:
                    status = response.status
                    content = response.read(10_000_001)
            except HTTPError as exc:
                status = exc.code
                content = exc.read(64_001)
                try:
                    error_data = json.loads(content[:64_000] or b"{}")
                except (json.JSONDecodeError, UnicodeDecodeError):
                    error_data = {}
                if allow_status and status in allow_status:
                    return status, error_data
                message = self._safe_message(error_data.get("message", "GitHub API request failed"))
                error = GitHubError(status, "http_error", f"GitHub API {status}: {message}")
                if retryable and status in {429, 500, 502, 503, 504} and attempt < retries:
                    last_error = error
                    time.sleep(min(2**attempt, 4))
                    continue
                raise error from None
            except (URLError, TimeoutError, OSError) as exc:
                error = GitHubError(
                    0, "network_error", f"GitHub API network error: {type(exc).__name__}"
                )
                if retryable and attempt < retries:
                    last_error = error
                    time.sleep(min(2**attempt, 4))
                    continue
                raise error from None

            if status > 299:
                raise GitHubError(status, "http_error", f"GitHub API returned HTTP {status}")
            if len(content) > 10_000_000:
                raise GitHubError(
                    status, "response_too_large", "GitHub API response exceeded 10 MB limit"
                )
            if not content:
                return status, None
            try:
                return status, json.loads(content)
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise GitHubError(
                    status, "invalid_json", "GitHub API returned invalid JSON"
                ) from exc
        if last_error is not None:
            raise last_error
        raise GitHubError(0, "request_failed", "GitHub API request failed")

    @staticmethod
    def _safe_message(message: Any) -> str:
        value = str(message)[:300]
        value = re.sub(r"(?i)(bearer|token|password|secret)\s+\S+", r"\1 [REDACTED]", value)
        return value.replace("\r", " ").replace("\n", " ")

    @staticmethod
    def _slug(repo: str) -> tuple[str, str]:
        parts = repo.split("/")
        if len(parts) != 2 or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) for part in parts):
            raise ValueError("repository must be owner/name")
        return parts[0], parts[1]

    def ensure_private_repository(self, repo: str, description: str) -> dict[str, Any]:
        owner, name = self._slug(repo)
        path = f"/repos/{quote(owner)}/{quote(name)}"
        status, data = self.request("GET", path, allow_status={404})
        if status == 404:
            _, owner_data = self.request("GET", f"/users/{quote(owner)}")
            if not isinstance(owner_data, dict):
                raise GitHubError(
                    502, "invalid_owner_response", "repository owner could not be verified"
                )
            if owner_data.get("type") == "Organization":
                create_path = f"/orgs/{quote(owner)}/repos"
            else:
                _, identity = self.request("GET", "/user")
                if (
                    not isinstance(identity, dict)
                    or identity.get("login", "").casefold() != owner.casefold()
                ):
                    raise GitHubError(
                        403,
                        "owner_mismatch",
                        "token cannot create a personal repository for the requested owner",
                    )
                create_path = "/user/repos"
            payload = {
                "name": name,
                "private": True,
                "description": description,
                "auto_init": True,
            }
            status, data = self.request("POST", create_path, payload, allow_status={422})
            if status == 422:
                _, data = self.request("GET", path)
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("full_name"), str)
            or data["full_name"].casefold() != repo.casefold()
        ):
            raise GitHubError(502, "invalid_repository_response", "repository verification failed")
        if data.get("private") is not True:
            raise GitHubError(
                409, "repository_not_private", "existing audit repository is not private"
            )
        if not str(data.get("description", "")).startswith("Private HVE Audit evidence for "):
            raise GitHubError(
                409, "repository_name_collision", "repository name is not owned by HVE Audit"
            )
        return data

    def get_repository(self, repo: str) -> dict[str, Any]:
        owner, name = self._slug(repo)
        _, data = self.request("GET", f"/repos/{quote(owner)}/{quote(name)}")
        if (
            not isinstance(data, dict)
            or str(data.get("full_name", "")).casefold() != repo.casefold()
        ):
            raise GitHubError(
                502, "invalid_repository_response", "repository identity could not be verified"
            )
        return data

    def set_repository_topic(self, repo: str, topic: str, *, enabled: bool) -> list[str]:
        owner, name = self._slug(repo)
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,49}", topic):
            raise ValueError("repository topic must be a lowercase GitHub topic")
        base = f"/repos/{quote(owner)}/{quote(name)}/topics"
        _, response = self.request("GET", base)
        current = response.get("names") if isinstance(response, dict) else None
        if not isinstance(current, list) or not all(isinstance(item, str) for item in current):
            raise GitHubError(502, "invalid_topics_response", "repository topics are unavailable")
        topics = {item.casefold(): item for item in current}
        if enabled:
            topics[topic] = topic
        else:
            topics.pop(topic, None)
        ordered = sorted(topics.values(), key=str.casefold)
        _, updated = self.request("PUT", base, {"names": ordered})
        names = updated.get("names") if isinstance(updated, dict) else None
        if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
            raise GitHubError(502, "invalid_topics_response", "updated topics are unavailable")
        if (topic in {item.casefold() for item in names}) != enabled:
            raise GitHubError(
                502, "topic_update_failed", "repository offboarding state was not saved"
            )
        return names

    def get_repository_topics(self, repo: str) -> list[str]:
        owner, name = self._slug(repo)
        _, response = self.request("GET", f"/repos/{quote(owner)}/{quote(name)}/topics")
        names = response.get("names") if isinstance(response, dict) else None
        if not isinstance(names, list) or not all(isinstance(item, str) for item in names):
            raise GitHubError(502, "invalid_topics_response", "repository topics are unavailable")
        return names

    def verify_private_audit_repository(self, repo: str) -> dict[str, Any]:
        owner, name = self._slug(repo)
        _, data = self.request("GET", f"/repos/{quote(owner)}/{quote(name)}")
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("full_name"), str)
            or data["full_name"].casefold() != repo.casefold()
        ):
            raise GitHubError(502, "invalid_repository_response", "repository verification failed")
        if data.get("private") is not True:
            raise GitHubError(
                409, "repository_not_private", "existing audit repository is not private"
            )
        if not str(data.get("description", "")).startswith("Private HVE Audit evidence for "):
            raise GitHubError(
                409, "repository_name_collision", "repository is not owned by HVE Audit"
            )
        return data

    def branch_head(self, repo: str, branch: str = "main") -> str:
        owner, name = self._slug(repo)
        if not branch:
            raise ValueError("branch must be nonempty")
        _, response = self.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(name)}/git/ref/heads/{quote(branch, safe='')}",
        )
        obj = response.get("object") if isinstance(response, dict) else None
        sha = obj.get("sha") if isinstance(obj, dict) and obj.get("type") == "commit" else None
        if not isinstance(sha, str) or not re.fullmatch(r"[a-fA-F0-9]{40}", sha):
            raise GitHubError(502, "invalid_ref_response", "archive branch head is unavailable")
        return sha

    def commit_files(
        self,
        repo: str,
        files: dict[str, bytes],
        message: str,
        *,
        branch: str = "main",
        expected_parent: str | None = None,
    ) -> str:
        owner, name = self._slug(repo)
        base = f"/repos/{quote(owner)}/{quote(name)}"
        for path in files:
            normalized = path.replace("\\", "/")
            if (
                not normalized
                or normalized.startswith("/")
                or "\x00" in normalized
                or ".." in normalized.split("/")
                or normalized != path
            ):
                raise ValueError("archive file paths must be relative and may not traverse")

        encoded_blobs: list[dict[str, Any]] = []
        for path, content in sorted(files.items()):
            _, blob = self.request(
                "POST",
                f"{base}/git/blobs",
                {"content": base64.b64encode(content).decode("ascii"), "encoding": "base64"},
            )
            encoded_blobs.append(
                {"path": path, "mode": "100644", "type": "blob", "sha": blob["sha"]}
            )

        read_ref_path = f"{base}/git/ref/heads/{quote(branch, safe='')}"
        update_ref_path = f"{base}/git/refs/heads/{quote(branch, safe='')}"
        for _attempt in range(4):
            status, ref = self.request("GET", read_ref_path, allow_status={404})
            parent_sha = ref["object"]["sha"] if status != 404 else None
            if expected_parent is not None and parent_sha != expected_parent:
                raise GitHubError(
                    409, "commit_conflict", "archive branch changed; retry the operation"
                )
            tree_payload: dict[str, Any] = {"tree": encoded_blobs}
            if parent_sha:
                _, parent_commit = self.request("GET", f"{base}/git/commits/{quote(parent_sha)}")
                tree_payload["base_tree"] = parent_commit["tree"]["sha"]
            _, tree = self.request("POST", f"{base}/git/trees", tree_payload)
            commit_payload: dict[str, Any] = {"message": message[:500], "tree": tree["sha"]}
            if parent_sha:
                commit_payload["parents"] = [parent_sha]
            _, commit = self.request("POST", f"{base}/git/commits", commit_payload)
            if status == 404:
                try:
                    _, result = self.request(
                        "POST",
                        f"{base}/git/refs",
                        {"ref": f"refs/heads/{branch}", "sha": commit["sha"]},
                    )
                    return result["object"]["sha"]
                except GitHubError as exc:
                    if exc.status not in {409, 422}:
                        raise
                    continue
            try:
                _, result = self.request(
                    "PATCH",
                    update_ref_path,
                    {"sha": commit["sha"], "force": False},
                    retries=0,
                )
                return result["object"]["sha"]
            except GitHubError as exc:
                if exc.status not in {409, 422}:
                    raise
        raise GitHubError(
            409, "commit_conflict", "archive branch kept changing; retry the operation"
        )

    def get_content(self, repo: str, path: str, *, ref: str = "main") -> bytes:
        owner, name = self._slug(repo)
        normalized = path.replace("\\", "/")
        if (
            not normalized
            or normalized.startswith("/")
            or "\x00" in normalized
            or ".." in normalized.split("/")
            or normalized != path
        ):
            raise ValueError("archive content path must be relative and may not traverse")
        segments = "/".join(quote(segment, safe="") for segment in path.split("/"))
        _, data = self.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(name)}/contents/{segments}?ref={quote(ref, safe='')}",
        )
        if not isinstance(data, dict):
            raise GitHubError(
                502, "invalid_content_response", "archive content response is invalid"
            )
        if data.get("encoding") == "none":
            blob_sha = data.get("sha")
            if not isinstance(blob_sha, str) or not re.fullmatch(r"[a-fA-F0-9]{40}", blob_sha):
                raise GitHubError(
                    502, "invalid_content_response", "archive blob reference is invalid"
                )
            _, data = self.request(
                "GET",
                f"/repos/{quote(owner)}/{quote(name)}/git/blobs/{quote(blob_sha)}",
            )
        if not isinstance(data, dict) or data.get("encoding") != "base64":
            raise GitHubError(
                502, "invalid_content_response", "archive content response is invalid"
            )
        try:
            return base64.b64decode(data["content"], validate=False)
        except (KeyError, ValueError) as exc:
            raise GitHubError(
                502, "invalid_content_response", "archive content is not valid base64"
            ) from exc

    def list_content_entries(
        self, repo: str, path: str, *, ref: str = "main"
    ) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        normalized = path.replace("\\", "/")
        if normalized.startswith("/") or ".." in normalized.split("/") or normalized != path:
            raise ValueError("archive directory path must be relative and may not traverse")
        segments = "/".join(quote(segment, safe="") for segment in path.split("/") if segment)
        content_path = f"/repos/{quote(owner)}/{quote(name)}/contents"
        if segments:
            content_path = f"{content_path}/{segments}"
        _, data = self.request(
            "GET",
            f"{content_path}?ref={quote(ref, safe='')}",
        )
        if not isinstance(data, list) or not all(isinstance(entry, dict) for entry in data):
            raise GitHubError(
                502, "invalid_content_response", "archive directory response is invalid"
            )
        return data

    def list_open_pull_requests(self, repo: str) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        data = self._paginate(
            f"/repos/{quote(owner)}/{quote(name)}/pulls",
            {"state": "open"},
        )
        if not isinstance(data, list):
            raise GitHubError(
                502, "invalid_pull_request_response", "pull request response is invalid"
            )
        return data

    def get_pull_request(self, repo: str, pull_number: int) -> dict[str, Any]:
        owner, name = self._slug(repo)
        if pull_number < 1:
            raise ValueError("pull request number must be positive")
        _, data = self.request("GET", f"/repos/{quote(owner)}/{quote(name)}/pulls/{pull_number}")
        if not isinstance(data, dict):
            raise GitHubError(
                502, "invalid_pull_request_response", "pull request response is invalid"
            )
        return data

    def list_reviews(self, repo: str, pull_number: int) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        if pull_number < 1:
            raise ValueError("pull request number must be positive")
        return self._paginate(f"/repos/{quote(owner)}/{quote(name)}/pulls/{pull_number}/reviews")

    def list_pull_request_files(self, repo: str, pull_number: int) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        if pull_number < 1:
            raise ValueError("pull request number must be positive")
        return self._paginate(f"/repos/{quote(owner)}/{quote(name)}/pulls/{pull_number}/files")

    def list_pull_request_commits(self, repo: str, pull_number: int) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        if pull_number < 1:
            raise ValueError("pull request number must be positive")
        commits = self._paginate(f"/repos/{quote(owner)}/{quote(name)}/pulls/{pull_number}/commits")
        with_files: list[dict[str, Any]] = []
        for commit in commits:
            sha = commit.get("sha") if isinstance(commit, dict) else None
            if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40,64}", sha):
                continue
            _, data = self.request(
                "GET",
                f"/repos/{quote(owner)}/{quote(name)}/commits/{quote(sha, safe='')}",
            )
            if isinstance(data, dict):
                with_files.append(data)
        return with_files

    def list_repository_rulesets(self, repo: str) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        return self._paginate(
            f"/repos/{quote(owner)}/{quote(name)}/rulesets",
            {"includes_parents": "true"},
        )

    def get_repository_ruleset(self, repo: str, ruleset_id: int) -> dict[str, Any]:
        owner, name = self._slug(repo)
        if ruleset_id < 1:
            raise ValueError("ruleset id must be positive")
        _, data = self.request(
            "GET",
            f"/repos/{quote(owner)}/{quote(name)}/rulesets/{ruleset_id}",
        )
        if not isinstance(data, dict):
            raise GitHubError(502, "invalid_ruleset_response", "ruleset response is invalid")
        return data

    def create_repository_ruleset(self, repo: str, payload: dict[str, Any]) -> dict[str, Any]:
        owner, name = self._slug(repo)
        _, data = self.request(
            "POST",
            f"/repos/{quote(owner)}/{quote(name)}/rulesets",
            payload,
            retries=0,
        )
        if not isinstance(data, dict):
            raise GitHubError(502, "invalid_ruleset_response", "ruleset response is invalid")
        return data

    def list_organization_rulesets(self, organization: str) -> list[dict[str, Any]]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", organization):
            raise ValueError("organization must be a GitHub owner slug")
        return self._paginate(f"/orgs/{quote(organization)}/rulesets")

    def get_organization_ruleset(self, organization: str, ruleset_id: int) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", organization) or ruleset_id < 1:
            raise ValueError("organization and ruleset id are invalid")
        _, data = self.request("GET", f"/orgs/{quote(organization)}/rulesets/{ruleset_id}")
        if not isinstance(data, dict):
            raise GitHubError(502, "invalid_ruleset_response", "organization ruleset is invalid")
        return data

    def create_organization_ruleset(
        self, organization: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", organization):
            raise ValueError("organization must be a GitHub owner slug")
        _, data = self.request(
            "POST",
            f"/orgs/{quote(organization)}/rulesets",
            payload,
            retries=0,
        )
        if not isinstance(data, dict):
            raise GitHubError(502, "invalid_ruleset_response", "created ruleset is invalid")
        return data

    def list_releases(self, repo: str) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        return self._paginate(f"/repos/{quote(owner)}/{quote(name)}/releases")

    def list_organization_repositories(self, organization: str) -> list[dict[str, Any]]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", organization):
            raise ValueError("organization must be a GitHub owner slug")
        repositories = self._paginate(
            f"/orgs/{quote(organization)}/repos",
            {"type": "all"},
        )
        for repository in repositories:
            full_name = repository.get("full_name")
            if not isinstance(full_name, str):
                raise GitHubError(
                    502,
                    "invalid_repository_response",
                    "organization repository is missing full_name",
                )
            owner, _ = self._slug(full_name)
            if owner.casefold() != organization.casefold():
                raise GitHubError(
                    502,
                    "invalid_repository_response",
                    "organization repository belongs to an unexpected owner",
                )
        return sorted(repositories, key=lambda item: str(item["full_name"]).casefold())

    def list_security_alerts(self, repo: str, kind: str) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        paths = {
            "code_scanning": f"/repos/{quote(owner)}/{quote(name)}/code-scanning/alerts",
            "secret_scanning": f"/repos/{quote(owner)}/{quote(name)}/secret-scanning/alerts",
            "dependabot": f"/repos/{quote(owner)}/{quote(name)}/dependabot/alerts",
        }
        try:
            path = paths[kind]
        except KeyError as exc:
            raise ValueError("unsupported GitHub security alert type") from exc
        return self._paginate(path)

    def list_workflow_runs(self, repo: str, *, head_sha: str | None = None) -> list[dict[str, Any]]:
        owner, name = self._slug(repo)
        params = {"head_sha": head_sha} if head_sha else {}
        return self._paginate(
            f"/repos/{quote(owner)}/{quote(name)}/actions/runs",
            params,
            collection_key="workflow_runs",
        )

    def get_copilot_metrics(self, organization: str) -> list[dict[str, Any]]:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", organization):
            raise ValueError("organization must be a GitHub owner slug")
        return self._paginate(
            f"/orgs/{quote(organization)}/copilot/metrics",
            collection_key=None,
        )

    def delete_private_repository(self, repo: str, *, confirm_repository: str) -> None:
        owner, name = self._slug(repo)
        if confirm_repository.casefold() != repo.casefold():
            raise ValueError("explicit repository confirmation must match owner/name")
        if not re.fullmatch(r".+-hve-audit-\d{4}(?:-\d{2})?", name):
            raise ValueError("retention may delete only time-partitioned HVE Audit repositories")
        _, verified = self.request("GET", f"/repos/{quote(owner)}/{quote(name)}")
        if (
            not isinstance(verified, dict)
            or not isinstance(verified.get("full_name"), str)
            or verified["full_name"].casefold() != repo.casefold()
        ):
            raise GitHubError(502, "invalid_repository_response", "repository verification failed")
        if verified.get("private") is not True:
            raise GitHubError(
                409, "repository_not_private", "refusing to delete a public repository"
            )
        if not str(verified.get("description", "")).startswith("Private HVE Audit evidence for "):
            raise GitHubError(
                409, "repository_name_collision", "repository is not owned by HVE Audit"
            )
        if self.list_open_pull_requests(repo):
            raise GitHubError(
                409, "active_pull_requests", "refusing to delete a repository with open PRs"
            )
        self.request("DELETE", f"/repos/{quote(owner)}/{quote(name)}", retries=0)

    def _paginate(
        self,
        path: str,
        params: dict[str, str] | None = None,
        *,
        collection_key: str | None = None,
        max_pages: int = 100,
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for page in range(1, max_pages + 1):
            query = {**(params or {}), "per_page": "100", "page": str(page)}
            _, result = self.request("GET", f"{path}?{urlencode(query)}")
            if collection_key is not None:
                if not isinstance(result, dict) or not isinstance(result.get(collection_key), list):
                    raise GitHubError(
                        502, "invalid_collection", "GitHub API collection response is invalid"
                    )
                current = result[collection_key]
            else:
                current = result
            if not isinstance(current, list):
                raise GitHubError(
                    502, "invalid_collection", "GitHub API collection response is invalid"
                )
            items.extend(item for item in current if isinstance(item, dict))
            if len(current) < 100:
                return items
        raise GitHubError(502, "pagination_limit", "GitHub API pagination limit exceeded")
