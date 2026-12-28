"""Regression tests for review findings on PR #85."""
import json
import subprocess

import pytest

from retrieval_lab import optimize, run
from retrieval_lab.search import service_name, validate_endpoint


@pytest.mark.parametrize("url", [
    "https://attacker.example/.search.windows.net",
    "https://attacker.example/x?h=.search.windows.net",
    "http://svc.search.windows.net",
    "https://user@svc.search.windows.net",
    "https://svc.search.windows.net:8443",
    "https://svc.search.windows.net/indexes",
    "https://svc.search.windows.net.attacker.example",
    "https://.search.windows.net",
])
def test_endpoint_rejects_other_hosts(url):
    with pytest.raises(SystemExit):
        validate_endpoint(url)


def test_endpoint_accepts_service():
    assert validate_endpoint("https://My-Svc.search.windows.net/") == "https://my-svc.search.windows.net"
    assert service_name("https://my-svc.search.windows.net") == "my-svc"


def _az_dev(*_a, **_k):
    return subprocess.CompletedProcess([], 0, stdout=json.dumps({"environment": "dev"}), stderr="")


def test_dev_guard_rejects_other_service_resource_id():
    rid = "/subscriptions/s/resourceGroups/rg/providers/Microsoft.Search/searchServices/devsvc"
    ok, why = optimize.is_dev_service("prodsvc", [], rid, run=_az_dev)
    assert not ok and "devsvc" in why
    ok, _ = optimize.is_dev_service("devsvc", [], rid, run=_az_dev)
    assert ok
    ok, _ = optimize.is_dev_service("DevSvc", ["devsvc"])
    assert ok


def test_compare_with_no_common_k_fails():
    a = {"metrics": {"5": {m: 1.0 for m in run.METRICS}}}
    b = {"metrics": {"10": {m: 1.0 for m in run.METRICS}}}
    text, ok = run.compare(a, b, {})
    assert not ok and "nothing was compared" in text


def test_query_time_experiments_carry_settings():
    exps = {e.variant: e for e in optimize.plan({"fields": []}, "idx")}
    assert exps["vector-only"].query == {"mode": "vector", "semantic_configuration": ""}
    assert exps["hybrid-semantic"].query == {"mode": "hybrid"}
    assert exps["kb-reasoning-low"].query is None
