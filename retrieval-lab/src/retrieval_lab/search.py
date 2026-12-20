"""Read-only retrieval against Azure AI Search (optional extra: search).

Only document keys are requested (select=[key_field]); document content is never
read. Recorded rankings replace live queries for offline runs and tests.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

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


class SearchRetriever:
    """Live, read-only. Needs Search Index Data Reader on the index."""

    def __init__(self, cfg: EvalConfig, index: str | None = None):
        try:
            from azure.identity import DefaultAzureCredential  # noqa: PLC0415
            from azure.search.documents import SearchClient  # noqa: PLC0415
        except ImportError as exc:  # pragma: no cover - optional extra
            raise SystemExit("install the search extra: pip install 'foundry-retrieval-lab[search]'") from exc
        if not cfg.endpoint.startswith("https://") or not cfg.endpoint.rstrip("/").endswith(".search.windows.net"):
            raise SystemExit("endpoint must be https://<service>.search.windows.net")
        self.cfg = cfg
        self.client = SearchClient(cfg.endpoint, index or cfg.index, DefaultAzureCredential())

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
        found = set()
        for k in keys:
            try:
                self.client.get_document(key=k, selected_fields=[self.cfg.key_field])
                found.add(k)
            except Exception:  # noqa: BLE001 - not found or no access
                pass
        return found
