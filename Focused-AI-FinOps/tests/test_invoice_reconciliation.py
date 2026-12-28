from dataclasses import replace
from decimal import Decimal, localcontext

import pytest

from unified_ai_finops.invoice_reconciliation import (
    BilledCharge,
    InvoiceKey,
    InvoiceTotal,
    compare_invoices,
    parse_billed_charges_csv,
    parse_invoice_totals_csv,
)

KEY = InvoiceKey("tenant-provider", "account", "issuer", "invoice", "USD")


def test_exact_financial_comparison_supports_credits_without_context_rounding():
    invoices = [InvoiceTotal(KEY, Decimal("9.999999999999"))]
    charges = [
        BilledCharge(KEY, "charge", Decimal(10)),
        BilledCharge(KEY, "credit", Decimal("-0.000000000001")),
    ]
    with localcontext(prec=2):
        result = compare_invoices(invoices, charges)[0]
    assert result.status == "supplied_amounts_equal"
    assert result.known_charge_subtotal == Decimal("9.999999999999")
    assert result.difference == 0


def test_missing_values_and_invoices_are_not_zero_or_success():
    missing_key = replace(KEY, invoice_id="missing-invoice")
    empty_key = replace(KEY, invoice_id="missing-charges")
    rows = compare_invoices(
        [InvoiceTotal(KEY, Decimal(5)), InvoiceTotal(empty_key, Decimal(0))],
        [
            BilledCharge(KEY, "a", Decimal(5)),
            BilledCharge(KEY, "b", None),
            BilledCharge(missing_key, "c", Decimal(0)),
        ],
    )
    by_id = {row.key.invoice_id: row for row in rows}
    assert (by_id["invoice"].status, by_id["invoice"].missing_count) == ("incomplete", 1)
    assert by_id["invoice"].known_charge_subtotal == 5
    assert by_id["invoice"].difference is None
    assert by_id["missing-invoice"].status == "invoice_missing"
    assert by_id["missing-invoice"].invoice_amount is None
    assert by_id["missing-charges"].status == "charges_missing"
    assert by_id["missing-charges"].known_charge_subtotal is None


def test_currency_and_issuer_are_part_of_key_and_mismatches_are_explicit():
    other_currency = replace(KEY, currency="EUR")
    other_issuer = replace(KEY, invoice_issuer="another")
    other_source = replace(KEY, financial_source="another-tenant-provider")
    rows = compare_invoices(
        [InvoiceTotal(KEY, Decimal("1.01")), InvoiceTotal(other_currency, Decimal(1))],
        [
            BilledCharge(KEY, "1", Decimal(1)),
            BilledCharge(other_issuer, "1", Decimal(1)),
            BilledCharge(other_source, "1", Decimal(1)),
        ],
    )
    by_key = {row.key: row for row in rows}
    assert by_key[KEY].status == "supplied_amounts_differ"
    assert by_key[KEY].difference == Decimal("-0.01")
    assert by_key[other_currency].status == "charges_missing"
    assert by_key[other_issuer].status == "invoice_missing"
    assert by_key[other_source].status == "invoice_missing"


@pytest.mark.parametrize(
    "value", [1.0, Decimal("NaN"), Decimal("Infinity"), Decimal("1e-13"), Decimal("1e26")]
)
def test_rejects_nonexact_or_out_of_range_amounts(value):
    with pytest.raises(ValueError):
        compare_invoices([InvoiceTotal(KEY, value)], [])


def test_rejects_duplicate_financial_evidence_and_bad_keys():
    invoice = InvoiceTotal(KEY, Decimal(1))
    with pytest.raises(ValueError, match="duplicate invoice"):
        compare_invoices([invoice, invoice], [])
    charge = BilledCharge(KEY, "same-id", Decimal(1))
    with pytest.raises(ValueError, match="duplicate charge"):
        compare_invoices([invoice], [charge, charge])
    with pytest.raises(ValueError, match="currency"):
        compare_invoices([InvoiceTotal(replace(KEY, currency="usd"), Decimal(1))], [])
    with pytest.raises(ValueError, match="identifier"):
        compare_invoices([InvoiceTotal(replace(KEY, invoice_id=" invoice"), Decimal(1))], [])


def test_rejects_records_above_configured_bound(monkeypatch):
    import unified_ai_finops.invoice_reconciliation as module

    monkeypatch.setattr(module, "MAX_RECORDS", 1)
    with pytest.raises(ValueError, match="invoice limit"):
        compare_invoices([InvoiceTotal(KEY, Decimal(1))] * 2, [])
    with pytest.raises(ValueError, match="charge limit"):
        compare_invoices(
            [], [BilledCharge(KEY, "a", Decimal(1)), BilledCharge(KEY, "b", Decimal(1))]
        )


INVOICE_CSV = (
    "financial_source,billing_account_id,invoice_issuer,invoice_id,currency,amount\n"
    "tenant-provider,account,issuer,invoice,USD,10.00\n"
)
CHARGE_CSV = (
    "financial_source,billing_account_id,invoice_issuer,invoice_id,currency,charge_id,amount\n"
    "tenant-provider,account,issuer,invoice,USD,first,10\n"
    "tenant-provider,account,issuer,invoice,USD,unknown,\n"
)


def test_financial_csv_import_preserves_missing_and_exact_amounts():
    invoices = parse_invoice_totals_csv(INVOICE_CSV)
    charges = parse_billed_charges_csv(CHARGE_CSV)
    assert invoices == (InvoiceTotal(KEY, Decimal("10.00")),)
    assert charges[1].amount is None
    result = compare_invoices(invoices, charges)[0]
    assert (result.status, result.known_charge_subtotal, result.missing_count) == (
        "incomplete",
        Decimal(10),
        1,
    )


@pytest.mark.parametrize("amount", ["", "1e2", "NaN", "1.0000000000001", " 1", "01", "1,2"])
def test_financial_csv_rejects_invalid_invoice_amounts(amount):
    with pytest.raises(ValueError):
        parse_invoice_totals_csv(INVOICE_CSV.replace("10.00", amount))


def test_financial_csv_rejects_duplicate_rows_and_invalid_headers():
    with pytest.raises(ValueError, match="duplicate invoice"):
        parse_invoice_totals_csv(INVOICE_CSV + INVOICE_CSV.splitlines()[1] + "\n")
    with pytest.raises(ValueError, match="duplicate charge"):
        parse_billed_charges_csv(CHARGE_CSV + CHARGE_CSV.splitlines()[1] + "\n")
    with pytest.raises(ValueError, match="columns"):
        parse_invoice_totals_csv(INVOICE_CSV.replace("financial_source", "source"))
    with pytest.raises(ValueError, match="at least one"):
        parse_invoice_totals_csv(INVOICE_CSV.splitlines()[0] + "\n")


def test_financial_csv_limits_input_before_returning_records():
    with pytest.raises(ValueError, match="size limit"):
        parse_invoice_totals_csv(INVOICE_CSV + "x" * 1_000_000)
    header = CHARGE_CSV.splitlines()[0] + "\n"
    rows = "".join(
        f"tenant-provider,account,issuer,invoice,USD,id-{index},1\n" for index in range(10_001)
    )
    with pytest.raises(ValueError, match="row limit"):
        parse_billed_charges_csv(header + rows)


def test_financial_csv_rejects_invisible_identifiers_and_invalid_unicode():
    with pytest.raises(ValueError, match="identifier"):
        parse_invoice_totals_csv(INVOICE_CSV.replace("invoice,USD", "invoice\u200b,USD"))
    with pytest.raises(ValueError, match="UTF-8"):
        parse_invoice_totals_csv(INVOICE_CSV + "\ud800")
