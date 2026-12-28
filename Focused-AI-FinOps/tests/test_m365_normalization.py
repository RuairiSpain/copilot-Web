from datetime import date
from decimal import Decimal

import pytest

from unified_ai_finops.normalization import normalize_m365_credit

TENANT = "00000000-0000-0000-0000-000000000001"
USER = "00000000-0000-0000-0000-000000000002"
DAY = date(2026, 12, 1)


def test_credit_is_qualified_by_tenant_and_keeps_native_unit():
    result = normalize_m365_credit(
        row={
            "userId": USER,
            "unit": "copilotCredit",
            "consumedQuantity": Decimal("12.5"),
            "sessionCount": 2,
            "displayName": "not retained",
        },
        tenant_id=TENANT,
        reporting_day=DAY,
    )
    assert result.identity.tenant_id == TENANT
    assert result.identity.subject_id == USER
    assert result.quantity == Decimal("12.5")
    assert result.unit == "copilotCredit"
    assert "not retained" not in result.model_dump_json()


@pytest.mark.parametrize(
    "row",
    [
        {"userId": USER, "unit": "credits"},
        {"userId": "user@example.invalid", "unit": "copilotCredit"},
        {"userId": USER, "unit": "copilotCredit", "consumedQuantity": 0.1},
        {"userId": USER, "unit": "copilotCredit", "consumedQuantity": Decimal("-0.1")},
        {"userId": USER, "unit": "copilotCredit", "sessionCount": True},
    ],
)
def test_unqualified_identifiers_units_and_invalid_numbers_are_rejected(row):
    with pytest.raises(ValueError):
        normalize_m365_credit(row=row, tenant_id=TENANT, reporting_day=DAY)


def test_zero_and_unknown_credit_quantities_are_distinct():
    zero = normalize_m365_credit(
        row={"userId": USER, "unit": "copilotCredit", "consumedQuantity": 0},
        tenant_id=TENANT,
        reporting_day=DAY,
    )
    unknown = normalize_m365_credit(
        row={"userId": USER, "unit": "copilotCredit"},
        tenant_id=TENANT,
        reporting_day=DAY,
    )
    assert zero.quantity == 0
    assert unknown.quantity is None
