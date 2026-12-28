"""Golden set loading and validation (RL-01; rules FND-RET-002, -003, -004)."""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Query:
    query_id: str
    query: str
    intent: str | None = None
    filters: str | None = None


@dataclass
class GoldenSet:
    queries: dict[str, Query]
    # qrels[query_id][doc_key] = label 0..4
    qrels: dict[str, dict[str, int]]


@dataclass
class Issue:
    rule: str
    severity_hint: str
    message: str
    rows: list[int] = field(default_factory=list)

    def render(self) -> str:
        rows = ""
        if self.rows:
            shown = ", ".join(str(r) for r in self.rows[:10])
            more = f" and {len(self.rows) - 10} more" if len(self.rows) > 10 else ""
            rows = f" (rows {shown}{more})"
        return f"{self.rule}: {self.message}{rows}"


def _read_jsonl(path: Path) -> tuple[list[tuple[int, dict]], list[int]]:
    rows, bad = [], []
    for i, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            bad.append(i)
            continue
        if not isinstance(obj, dict):
            bad.append(i)
            continue
        rows.append((i, obj))
    return rows, bad


def load(queries_path: Path, qrels_path: Path) -> tuple[GoldenSet, list[Issue]]:
    """Load and validate. Issues never contain query text or document content."""
    issues: list[Issue] = []
    qrows, qbad = _read_jsonl(queries_path)
    rrows, rbad = _read_jsonl(qrels_path)
    queries: dict[str, Query] = {}
    schema_rows: list[int] = list(qbad)
    for line, obj in qrows:
        qid, text = obj.get("query_id"), obj.get("query")
        if not isinstance(qid, str) or not qid or not isinstance(text, str) or not text.strip():
            schema_rows.append(line)
            continue
        queries[qid] = Query(qid, text, obj.get("intent"), obj.get("filters"))
    if schema_rows:
        issues.append(Issue("FND-RET-002", "error", f"{queries_path.name}: {len(schema_rows)} rows lack query_id or query", sorted(schema_rows)))
    qrels: dict[str, dict[str, int]] = {}
    rel_rows: list[int] = list(rbad)
    for line, obj in rrows:
        qid, key, label = obj.get("query_id"), obj.get("doc_key"), obj.get("label")
        if not isinstance(qid, str) or not isinstance(key, str) or not key or isinstance(label, bool) or not isinstance(label, int) or not 0 <= label <= 4:
            rel_rows.append(line)
            continue
        qrels.setdefault(qid, {})[key] = label
    if rel_rows:
        issues.append(Issue("FND-RET-002", "error", f"{qrels_path.name}: {len(rel_rows)} rows need query_id, doc_key and an integer label 0-4", sorted(rel_rows)))
    orphans = sorted(set(qrels) - set(queries))
    if orphans:
        issues.append(Issue("FND-RET-002", "error", f"{len(orphans)} qrels query_ids have no query"))
    return GoldenSet(queries, qrels), issues


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def quality(gs: GoldenSet, relevant_from: int = 2, prompt_files: list[Path] | None = None) -> list[Issue]:
    """FND-RET-003 (size) and FND-RET-004 (duplicates, leakage into prompts)."""
    issues: list[Issue] = []
    n = len(gs.queries)
    thin = [q for q in gs.queries if sum(1 for lbl in gs.qrels.get(q, {}).values() if lbl > 0) < 3]
    if n < 50:
        issues.append(Issue("FND-RET-003", "warning", f"{n} queries; at least 50 are needed for stable metrics"))
    if thin:
        issues.append(Issue("FND-RET-003", "warning", f"{len(thin)} of {n} queries have fewer than 3 labelled relevant documents"))
    seen: dict[str, str] = {}
    dups = 0
    for qid, q in gs.queries.items():
        k = _norm(q.query)
        if k in seen:
            dups += 1
        else:
            seen[k] = qid
    if dups:
        issues.append(Issue("FND-RET-004", "warning", f"{dups} duplicate queries (normalised text)"))
    leaked = 0
    for p in prompt_files or []:
        try:
            text = _norm(p.read_text(encoding="utf-8", errors="ignore"))
        except OSError:
            continue
        leaked += sum(1 for k in seen if len(k) > 20 and k in text)
    if leaked:
        issues.append(Issue("FND-RET-004", "error", f"{leaked} golden queries appear in prompt or few-shot files"))
    return issues
