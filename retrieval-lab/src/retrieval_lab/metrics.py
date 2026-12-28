"""Retrieval metrics at k (RL-02). Standard library only."""
from __future__ import annotations

import math


def precision_at_k(ranked: list[str], rel: dict[str, int], k: int, threshold: int = 2) -> float:
    top = ranked[:k]
    if k <= 0:
        return 0.0
    return sum(1 for d in top if rel.get(d, 0) >= threshold) / k


def recall_at_k(ranked: list[str], rel: dict[str, int], k: int, threshold: int = 2) -> float:
    relevant = {d for d, lbl in rel.items() if lbl >= threshold}
    if not relevant:
        return 0.0
    return sum(1 for d in ranked[:k] if d in relevant) / len(relevant)


def f1(p: float, r: float) -> float:
    return 0.0 if p + r == 0 else 2 * p * r / (p + r)


def mrr_at_k(ranked: list[str], rel: dict[str, int], k: int, threshold: int = 2) -> float:
    for i, d in enumerate(ranked[:k], start=1):
        if rel.get(d, 0) >= threshold:
            return 1.0 / i
    return 0.0


def hit_rate_at_k(ranked: list[str], rel: dict[str, int], k: int, threshold: int = 2) -> float:
    return 1.0 if any(rel.get(d, 0) >= threshold for d in ranked[:k]) else 0.0


def ndcg_at_k(ranked: list[str], rel: dict[str, int], k: int) -> float:
    """NDCG with graded gains (2^label - 1) and log2 discounts."""
    def dcg(labels: list[int]) -> float:
        return sum((2 ** lbl - 1) / math.log2(i + 2) for i, lbl in enumerate(labels))
    actual = dcg([rel.get(d, 0) for d in ranked[:k]])
    ideal = dcg(sorted(rel.values(), reverse=True)[:k])
    return 0.0 if ideal == 0 else actual / ideal


METRICS = ("precision", "recall", "f1", "mrr", "ndcg", "hitRate")


def per_query(ranked: list[str], rel: dict[str, int], k: int, threshold: int = 2) -> dict[str, float]:
    p = precision_at_k(ranked, rel, k, threshold)
    r = recall_at_k(ranked, rel, k, threshold)
    return {"precision": p, "recall": r, "f1": f1(p, r), "mrr": mrr_at_k(ranked, rel, k, threshold),
            "ndcg": ndcg_at_k(ranked, rel, k), "hitRate": hit_rate_at_k(ranked, rel, k, threshold)}


def average(rows: list[dict[str, float]]) -> dict[str, float]:
    if not rows:
        return {m: 0.0 for m in METRICS}
    return {m: round(sum(r[m] for r in rows) / len(rows), 4) for m in METRICS}
