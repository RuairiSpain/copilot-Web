import json
from dataclasses import asdict, replace
from datetime import UTC, date, datetime
from decimal import Decimal

from unified_ai_finops.attribution import resolve_cost_center, resolve_verified_entra_caller
from unified_ai_finops.curated import (
    ReportingContext,
    curate_github_report_row,
    curate_m365_user_credit,
    curate_token_observation,
)
from unified_ai_finops.models import CostCenterAssignment, IdentityRef, SourceScope
from unified_ai_finops.normalization import normalize_foundry_request, normalize_m365_credit
from unified_ai_finops.sources.foundry import COLUMNS, LogResult, fetch_diagnostics
from unified_ai_finops.sources.github import HttpResult, fetch_usage
from unified_ai_finops.sources.m365 import GraphResult, fetch_user_credits

TENANT = "00000000-0000-0000-0000-000000000001"
USER = "00000000-0000-0000-0000-000000000002"
WORKSPACE = "00000000-0000-0000-0000-000000000003"
RESOURCE = "/subscriptions/a/resourceGroups/rg/providers/Microsoft.CognitiveServices/accounts/ai"
DAY = date(2026, 7, 1)


def test_synthetic_source_to_curated_measures():
    def foundry_request(_workspace, _token, _body):
        row = [
            "2026-07-01T12:00:00Z",
            RESOURCE,
            "RequestResponse",
            None,
            "model",
            "deployment",
            10,
            5,
            None,
            None,
            None,
            None,
            USER,
        ]
        return LogResult(
            json.dumps(
                {
                    "tables": [
                        {
                            "columns": [{"name": c} for c in (*COLUMNS, "CallerObjectId")],
                            "rows": [row],
                        }
                    ]
                }
            ).encode()
        )

    start = datetime(2026, 7, 1, tzinfo=UTC)
    foundry = fetch_diagnostics(
        workspace_id=WORKSPACE,
        resource_ids=[RESOURCE],
        start=start,
        end=datetime(2026, 7, 2, tzinfo=UTC),
        token="synthetic-token",
        include_caller_object_id=True,
        request=foundry_request,
    )[0]
    verified_user = IdentityRef(tenant_id=TENANT, namespace="entra", kind="user", subject_id=USER)
    identity, status = resolve_verified_entra_caller(
        tenant_id=TENANT,
        caller_object_id=foundry["CallerObjectId"],
        candidates=[verified_user],
    )
    assert (identity, status) == (verified_user, "resolved")
    assignment = CostCenterAssignment(
        identity=verified_user,
        cost_center="source-center",
        effective_from=start,
        effective_to=datetime(2027, 1, 1, tzinfo=UTC),
        priority=1,
        rule_id="synthetic",
        approved=True,
    )
    assert resolve_cost_center([identity], [assignment], start) == ("source-center", "synthetic")
    usage = normalize_foundry_request(
        row=foundry,
        scope=SourceScope(tenant_id=TENANT, resource_id=RESOURCE, source="foundry"),
        native_id="externally-verified-synthetic-attempt",
    )
    context = ReportingContext(
        tenant_key="report-tenant",
        resource_key="report-resource",
        owner_kind="user",
        owner_key="report-user",
        cost_center_key="report-center",
        allocation_status="allocated",
        series_key="foundry-series",
        grain="request",
    )
    foundry_measures = curate_token_observation(usage, context)

    github_item = {
        "product": "Copilot",
        "sku": "demo",
        "model": "demo",
        "unitType": "credits",
        "pricePerUnit": 1,
        "grossQuantity": 3,
        "grossAmount": 3,
        "discountQuantity": 1,
        "discountAmount": 1,
        "netQuantity": 2,
        "netAmount": 2,
        "tokenInput": 99,
    }
    github_payload = {
        "timePeriod": {"year": 2026, "month": 7, "day": 1},
        "enterprise": "example",
        "usageItems": [github_item],
    }
    github = fetch_usage(
        scope_kind="enterprise",
        scope_name="example",
        report="ai_credit",
        day=DAY,
        token="synthetic-token",
        request=lambda *_: HttpResult(json.dumps(github_payload).encode(), None),
    )[0]
    github_measures = curate_github_report_row(
        row=github,
        reporting_day=DAY,
        report="ai_credit",
        context=replace(
            context,
            owner_kind="unknown",
            owner_key=None,
            cost_center_key=None,
            allocation_status="unallocated",
            series_key="github-sku-series",
            grain="daily-sku",
        ),
    )

    graph = fetch_user_credits(
        enabled=True,
        approved_person_level=True,
        day=DAY,
        token="synthetic-token",
        request=lambda *_: GraphResult(
            json.dumps(
                {"value": [{"userId": USER, "unit": "copilotCredit", "consumedQuantity": 3.25}]}
            ).encode()
        ),
    )[0]
    credit = normalize_m365_credit(row=graph, tenant_id=TENANT, reporting_day=DAY)
    assert credit.identity == verified_user
    credit_measure = curate_m365_user_credit(
        credit, replace(context, series_key="m365-user-series", grain="daily-user")
    )

    assert {row.measure: row.quantity for row in foundry_measures}["input_tokens"] == 10
    assert {row.measure: row.quantity for row in github_measures}["input_tokens"] is None
    assert credit_measure.quantity == Decimal("3.25")
    for row in (*foundry_measures, *github_measures, credit_measure):
        assert TENANT not in str(asdict(row))
        assert USER not in str(asdict(row))
        assert RESOURCE not in str(asdict(row))
