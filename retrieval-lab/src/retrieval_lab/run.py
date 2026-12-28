"""run and compare (RL-02, RL-04)."""
from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

from . import __version__
from .config import EvalConfig, load_thresholds
from .golden import GoldenSet
from .metrics import METRICS, average, per_query


def evaluate(gs: GoldenSet, retriever, cfg: EvalConfig, thresholds: dict, now: dt.datetime | None = None) -> dict:
    ks = sorted(set(cfg.k))
    top = max(ks)
    per: list[dict] = []
    by_intent: dict[str, dict[int, list]] = {}
    overall: dict[int, list] = {k: [] for k in ks}
    for qid in sorted(gs.queries):
        q = gs.queries[qid]
        ranked = retriever.ranked_keys(q, top)
        rel = gs.qrels.get(qid, {})
        row = {"queryId": qid, "metrics": {}}
        for k in ks:
            m = {name: round(v, 4) for name, v in per_query(ranked, rel, k, cfg.relevance_threshold).items()}
            row["metrics"][str(k)] = m
            overall[k].append(m)
            if q.intent:
                by_intent.setdefault(q.intent, {kk: [] for kk in ks})[k].append(m)
        per.append(row)
    metrics = {str(k): average(overall[k]) for k in ks}
    passed, failures = check(metrics, thresholds)
    return {
        "schemaVersion": "retrieval-results-v1", "tool": f"foundry-retrieval-lab {__version__}",
        "index": cfg.index or None, "knowledgeBase": cfg.knowledge_base or None,
        "config": {"mode": cfg.mode, "semanticConfiguration": cfg.semantic_configuration or None,
                   "keyField": cfg.key_field, "relevanceThreshold": cfg.relevance_threshold, "queries": len(gs.queries)},
        "k": ks, "metrics": metrics,
        "byIntent": {i: {str(k): average(v[k]) for k in ks} for i, v in sorted(by_intent.items())},
        "perQuery": per, "thresholds": thresholds, "passed": passed, "failures": failures,
        "generatedAt": (now or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
    }


def check(metrics: dict, thresholds: dict) -> tuple[bool | None, list[str]]:
    if not thresholds:
        return None, []
    k = str(thresholds.get("k", 5))
    got = metrics.get(k)
    if got is None:
        return False, [f"thresholds use k={k}, which was not measured"]
    fails = []
    for name, minimum in (thresholds.get("minimum") or {}).items():
        if name not in METRICS:
            fails.append(f"unknown metric {name} in thresholds")
        elif got[name] < float(minimum):
            fails.append(f"{name}@{k} {got[name]:.3f} < {float(minimum):.3f}")
    return not fails, fails


def write(result: dict, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2, sort_keys=False) + "\n", encoding="utf-8")


def compare(a: dict, b: dict, thresholds: dict) -> tuple[str, bool]:
    lines = [f"{'metric@k':<14}{'A':>9}{'B':>9}{'delta':>9}"]
    ok = True
    max_reg = float(thresholds.get("maxRegression", 0.0)) if thresholds else 0.0
    common = sorted(set(a.get("metrics", {})) & set(b.get("metrics", {})), key=int)
    if not common:
        lines.append("no k value was measured in both results; nothing was compared")
        return "\n".join(lines), False
    for k in common:
        for m in METRICS:
            x, y = a["metrics"][k][m], b["metrics"][k][m]
            d = y - x
            flag = ""
            if d < -max_reg - 1e-9:
                flag, ok = "  regression", False
            lines.append(f"{m + '@' + k:<14}{x:>9.3f}{y:>9.3f}{d:>+9.3f}{flag}")
    if thresholds:
        passed, fails = check(b.get("metrics", {}), thresholds)
        lines.append(f"B against thresholds: {'pass' if passed else 'fail'}{': ' + '; '.join(fails) if fails else ''}")
        ok = ok and passed is not False
    return "\n".join(lines), ok


def guidance() -> str:
    return ("Retrieval evaluation is not a per-PR gate: labels go stale when the index is rebuilt. "
            "Run it nightly or before index changes, and refresh labels with retrieval-lab stale-labels (RL-07).")
