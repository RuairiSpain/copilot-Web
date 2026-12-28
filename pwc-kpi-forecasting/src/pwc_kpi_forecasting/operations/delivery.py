"""Send the queued emails, with retries, and move the hopeless ones to the dead letters."""

import html
import logging
import time
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta
from decimal import Decimal
from itertools import zip_longest
from random import Random
from uuid import UUID, uuid4

from pwc_kpi_forecasting.contracts import Threshold, compare_values, utc_now
from pwc_kpi_forecasting.environment import NotificationSettings
from pwc_kpi_forecasting.notifications import (
    DeliveryState,
    NotificationIntent,
    Recipient,
    RenderedEmail,
    render_email,
    should_alert_dlq,
)
from pwc_kpi_forecasting.operations.detection import to_decimal
from pwc_kpi_forecasting.operations.services import (
    AnomalyFacts,
    EmailClient,
    Explainer,
)
from pwc_kpi_forecasting.operations.store import Message, Store, StoreConflict
from pwc_kpi_forecasting.schema import ADDITIVE_KPIS

LOGGER = logging.getLogger(__name__)
LEASE_SECONDS = 600
# The provider may register an operation shortly after it lost the answer.
UNKNOWN_GRACE = timedelta(seconds=60)
UNKNOWN_LIMIT = timedelta(hours=6)
SUBMISSION_CONFIRMATION_LIMIT = timedelta(hours=24)
QUEUE_LIMIT = timedelta(hours=24)
POLL_LIMIT = 10
POLL_REQUEST_SECONDS = 5
ESCALATION_BATCH = 1000
UNTICKETED_BATCH = 1000

Clock = Callable[[], datetime]


class DeliveryError(RuntimeError):
    """Emails cannot be sent, and the run must fail so that operators notice."""


def require_delivery_settings(policy: NotificationSettings) -> None:
    for name in (
        "email_endpoint",
        "sender_address",
        "dashboard_base_url",
        "allowed_recipient_domains",
        "admin_recipients",
        "dlq_count_threshold",
        "dlq_oldest_age_minutes",
    ):
        if getattr(policy, name) in (None, "", []):
            raise ValueError(f"notifications.{name} is required to send email")


def _render(message: Message, policy: NotificationSettings, context: str | None) -> RenderedEmail:
    if not message.subscribed:
        raise PermissionError("The subscription was removed")
    intent = NotificationIntent(
        notification_id=message.notification_id,
        subscriber_id=message.user_id,
        anomaly_id=message.anomaly_id,
        node_id=message.node_id,
        kpi=message.kpi,
        alert_type="actual_vs_forecast",
        origin=message.forecast_origin,
        comparison=compare_values(
            to_decimal(message.kpi, message.actual),
            to_decimal(message.kpi, message.expected),
            Threshold(value=message.threshold_percent, direction=message.direction),
        ),
        template_version="v1",
    )
    recipient = Recipient(
        subject_id=message.user_id,
        email=message.email,
        active=message.active,
        # The address comes from Entra ID, and an administrator activated the person.
        verified=message.active,
    )
    allowed = {(message.node_id, message.kpi)} if message.permitted else set()
    return render_email(
        intent,
        recipient,
        allowed,
        policy,
        context=" ".join(filter(None, [context, message.explanation])),
        details={
            "Month": f"{message.month_start:%B %Y}",
            "Your alert": message.description,
            "Your threshold": f"{message.threshold_percent.normalize():f}% ({message.direction})",
        },
    )


class Courier:
    def __init__(
        self,
        store: Store,
        policy: NotificationSettings,
        email: EmailClient,
        explainer: Explainer | None,
        *,
        actor: str,
        budget_seconds: float,
        now: Clock = utc_now,
        sleep: Callable[[float], None] = time.sleep,
        random: Random | None = None,
    ) -> None:
        require_delivery_settings(policy)
        self.store = store
        self.policy = policy
        self.email = email
        self.explainer = explainer
        self.actor = actor
        self.now = now
        self.sleep = sleep
        self.random = random
        self.deadline = now() + timedelta(seconds=budget_seconds)
        self.counts: Counter[str] = Counter()
        self._reported_unconfirmed: set[UUID] = set()

    def run(self) -> dict[str, int]:
        """Work until the queue is empty or the time is used; the next run continues."""
        self.store.expire_leases(now=self.now(), actor=self.actor)
        try:
            self.confirm()
            self._send_queued()
            self.confirm()
        finally:
            self.alert_administrators()
        oldest = self.store.oldest_queued()
        if oldest and self.now() - oldest > QUEUE_LIMIT:
            raise DeliveryError("Emails have waited for more than a day")
        return dict(self.counts)

    def _send_queued(self) -> None:
        while self.now() < self.deadline:
            message = self.store.claim(
                now=self.now(), lease_seconds=LEASE_SECONDS, actor=self.actor
            )
            if message:
                self._deliver(message)
                continue
            due = self.store.next_due()
            if due is None or due > self.deadline:
                return
            self.sleep(max((due - self.now()).total_seconds(), 1.0))

    def _finish(self, message: Message, *states: DeliveryState, **details: object) -> None:
        self.store.move(message, *states, now=self.now(), actor=self.actor, **details)
        self.counts[str(states[-1])] += 1
        LOGGER.info(
            "Notification moved",
            extra={
                "event_code": f"notification_{states[-1]}",
                "notification_id": str(message.notification_id),
                "operation_id": str(message.operation_id),
            },
        )

    def _context(self, message: Message) -> str | None:
        """The LLM text of an anomaly is written once and shared by its recipients."""
        if message.context or not self.explainer:
            return message.context
        if self.policy.email_template_mode != "financial_table":
            return None
        level, deltas = self.store.child_deltas(message.node_id, message.kpi, message.month_start)
        actual, expected = Decimal(repr(message.actual)), Decimal(repr(message.expected))
        delta = actual - expected
        context = self.explainer(
            AnomalyFacts.build(
                kpi=message.kpi,
                level=level,
                month=f"{message.month_start:%B %Y}",
                delta=delta,
                percentage=delta / abs(expected) * 100 if expected else None,
                child_deltas=deltas,
                additive=message.kpi in ADDITIVE_KPIS,
            )
        )
        if context:
            self.store.set_context(message.anomaly_id, context)
        else:
            self.counts["without_llm_text"] += 1
        return context

    def _deliver(self, message: Message) -> None:
        state = DeliveryState
        if message.superseded:
            # The actual was restated: this email would report a wrong figure.
            return self._finish(message, state.PROCESSING, state.SUPPRESSED, reason="superseded")
        try:
            # Render before calling the LLM, so that a refused email costs nothing.
            _render(message, self.policy, None)
            try:
                context = self._context(message)
            except Exception:
                # The text is a courtesy; its absence must not hold back an alert.
                self.counts["without_llm_text"] += 1
                context = None
            email = _render(message, self.policy, context)
        except PermissionError:
            return self._finish(
                message, state.PROCESSING, state.SUPPRESSED, reason="not_authorised"
            )
        except ValueError:
            return self._finish(
                message,
                state.PROCESSING,
                state.PERMANENT_FAILURE,
                state.DEAD_LETTERED,
                reason="invalid_message",
            )
        result = self.email.send(message.operation_id, message.email, email)
        now = self.now()
        if result.kind == "accepted":
            self._finish(message, state.PROCESSING, state.ACCEPTED)
        elif result.kind == "unknown":
            self._finish(message, state.PROCESSING, state.UNKNOWN, reason=result.code)
        elif result.kind == "rejected":
            self._finish(
                message,
                state.PROCESSING,
                state.PERMANENT_FAILURE,
                state.DEAD_LETTERED,
                reason=result.code,
            )
        else:
            # Neither a shared rate limit nor a missing permission is the fault of this email.
            wait = timedelta(seconds=result.retry_after or 60)
            self._finish(
                message,
                state.PROCESSING,
                state.TRANSIENT_FAILURE,
                state.QUEUED,
                reason=result.code,
                retry_at=now + wait,
                refund_attempt=True,
            )
            if result.kind == "denied":
                raise DeliveryError("The email service refused the application")
            if now + wait >= self.deadline:
                self.deadline = now
            else:
                self.sleep(wait.total_seconds())

    def confirm(self) -> None:
        """Ask the provider about every submission whose end is not known."""
        state = DeliveryState
        now = self.now()
        poll_deadline = min(
            self.deadline,
            now + min((self.deadline - now) / 2, timedelta(seconds=50)),
        )
        polls = 0

        def can_poll() -> bool:
            return (
                polls < POLL_LIMIT
                and self.now() + timedelta(seconds=POLL_REQUEST_SECONDS) <= poll_deadline
            )

        def report_unconfirmed(message: Message) -> None:
            identifier = message.notification_id
            if identifier in self._reported_unconfirmed:
                return
            self._reported_unconfirmed.add(identifier)
            self.counts["unconfirmed_submission"] += 1
            LOGGER.warning(
                "Submission delivery remains unconfirmed",
                extra={
                    "event_code": "recipient_delivery_unconfirmed",
                    "notification_id": str(identifier),
                    "operation_id": str(message.operation_id),
                },
            )

        def finish_if_current(message: Message, *states: DeliveryState, **details: object) -> bool:
            try:
                self._finish(message, *states, **details)
                return True
            except StoreConflict:
                # A concurrent weekly/hourly worker changed this notification first.
                return False

        def poll_unknown(message: Message, status: str) -> None:
            if status == "missing":
                finish_if_current(
                    message,
                    state.UNKNOWN,
                    state.RECONCILIATION_REQUIRED,
                    reason="provider_operation_missing",
                )
            elif status == "failed":
                finish_if_current(
                    message, state.UNKNOWN, state.DEAD_LETTERED, reason="provider_reported_failure"
                )
            elif status == "submitted":
                finish_if_current(message, state.UNKNOWN, state.SUBMITTED)
            elif status == "running":
                if now - message.updated_at > UNKNOWN_LIMIT:
                    finish_if_current(
                        message,
                        state.UNKNOWN,
                        state.RECONCILIATION_REQUIRED,
                        reason="ambiguous_submission_age",
                    )
                else:
                    report_unconfirmed(message)
            elif status == "unavailable":
                if now - message.updated_at > UNKNOWN_LIMIT:
                    finish_if_current(
                        message,
                        state.UNKNOWN,
                        state.RECONCILIATION_REQUIRED,
                        reason="provider_status_unavailable",
                    )
                else:
                    report_unconfirmed(message)

        def poll_accepted(message: Message, status: str) -> None:
            if status == "failed":
                finish_if_current(
                    message,
                    state.ACCEPTED,
                    state.PERMANENT_FAILURE,
                    state.DEAD_LETTERED,
                    reason="provider_reported_failure",
                )
            elif status == "submitted":
                finish_if_current(message, state.ACCEPTED, state.SUBMITTED)
            elif status in {"running", "missing", "unavailable"}:
                if now - message.updated_at > SUBMISSION_CONFIRMATION_LIMIT:
                    finish_if_current(
                        message,
                        state.ACCEPTED,
                        state.RECONCILIATION_REQUIRED,
                        reason="provider_status_unconfirmed",
                    )
                else:
                    report_unconfirmed(message)

        self.store.assign_missing_poll_orders(UNTICKETED_BATCH)
        unknown = self.store.in_state(
            state.UNKNOWN, updated_before=now - UNKNOWN_GRACE, limit=POLL_LIMIT, poll_order=True
        )
        accepted = self.store.in_state(
            state.ACCEPTED, updated_before=now, limit=POLL_LIMIT, poll_order=True
        )
        if self.store.poll_first() == state.ACCEPTED:
            groups = ((state.ACCEPTED, accepted), (state.UNKNOWN, unknown))
        else:
            groups = ((state.UNKNOWN, unknown), (state.ACCEPTED, accepted))
        for pair in zip_longest(groups[0][1], groups[1][1]):
            for (current, _), message in zip(groups, pair, strict=True):
                if message is None:
                    continue
                if not can_poll():
                    break
                if not self.store.record_poll(message, current):
                    continue
                polls += 1
                status = self.email.status(message.operation_id)
                if current == state.UNKNOWN:
                    poll_unknown(message, status)
                else:
                    poll_accepted(message, status)
            if not can_poll():
                break
        escalated = self.store.escalate_submitted(
            before=now - SUBMISSION_CONFIRMATION_LIMIT,
            now=self.now(),
            actor=self.actor,
            limit=ESCALATION_BATCH,
        )
        if escalated:
            self.counts[str(state.RECONCILIATION_REQUIRED)] += escalated
        for message in self.store.in_state(state.SUBMITTED, updated_before=now, limit=POLL_LIMIT):
            report_unconfirmed(message)

    def alert_administrators(self) -> bool:
        """Email the administrators about a backlog, at most once in each cooldown."""
        now = self.now()
        count, oldest = self.store.unresolved_delivery_backlog(
            submitted_before=now - SUBMISSION_CONFIRMATION_LIMIT
        )
        minutes = int((now - oldest).total_seconds() // 60) if oldest else 0
        if not should_alert_dlq(count, Decimal(max(minutes, 0)), self.policy):
            return False
        last = self.store.last_admin_alert()
        if last and now - last < timedelta(hours=max(self.policy.cooldown_hours, 1)):
            return False
        email = render_admin_alert(count, minutes, self.policy)
        reached = [
            self.email.send(uuid4(), address, email).kind == "accepted"
            for address in self.policy.admin_recipients
        ]
        if not any(reached):
            raise DeliveryError("The dead-letter alert could not be sent")
        self.store.record_admin_alert(now=now, count=count, oldest_minutes=max(minutes, 0))
        self.counts["admin_alert"] += 1
        return True


def render_failure_report(
    environment: str, pipeline: str, step: str, pipeline_run: str
) -> RenderedEmail:
    text = (
        f"The step '{step}' of the Fabric pipeline {pipeline} failed in {environment}. "
        f"The last good forecasts stay available. Open run {pipeline_run} in the Fabric "
        "monitoring hub, correct the cause and start the pipeline again."
    )
    return RenderedEmail(
        subject=f"KPI {environment}: {pipeline} failed",
        text_body=text,
        html_body=f"<p>{html.escape(text)}</p>",
        template_mode="admin",
    )


def render_admin_alert(count: int, minutes: int, policy: NotificationSettings) -> RenderedEmail:
    """Counts only: the administrators may have no access to the KPIs themselves."""
    link = f"{policy.dashboard_base_url.rstrip('/')}/dead-letters"
    text = (
        f"{count} KPI notifications are dead-lettered or have unconfirmed delivery. "
        f"The oldest has waited {minutes} "
        f"minutes. Inspect the backlog here: {link}. Aged accepted or submitted operations "
        "may not be listed individually until escalated. Unconfirmed submissions cannot "
        "currently be resolved or safely retried."
    )
    return RenderedEmail(
        subject=f"KPI notifications: {count} need attention",
        text_body=text,
        html_body=f"<p>{html.escape(text)}</p>",
        template_mode="admin",
    )
