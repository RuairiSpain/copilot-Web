"""Build token measures for an independently authorized analytics boundary."""

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from decimal import Context, Decimal, Inexact, InvalidOperation
from typing import Literal, cast

from .attribution import resolve_cost_center
from .deduplication import DeduplicationResult, deduplicate_verified_source_observations
from .models import (
    CostCenterAssignment,
    IdentityRef,
    M365CreditUsage,
    RetailRate,
    SourceScope,
    UsageObservation,
)
from .pricing import Category, InputMetering, estimate_foundry_showback
from .sources.github import TOKEN_START
from .sources.github_checkpoint import _validate_result as _validate_github_result
from .sources.github_config import GitHubCostCenterAssignment, GitHubFeedResult

OwnerKind = Literal["user", "application", "agent", "unknown"]
AllocationStatus = Literal["allocated", "unallocated", "ambiguous"]
GitHubUnit = Literal["premium_request", "credits", "ai-credits", "requests"]
MeasureUnit = Literal[
    "token", "copilotCredit", "premium_request", "credits", "ai-credits", "requests", "currency"
]


@dataclass(frozen=True)
class ReportingContext:
    tenant_key: str
    resource_key: str
    owner_kind: OwnerKind
    owner_key: str | None
    cost_center_key: str | None
    allocation_status: AllocationStatus
    series_key: str
    grain: str
    subscription_key: str | None = None
    resource_group_key: str | None = None
    project_key: str | None = None


@dataclass(frozen=True)
class CuratedMeasure:
    tenant_key: str
    resource_key: str
    subscription_key: str | None
    resource_group_key: str | None
    project_key: str | None
    owner_kind: OwnerKind
    owner_key: str | None
    cost_center_key: str | None
    allocation_status: AllocationStatus
    source: str
    series_key: str
    grain: str
    usage_date: date
    measure_kind: Literal["usage", "retail_estimate", "reported_amount"]
    measure: str
    unit: MeasureUnit
    currency: str | None
    rate_snapshot_key: str | None
    pricing_method: InputMetering | None
    quantity: Decimal | None


@dataclass(frozen=True)
class CuratedObservationBatch:
    deduplication: DeduplicationResult
    measures: tuple[CuratedMeasure, ...]


@dataclass(frozen=True)
class AllocatedShowback:
    allocation_status: AllocationStatus
    assignment_rule_id: str | None
    measures: tuple[CuratedMeasure, ...]


@dataclass(frozen=True)
class AllocatedCredit:
    allocation_status: AllocationStatus
    assignment_rule_ids: tuple[str, ...]
    measure: CuratedMeasure


@dataclass(frozen=True)
class AllocatedGitHubFeed:
    allocation_status: AllocationStatus
    assignment_rule_id: str | None
    measures: tuple[CuratedMeasure, ...]


def _key(value: object, name: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or len(value) > 256
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError(f"{name} must be a nonempty reporting key")
    return value


def _validate_context(context: ReportingContext) -> None:
    _key(context.tenant_key, "tenant_key")
    _key(context.resource_key, "resource_key")
    _key(context.series_key, "series_key")
    _key(context.grain, "grain")
    for name in ("subscription_key", "resource_group_key", "project_key"):
        value = getattr(context, name)
        if value is not None:
            _key(value, name)
    if context.owner_kind not in ("user", "application", "agent", "unknown"):
        raise ValueError("invalid owner kind")
    if context.owner_kind == "unknown":
        if context.owner_key is not None:
            raise ValueError("unknown owners must not have a key")
    else:
        _key(context.owner_key, "owner_key")
    if context.allocation_status not in ("allocated", "unallocated", "ambiguous"):
        raise ValueError("invalid allocation status")
    if context.allocation_status == "allocated":
        _key(context.cost_center_key, "cost_center_key")
    elif context.cost_center_key is not None:
        raise ValueError("unallocated or ambiguous rows must not have a cost center")


def _quantity(value: Decimal | None) -> Decimal | None:
    if value is None:
        return None
    if not value.is_finite() or value < 0:
        raise ValueError("quantity must be finite and nonnegative")
    try:
        return value.quantize(
            Decimal("0.000000000001"), context=Context(prec=38, traps=[InvalidOperation, Inexact])
        )
    except (InvalidOperation, Inexact):
        raise ValueError("quantity cannot be represented exactly as decimal(38,12)") from None


def _validate_observation(observation: UsageObservation) -> UsageObservation:
    scope = SourceScope.model_validate(
        {name: getattr(observation.scope, name) for name in SourceScope.model_fields}
    )
    fields = {name: getattr(observation, name) for name in UsageObservation.model_fields}
    fields["scope"] = scope
    item = UsageObservation.model_validate(fields)
    if item.scope.source not in ("foundry", "otel"):
        raise ValueError("token observations must come from Foundry or OpenTelemetry")
    return item


def curate_token_observation(
    observation: UsageObservation, context: ReportingContext
) -> tuple[CuratedMeasure, ...]:
    """Produce separately labeled token measures, never an authorization decision.

    The caller must independently verify the input and source-event identity,
    deduplicate before projection, select one owner, approve all reporting keys,
    and enforce the publication boundary. Prefer curate_token_observations for
    batches so native IDs are still available to the deduplicator.
    """
    item = _validate_observation(observation)
    _validate_context(context)

    values = (
        ("input_tokens", item.input_tokens),
        ("output_tokens", item.output_tokens),
        ("cache_read_tokens", item.cache_read_tokens),
        ("cache_write_tokens", item.cache_write_tokens),
        ("reasoning_tokens", item.reasoning_tokens),
    )
    result = []
    for measure, count in values:
        result.append(
            CuratedMeasure(
                tenant_key=context.tenant_key,
                resource_key=context.resource_key,
                subscription_key=context.subscription_key,
                resource_group_key=context.resource_group_key,
                project_key=context.project_key,
                owner_kind=context.owner_kind,
                owner_key=context.owner_key,
                cost_center_key=context.cost_center_key,
                allocation_status=context.allocation_status,
                source=item.scope.source,
                series_key=context.series_key,
                grain=context.grain,
                usage_date=item.observed_at.astimezone(UTC).date(),
                measure_kind="usage",
                measure=measure,
                unit="token",
                currency=None,
                rate_snapshot_key=None,
                pricing_method=None,
                quantity=_quantity(Decimal(count)) if count is not None else None,
            )
        )
    return tuple(result)


def curate_token_observations(
    observations: Iterable[UsageObservation],
    *,
    context_for: Callable[[UsageObservation], ReportingContext],
) -> CuratedObservationBatch:
    """Deduplicate externally verified source events before dropping native IDs."""
    validated = []
    for observation in observations:
        if not isinstance(observation, UsageObservation):
            raise TypeError("observations must contain UsageObservation values")
        validated.append(UsageObservation.model_validate_json(observation.model_dump_json()))
    deduplication = deduplicate_verified_source_observations(tuple(validated))
    measures = tuple(
        measure
        for observation in deduplication.observations
        for measure in curate_token_observation(observation, context_for(observation))
    )
    return CuratedObservationBatch(deduplication, measures)


def curate_foundry_showback(
    *,
    observation: UsageObservation,
    context: ReportingContext,
    region: str,
    skus: Mapping[Category, str],
    input_metering: InputMetering,
    snapshot_id: str,
    rates: Iterable[RetailRate],
) -> tuple[CuratedMeasure, ...]:
    """Prepare 50-digit estimates without additional rounding or authorization."""
    item = _validate_observation(observation)
    _validate_context(context)
    _key(snapshot_id, "snapshot_id")
    for value in (
        item.input_tokens,
        item.output_tokens,
        item.cache_read_tokens,
        item.cache_write_tokens,
    ):
        if value is not None:
            _quantity(Decimal(value))
    estimate = estimate_foundry_showback(
        observation=item,
        region=region,
        skus=skus,
        input_metering=input_metering,
        snapshot_id=snapshot_id,
        rates=rates,
    )
    return tuple(
        CuratedMeasure(
            tenant_key=context.tenant_key,
            resource_key=context.resource_key,
            subscription_key=context.subscription_key,
            resource_group_key=context.resource_group_key,
            project_key=context.project_key,
            owner_kind=context.owner_kind,
            owner_key=context.owner_key,
            cost_center_key=context.cost_center_key,
            allocation_status=context.allocation_status,
            source=item.scope.source,
            series_key=context.series_key,
            grain=context.grain,
            usage_date=item.observed_at.astimezone(UTC).date(),
            measure_kind="retail_estimate",
            measure=f"{line.category}_retail_estimate",
            unit="currency",
            currency="USD",
            rate_snapshot_key=snapshot_id,
            pricing_method=input_metering,
            quantity=_quantity(line.amount_usd),
        )
        for line in estimate.lines
    )


def allocate_foundry_showback(
    *,
    observation: UsageObservation,
    context: ReportingContext,
    identities: Iterable[IdentityRef],
    assignments: Iterable[CostCenterAssignment],
    reporting_center_keys: Mapping[str, str],
    region: str,
    skus: Mapping[Category, str],
    input_metering: InputMetering,
    snapshot_id: str,
    rates: Iterable[RetailRate],
) -> AllocatedShowback:
    """Allocate one estimate once using externally approved identity evidence.

    The caller must enforce policy, identity, assignment and reporting-key
    approval independently. This is not a ledger posting or authorization check.
    """
    item = _validate_observation(observation)
    if context.allocation_status != "unallocated" or context.cost_center_key is not None:
        raise ValueError("the initial reporting context must be unallocated")
    qualified = tuple(identities)
    if any(identity.tenant_id != item.scope.tenant_id for identity in qualified):
        raise ValueError("cross-tenant identity links require a separate approved mechanism")
    center, result = resolve_cost_center(qualified, assignments, item.observed_at)
    if center is None:
        status: AllocationStatus = "ambiguous" if result == "ambiguous" else "unallocated"
        rule_id = None
        reporting_key = None
    else:
        status = "allocated"
        rule_id = result
        if center not in reporting_center_keys:
            raise ValueError("resolved cost center has no reporting key")
        reporting_key = _key(reporting_center_keys[center], "cost_center_key")
    allocated_context = replace(context, allocation_status=status, cost_center_key=reporting_key)
    measures = curate_foundry_showback(
        observation=item,
        context=allocated_context,
        region=region,
        skus=skus,
        input_metering=input_metering,
        snapshot_id=snapshot_id,
        rates=rates,
    )
    return AllocatedShowback(status, rule_id, measures)


def _validate_m365_credit(usage: M365CreditUsage) -> M365CreditUsage:
    identity = IdentityRef.model_validate(
        {name: getattr(usage.identity, name) for name in IdentityRef.model_fields}
    )
    fields = {name: getattr(usage, name) for name in M365CreditUsage.model_fields}
    fields["identity"] = identity
    if usage.quantity is not None and not isinstance(usage.quantity, Decimal):
        raise ValueError("credit quantity must be an exact Decimal")
    return M365CreditUsage.model_validate(fields)


def curate_m365_user_credit(usage: M365CreditUsage, context: ReportingContext) -> CuratedMeasure:
    """Prepare a user-credit measure without proving owner or reporting authorization."""
    item = _validate_m365_credit(usage)
    _validate_context(context)
    if context.owner_kind not in ("user", "unknown"):
        raise ValueError("a user credit cannot be attributed to an application or agent")
    return CuratedMeasure(
        tenant_key=context.tenant_key,
        resource_key=context.resource_key,
        subscription_key=context.subscription_key,
        resource_group_key=context.resource_group_key,
        project_key=context.project_key,
        owner_kind=context.owner_kind,
        owner_key=context.owner_key,
        cost_center_key=context.cost_center_key,
        allocation_status=context.allocation_status,
        source="m365",
        series_key=context.series_key,
        grain=context.grain,
        usage_date=item.reporting_day,
        measure_kind="usage",
        measure="copilot_credits",
        unit="copilotCredit",
        currency=None,
        rate_snapshot_key=None,
        pricing_method=None,
        quantity=_quantity(item.quantity),
    )


def allocate_m365_user_credit(
    *,
    usage: M365CreditUsage,
    context: ReportingContext,
    assignments: Iterable[CostCenterAssignment],
    reporting_center_keys: Mapping[str, str],
) -> AllocatedCredit:
    """Allocate a daily user-credit record only if one center covers the whole UTC day.

    The caller must independently verify the source identity, UTC day semantics,
    assignment approvals, reporting keys and authorization to publish the result.
    """
    item = _validate_m365_credit(usage)
    _validate_context(context)
    if context.allocation_status != "unallocated" or context.cost_center_key is not None:
        raise ValueError("the initial reporting context must be unallocated")
    try:
        start = datetime.combine(item.reporting_day, time.min, tzinfo=UTC)
        end = start + timedelta(days=1)
    except OverflowError:
        raise ValueError("reporting day has no representable end") from None

    relevant = []
    boundaries = {start, end}
    for candidate in assignments:
        identity = IdentityRef.model_validate(
            {name: getattr(candidate.identity, name) for name in IdentityRef.model_fields}
        )
        if identity != item.identity:
            continue
        fields = {name: getattr(candidate, name) for name in CostCenterAssignment.model_fields}
        fields["identity"] = identity
        assignment = CostCenterAssignment.model_validate(fields)
        assignment_start = assignment.effective_from.astimezone(UTC)
        assignment_end = assignment.effective_to.astimezone(UTC)
        if not assignment.approved or assignment_start >= end or assignment_end <= start:
            continue
        relevant.append(assignment)
        if len(relevant) > 256:
            raise ValueError("too many assignments overlap the reporting day")
        boundaries.update((max(start, assignment_start), min(end, assignment_end)))

    centers: set[str] = set()
    rules: set[str] = set()
    has_gap = False
    has_conflict = False
    for at in sorted(boundaries)[:-1]:
        center, result = resolve_cost_center((item.identity,), relevant, at)
        if center is None:
            has_conflict |= result == "ambiguous"
            has_gap |= result == "unallocated"
        else:
            centers.add(center)
            rules.add(result)

    if has_conflict or len(centers) > 1:
        status: AllocationStatus = "ambiguous"
    elif has_gap or not centers:
        status = "unallocated"
    else:
        status = "allocated"
    center_key = None
    if status == "allocated":
        center = next(iter(centers))
        if center not in reporting_center_keys:
            raise ValueError("resolved cost center has no reporting key")
        center_key = _key(reporting_center_keys[center], "cost_center_key")
    allocated = replace(context, allocation_status=status, cost_center_key=center_key)
    measure = curate_m365_user_credit(item, allocated)
    return AllocatedCredit(status, tuple(sorted(rules)) if status == "allocated" else (), measure)


def curate_github_report_row(
    *,
    row: Mapping[str, object],
    reporting_day: date,
    report: Literal["ai_credit", "premium_request"],
    context: ReportingContext,
    verified_currency: str | None = None,
) -> tuple[CuratedMeasure, ...]:
    """Prepare native-unit measures without inferring currency or ownership.

    The caller must independently verify any supplied currency for this report.
    """
    _validate_context(context)
    if type(reporting_day) is not date:
        raise ValueError("a reporting day is required")
    if report not in ("ai_credit", "premium_request"):
        raise ValueError("unsupported GitHub report")
    if context.owner_kind != "unknown":
        raise ValueError("aggregate GitHub reports do not establish an individual owner")
    value = row.get("unitType")
    if value not in ("premium_request", "credits", "ai-credits", "requests"):
        raise ValueError("unsupported GitHub usage unit")
    unit = cast(GitHubUnit, value)
    status = row.get("tokenUsageStatus")
    if status not in ("historically_incomplete", "reported_not_validated", "not_reported"):
        raise ValueError("GitHub token coverage status is required")
    if report == "ai_credit" and (
        (reporting_day < TOKEN_START) != (status == "historically_incomplete")
    ):
        raise ValueError("GitHub token coverage status conflicts with the report day")
    if report == "premium_request" and status != "not_reported":
        raise ValueError("premium request reports do not provide token coverage")
    token_fields = (
        ("tokenInput", "input_tokens"),
        ("tokenOutput", "output_tokens"),
        ("tokenImageInput", "image_input_tokens"),
        ("tokenImageOutput", "image_output_tokens"),
        ("tokenCacheRead", "cache_read_tokens"),
        ("tokenCacheWrite", "cache_write_tokens"),
    )
    tokens = [row.get(key) for key, _ in token_fields]
    if status != "reported_not_validated" and any(value is not None for value in tokens):
        raise ValueError("GitHub token data conflicts with its coverage status")
    if status == "reported_not_validated" and (
        report != "ai_credit" or not any(value is not None for value in tokens)
    ):
        raise ValueError("GitHub token data conflicts with its coverage status")
    if report == "premium_request" and any(field in row for field, _ in token_fields):
        raise ValueError("premium request reports cannot contain token fields")
    measures: list[tuple[str, MeasureUnit, Decimal | None]] = []
    for field, measure in (
        ("grossQuantity", "gross_quantity"),
        ("discountQuantity", "discount_quantity"),
        ("netQuantity", "net_quantity"),
    ):
        value = row.get(field)
        if type(value) not in (int, Decimal):
            raise ValueError(f"{field} must be an exact number")
        measures.append((measure, unit, _quantity(Decimal(value))))
    if report == "ai_credit":
        for (field, measure), value in zip(token_fields, tokens):
            if value is not None and (type(value) is not int or not 0 <= value <= 2**63 - 1):
                raise ValueError(f"{field} must be a nonnegative integer")
            measures.append(
                (measure, "token", _quantity(Decimal(value)) if value is not None else None)
            )
    result = tuple(
        CuratedMeasure(
            tenant_key=context.tenant_key,
            resource_key=context.resource_key,
            subscription_key=context.subscription_key,
            resource_group_key=context.resource_group_key,
            project_key=context.project_key,
            owner_kind=context.owner_kind,
            owner_key=context.owner_key,
            cost_center_key=context.cost_center_key,
            allocation_status=context.allocation_status,
            source="github",
            series_key=context.series_key,
            grain=context.grain,
            usage_date=reporting_day,
            measure_kind="usage",
            measure=measure,
            unit=measure_unit,
            currency=None,
            rate_snapshot_key=None,
            pricing_method=None,
            quantity=quantity,
        )
        for measure, measure_unit, quantity in measures
    )
    if verified_currency is None:
        return result
    if (
        not isinstance(verified_currency, str)
        or len(verified_currency) != 3
        or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZ" for char in verified_currency)
    ):
        raise ValueError("reported currency must use three uppercase letters")
    amount_rows = []
    for field, measure in (
        ("grossAmount", "gross_reported_amount"),
        ("discountAmount", "discount_reported_amount"),
        ("netAmount", "net_reported_amount"),
    ):
        value = row.get(field)
        if type(value) not in (int, Decimal):
            raise ValueError(f"{field} must be an exact number")
        amount_rows.append(
            replace(
                result[0],
                measure_kind="reported_amount",
                measure=measure,
                unit="currency",
                currency=verified_currency,
                quantity=_quantity(Decimal(value)),
            )
        )
    return result + tuple(amount_rows)


def allocate_github_feed(
    *,
    result: GitHubFeedResult,
    context: ReportingContext,
    assignments: Iterable[GitHubCostCenterAssignment],
    series_by_dimension: Mapping[tuple[str, str, str, str], str],
    verified_currency: str | None = None,
) -> AllocatedGitHubFeed:
    """Allocate one validated filtered feed using separately approved mappings.

    Mapping dates are whole reporting days, with an exclusive end. The caller
    must independently verify source completeness, mapping approval, enterprise
    ownership, dimension-to-series mappings, report overlap, currency and
    permission to publish.
    """
    item = _validate_github_result(result)
    _validate_context(context)
    if context.allocation_status != "unallocated" or context.cost_center_key is not None:
        raise ValueError("the initial reporting context must be unallocated")
    center_id = item.feed.cost_center_id
    if center_id is not None and center_id.int == 0:
        raise ValueError("cost center ID must not be nil")
    matches = []
    for candidate in assignments:
        if not isinstance(candidate, GitHubCostCenterAssignment):
            raise TypeError("assignments must be GitHubCostCenterAssignment values")
        assignment = GitHubCostCenterAssignment.model_validate(
            {name: getattr(candidate, name) for name in GitHubCostCenterAssignment.model_fields}
        )
        if (
            center_id is not None
            and assignment.enterprise.casefold() == item.feed.scope_name.casefold()
            and assignment.cost_center_id == center_id
            and assignment.approved
            and assignment.effective_from <= item.day < assignment.effective_to
        ):
            matches.append(assignment)
            if len(matches) > 10_000:
                raise ValueError("too many applicable GitHub cost center assignments")
    status: AllocationStatus = "unallocated"
    rule_id = None
    center_key = None
    if matches:
        priority = min(assignment.priority for assignment in matches)
        best = [assignment for assignment in matches if assignment.priority == priority]
        if len(best) == 1:
            status = "allocated"
            rule_id = best[0].rule_id
            center_key = best[0].reporting_center_key
        else:
            status = "ambiguous"
    measures = []
    seen_dimensions: set[tuple[str, str, str, str]] = set()
    seen_series: set[str] = set()
    for row in item.rows:
        dimension = tuple(row[name] for name in ("product", "sku", "model", "unitType"))
        if not all(isinstance(value, str) for value in dimension):
            raise ValueError("GitHub report dimensions must be strings")
        dimension = cast(tuple[str, str, str, str], dimension)
        if dimension in seen_dimensions:
            raise ValueError("GitHub feed has repeated reporting dimensions")
        if dimension not in series_by_dimension:
            raise ValueError("GitHub report dimensions have no approved series key")
        series = _key(series_by_dimension[dimension], "series_key")
        if series in seen_series:
            raise ValueError("distinct GitHub dimensions must use distinct series keys")
        seen_dimensions.add(dimension)
        seen_series.add(series)
        allocated = replace(
            context, allocation_status=status, cost_center_key=center_key, series_key=series
        )
        measures.extend(
            curate_github_report_row(
                row=row,
                reporting_day=item.day,
                report=item.feed.report,
                context=allocated,
                verified_currency=verified_currency,
            )
        )
    return AllocatedGitHubFeed(status, rule_id, tuple(measures))
