# Foundry Retrieval Lab

Measure whether Azure AI Search returns the right documents, and whether an index can be cheaper or faster
(Foundry Doctor Suite PRD 10.5). Part of the Foundry Doctor Suite; it does not need the Go binary.

```
pip install foundry-retrieval-lab            # metrics, validation, offline runs
pip install "foundry-retrieval-lab[search]"  # live queries against Azure AI Search
```

| Command | What it does |
|---|---|
| `retrieval-lab init` | Scaffolds `golden/queries.jsonl`, `golden/qrels.jsonl`, `golden/thresholds.yaml`, `eval.yaml` |
| `retrieval-lab validate` | Golden set checks FND-RET-002 (schema), -003 (size), -004 (duplicates, leakage into prompts). Prints counts and row numbers only |
| `retrieval-lab run` | Queries the index read-only (document keys only) and computes precision, recall, F1, MRR, graded NDCG and hit rate at k, per query and per intent |
| `retrieval-lab compare A.json B.json` | Side-by-side deltas and threshold check; exit 1 on regression |
| `retrieval-lab optimize --plan` | Proposes index experiments with expected effect and risk; writes variant definitions |
| `retrieval-lab optimize --run [--apply-to-dev]` | Runs experiments; creates `exp-` indexes only in a dev service, after confirmation |
| `retrieval-lab stale-labels` | FND-RET-007: labelled keys that no longer exist (key lookups only) |

## Data handling

- The result file (`.foundry-doctor/retrieval/latest.json`) holds metrics, configuration and query IDs. It never holds
  query text or document content (RL-04). Foundry Doctor rule FND-RET-006 reads it.
- `--debug-out` writes query text to a separate file; `init` git-ignores it.
- Live runs need **Search Index Data Reader** on the index. `optimize --apply-to-dev` needs **Search Service Contributor**
  and **Search Index Data Contributor** on the dev service only, and refuses a service that is not tagged
  `environment=dev` or listed with `--dev-service`.
- Run evaluations nightly or before index changes, not per pull request: labels go stale when an index is rebuilt.

## Limits

- Knowledge base (agentic retrieval) queries are not run yet; the knowledge base experiments in `optimize --plan` are
  plans only.
- Index property names in variant definitions follow the Search REST API 2024-07-01 and are marked `[VERIFY]`; confirm
  them against your API version before `--apply-to-dev`.
- `--foundry-evaluator` (RL-03) is not implemented; precision, recall and F1 are computed locally.
