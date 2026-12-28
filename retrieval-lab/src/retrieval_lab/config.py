"""eval.yaml and thresholds.yaml."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml


@dataclass
class EvalConfig:
    endpoint: str = ""
    index: str = ""
    knowledge_base: str = ""
    key_field: str = "id"
    mode: str = "hybrid"  # text | vector | hybrid
    semantic_configuration: str = ""
    vector_field: str = ""
    k: list[int] = field(default_factory=lambda: [5, 10])
    relevance_threshold: int = 2
    queries: str = "golden/queries.jsonl"
    qrels: str = "golden/qrels.jsonl"
    thresholds: str = "golden/thresholds.yaml"
    results: str = ".foundry-doctor/retrieval/latest.json"
    # Offline: a JSONL of {"query_id", "ranked": [doc keys]} instead of querying.
    recorded: str = ""

    @staticmethod
    def load(path: Path) -> "EvalConfig":
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        known = set(EvalConfig.__dataclass_fields__)
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"{path.name}: unknown keys {', '.join(unknown)}")
        cfg = EvalConfig(**data)
        if cfg.mode not in ("text", "vector", "hybrid"):
            raise ValueError("mode must be text, vector or hybrid")
        if not cfg.k or any(not isinstance(x, int) or x < 1 or x > 100 for x in cfg.k):
            raise ValueError("k must be a list of integers 1-100")
        return cfg


def load_thresholds(path: Path) -> dict:
    """{k: 5, minimum: {recall: 0.8, ndcg: 0.7}, maxRegression: 0.02}"""
    if not path.exists():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    allowed = {"k", "minimum", "maxRegression"}
    if set(data) - allowed:
        raise ValueError(f"{path.name}: unknown keys {sorted(set(data) - allowed)}")
    return data
