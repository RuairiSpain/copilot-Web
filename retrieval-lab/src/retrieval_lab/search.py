"""Read-only retrieval against Azure AI Search (optional extra: search).

Only document keys are requested (select=[key_field]); document content is never
read. Recorded rankings replace live queries for offline runs and tests.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Protocol
from urllib.parse import urlsplit

from .config import EvalConfig
from .golden import Query


class Retriever(Protocol):
    def ranked_keys(self, q: Query, top: int) -> list[str]: ...


class RecordedRetriever:
    """{"query_id": "...", "ranked": ["doc-1", ...]} per line."""

    def __init__(self, path: Path):
        self.rank: dict[str, list[str]] = {}
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                obj = json.loads(line)
                self.rank[obj["query_id"]] = [str(x) for x in obj.get("ranked", [])]

    def ranked_keys(self, q: Query, top: int) -> list[str]:
        return self.rank.get(q.query_id, [])[:top]


def validate_endpoint(endpoint: str) -> str:
    """Return the endpoint when it is https://<service>.search.windows.net with no
    user info, port, path, query or fragment; otherwise exit. Golden-set queries
    must never go to another host."""
    try:
        u = urlsplit(endpoint.strip())
        port = u.port
    except ValueError:
        raise SystemExit("endpoint must be https://<service>.search.windows.net") from None
    host = (u.hostname or "").lower()
    ok = (
        u.scheme == "https"
        and port is None
        and u.username is None
        and u.password is None
        and u.path in ("", "/")
        and not u.query
        and not u.fragment
        and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,58}[a-z0-9]\.search\.windows\.net", host) is not None
    )
    if not ok:
        raise SystemExit("endpoint must be https://<service>.search.windows.net")
    return f"https://{host}"


def service_name(endpoint: str) -> str:
    """The service name of a validated endpoint."""
    return urlsplit(validate_endpoint(endpoint)).hostname.split(".")[0]


class SearchRetriever:
    """Live, read-only. Needs Search Index Data Reader on the index."""

    def __init__(self, cfg: EvalConfig, index: str | None = None):
        try:
            from azure.identity import DefaultAzureCredential  # noqa: PLC0415
            from azure.search.documents import SearchClient  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - optional extra
            raise SystemExit("install the search extra: pip install 'foundry-retrieval-lab[search]'") from exc
        endpoint = validate_endpoint(cfg.endpoint)
        self.cfg = cfg
        self.client = SearchClient(endpoint, index or cfg.index, DefaultAzureCredential())

    def ranked_keys(self, q: Query, top: int) -> list[str]:  # pragma: no cover - live
        kwargs: dict = {"top": top, "select": [self.cfg.key_field]}
        text = q.query if self.cfg.mode in ("text", "hybrid") else None
        if self.cfg.mode in ("vector", "hybrid"):
            from azure.search.documents.models import VectorizableTextQuery  # noqa: PLC0415
            kwargs["vector_queries"] = [VectorizableTextQuery(text=q.query, k_nearest_neighbors=top, fields=self.cfg.vector_field)]
        if self.cfg.semantic_configuration:
            kwargs["query_type"] = "semantic"
            kwargs["semantic_configuration_name"] = self.cfg.semantic_configuration
        if q.filters:
            kwargs["filter"] = q.filters
        return [str(r[self.cfg.key_field]) for r in self.client.search(search_text=text, **kwargs)]

    def existing_keys(self, keys: list[str]) -> set[str]:  # pragma: no cover - live
        """Keys that exist. Only a confirmed not-found response counts as missing;
        authentication, throttling and connection errors propagate, so an
        unreachable index is never reported as stale labels."""
        from azure.core.exceptions import ResourceNotFoundError  # noqa: PLC0415
        found = set()
        for k in keys:
            try:
                self.client.get_document(key=k, selected_fields=[self.cfg.key_field])
                found.add(k)
            except ResourceNotFoundError:
                pass
        return found
