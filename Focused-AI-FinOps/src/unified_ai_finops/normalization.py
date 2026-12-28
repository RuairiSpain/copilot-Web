"""Normalize explicitly identified API usage records without guessing semantics."""

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from .models import IdentityRef, M365CreditUsage, SourceScope, UsageObservation

Protocol = Literal["openai-chat-v1", "openai-responses-v1", "anthropic-messages-v1"]
OTEL_GENAI_SCHEMAS = frozenset(
    f"https://opentelemetry.io/schemas/{version}"
    for version in ("1.27.0", "1.30.0", "1.31.0", "1.32.0")
)


def _object(value: Any, name: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name} must be an object")
    return value


def _count(value: Any, name: str) -> int | None:
    if value is None:
        return None
    if type(value) is not int or value < 0:
        raise ValueError(f"{name} must be a nonnegative integer or null")
    return value


def _detail(usage: Mapping[str, Any], key: str, field: str) -> int | None:
    if usage.get(key) is None:
        return None
    return _count(_object(usage[key], key).get(field), f"{key}.{field}")


def normalize_api_usage(
    *,
    protocol: Protocol,
    usage: Mapping[str, Any],
    scope: SourceScope,
    native_id: str,
    observed_at: datetime,
    model: str | None = None,
    deployment: str | None = None,
) -> UsageObservation:
    """Return normalized token counts; ignore non-usage response content."""
    read: int | None
    write: int | None
    reasoning: int | None
    derived = False
    if protocol == "openai-chat-v1":
        input_tokens = _count(usage.get("prompt_tokens"), "prompt_tokens")
        output_tokens = _count(usage.get("completion_tokens"), "completion_tokens")
        read = _detail(usage, "prompt_tokens_details", "cached_tokens")
        write = None
        reasoning = _detail(usage, "completion_tokens_details", "reasoning_tokens")
    elif protocol == "openai-responses-v1":
        input_tokens = _count(usage.get("input_tokens"), "input_tokens")
        output_tokens = _count(usage.get("output_tokens"), "output_tokens")
        read = _detail(usage, "input_tokens_details", "cached_tokens")
        write = None
        reasoning = _detail(usage, "output_tokens_details", "reasoning_tokens")
    elif protocol == "anthropic-messages-v1":
        uncached = _count(usage.get("input_tokens"), "input_tokens")
        read = _count(usage.get("cache_read_input_tokens"), "cache_read_input_tokens")
        write = _count(usage.get("cache_creation_input_tokens"), "cache_creation_input_tokens")
        output_tokens = _count(usage.get("output_tokens"), "output_tokens")
        input_tokens = (
            uncached + read + write
            if uncached is not None and read is not None and write is not None
            else None
        )
        derived = input_tokens is not None
        reasoning = None
    else:
        raise ValueError("unsupported usage protocol")

    return UsageObservation(
        scope=scope,
        native_id=native_id,
        observed_at=observed_at,
        model=model,
        deployment=deployment,
        rule_id=protocol,
        rule_version="1",
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=read,
        cache_write_tokens=write,
        reasoning_tokens=reasoning,
        provider_total_tokens=_count(usage.get("total_tokens"), "total_tokens"),
        derived_input=derived,
    )


def _foundry_context(
    row: Mapping[str, Any], scope: SourceScope, category: str
) -> tuple[datetime, str | None, str | None]:
    if scope.source != "foundry" or row.get("Category") != category:
        raise ValueError("unsupported diagnostic category or source")
    resource = row.get("ResourceId")
    if not isinstance(resource, str) or resource.lower() != scope.resource_id.lower():
        raise ValueError("diagnostic resource does not match the authorized scope")
    timestamp = row.get("TimeGenerated")
    if not isinstance(timestamp, str):
        raise TypeError("diagnostic timestamp is required")
    try:
        observed_at = datetime.fromisoformat(timestamp)
    except ValueError:
        raise ValueError("diagnostic timestamp is invalid") from None
    model = row.get("ModelName")
    deployment = row.get("ModelDeploymentName")
    if model is not None and not isinstance(model, str):
        raise ValueError("invalid model name")
    if deployment is not None and not isinstance(deployment, str):
        raise ValueError("invalid deployment name")
    return observed_at, model or None, deployment or None


def normalize_foundry_request(
    *,
    row: Mapping[str, Any],
    scope: SourceScope,
    native_id: str,
) -> UsageObservation:
    """Normalize an allowlisted RequestResponse row with an externally verified ID."""
    observed_at, model, deployment = _foundry_context(row, scope, "RequestResponse")
    return UsageObservation(
        scope=scope,
        native_id=native_id,
        observed_at=observed_at,
        model=model,
        deployment=deployment,
        rule_id="foundry-requestresponse",
        rule_version="1",
        input_tokens=_count(row.get("PromptTokens"), "PromptTokens"),
        output_tokens=_count(row.get("CompletionTokens"), "CompletionTokens"),
    )


def normalize_foundry_detailed(
    *,
    row: Mapping[str, Any],
    scope: SourceScope,
    native_id: str,
) -> UsageObservation:
    """Normalize only unambiguous single-element detailed usage arrays.

    The caller must independently verify the attempt ID and keep this category
    separate from potentially overlapping RequestResponse and OTel records.
    Cache and TTL fields are not interpreted or priced by this rule.
    """
    observed_at, model, deployment = _foundry_context(row, scope, "AzureOpenAIRequestUsage")
    groups = {
        "short": (
            "PromptTokens",
            "CachedTokens",
            "CacheWriteTokens",
            "CacheWriteTokens12h",
            "GeneratedTokens",
        ),
        "long": (
            "LongContextPromptTokens",
            "LongContextCachedTokens",
            "LongContextCacheWriteTokens",
            "LongContextCacheWriteTokens12h",
            "LongContextGeneratedTokens",
        ),
    }
    values: dict[str, int | None] = {}
    for fields in groups.values():
        for field in fields:
            if field not in row:
                raise ValueError("detailed usage is missing a required token field")
            value = row[field]
            if value is None:
                values[field] = None
            elif isinstance(value, list) and len(value) == 1:
                values[field] = _count(value[0], field)
                if values[field] is None:
                    raise ValueError("detailed token arrays must contain integers")
            else:
                raise ValueError("detailed token arrays must contain exactly one integer")
    short_present = any(values[field] is not None for field in groups["short"])
    long_present = any(values[field] is not None for field in groups["long"])
    if short_present and long_present:
        raise ValueError("detailed usage mixes short- and long-context categories")
    context = "long" if long_present else "short" if short_present else "unknown"
    prefix = "LongContext" if long_present else ""
    return UsageObservation(
        scope=scope,
        native_id=native_id,
        observed_at=observed_at,
        model=model,
        deployment=deployment,
        rule_id=f"foundry-detailed-{context}",
        rule_version="1",
        input_tokens=values[f"{prefix}PromptTokens"],
        output_tokens=values[f"{prefix}GeneratedTokens"],
    )


def normalize_otel_span(
    *,
    attributes: Mapping[str, Any],
    scope: SourceScope,
    native_id: str,
    observed_at: datetime,
    schema_version: str,
) -> UsageObservation:
    """Normalize documented GenAI span token attributes; do not retain span content."""
    if scope.source != "otel":
        raise ValueError("the source must be otel")
    if schema_version not in OTEL_GENAI_SCHEMAS:
        raise ValueError("unsupported OpenTelemetry schema version")
    model = attributes.get("gen_ai.response.model")
    if model is not None and not isinstance(model, str):
        raise ValueError("invalid response model")
    return UsageObservation(
        scope=scope,
        native_id=native_id,
        observed_at=observed_at,
        model=model or None,
        source_schema_version=schema_version,
        rule_id="otel-genai-span",
        rule_version="1",
        input_tokens=_count(attributes.get("gen_ai.usage.input_tokens"), "input_tokens"),
        output_tokens=_count(attributes.get("gen_ai.usage.output_tokens"), "output_tokens"),
    )


def normalize_m365_credit(
    *, row: Mapping[str, Any], tenant_id: str, reporting_day: date
) -> M365CreditUsage:
    """Normalize a Graph user-credit record without inferring names or costs."""
    if row.get("unit") != "copilotCredit":
        raise ValueError("unsupported M365 credit unit")
    user_id = row.get("userId")
    if not isinstance(user_id, str) or not isinstance(tenant_id, str):
        raise TypeError("tenant and user identifiers must be UUIDs")
    try:
        tenant = str(UUID(tenant_id))
        user = str(UUID(user_id))
    except ValueError:
        raise ValueError("tenant and user identifiers must be UUIDs") from None
    quantity = row.get("consumedQuantity")
    if quantity is not None and (
        type(quantity) not in (int, Decimal) or not Decimal(quantity).is_finite()
    ):
        raise ValueError("invalid consumedQuantity")
    if quantity is not None and Decimal(quantity) < 0:
        raise ValueError("consumedQuantity must be nonnegative")
    return M365CreditUsage(
        reporting_day=reporting_day,
        identity=IdentityRef(tenant_id=tenant, namespace="entra", kind="user", subject_id=user),
        quantity=Decimal(quantity) if quantity is not None else None,
        unit="copilotCredit",
        session_count=_count(row.get("sessionCount"), "sessionCount"),
    )
