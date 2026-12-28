"""Start a scoring run from Fabric (or any scheduler) through Azure Resource Manager.

Standard library only, so it runs in a Fabric notebook without extra packages. ARM is
public and authorised by Entra ID; the workspace itself needs no public access.
"""

import json
import re
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any
from uuid import UUID

ARM = "https://management.azure.com"
API_VERSION = "2026-03-01"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,62}")
VERSION = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
RETRYABLE = {408, 429, 500, 502, 503, 504}
FAILED = {"Failed", "Canceled", "NotResponding"}


class ScoringError(RuntimeError):
    """The run did not produce forecasts that may be loaded."""


@dataclass(frozen=True)
class ScoringTarget:
    subscription_id: str
    resource_group: str
    workspace_name: str
    environment: str
    component_version: str
    model_name: str
    model_version: str

    def __post_init__(self) -> None:
        UUID(self.subscription_id)
        for value in (self.component_version, self.model_version):
            if not VERSION.fullmatch(value) or ".." in value or value.lower() == "latest":
                raise ValueError("Component and model versions must be pinned")
        for value in (self.workspace_name, self.model_name, self.environment):
            if not NAME.fullmatch(value):
                raise ValueError("Workspace, model and environment must be plain names")
        if not re.fullmatch(r"[A-Za-z0-9._()-]{1,90}", self.resource_group):
            raise ValueError("Invalid resource group name")

    @property
    def workspace_id(self) -> str:
        return (
            f"/subscriptions/{self.subscription_id}/resourceGroups/{self.resource_group}"
            f"/providers/Microsoft.MachineLearningServices/workspaces/{self.workspace_name}"
        )


def build_request(
    target: ScoringTarget, *, run_id: str, cutoff: date, forecast_origin: datetime
) -> dict[str, Any]:
    """``run_id`` names the snapshot folder that Fabric wrote and the forecast folder."""
    if not NAME.fullmatch(run_id):
        raise ValueError("run_id must be a plain name")
    if cutoff.day != 1:
        raise ValueError("cutoff must be the first day of the last closed month")
    if forecast_origin.tzinfo is None:
        raise ValueError("forecast_origin must include a timezone")

    def folder(datastore: str, path: str, mode: str, kind: str) -> dict[str, str]:
        uri = f"azureml://datastores/{datastore}/paths/{path}/"
        return {kind: "uri_folder", "uri": uri, "mode": mode}

    def literal(value: str) -> dict[str, str]:
        return {"jobInputType": "literal", "value": value}

    model = f"{target.workspace_id}/models/{target.model_name}/versions/{target.model_version}"
    component = f"{target.workspace_id}/components/kpi_scoring/versions/{target.component_version}"
    origin = forecast_origin.astimezone(UTC).isoformat()
    return {
        "properties": {
            "jobType": "Pipeline",
            "displayName": f"kpi-scoring {run_id}",
            "experimentName": f"kpi-scoring-{target.environment}",
            "componentId": component,
            "identity": {"identityType": "Managed"},
            "settings": {"default_compute": f"{target.workspace_id}/computes/scorer"},
            "inputs": {
                "dataset": folder("snapshots", run_id, "ReadOnlyMount", "jobInputType"),
                "bundle": {"jobInputType": "custom_model", "uri": model, "mode": "ReadOnlyMount"},
                "cutoff": literal(cutoff.isoformat()),
                "forecast_origin": literal(origin),
                "model_version": literal(f"{target.model_name}:{target.model_version}"),
            },
            "outputs": {
                "forecasts": folder("forecasts", f"runs/{run_id}", "Upload", "jobOutputType"),
                "archive": folder("archive", f"runs/{run_id}", "Upload", "jobOutputType"),
            },
        }
    }


def _call(
    method: str,
    url: str,
    get_token: Callable[[], str],
    body: dict[str, Any] | None,
    sleep: Callable[[float], None],
    attempts: int = 6,
) -> dict[str, Any] | None:
    """Return the response, or None for 404. PUT is safe to repeat: the name is fixed."""
    for attempt in range(1, attempts + 1):
        # A new token each time: a scoring run can outlive one token.
        request = urllib.request.Request(
            url,
            method=method,
            data=json.dumps(body).encode() if body else None,
            headers={"Authorization": f"Bearer {get_token()}", "Content-Type": "application/json"},
        )
        delay = min(2.0**attempt, 60.0)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                return json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as error:
            if error.code == 404 and method == "GET":
                return None
            if error.code not in RETRYABLE or attempt == attempts:
                detail = error.read(500).decode(errors="replace")
                raise ScoringError(f"Azure returned HTTP {error.code}: {detail}") from None
            retry_after = error.headers.get("Retry-After", "")
            if retry_after.isdigit():
                delay = min(float(retry_after), 300.0)
        except (urllib.error.URLError, TimeoutError):
            if attempt == attempts:
                raise ScoringError("Azure Resource Manager could not be reached") from None
        sleep(delay)
    raise AssertionError("unreachable")


def run_scoring(
    target: ScoringTarget,
    *,
    run_id: str,
    cutoff: date,
    forecast_origin: datetime,
    get_token: Callable[[], str],
    timeout_seconds: float = 4 * 3600,
    poll_seconds: float = 30,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> str:
    """Start the run, or rejoin it after an interruption, and wait for the result.

    Returns the folder of the forecasts. A failed run keeps its name: retry it with a
    new ``run_id``, because its output folders may hold partial evidence.
    """
    body = build_request(target, run_id=run_id, cutoff=cutoff, forecast_origin=forecast_origin)
    url = f"{ARM}{target.workspace_id}/jobs/kpi-scoring-{run_id}?api-version={API_VERSION}"
    deadline = clock() + timeout_seconds
    job = _call("GET", url, get_token, None, sleep)
    if job is None:
        job = _call("PUT", url, get_token, body, sleep)
    else:
        existing = job["properties"].get("inputs", {}).get("cutoff", {}).get("value")
        if existing != cutoff.isoformat():
            raise ScoringError("This run_id was already used for another cutoff")
    while True:
        status = (job or {}).get("properties", {}).get("status", "Unknown")
        if status == "Completed":
            return f"runs/{run_id}"
        if status in FAILED:
            raise ScoringError(f"Scoring run {run_id} ended with status {status}")
        if clock() >= deadline:
            raise ScoringError(f"Scoring run {run_id} is still {status}; call again to rejoin it")
        sleep(poll_seconds)
        job = _call("GET", url, get_token, None, sleep)
