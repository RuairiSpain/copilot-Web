import io
import json
import urllib.error
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from pwc_kpi_forecasting import scoring_client
from pwc_kpi_forecasting.scoring_client import ScoringError, ScoringTarget, run_scoring

TARGET = ScoringTarget(
    "00000000-0000-0000-0000-000000000001",
    "rg-kpi-prod",
    "mlw-kpi-prod",
    "prod",
    "3",
    "kpi-forecast-approved",
    "7",
)


@pytest.fixture
def azure(monkeypatch):
    """Answers from a list; numbers are HTTP errors, text is a job status."""
    calls = []

    def start(*answers, cutoff="2026-11-01"):
        remaining = list(answers)

        def urlopen(request, timeout=None):
            calls.append(request.get_method())
            answer = remaining.pop(0)
            if isinstance(answer, int):
                raise urllib.error.HTTPError(
                    request.full_url, answer, "error", {}, io.BytesIO(b"{}")
                )
            properties = {"status": answer, "inputs": {"cutoff": {"value": cutoff}}}
            return io.BytesIO(json.dumps({"properties": properties}).encode())

        monkeypatch.setattr(scoring_client.urllib.request, "urlopen", urlopen)
        return calls

    return start


def _run(**changes):
    return run_scoring(
        TARGET,
        **{
            "run_id": "run-1",
            "cutoff": date(2026, 11, 1),
            "forecast_origin": datetime(2026, 12, 3, tzinfo=UTC),
            "get_token": lambda: "token",
            "sleep": lambda _: None,
            **changes,
        },
    )


def test_a_new_run_survives_throttling_and_outages(azure):
    calls = azure(404, 429, 503, "Starting", 500, "Running", "Completed")
    assert _run() == "runs/run-1"
    assert calls == ["GET", "PUT", "PUT", "PUT", "GET", "GET", "GET"]


def test_an_interrupted_run_is_rejoined_not_started_again(azure):
    calls = azure("Running", "Completed")
    assert _run() == "runs/run-1"
    assert "PUT" not in calls


@pytest.mark.parametrize(
    ("answers", "cutoff", "message"),
    [
        (["Failed"], "2026-11-01", "ended with status Failed"),
        (["Completed"], "2026-10-01", "another cutoff"),
        ([403], "2026-11-01", "403"),
    ],
)
def test_failures_are_raised_without_starting_a_run(azure, answers, cutoff, message):
    calls = azure(*answers, cutoff=cutoff)
    with pytest.raises(ScoringError, match=message):
        _run()
    assert calls == ["GET"]


def test_waiting_stops_at_the_deadline(azure):
    azure("Running", "Running")
    times = iter([0, 10, 200])
    with pytest.raises(ScoringError, match="call again to rejoin"):
        _run(timeout_seconds=100, clock=lambda: next(times))


def test_unpinned_or_unsafe_values_are_refused():
    with pytest.raises(ValueError, match="pinned"):
        ScoringTarget(*list(TARGET.__dict__.values())[:-1], "latest")
    with pytest.raises(ValueError, match="run_id"):
        _run(run_id="../truth")


def test_scoring_versions_match_pipeline_versions():
    from pwc_kpi_forecasting.pipelines import _version

    for version in ("1.2.3", "v2_rc-1", "9" * 256):
        assert _version(version) == version
        assert replace(TARGET, component_version=version, model_version=version)
    for version in ("latest", "LATEST", "../x", "a..b", "v/1", ""):
        with pytest.raises(ValueError):
            _version(version)
        with pytest.raises(ValueError):
            replace(TARGET, component_version=version)
        with pytest.raises(ValueError):
            replace(TARGET, model_version=version)
