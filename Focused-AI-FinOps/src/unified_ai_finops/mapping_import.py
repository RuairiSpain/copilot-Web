"""Parse customer-supplied cost-center proposals without approving them."""

import csv
import io
import re
from collections.abc import Iterator
from datetime import date, datetime
from uuid import UUID

from .models import CostCenterAssignment, IdentityRef
from .sources.github_config import GitHubCostCenterAssignment

FIELDS = (
    "tenant_id",
    "identity_kind",
    "subject_id",
    "cost_center",
    "effective_from",
    "effective_to",
    "priority",
    "rule_id",
)
MAX_BYTES = 1_000_000
MAX_ROWS = 10_000
GITHUB_FIELDS = (
    "enterprise",
    "cost_center_id",
    "reporting_center_key",
    "effective_from",
    "effective_to",
    "priority",
    "rule_id",
)


def _text(value: object, name: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{name} must be a nonempty string of at most 256 characters")
    if any(ord(character) < 32 or ord(character) == 127 for character in value):
        raise ValueError(f"{name} cannot contain control characters")
    return value


def _rows(
    content: str, fields: tuple[str, ...], *, document: str = "mapping"
) -> Iterator[dict[str, str]]:
    if not isinstance(content, str):
        raise TypeError(f"{document} content must be text")
    if len(content) > MAX_BYTES:
        raise ValueError(f"{document} content exceeds the size limit")
    try:
        byte_length = len(content.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValueError(f"{document} content must be valid UTF-8 text") from None
    if byte_length > MAX_BYTES:
        raise ValueError(f"{document} content exceeds the size limit")
    reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
    try:
        fieldnames = reader.fieldnames
    except csv.Error:
        raise ValueError(f"{document} CSV is malformed") from None
    if fieldnames != list(fields):
        raise ValueError(f"{document} CSV must have the exact expected columns")
    try:
        for index, row in enumerate(reader):
            if index >= MAX_ROWS:
                raise ValueError(f"{document} CSV exceeds the row limit")
            if None in row or any(value is None for value in row.values()):
                raise ValueError(f"{document} CSV row has the wrong number of columns")
            yield row
    except csv.Error:
        raise ValueError(f"{document} CSV is malformed") from None


def _priority(value: object) -> int:
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{1,6}", value):
        raise ValueError("priority must be a nonnegative integer")
    return int(value)


def parse_entra_cost_center_proposals(content: str) -> tuple[CostCenterAssignment, ...]:
    """Parse bounded Entra mappings as unapproved proposals, never as authorization."""
    results = []
    for row in _rows(content, FIELDS):
        try:
            tenant = str(UUID(_text(row["tenant_id"], "tenant_id")))
            subject = str(UUID(_text(row["subject_id"], "subject_id")))
        except ValueError:
            raise ValueError("tenant_id and subject_id must be UUIDs") from None
        kind = row["identity_kind"]
        namespaces = {
            "user": "entra",
            "application": "entra-service-principal-object",
            "agent": "entra-agent-object",
        }
        if kind not in namespaces:
            raise ValueError("identity_kind must be user, application or agent")
        try:
            start = datetime.fromisoformat(_text(row["effective_from"], "effective_from"))
            end = datetime.fromisoformat(_text(row["effective_to"], "effective_to"))
        except ValueError:
            raise ValueError("mapping timestamps must be valid ISO 8601 values") from None
        results.append(
            CostCenterAssignment(
                identity=IdentityRef(
                    tenant_id=tenant,
                    namespace=namespaces[kind],
                    kind=kind,
                    subject_id=subject,
                ),
                cost_center=_text(row["cost_center"], "cost_center"),
                effective_from=start,
                effective_to=end,
                priority=_priority(row["priority"]),
                rule_id=_text(row["rule_id"], "rule_id"),
                approved=False,
            )
        )
    if not results:
        raise ValueError("mapping CSV must contain at least one proposal")
    return tuple(results)


def parse_github_cost_center_proposals(content: str) -> tuple[GitHubCostCenterAssignment, ...]:
    """Parse bounded enterprise/center mappings without conferring approval."""
    results = []
    for row in _rows(content, GITHUB_FIELDS):
        try:
            center_id = UUID(_text(row["cost_center_id"], "cost_center_id"))
        except ValueError:
            raise ValueError("cost_center_id must be a UUID") from None
        dates = []
        for name in ("effective_from", "effective_to"):
            value = _text(row[name], name)
            try:
                parsed = date.fromisoformat(value)
            except ValueError:
                raise ValueError("mapping dates must use YYYY-MM-DD") from None
            if parsed.isoformat() != value:
                raise ValueError("mapping dates must use YYYY-MM-DD")
            dates.append(parsed)
        results.append(
            GitHubCostCenterAssignment(
                enterprise=_text(row["enterprise"], "enterprise"),
                cost_center_id=center_id,
                reporting_center_key=_text(row["reporting_center_key"], "reporting_center_key"),
                effective_from=dates[0],
                effective_to=dates[1],
                priority=_priority(row["priority"]),
                rule_id=_text(row["rule_id"], "rule_id"),
                approved=False,
            )
        )
    if not results:
        raise ValueError("mapping CSV must contain at least one proposal")
    return tuple(results)
