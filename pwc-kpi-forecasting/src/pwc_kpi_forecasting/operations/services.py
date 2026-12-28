"""Clients of the services outside Fabric: Entra tokens, the email service and the LLM."""

import base64
import json
import re
import urllib.error
import urllib.request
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
    ) -> Literal["submitted", "failed", "running", "missing", "unavailable"]:
        answer = call(
            "GET",
            f"{self.endpoint}/emails/operations/{operation_id}?api-version={EMAIL_API}",
            self.get_token(EMAIL_AUDIENCE),
            timeout=5,
        )
        if answer.status == 404:
            return "missing"
        if answer.status != 200:
            return "unavailable"
        return {
            "Succeeded": "submitted",
            "Failed": "failed",
            "Canceled": "failed",
        }.get(str(answer.content.get("status")), "running")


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
