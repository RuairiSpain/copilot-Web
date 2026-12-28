import json
from pathlib import Path

import pytest

from retrieval_lab import cli, golden, optimize


def write(p: Path, text: str) -> Path:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    secret_query = "what is the merger codename zebra"
    write(tmp_path / "golden/queries.jsonl", "\n".join(json.dumps({"query_id": f"q{i}", "query": f"{secret_query} {i}", "intent": "x"}) for i in range(3)) + "\n")
    write(tmp_path / "golden/qrels.jsonl", "\n".join(json.dumps({"query_id": f"q{i}", "doc_key": f"d{i}", "label": 3}) for i in range(3)) + "\n")
    write(tmp_path / "golden/thresholds.yaml", "k: 5\nminimum:\n  recall: 0.6\n")
    write(tmp_path / "ranked.jsonl", "\n".join(json.dumps({"query_id": f"q{i}", "ranked": [f"d{i}" if i < 2 else "zz"]}) for i in range(3)) + "\n")
    write(tmp_path / "eval.yaml", "index: idx\nrecorded: ranked.jsonl\nk: [5]\n")
    return tmp_path, secret_query


def test_run_writes_metrics_without_content(lab, capsys):
    root, secret = lab
    assert cli.main(["run"]) == 0
    out = (root / ".foundry-doctor/retrieval/latest.json").read_text()
    assert secret not in out and "d0" not in out  # no query text, no document keys
    r = json.loads(out)
    assert r["metrics"]["5"]["recall"] == pytest.approx(0.6667, abs=1e-3)
    assert r["passed"] is True
    assert r["perQuery"][0]["queryId"] == "q0"


def test_run_fails_below_thresholds(lab):
    root, _ = lab
    write(root / "golden/thresholds.yaml", "k: 5\nminimum:\n  recall: 0.9\n")
    assert cli.main(["run"]) == 1


def test_validate_reports_rules_with_row_numbers_only(lab, capsys):
    root, secret = lab
    write(root / "golden/qrels.jsonl", '{"query_id": "q0", "doc_key": "d0", "label": 7}\nnot json\n')
    assert cli.main(["validate"]) == 1
    out = capsys.readouterr().out
    assert "FND-RET-002" in out and "rows 1, 2" in out and "FND-RET-003" in out
    assert secret not in out


def test_duplicates_and_leakage(tmp_path):
    q = write(tmp_path / "q.jsonl", '{"query_id": "a", "query": "How long is the refund window for orders?"}\n{"query_id": "b", "query": "how long is the refund  window for orders?"}\n')
    r = write(tmp_path / "r.jsonl", '{"query_id": "a", "doc_key": "x", "label": 2}\n')
    gs, issues = golden.load(q, r)
    assert not issues
    prompt = write(tmp_path / "p.prompty", "Example: How long is the refund window for orders? Answer: 30 days")
    found = {i.rule for i in golden.quality(gs, prompt_files=[prompt])}
    assert {"FND-RET-003", "FND-RET-004"} <= found


def test_compare_flags_regression(tmp_path, capsys):
    base = {"metrics": {"5": {"precision": .5, "recall": .8, "f1": .6, "mrr": .7, "ndcg": .7, "hitRate": .9}}}
    worse = json.loads(json.dumps(base))
    worse["metrics"]["5"]["recall"] = .7
    a, b = write(tmp_path / "a.json", json.dumps(base)), write(tmp_path / "b.json", json.dumps(worse))
    assert cli.main(["compare", str(a), str(b)]) == 1
    assert "regression" in capsys.readouterr().out


INDEX = {"name": "docs", "fields": [{"name": "id", "type": "Edm.String", "key": True},
                                    {"name": "vec", "type": "Collection(Edm.Single)", "dimensions": 1536, "retrievable": True}],
         "vectorSearch": {"algorithms": [{"name": "h", "kind": "hnsw"}], "profiles": [{"name": "p", "algorithm": "h"}]}}


def test_plan_writes_exp_prefixed_variants(lab, capsys):
    root, _ = lab
    write(root / "index.json", json.dumps(INDEX))
    assert cli.main(["optimize", "--plan", "--index-definition", "index.json"]) == 0
    names = sorted(p.name for p in (root / ".foundry-doctor/retrieval/experiments").iterdir())
    assert names and all(n.startswith("exp-docs-") for n in names)
    variants = {e.variant for e in optimize.plan(INDEX, "docs")}
    assert {"scalar-quantization", "binary-quantization", "half-precision", "vectors-not-retrievable", "hnsw-tuned", "hybrid-semantic", "vector-only", "mrl-768"} <= variants


def test_apply_to_dev_refuses_non_dev_service(lab, capsys):
    root, _ = lab
    write(root / "index.json", json.dumps(INDEX))
    write(root / "eval.yaml", "endpoint: https://prodsearch.search.windows.net\nindex: docs\nrecorded: ranked.jsonl\nk: [5]\n")
    assert cli.main(["optimize", "--run", "--apply-to-dev", "--index-definition", "index.json"]) == 2
    assert "refusing --apply-to-dev" in capsys.readouterr().err


def test_dev_service_tag_check():
    class P:
        returncode, stdout = 0, '{"Environment": "Dev"}'
    rid = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Search/searchServices/svc"
    assert optimize.is_dev_service("svc", [], rid, run=lambda *a, **k: P())[0]
    P.stdout = '{"environment": "prod"}'
    assert not optimize.is_dev_service("svc", [], rid, run=lambda *a, **k: P())[0]
    assert optimize.is_dev_service("svc", ["svc"])[0]


def test_stale_labels_offline(lab, capsys):
    root, _ = lab
    write(root / "keys.txt", "d0\nd1\n")
    assert cli.main(["stale-labels", "--existing-keys", "keys.txt"]) == 1
    assert "1 of 3" in capsys.readouterr().out


def test_init_scaffolds_and_ignores_debug(tmp_path, capsys):
    assert cli.main(["init", "--dir", str(tmp_path)]) == 0
    for f in ["golden/queries.jsonl", "golden/qrels.jsonl", "golden/thresholds.yaml", "eval.yaml"]:
        assert (tmp_path / f).exists()
    assert "debug" in (tmp_path / ".gitignore").read_text()
    assert cli.main(["init", "--dir", str(tmp_path)]) == 0
    assert "keep eval.yaml" in capsys.readouterr().out
