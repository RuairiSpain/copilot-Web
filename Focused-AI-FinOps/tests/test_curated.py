from dataclasses import replace
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal, localcontext
from uuid import UUID

import pytest

from unified_ai_finops.curated import (
    ReportingContext,
    allocate_foundry_showback,
    allocate_github_feed,
    allocate_m365_user_credit,
    curate_foundry_showback,
    curate_github_report_row,
    curate_m365_user_credit,
    curate_token_observation,
    curate_token_observations,
)
from unified_ai_finops.models import (
    CostCenterAssignment,
    IdentityRef,
    M365CreditUsage,
    RetailRate,
    SourceScope,
    UsageObservation,
)
from unified_ai_finops.sources.errors import SourceError
from unified_ai_finops.sources.github_config import (
    GitHubCostCenterAssignment,
    GitHubFeed,
    GitHubFeedResult,
)

CONTEXT = ReportingContext(
    tenant_key="tenant-key",
    resource_key="resource-key",
    owner_kind="unknown",
    owner_key=None,
    cost_center_key=None,
    allocation_status="unallocated",
    series_key="series-key",
    grain="request",
)


def observation(**updates):
    fields = {
        "scope": SourceScope(tenant_id="tenant", resource_id="resource", source="foundry"),
        "native_id": "native-id",
        "observed_at": datetime(2026, 12, 1, 23, tzinfo=timezone(-timedelta(hours=2))),
        "rule_id": "test",
        "rule_version": "1",
        "input_tokens": 10,
        "output_tokens": 0,
        "cache_read_tokens": 3,
    }
    return UsageObservation(**(fields | updates))


def test_curated_rows_preserve_missing_zero_and_utc_date_without_native_ids():
    rows = curate_token_observation(observation(), CONTEXT)
    assert {row.measure: row.quantity for row in rows} == {
        "input_tokens": Decimal(10),
        "output_tokens": Decimal(0),
        "cache_read_tokens": Decimal(3),
        "cache_write_tokens": None,
        "reasoning_tokens": None,
    }
    assert all(row.usage_date == datetime(2026, 12, 2, tzinfo=UTC).date() for row in rows)
    assert all(not hasattr(row, "native_id") for row in rows)


def test_source_event_dedup_precedes_projection_and_preserves_distinct_requests():
    first = observation(native_id="request-1")
    second = observation(native_id="request-2", input_tokens=12)
    missing = observation(native_id="request-3", input_tokens=None)
    result = curate_token_observations(
        [first, first, second, missing],
        context_for=lambda _: CONTEXT,
    )

    input_rows = [measure for measure in result.measures if measure.measure == "input_tokens"]
    assert [measure.quantity for measure in input_rows] == [
        Decimal(10),
        Decimal(12),
        None,
    ]
    assert result.deduplication.duplicate_count == 1
    assert result.deduplication.conflicts == ()
    assert all(not hasattr(measure, "native_id") for measure in result.measures)


def test_conflicting_source_event_identity_is_quarantined_before_projection():
    original = observation(native_id="request-1")
    conflict = observation(native_id="request-1", input_tokens=11)
    distinct = observation(native_id="request-2")
    result = curate_token_observations(
        [original, conflict, distinct],
        context_for=lambda _: CONTEXT,
    )

    assert len(result.deduplication.conflicts) == 1
    assert {
        measure.quantity for measure in result.measures if measure.measure == "input_tokens"
    } == {Decimal(10)}


def test_resolved_owner_and_allocation_are_retained_without_inferring_them():
    context = replace(
        CONTEXT,
        owner_kind="agent",
        owner_key="agent-key",
        allocation_status="allocated",
        cost_center_key="center-key",
    )
    rows = curate_token_observation(observation(), context)
    assert all((row.owner_kind, row.owner_key) == ("agent", "agent-key") for row in rows)
    assert all(
        (row.allocation_status, row.cost_center_key) == ("allocated", "center-key") for row in rows
    )


def test_retail_estimate_preserves_submicro_usd_and_unknown_coverage():
    item = observation(model="model", input_tokens=1, output_tokens=None, cache_read_tokens=None)
    rate = RetailRate(
        rate_id="input-rate",
        model="model",
        region="region",
        sku="input-sku",
        category="input",
        currency="USD",
        amount=Decimal("0.1"),
        tokens_per_unit=1_000_000,
        effective_from=datetime(2026, 12, 1, tzinfo=UTC),
        effective_to=datetime(2026, 12, 3, tzinfo=UTC),
        snapshot_id="snapshot",
    )
    rows = curate_foundry_showback(
        observation=item,
        context=CONTEXT,
        region="region",
        skus={"input": "input-sku"},
        input_metering="inclusive",
        snapshot_id="snapshot",
        rates=[rate],
    )
    assert [(row.measure, row.quantity) for row in rows] == [
        ("input_retail_estimate", Decimal("0.0000001")),
        ("output_retail_estimate", None),
    ]
    assert all(
        row.measure_kind == "retail_estimate" and row.unit == "currency" and row.currency == "USD"
        for row in rows
    )
    assert all(
        row.rate_snapshot_key == "snapshot" and row.pricing_method == "inclusive" for row in rows
    )


def test_retail_estimate_rejects_amounts_that_need_rounding():
    item = observation(model="model", input_tokens=1, output_tokens=None, cache_read_tokens=None)
    rate = RetailRate(
        rate_id="input-rate",
        model="model",
        region="region",
        sku="input-sku",
        category="input",
        currency="USD",
        amount=Decimal("0.1"),
        tokens_per_unit=3,
        effective_from=datetime(2026, 12, 1, tzinfo=UTC),
        effective_to=datetime(2026, 12, 3, tzinfo=UTC),
        snapshot_id="snapshot",
    )
    with pytest.raises(ValueError, match="exactly"):
        curate_foundry_showback(
            observation=item,
            context=CONTEXT,
            region="region",
            skus={"input": "input-sku"},
            input_metering="inclusive",
            snapshot_id="snapshot",
            rates=[rate],
        )


def test_allocated_showback_preserves_unallocated_and_ambiguous_values():
    item = observation(model="model", input_tokens=1, output_tokens=None, cache_read_tokens=None)
    identity = IdentityRef(tenant_id="tenant", namespace="entra", kind="user", subject_id="user-id")
    assignment = CostCenterAssignment(
        identity=identity,
        cost_center="source-center",
        effective_from=datetime(2026, 12, 1, tzinfo=UTC),
        effective_to=datetime(2026, 12, 3, tzinfo=UTC),
        priority=1,
        rule_id="rule",
        approved=True,
    )
    rate = RetailRate(
        rate_id="input-rate",
        model="model",
        region="region",
        sku="input-sku",
        category="input",
        currency="USD",
        amount=Decimal("0.1"),
        tokens_per_unit=1_000_000,
        effective_from=assignment.effective_from,
        effective_to=assignment.effective_to,
        snapshot_id="snapshot",
    )
    options = {
        "observation": item,
        "context": CONTEXT,
        "identities": [identity],
        "reporting_center_keys": {"source-center": "report-center"},
        "region": "region",
        "skus": {"input": "input-sku"},
        "input_metering": "inclusive",
        "snapshot_id": "snapshot",
        "rates": [rate],
    }
    allocated = allocate_foundry_showback(**options, assignments=[assignment])
    assert (allocated.allocation_status, allocated.assignment_rule_id) == ("allocated", "rule")
    assert allocated.measures[0].cost_center_key == "report-center"
    assert allocated.measures[0].quantity == Decimal("0.0000001")

    unallocated = allocate_foundry_showback(
        **options, assignments=[assignment.model_copy(update={"approved": False})]
    )
    ambiguous = allocate_foundry_showback(**options, assignments=[assignment, assignment])
    for result, status in ((unallocated, "unallocated"), (ambiguous, "ambiguous")):
        assert result.allocation_status == status
        assert result.measures[0].cost_center_key is None
        assert result.measures[0].quantity == Decimal("0.0000001")
    with pytest.raises(ValueError, match="cross-tenant"):
        allocate_foundry_showback(
            **(options | {"identities": [identity.model_copy(update={"tenant_id": "other"})]}),
            assignments=[assignment],
        )
    with pytest.raises(ValueError, match="reporting key"):
        allocate_foundry_showback(
            **(options | {"reporting_center_keys": {}}), assignments=[assignment]
        )


@pytest.mark.parametrize(
    "context",
    [
        replace(CONTEXT, owner_kind="user"),
        replace(CONTEXT, owner_key="not-unknown"),
        replace(CONTEXT, allocation_status="allocated"),
        replace(CONTEXT, cost_center_key="unexpected"),
        replace(CONTEXT, series_key=""),
        replace(CONTEXT, resource_key="bad\nkey"),
        replace(CONTEXT, project_key=" "),
    ],
)
def test_invalid_reporting_context_is_rejected(context):
    with pytest.raises(ValueError):
        curate_token_observation(observation(), context)


def test_unrepresentable_or_unvalidated_counts_are_rejected():
    with pytest.raises(ValueError, match="decimal"):
        curate_token_observation(observation(input_tokens=10**26), CONTEXT)
    invalid = observation().model_copy(update={"input_tokens": -1})
    with pytest.raises(ValueError):
        curate_token_observation(invalid, CONTEXT)


def credit(quantity):
    return M365CreditUsage(
        reporting_day=date(2026, 12, 1),
        identity=IdentityRef(tenant_id="tenant", namespace="entra", kind="user", subject_id="user"),
        quantity=quantity,
        unit="copilotCredit",
        session_count=None,
    )


def test_m365_credit_preserves_exact_quantity_and_caller_selected_owner():
    context = replace(CONTEXT, owner_kind="user", owner_key="user-key")
    with localcontext(prec=3):
        row = curate_m365_user_credit(credit(Decimal("123.4567890")), context)
    assert (row.source, row.measure, row.unit) == ("m365", "copilot_credits", "copilotCredit")
    assert row.quantity == Decimal("123.456789")
    assert row.owner_key == "user-key"
    assert curate_m365_user_credit(credit(None), CONTEXT).quantity is None
    assert curate_m365_user_credit(credit(Decimal(0)), CONTEXT).quantity == 0


@pytest.mark.parametrize("quantity", [Decimal(-1), Decimal("0.0000000000001"), Decimal("1e26")])
def test_m365_credit_rejects_negative_or_inexact_spark_quantities(quantity):
    with pytest.raises(ValueError):
        curate_m365_user_credit(credit(quantity), CONTEXT)


def test_m365_credit_does_not_infer_agent_or_application_owner():
    with pytest.raises(ValueError, match="user credit"):
        curate_m365_user_credit(
            credit(Decimal(1)),
            replace(CONTEXT, owner_kind="agent", owner_key="agent-key"),
        )


def test_m365_daily_allocation_requires_one_center_for_the_entire_day():
    usage = credit(Decimal("2.5"))
    start = datetime(2026, 12, 1, tzinfo=UTC)
    noon = start + timedelta(hours=12)
    end = start + timedelta(days=1)
    assignment = CostCenterAssignment(
        identity=usage.identity,
        cost_center="finance",
        effective_from=start,
        effective_to=end,
        priority=1,
        rule_id="full-day",
        approved=True,
    )
    options = {
        "usage": usage,
        "context": CONTEXT,
        "reporting_center_keys": {"finance": "finance-key", "sales": "sales-key"},
    }
    allocated = allocate_m365_user_credit(**options, assignments=[assignment])
    assert allocated.allocation_status == "allocated"
    assert allocated.assignment_rule_ids == ("full-day",)
    assert allocated.measure.cost_center_key == "finance-key"
    assert allocated.measure.quantity == Decimal("2.5")

    gap = assignment.model_copy(update={"effective_from": noon})
    assert (
        allocate_m365_user_credit(**options, assignments=[gap]).allocation_status == "unallocated"
    )

    first = assignment.model_copy(update={"effective_to": noon})
    second = assignment.model_copy(
        update={"effective_from": noon, "cost_center": "sales", "rule_id": "second"}
    )
    changed = allocate_m365_user_credit(**options, assignments=[first, second])
    assert changed.allocation_status == "ambiguous"
    assert changed.measure.cost_center_key is None

    same = second.model_copy(update={"cost_center": "finance"})
    assert allocate_m365_user_credit(**options, assignments=[first, same]).assignment_rule_ids == (
        "full-day",
        "second",
    )
    assert (
        allocate_m365_user_credit(**options, assignments=[assignment, assignment]).allocation_status
        == "ambiguous"
    )
    other_identity = usage.identity.model_copy(update={"tenant_id": "other"})
    other = assignment.model_copy(update={"identity": other_identity})
    unapproved = assignment.model_copy(update={"approved": False})
    assert (
        allocate_m365_user_credit(**options, assignments=[other, unapproved]).allocation_status
        == "unallocated"
    )
    preferred = assignment.model_copy(update={"priority": 0, "rule_id": "preferred"})
    assert allocate_m365_user_credit(
        **options, assignments=[assignment, preferred]
    ).assignment_rule_ids == ("preferred",)
    with pytest.raises(ValueError, match="reporting key"):
        allocate_m365_user_credit(
            **(options | {"reporting_center_keys": {}}), assignments=[assignment]
        )


def github_row(**changes):
    return {
        "unitType": "credits",
        "grossQuantity": Decimal("2.5"),
        "discountQuantity": 1,
        "netQuantity": Decimal("1.5"),
        "tokenUsageStatus": "reported_not_validated",
        "tokenInput": 0,
        "tokenOutput": 4,
        **changes,
    }


def test_github_usage_keeps_grains_and_token_coverage_without_inventing_currency():
    rows = curate_github_report_row(
        row=github_row(), reporting_day=date(2026, 12, 1), report="ai_credit", context=CONTEXT
    )
    measures = {row.measure: (row.unit, row.quantity) for row in rows}
    assert measures["gross_quantity"] == ("credits", Decimal("2.5"))
    assert measures["net_quantity"] == ("credits", Decimal("1.5"))
    assert measures["input_tokens"] == ("token", Decimal(0))
    assert measures["output_tokens"] == ("token", Decimal(4))
    assert measures["cache_read_tokens"] == ("token", None)
    assert all(row.currency is None and row.owner_kind == "unknown" for row in rows)


def test_github_amounts_require_an_explicitly_verified_currency():
    item = github_row(grossAmount=Decimal("3.5"), discountAmount=1, netAmount=Decimal("2.5"))
    rows = curate_github_report_row(
        row=item,
        reporting_day=date(2026, 12, 1),
        report="ai_credit",
        context=CONTEXT,
        verified_currency="USD",
    )
    amounts = {row.measure: row for row in rows if row.measure_kind == "reported_amount"}
    assert amounts["gross_reported_amount"].quantity == Decimal("3.5")
    assert amounts["net_reported_amount"].quantity == Decimal("2.5")
    assert all(row.currency == "USD" and row.unit == "currency" for row in amounts.values())
    with pytest.raises(ValueError, match="currency"):
        curate_github_report_row(
            row=item,
            reporting_day=date(2026, 12, 1),
            report="ai_credit",
            context=CONTEXT,
            verified_currency="usd",
        )


@pytest.mark.parametrize("value", [0.1, Decimal(-1), Decimal("0.0000000000001"), None])
def test_github_reported_amount_rejects_inexact_or_negative_values(value):
    with pytest.raises(ValueError):
        curate_github_report_row(
            row=github_row(grossAmount=value, discountAmount=0, netAmount=0),
            reporting_day=date(2026, 12, 1),
            report="ai_credit",
            context=CONTEXT,
            verified_currency="USD",
        )


def test_historical_github_token_usage_remains_unknown():
    rows = curate_github_report_row(
        row=github_row(
            tokenInput=None, tokenOutput=None, tokenUsageStatus="historically_incomplete"
        ),
        reporting_day=date(2026, 11, 30),
        report="ai_credit",
        context=CONTEXT,
    )
    assert all(row.quantity is None for row in rows if row.unit == "token")


def test_github_premium_request_report_does_not_create_token_measures():
    rows = curate_github_report_row(
        row={
            "unitType": "requests",
            "grossQuantity": 10,
            "discountQuantity": 2,
            "netQuantity": 8,
            "tokenUsageStatus": "not_reported",
        },
        reporting_day=date(2026, 12, 1),
        report="premium_request",
        context=CONTEXT,
    )
    assert len(rows) == 3
    assert all(row.unit == "requests" for row in rows)


@pytest.mark.parametrize(
    "row,day",
    [
        (github_row(unitType="unknown"), date(2026, 12, 1)),
        (github_row(netQuantity=0.1), date(2026, 12, 1)),
        (github_row(tokenInput=True), date(2026, 12, 1)),
        (github_row(tokenUsageStatus="not_reported"), date(2026, 12, 1)),
        (github_row(), date(2026, 11, 30)),
    ],
)
def test_github_rejects_unverified_units_values_and_coverage(row, day):
    with pytest.raises(ValueError):
        curate_github_report_row(row=row, reporting_day=day, report="ai_credit", context=CONTEXT)


def test_github_report_does_not_infer_individual_owner():
    with pytest.raises(ValueError, match="individual owner"):
        curate_github_report_row(
            row=github_row(),
            reporting_day=date(2026, 12, 1),
            report="ai_credit",
            context=replace(CONTEXT, owner_kind="user", owner_key="user-key"),
        )


def test_github_enterprise_cost_center_allocation_uses_approved_qualified_evidence():
    day = date(2026, 12, 1)
    center_id = UUID("10000000-0000-0000-0000-000000000001")
    feed = GitHubFeed(
        scope_kind="enterprise",
        scope_name="Example",
        report="premium_request",
        cost_center_id=center_id,
        effective_from=day,
        effective_to=day + timedelta(days=1),
    )
    row = {
        "product": "Copilot",
        "sku": "premium",
        "model": "model",
        "unitType": "requests",
        "pricePerUnit": Decimal("0.04"),
        "grossQuantity": 10,
        "grossAmount": Decimal("0.4"),
        "discountQuantity": 2,
        "discountAmount": Decimal("0.08"),
        "netQuantity": 8,
        "netAmount": Decimal("0.32"),
        "sourceCostCenterId": str(center_id),
        "tokenUsageStatus": "not_reported",
    }
    result = GitHubFeedResult(feed, day, "complete", (row,))
    assignment = GitHubCostCenterAssignment(
        enterprise="example",
        cost_center_id=center_id,
        reporting_center_key="center-a",
        effective_from=day,
        effective_to=day + timedelta(days=1),
        priority=1,
        rule_id="rule-a",
        approved=True,
    )
    series = {("Copilot", "premium", "model", "requests"): "premium-model"}
    allocated = allocate_github_feed(
        result=result,
        context=CONTEXT,
        assignments=[assignment],
        series_by_dimension=series,
        verified_currency="USD",
    )
    assert (allocated.allocation_status, allocated.assignment_rule_id) == ("allocated", "rule-a")
    assert len(allocated.measures) == 6
    assert all(measure.cost_center_key == "center-a" for measure in allocated.measures)
    assert allocated.measures[0].quantity == Decimal(10)

    wrong_enterprise = assignment.model_copy(update={"enterprise": "other"})
    unapproved = assignment.model_copy(update={"approved": False})
    outside = assignment.model_copy(
        update={"effective_from": day - timedelta(days=1), "effective_to": day}
    )
    unknown = allocate_github_feed(
        result=result,
        context=CONTEXT,
        assignments=[wrong_enterprise, unapproved, outside],
        series_by_dimension=series,
    )
    assert unknown.allocation_status == "unallocated"
    assert all(measure.cost_center_key is None for measure in unknown.measures)
    conflict = allocate_github_feed(
        result=result, context=CONTEXT, assignments=[assignment] * 2, series_by_dimension=series
    )
    assert conflict.allocation_status == "ambiguous"
    assert conflict.assignment_rule_id is None

    preferred = assignment.model_copy(update={"priority": 0, "rule_id": "preferred"})
    assert (
        allocate_github_feed(
            result=result,
            context=CONTEXT,
            assignments=[assignment, preferred],
            series_by_dimension=series,
        ).assignment_rule_id
        == "preferred"
    )
    mismatched = GitHubFeedResult(
        feed, day, "complete", (row | {"sourceCostCenterId": str(UUID(int=2))},)
    )
    with pytest.raises((ValueError, SourceError)):
        allocate_github_feed(
            result=mismatched, context=CONTEXT, assignments=[assignment], series_by_dimension=series
        )
    unfiltered_feed = feed.model_copy(update={"cost_center_id": None})
    unfiltered_row = {key: value for key, value in row.items() if key != "sourceCostCenterId"}
    unfiltered = GitHubFeedResult(unfiltered_feed, day, "complete", (unfiltered_row,))
    assert (
        allocate_github_feed(
            result=unfiltered, context=CONTEXT, assignments=[assignment], series_by_dimension=series
        ).allocation_status
        == "unallocated"
    )
    forged_unfiltered = GitHubFeedResult(unfiltered_feed, day, "complete", (row,))
    with pytest.raises(ValueError, match="unexpected"):
        allocate_github_feed(
            result=forged_unfiltered, context=CONTEXT, assignments=[], series_by_dimension=series
        )
    with pytest.raises(ValueError, match="no approved series"):
        allocate_github_feed(result=result, context=CONTEXT, assignments=[], series_by_dimension={})
    duplicate = GitHubFeedResult(feed, day, "complete", (row, row))
    with pytest.raises(ValueError, match="repeated reporting dimensions"):
        allocate_github_feed(
            result=duplicate, context=CONTEXT, assignments=[], series_by_dimension=series
        )
    other_row = row | {"model": "other-model"}
    different = GitHubFeedResult(feed, day, "complete", (row, other_row))
    with pytest.raises(ValueError, match="distinct series"):
        allocate_github_feed(
            result=different,
            context=CONTEXT,
            assignments=[],
            series_by_dimension=series
            | {("Copilot", "premium", "other-model", "requests"): "premium-model"},
        )
    separated = allocate_github_feed(
        result=different,
        context=CONTEXT,
        assignments=[],
        series_by_dimension=series | {("Copilot", "premium", "other-model", "requests"): "other"},
    )
    assert {measure.series_key for measure in separated.measures} == {"premium-model", "other"}
    invalid_assignment = assignment.model_copy(update={"approved": "yes"})
    with pytest.raises(ValueError):
        allocate_github_feed(
            result=result,
            context=CONTEXT,
            assignments=[invalid_assignment],
            series_by_dimension=series,
        )
