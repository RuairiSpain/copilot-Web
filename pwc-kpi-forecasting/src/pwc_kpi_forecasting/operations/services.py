"""Clients of the services outside Fabric: Entra tokens, the email service and the LLM."""

import base64
import binascii
import json
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from pwc_kpi_forecasting.environment import NotebookSettings
from pwc_kpi_forecasting.notifications import RenderedEmail

ARM_AUDIENCE = "https://management.azure.com/.default"
EMAIL_AUDIENCE = "https://communication.azure.com/.default"
EMAIL_API = "2025-09-01"
STORAGE_AUDIENCE = "https://storage.azure.com/.default"
OPENAI_AUDIENCE = "https://cognitiveservices.azure.com/.default"
OPENAI_API = "2024-10-21"
MAXIMUM_CONTEXT = 500

GetToken = Callable[[str], str]


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    # A redirect would send the token to another address.
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirects)


@dataclass(frozen=True)
class Response:
    # Zero means that no answer arrived, so the outcome is unknown.
    status: int
    content: Mapping[str, Any]
    retry_after: int | None = None


def call(
    method: str,
    url: str,
    token: str,
    *,
    body: Mapping[str, Any] | None = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = 30,
) -> Response:
    request = urllib.request.Request(
        url,
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            **(headers or {}),
        },
    )
    try:
        with _OPENER.open(request, timeout=timeout) as answer:
            status, raw, wait = answer.status, answer.read(1_000_000), ""
    except urllib.error.HTTPError as error:
        status, raw, wait = error.code, b"", error.headers.get("Retry-After", "")
    except OSError:
        return Response(0, {})
    try:
        content = json.loads(raw or b"{}")
    except ValueError:
        content = {}
    return Response(
        status,
        content if isinstance(content, dict) else {},
        int(wait) if wait.isdigit() else None,
    )


def notebook_tokens(settings: NotebookSettings, notebookutils: Any) -> GetToken:
    """Sign in as the notebook application with its certificate from the private vault.

    Only the identity that runs the pipelines can read the certificate, so an editor who
    runs a notebook by hand gets none of these tokens.
    """
    fabric = settings.fabric
    if not (fabric.app_client_id and fabric.key_vault_url and fabric.certificate_name):
        raise ValueError("The notebook application is not configured")
    from azure.identity import CertificateCredential

    secret = notebookutils.credentials.getSecret(fabric.key_vault_url, fabric.certificate_name)
    credential = CertificateCredential(
        tenant_id=str(settings.azure.tenant_id),
        client_id=str(fabric.app_client_id),
        certificate_data=base64.b64decode(secret),
    )
    return lambda scope: credential.get_token(scope).token


@dataclass(frozen=True)
class SendResult:
    kind: Literal["accepted", "throttled", "denied", "rejected", "unknown"]
    code: str
    retry_after: int | None = None


class EmailClient:
    def __init__(self, endpoint: str, sender: str, get_token: GetToken) -> None:
        self.endpoint = endpoint.rstrip("/")
        self.sender = sender
        self.get_token = get_token

    def send(self, operation_id: UUID, address: str, email: RenderedEmail) -> SendResult:
        answer = call(
            "POST",
            f"{self.endpoint}/emails:send?api-version={EMAIL_API}",
            self.get_token(EMAIL_AUDIENCE),
            body={
                "senderAddress": self.sender,
                "recipients": {"to": [{"address": address}]},
                "content": {
                    "subject": email.subject,
                    "plainText": email.text_body,
                    "html": email.html_body,
                },
                "userEngagementTrackingDisabled": True,
            },
            headers={"Operation-Id": str(operation_id)},
        )
        code = f"http_{answer.status}"
        if answer.status in (200, 202):
            return SendResult("accepted", code)
        if answer.status == 429:
            return SendResult("throttled", code, answer.retry_after)
        if answer.status in (401, 403):
            return SendResult("denied", code)
        if 300 <= answer.status < 500 and answer.status != 408:
            return SendResult("rejected", code)
        # A gateway error or a lost answer does not show that the email was not sent.
        return SendResult("unknown", code)

    def status(
        self, operation_id: UUID
    ) -> Literal["delivered", "failed", "running", "missing", "unavailable"]:
        answer = call(
            "GET",
            f"{self.endpoint}/emails/operations/{operation_id}?api-version={EMAIL_API}",
            self.get_token(EMAIL_AUDIENCE),
        )
        if answer.status == 404:
            return "missing"
        if answer.status != 200:
            return "unavailable"
        return {
            "Succeeded": "running",
            "Failed": "failed",
            "Canceled": "failed",
        }.get(str(answer.content.get("status")), "running")


@dataclass(frozen=True)
class DeliveryReport:
    message_id: UUID
    recipient: str
    status: str
    queue_message_id: str
    pop_receipt: str


def parse_delivery_report(text: str) -> DeliveryReport | None:
    """Parse an Event Grid delivery report without promoting Succeeded to delivery."""
    try:
        envelope = json.loads(text)
    except ValueError:
        try:
            envelope = json.loads(base64.b64decode(text, validate=True).decode("utf-8"))
        except (ValueError, binascii.Error, UnicodeDecodeError):
            return None
    if envelope.get("eventType") != "Microsoft.Communication.EmailDeliveryReportReceived":
        return None
    data = envelope.get("data")
    if not isinstance(data, dict):
        return None
    try:
        message_id = UUID(str(data["messageId"]))
        recipient = str(data["recipient"])
        status = str(data["status"])
    except (KeyError, TypeError, ValueError):
        return None
    return DeliveryReport(
        message_id=message_id,
        recipient=recipient,
        status=status,
        queue_message_id="",
        pop_receipt="",
    )


class DeliveryReportQueue:
    """Receive and delete ACS delivery reports through an Azure Storage queue."""

    def __init__(self, queue_url: str, get_token: GetToken) -> None:
        self.queue_url = queue_url.rstrip("/")
        self.get_token = get_token

    def receive(self) -> list[DeliveryReport]:
        url = (
            f"{self.queue_url}/messages?"
            "numofmessages=32&visibilitytimeout=300&api-version=2024-11-04"
        )
        request = urllib.request.Request(
            url,
            method="GET",
            headers={
                "Authorization": f"Bearer {self.get_token(STORAGE_AUDIENCE)}",
                "x-ms-version": "2024-11-04",
            },
        )
        try:
            with _OPENER.open(request, timeout=30) as answer:
                raw = answer.read(2_000_000)
        except (OSError, urllib.error.HTTPError):
            return []
        try:
            root = ElementTree.fromstring(raw)
        except ElementTree.ParseError:
            return []
        reports = []
        for message in root.findall("QueueMessage"):
            queue_id = message.findtext("MessageId", "")
            pop_receipt = message.findtext("PopReceipt", "")
            text = message.findtext("MessageText", "")
            report = parse_delivery_report(text)
            if report is not None:
                reports.append(
                    DeliveryReport(
                        message_id=report.message_id,
                        recipient=report.recipient,
                        status=report.status,
                        queue_message_id=queue_id,
                        pop_receipt=pop_receipt,
                    )
                )
        return reports

    def delete(self, report: DeliveryReport) -> bool:
        receipt = urllib.parse.quote(report.pop_receipt, safe="")
        message_id = urllib.parse.quote(report.queue_message_id, safe="")
        url = f"{self.queue_url}/messages/{message_id}?popreceipt={receipt}&api-version=2024-11-04"
        request = urllib.request.Request(
            url,
            method="DELETE",
            headers={
                "Authorization": f"Bearer {self.get_token(STORAGE_AUDIENCE)}",
                "x-ms-version": "2024-11-04",
            },
        )
        try:
            with _OPENER.open(request, timeout=30) as answer:
                return 200 <= answer.status < 300
        except (OSError, urllib.error.HTTPError):
            return False


@dataclass(frozen=True)
class AnomalyFacts:
    """All that the language model learns: no names, amounts, addresses or identifiers."""

    kpi: str
    level: str
    month: str
    direction: str
    percentage: str
    children: int
    children_same_direction: int
    largest_share: str | None

    @classmethod
    def build(
        cls,
        *,
        kpi: str,
        level: str,
        month: str,
        delta: Decimal,
        percentage: Decimal | None,
        child_deltas: Sequence[float],
        additive: bool,
    ) -> "AnomalyFacts":
        same = [value for value in child_deltas if value != 0 and (value > 0) == (delta > 0)]
        share = None
        if additive and same:
            share = f"{max(map(abs, same)) / sum(map(abs, same)) * 100:.0f}%"
        return cls(
            kpi=kpi,
            level={"L1": "firm", "L2": "line of service", "L3": "profit centre"}.get(
                level, "customer"
            ),
            month=month,
            direction="above" if delta > 0 else "below",
            percentage="not defined" if percentage is None else f"{abs(percentage):.0f}%",
            children=len(child_deltas),
            children_same_direction=len(same),
            largest_share=share,
        )

    def describe(self) -> str:
        text = (
            f"KPI: {self.kpi}. Level: {self.level}. Month: {self.month}. The actual was "
            f"{self.percentage} {self.direction} the forecast."
        )
        if self.children:
            text += (
                f" Units one level lower: {self.children}, of which "
                f"{self.children_same_direction} moved in the same direction."
            )
        if self.largest_share:
            text += f" The largest one explains {self.largest_share} of that movement."
        return text


INSTRUCTIONS = (
    "You write one short paragraph for a finance manager about a KPI that differs from its "
    "forecast. Use at most three plain sentences. Say what the difference means and whether it "
    "is broad or concentrated in one unit. Use only the facts given. Never state a cause as "
    "certain, never add numbers, names, links or formatting."
)
_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")
_UNSAFE = re.compile(r"[<>\[\]{}|*`#\\]|https?:|www\.|@", re.IGNORECASE)


def accept_context(text: object, facts: str) -> str | None:
    """Refuse text that a financial email must not carry, instead of repairing it."""
    if not isinstance(text, str):
        return None
    text = " ".join(text.split())
    if not text or len(text) > MAXIMUM_CONTEXT or not text.isprintable() or _UNSAFE.search(text):
        return None
    if not set(_NUMBER.findall(text)) <= set(_NUMBER.findall(facts)):
        return None
    return text


class Explainer:
    def __init__(self, endpoint: str, deployment: str, timeout: float, get_token: GetToken):
        self.url = (
            f"{endpoint.rstrip('/')}/openai/deployments/{deployment}/chat/completions"
            f"?api-version={OPENAI_API}"
        )
        self.timeout = timeout
        self.get_token = get_token

    def __call__(self, facts: AnomalyFacts) -> str | None:
        """Return None when there is no usable text: the email then keeps the plain facts."""
        description = facts.describe()
        answer = call(
            "POST",
            self.url,
            self.get_token(OPENAI_AUDIENCE),
            body={
                "messages": [
                    {"role": "system", "content": INSTRUCTIONS},
                    {"role": "user", "content": description},
                ],
                "max_completion_tokens": 1000,
            },
            timeout=self.timeout,
        )
        try:
            choice = answer.content["choices"][0]
            if choice["finish_reason"] != "stop":
                return None
            return accept_context(choice["message"]["content"], description)
        except (KeyError, IndexError, TypeError):
            return None
