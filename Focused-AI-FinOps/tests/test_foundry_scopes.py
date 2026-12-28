from datetime import UTC, datetime, timedelta

import pytest

from unified_ai_finops.sources.errors import SourceIncompleteError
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
