from datetime import UTC, datetime, timedelta
from threading import Barrier, Event, Lock

import pytest

from unified_ai_finops.sources import foundry
from unified_ai_finops.sources.errors import SourceIncompleteError, SourceTransientError
from unified_ai_finops.sources.foundry_scopes import FoundryScope, collect_scopes

TENANT_A = "00000000-0000-0000-0000-000000000001"
TENANT_B = "00000000-0000-0000-0000-000000000002"
WORKSPACE = "00000000-0000-0000-0000-000000000003"
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def collect(scopes, token_for_tenant, fetch):
    return collect_scopes(
        scopes=scopes,
        start=NOW,
        end=NOW + timedelta(hours=1),
        token_for_tenant=token_for_tenant,
        fetch=fetch,
    )


def test_denied_tenant_does_not_block_another_tenant():
    def token(tenant):
        if tenant == TENANT_B:
            raise PermissionError("private details")
        return "synthetic-token"

    def fetch(**kwargs):
        assert kwargs["token"] == "synthetic-token"
        return [{"TimeGenerated": "synthetic"}]

    results = collect(
        [
            FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,)),
            FoundryScope(TENANT_B, WORKSPACE, (RESOURCE + "-b",)),
        ],
        token,
        fetch,
    )
    assert [item.status for item in results] == ["complete", "denied"]
    assert results[0].start == NOW
    assert results[0].end == NOW + timedelta(hours=1)
    assert results[0].rows == ({"TimeGenerated": "synthetic"},)
    assert results[1].rows == ()


def test_duplicate_resource_is_rejected_before_credentials_are_requested():
    scopes = [
        FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,)),
        FoundryScope(TENANT_A, TENANT_B, (RESOURCE.upper(),)),
    ]

    def forbidden(*_args):
        raise AssertionError("must not request credentials")

    with pytest.raises(ValueError, match="multiple scopes"):
        collect(scopes, forbidden, forbidden)


def test_incomplete_scope_never_contains_partial_rows():
    def incomplete(**_kwargs):
        raise SourceIncompleteError("partial")

    result = collect(
        [FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,))], lambda _: "token", incomplete
    )
    assert result[0].status == "incomplete"
    assert result[0].rows == ()


def test_scope_rejects_ongoing_window_before_credentials_even_if_clock_later_advances(monkeypatch):
    class Clock(datetime):
        current = NOW + timedelta(minutes=59)

        @classmethod
        def now(cls, tz=None):
            return cls.current

    monkeypatch.setattr(foundry, "datetime", Clock)
    calls = []

    def token(_tenant):
        calls.append("token")
        return "token"

    def fetch(**_kwargs):
        calls.append("fetch")
        Clock.current = NOW + timedelta(hours=1)
        return []

    with pytest.raises(ValueError, match="complete before collection"):
        collect([FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,))], token, fetch)
    assert calls == []
    Clock.current = NOW + timedelta(hours=1)
    assert collect([FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,))], token, fetch)[0].status == (
        "complete"
    )
    assert calls == ["token", "fetch"]


def test_transient_scope_failure_preserves_retry_after():
    def transient(**_kwargs):
        raise SourceTransientError("throttled", retry_after=100)

    result = collect(
        [FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,))], lambda _: "token", transient
    )[0]
    assert result.status == "failed"
    assert result.rows == ()
    assert result.retry_after == 100


def test_credential_timeout_isolated_to_its_tenant():
    def token(tenant):
        if tenant == TENANT_A:
            raise TimeoutError("private")
        return "synthetic-token"

    results = collect(
        [
            FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,)),
            FoundryScope(TENANT_B, WORKSPACE, (RESOURCE + "-b",)),
        ],
        token,
        lambda **_: [],
    )
    assert [result.status for result in results] == ["failed", "complete"]


def test_caller_collection_is_selected_per_scope():
    flags = []

    def fetch(**kwargs):
        flags.append(kwargs["include_caller_object_id"])
        return []

    collect(
        [
            FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,), include_caller_object_id=True),
            FoundryScope(TENANT_B, WORKSPACE, (RESOURCE + "-b",)),
        ],
        lambda _: "token",
        fetch,
    )
    assert flags == [True, False]


def test_detailed_category_is_selected_per_scope_before_request():
    flags = []

    def fetch(**kwargs):
        flags.append(kwargs["category"])
        return []

    collect(
        [
            FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,), category="AzureOpenAIRequestUsage"),
            FoundryScope(TENANT_B, WORKSPACE, (RESOURCE + "-b",)),
        ],
        lambda _: "token",
        fetch,
    )
    assert flags == ["AzureOpenAIRequestUsage", "RequestResponse"]
    with pytest.raises(ValueError, match="only for RequestResponse"):
        collect(
            [
                FoundryScope(
                    TENANT_A,
                    WORKSPACE,
                    (RESOURCE,),
                    include_caller_object_id=True,
                    category="AzureOpenAIRequestUsage",
                )
            ],
            lambda _: pytest.fail("must reject before requesting credentials"),
            fetch,
        )


def test_parallel_tenants_are_bounded_serial_per_tenant_and_ordered():
    first_pair = Barrier(2, timeout=5)
    tenant_a_first_finished = Event()
    tenant_a_lock = Lock()
    a_first = RESOURCE + "-a1"
    b_first = RESOURCE + "-b1"
    a_second = RESOURCE + "-a2"
    scopes = [
        FoundryScope(TENANT_A, WORKSPACE, (a_first,)),
        FoundryScope(TENANT_B, WORKSPACE, (b_first,)),
        FoundryScope(TENANT_A, WORKSPACE, (a_second,)),
    ]

    def fetch(**kwargs):
        resource = kwargs["resource_ids"][0]
        is_tenant_a = kwargs["token"] == TENANT_A
        if is_tenant_a:
            assert tenant_a_lock.acquire(blocking=False)
        try:
            if resource in (a_first, b_first):
                first_pair.wait()
            if resource == a_second:
                assert tenant_a_first_finished.is_set()
            if resource == a_first:
                tenant_a_first_finished.set()
            return [{"resource": resource}]
        finally:
            if is_tenant_a:
                tenant_a_lock.release()

    results = collect_scopes(
        scopes=scopes,
        start=NOW,
        end=NOW + timedelta(hours=1),
        token_for_tenant=lambda tenant: tenant,
        fetch=fetch,
        max_parallel_tenants=2,
    )
    assert [result.rows[0]["resource"] for result in results] == [a_first, b_first, a_second]


def test_idle_worker_starts_later_tenant_before_slow_tenant_finishes():
    first_pair = Barrier(2, timeout=5)
    third_started = Event()
    tenant_c = "00000000-0000-0000-0000-000000000004"
    scopes = [
        FoundryScope(TENANT_A, WORKSPACE, (RESOURCE + "-a",)),
        FoundryScope(TENANT_B, WORKSPACE, (RESOURCE + "-b",)),
        FoundryScope(tenant_c, WORKSPACE, (RESOURCE + "-c",)),
    ]

    def fetch(**kwargs):
        tenant = kwargs["token"]
        if tenant in (TENANT_A, TENANT_B):
            first_pair.wait()
        if tenant == TENANT_A:
            assert third_started.wait(timeout=5)
        if tenant == tenant_c:
            third_started.set()
        return [{"tenant": tenant}]

    results = collect_scopes(
        scopes=scopes,
        start=NOW,
        end=NOW + timedelta(hours=1),
        token_for_tenant=lambda tenant: tenant,
        fetch=fetch,
        max_parallel_tenants=2,
    )
    assert [result.rows[0]["tenant"] for result in results] == [TENANT_A, TENANT_B, tenant_c]


@pytest.mark.parametrize("workers", [0, 9, True, 1.5])
def test_invalid_parallel_tenant_limit_fails_before_credentials(workers):
    with pytest.raises(ValueError, match="max_parallel_tenants"):
        collect_scopes(
            scopes=[FoundryScope(TENANT_A, WORKSPACE, (RESOURCE,))],
            start=NOW,
            end=NOW + timedelta(hours=1),
            token_for_tenant=lambda _: pytest.fail("must not request credentials"),
            fetch=lambda **_: pytest.fail("must not fetch"),
            max_parallel_tenants=workers,
        )
