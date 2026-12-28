import json
from datetime import UTC, datetime

import pytest

from unified_ai_finops.sources.directory import fetch_user_cost_center
from unified_ai_finops.sources.errors import SourceError, SourceTransientError

TENANT = "00000000-0000-0000-0000-000000000001"
USER = "00000000-0000-0000-0000-000000000002"


def fetch(request, **changes):
    options = {
        "enabled": True,
        "approved_person_level": True,
        "tenant_id": TENANT,
        "user_id": USER,
        "token": "synthetic-token",
        "request": request,
    }
    return fetch_user_cost_center(**(options | changes))


def test_current_cost_center_is_tenant_qualified_and_minimized():
    def request(url, token):
        assert url.startswith(f"https://graph.microsoft.com/v1.0/users/{USER}?")
        assert token == "synthetic-token"
        return json.dumps(
            {"id": USER, "displayName": "not retained", "employeeOrgData": {"costCenter": "cc-a"}}
        ).encode()

    before = datetime.now(UTC)
    result = fetch(request)
    after = datetime.now(UTC)
    assert result.identity.tenant_id == TENANT
    assert result.identity.subject_id == USER
    assert result.cost_center == "cc-a"
    assert before <= result.observed_at <= after
    assert "not retained" not in repr(result)


def test_disabled_and_unauthorized_requests_do_not_call_graph():
    def forbidden(*_args):
        raise AssertionError("request must not be sent")

    with pytest.raises(PermissionError):
        fetch(forbidden, enabled=False)
    with pytest.raises(PermissionError):
        fetch(forbidden, approved_person_level=False)


@pytest.mark.parametrize(
    "flags",
    [
        {"enabled": "true"},
        {"enabled": True, "approved_person_level": "true"},
        {"enabled": 1, "approved_person_level": True},
    ],
)
def test_nonboolean_or_truthy_string_flags_never_send_directory_request(flags):
    with pytest.raises(ValueError, match="booleans"):
        fetch_user_cost_center(
            tenant_id=TENANT,
            user_id=USER,
            token="synthetic-token",
            request=lambda *_: pytest.fail("invalid approval flags must not send"),
            **({"enabled": True, "approved_person_level": True} | flags),
        )


def test_missing_cost_center_is_unknown_not_an_assignment():
    result = fetch(lambda *_: json.dumps({"id": USER, "employeeOrgData": None}).encode())
    assert result.cost_center is None


def test_directory_transient_failure_is_retried_without_exposing_partial_data():
    calls = []
    sleeps = []

    def request(url, _token):
        calls.append(url)
        if len(calls) == 1:
            raise SourceTransientError("throttled", retry_after=2)
        return json.dumps({"id": USER, "employeeOrgData": {"costCenter": "cc"}}).encode()

    result = fetch(request, sleep=sleeps.append, jitter=lambda _a, _b: 0.0)
    assert result.cost_center == "cc"
    assert len(calls) == 2
    assert sleeps == [2]


@pytest.mark.parametrize(
    "payload",
    [
        {"id": TENANT, "employeeOrgData": {"costCenter": "cc"}},
        {"id": USER, "employeeOrgData": ["unexpected"]},
        {"id": USER, "employeeOrgData": {"costCenter": {"private": "x"}}},
        {"id": USER, "employeeOrgData": {"costCenter": ""}},
    ],
)
def test_mismatched_or_invalid_directory_response_fails(payload):
    with pytest.raises(SourceError):
        fetch(lambda *_: json.dumps(payload).encode())
