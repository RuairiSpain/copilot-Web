"""Pure retention selection; deletion requires an authorized storage adapter."""

from datetime import datetime, timedelta
from typing import Literal

from pydantic import Field, model_validator

from pwc_kpi_forecasting.contracts import Contract


class RetainedObject(Contract):
    object_id: str = Field(min_length=1)
    created_at: datetime
    immutable_until: datetime
    legal_hold: bool
    referenced: bool
    committed: bool

    @model_validator(mode="after")
    def aware_dates(self) -> "RetainedObject":
        if self.created_at.tzinfo is None or self.immutable_until.tzinfo is None:
            raise ValueError("Retention timestamps must be timezone aware")
        return self


class RetentionDecision(Contract):
    object_id: str
    eligible: bool
    reason: Literal["expired", "legal_hold", "referenced", "uncommitted", "retained", "immutable"]


def retention_decision(
    item: RetainedObject,
    *,
    now: datetime,
    retention_days: int,
    policy_verified: bool,
) -> RetentionDecision:
    if not policy_verified:
        raise PermissionError("Retention policy and legal-hold registry must be verified")
    if retention_days < 1 or now.tzinfo is None:
        raise ValueError("Positive retention and timezone-aware time are required")
    reason = (
        "legal_hold"
        if item.legal_hold
        else "referenced"
        if item.referenced
        else "uncommitted"
        if not item.committed
        else "immutable"
        if now < item.immutable_until
        else "retained"
        if now < item.created_at + timedelta(days=retention_days)
        else "expired"
    )
    return RetentionDecision(object_id=item.object_id, eligible=reason == "expired", reason=reason)
