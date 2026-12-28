"""Reconcile independently supplied financial invoice amounts without inferring bills."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from .mapping_import import _rows

MAX_RECORDS = 100_000
MAX_SCALE = 12
MAX_DIGITS = 38
_CURRENCY = re.compile(r"[A-Z]{3}\Z")
_AMOUNT = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]{1,12})?\Z")
_KEY_FIELDS = ("financial_source", "billing_account_id", "invoice_issuer", "invoice_id", "currency")


@dataclass(frozen=True)
class InvoiceKey:
    financial_source: str
    billing_account_id: str
    invoice_issuer: str
    invoice_id: str
    currency: str


@dataclass(frozen=True)
class InvoiceTotal:
    key: InvoiceKey
    amount: Decimal


@dataclass(frozen=True)
class BilledCharge:
    key: InvoiceKey
    charge_id: str
    amount: Decimal | None


@dataclass(frozen=True)
class InvoiceComparison:
    key: InvoiceKey
    invoice_amount: Decimal | None
    known_charge_subtotal: Decimal | None
    charge_count: int
    missing_count: int
    difference: Decimal | None
    status: Literal[
        "supplied_amounts_equal",
        "supplied_amounts_differ",
        "incomplete",
        "invoice_missing",
        "charges_missing",
    ]


def _text(value: object, name: str) -> str:
    if (
        not isinstance(value, str)
        or not value.strip()
        or value != value.strip()
        or len(value) > 256
        or any(unicodedata.category(char).startswith("C") for char in value)
    ):
        raise ValueError(f"{name} must be a bounded, nonempty identifier")
    return value


def _key(value: InvoiceKey) -> InvoiceKey:
    if not isinstance(value, InvoiceKey):
        raise TypeError("invoice key must be an InvoiceKey")
    _text(value.financial_source, "financial_source")
    _text(value.billing_account_id, "billing_account_id")
    _text(value.invoice_issuer, "invoice_issuer")
    _text(value.invoice_id, "invoice_id")
    if not isinstance(value.currency, str) or not _CURRENCY.fullmatch(value.currency):
        raise ValueError("currency must be three uppercase letters")
    return value


def _units(value: Decimal) -> int:
    if type(value) is not Decimal or not value.is_finite():
        raise ValueError("amount must be a finite Decimal")
    sign, digits, exponent = value.as_tuple()
    if len(digits) > MAX_DIGITS or exponent < -MAX_SCALE or exponent > MAX_DIGITS:
        raise ValueError("amount exceeds the supported precision or scale")
    coefficient = 0
    for digit in digits:
        coefficient = coefficient * 10 + digit
    if coefficient == 0:
        return 0
    if len(digits) + exponent > MAX_DIGITS - MAX_SCALE:
        raise ValueError("amount exceeds the supported precision or scale")
    result = coefficient * 10 ** (exponent + MAX_SCALE)
    return -result if sign else result


def _decimal(units: int) -> Decimal:
    sign = int(units < 0)
    digits = tuple(int(digit) for digit in str(abs(units)))
    return Decimal((sign, digits, -MAX_SCALE))


def _csv_amount(value: str) -> Decimal:
    if len(value) > 40 or not _AMOUNT.fullmatch(value):
        raise ValueError("financial amount must be a plain exact decimal")
    amount = Decimal(value)
    _units(amount)
    return amount


def _csv_key(row: dict[str, str]) -> InvoiceKey:
    return _key(InvoiceKey(*(row[field] for field in _KEY_FIELDS)))


def parse_invoice_totals_csv(content: str) -> tuple[InvoiceTotal, ...]:
    """Parse bounded, unverified invoice totals from a customer-supplied CSV."""
    invoices = []
    seen = set()
    for row in _rows(content, (*_KEY_FIELDS, "amount"), document="financial"):
        key = _csv_key(row)
        if key in seen:
            raise ValueError("duplicate invoice key")
        seen.add(key)
        invoices.append(InvoiceTotal(key, _csv_amount(row["amount"])))
    if not invoices:
        raise ValueError("financial invoice CSV must contain at least one row")
    return tuple(invoices)


def parse_billed_charges_csv(content: str) -> tuple[BilledCharge, ...]:
    """Parse bounded, unverified billed charges; an empty amount remains missing."""
    charges = []
    seen = set()
    for row in _rows(content, (*_KEY_FIELDS, "charge_id", "amount"), document="financial"):
        key = _csv_key(row)
        charge_id = _text(row["charge_id"], "charge_id")
        identifier = (key, charge_id)
        if identifier in seen:
            raise ValueError("duplicate charge ID within an invoice")
        seen.add(identifier)
        amount = _csv_amount(row["amount"]) if row["amount"] else None
        charges.append(BilledCharge(key, charge_id, amount))
    if not charges:
        raise ValueError("financial charge CSV must contain at least one row")
    return tuple(charges)


def compare_invoices(
    invoices: Iterable[InvoiceTotal], charges: Iterable[BilledCharge]
) -> tuple[InvoiceComparison, ...]:
    """Compare exact supplied amounts, retaining unmatched and missing evidence.

    Invoice totals and charge IDs must refer to independently obtained financial
    records. The caller must establish their authenticity, currency semantics,
    completeness and deduplication across files. This is not a FOCUS validator,
    invoice ingestion service, accounting ledger, or authorization boundary.
    """
    invoice_values: dict[InvoiceKey, int] = {}
    charge_values: dict[InvoiceKey, tuple[int, int, int]] = {}
    charge_ids: set[tuple[InvoiceKey, str]] = set()
    for index, invoice in enumerate(invoices):
        if index >= MAX_RECORDS:
            raise ValueError("invoice limit exceeded")
        if not isinstance(invoice, InvoiceTotal):
            raise TypeError("invoices must contain InvoiceTotal values")
        key = _key(invoice.key)
        if key in invoice_values:
            raise ValueError("duplicate invoice key")
        invoice_values[key] = _units(invoice.amount)
    for index, charge in enumerate(charges):
        if index >= MAX_RECORDS:
            raise ValueError("charge limit exceeded")
        if not isinstance(charge, BilledCharge):
            raise TypeError("charges must contain BilledCharge values")
        key = _key(charge.key)
        identifier = (key, _text(charge.charge_id, "charge_id"))
        if identifier in charge_ids:
            raise ValueError("duplicate charge ID within an invoice")
        charge_ids.add(identifier)
        total, count, missing = charge_values.get(key, (0, 0, 0))
        if charge.amount is None:
            missing += 1
        else:
            total += _units(charge.amount)
        charge_values[key] = total, count + 1, missing

    comparisons = []
    for key in sorted(
        invoice_values.keys() | charge_values.keys(),
        key=lambda item: (
            item.financial_source,
            item.billing_account_id,
            item.invoice_issuer,
            item.invoice_id,
            item.currency,
        ),
    ):
        invoice = invoice_values.get(key)
        total, count, missing = charge_values.get(key, (0, 0, 0))
        known = _decimal(total) if count > missing else None
        difference = None
        if invoice is None:
            status = "invoice_missing"
        elif not count:
            status = "charges_missing"
        elif missing:
            status = "incomplete"
        else:
            difference = _decimal(total - invoice)
            status = "supplied_amounts_equal" if total == invoice else "supplied_amounts_differ"
        comparisons.append(
            InvoiceComparison(
                key,
                _decimal(invoice) if invoice is not None else None,
                known,
                count,
                missing,
                difference,
                status,
            )
        )
    return tuple(comparisons)
