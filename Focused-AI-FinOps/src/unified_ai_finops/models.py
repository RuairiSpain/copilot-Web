"""Strict, source-qualified usage and attribution contracts."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

NonNegativeInt = Annotated[int, Field(strict=True, ge=0)]
NonEmptyString = Annotated[str, Field(min_length=1)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SourceScope(StrictModel):
    tenant_id: NonEmptyString
    resource_id: NonEmptyString
    source: Literal["foundry", "otel", "github", "m365"]


class UsageObservation(StrictModel):
    scope: SourceScope
    native_id: NonEmptyString
    observed_at: datetime
    model: str | None = None
    deployment: str | None = None
    source_schema_version: str | None = None
    rule_id: NonEmptyString
    rule_version: NonEmptyString
    input_tokens: NonNegativeInt | None = None
    output_tokens: NonNegativeInt | None = None
    cache_read_tokens: NonNegativeInt | None = None
    cache_write_tokens: NonNegativeInt | None = None
    reasoning_tokens: NonNegativeInt | None = None
    provider_total_tokens: NonNegativeInt | None = None
    derived_input: bool = False

    @model_validator(mode="after")
    def validate_token_relationships(self) -> "UsageObservation":
        if self.observed_at.utcoffset() is None:
            raise ValueError("observed_at must include a timezone")
        if self.input_tokens is not None:
            for value in (self.cache_read_tokens, self.cache_write_tokens):
                if value is not None and value > self.input_tokens:
                    raise ValueError("cache tokens exceed total input")
            if (
                self.cache_read_tokens is not None
                and self.cache_write_tokens is not None
                and self.cache_read_tokens + self.cache_write_tokens > self.input_tokens
            ):
                raise ValueError("cache categories exceed total input")
        if (
            self.output_tokens is not None
            and self.reasoning_tokens is not None
            and self.reasoning_tokens > self.output_tokens
        ):
            raise ValueError("reasoning tokens exceed total output")
        if (
            self.input_tokens is not None
            and self.output_tokens is not None
            and self.provider_total_tokens is not None
            and self.input_tokens + self.output_tokens != self.provider_total_tokens
        ):
            raise ValueError("provider total conflicts with input and output")
        return self

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None or self.output_tokens is None:
            return None
        return self.input_tokens + self.output_tokens


class IdentityRef(StrictModel):
    tenant_id: NonEmptyString
    namespace: NonEmptyString
    kind: Literal["user", "application", "agent"]
    subject_id: NonEmptyString


class CostCenterAssignment(StrictModel):
    identity: IdentityRef
    cost_center: NonEmptyString
    effective_from: datetime
    effective_to: datetime
    priority: int
    rule_id: NonEmptyString
    approved: Annotated[bool, Field(strict=True)]

    @model_validator(mode="after")
    def validate_interval(self) -> "CostCenterAssignment":
        if self.effective_from.utcoffset() is None or self.effective_to.utcoffset() is None:
            raise ValueError("assignment timestamps must include a timezone")
        if self.effective_from.astimezone(UTC) >= self.effective_to.astimezone(UTC):
            raise ValueError("assignment interval must be nonempty")
        return self


class M365CreditUsage(StrictModel):
    source: Literal["m365"] = "m365"
    reporting_day: Annotated[date, Field(strict=True)]
    identity: IdentityRef
    quantity: Annotated[Decimal, Field(allow_inf_nan=False)] | None
    unit: Literal["copilotCredit"]
    session_count: NonNegativeInt | None

    @model_validator(mode="after")
    def validate_identity(self) -> "M365CreditUsage":
        if self.identity.namespace != "entra" or self.identity.kind != "user":
            raise ValueError("M365 user credits require an Entra user identity")
        if self.quantity is not None and self.quantity < 0:
            raise ValueError("M365 credit quantity must be nonnegative")
        return self


class RetailRate(StrictModel):
    rate_id: NonEmptyString
    model: NonEmptyString
    region: NonEmptyString
    sku: NonEmptyString
    category: Literal["input", "cache_read", "cache_write", "output"]
    currency: Literal["USD"]
    amount: Annotated[Decimal, Field(ge=0, allow_inf_nan=False)]
    tokens_per_unit: Annotated[int, Field(strict=True, gt=0)]
    effective_from: datetime
    effective_to: datetime
    snapshot_id: NonEmptyString

    @model_validator(mode="after")
    def validate_interval(self) -> "RetailRate":
        if self.effective_from.utcoffset() is None or self.effective_to.utcoffset() is None:
            raise ValueError("rate timestamps must include a timezone")
        if self.effective_from.astimezone(UTC) >= self.effective_to.astimezone(UTC):
            raise ValueError("rate interval must be nonempty")
        return self
