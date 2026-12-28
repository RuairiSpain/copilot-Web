"""Tests against a real SQL Server, with the permissions of the notebooks."""

import json
from datetime import timedelta
from random import Random
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest
from operations_data import CLOSED, NOW, notebook_settings
from test_operations import THRESHOLDS, detection_frames

from pwc_kpi_forecasting.environment import NotificationSettings
from pwc_kpi_forecasting.notifications import DeliveryState
from pwc_kpi_forecasting.operations.delivery import Courier, DeliveryError
from pwc_kpi_forecasting.operations.detection import detect
from pwc_kpi_forecasting.operations.jobs import ForecastOverdue, Jobs
from pwc_kpi_forecasting.operations.services import SendResult
from pwc_kpi_forecasting.operations.store import Store, StoreConflict

POLICY = NotificationSettings(
    email_template_mode="financial_table",
    financial_email_approved=True,
    sender_address="kpi@example.com",
    email_endpoint="https://mail.example.com",
    dashboard_base_url="https://portal.example.com",
    allowed_recipient_domains=["example.com"],
    admin_recipients=["admin@example.com"],
    max_attempts=2,
    dlq_count_threshold=0,
    dlq_oldest_age_minutes=60,
    cooldown_hours=24,
)


class World:
    """One detected anomaly at a profit centre, and a clock that only sleeping moves."""

    def __init__(self, connect):
        self.connect = connect
        self.admin = Store(connect())
        self.store = Store(connect("kpi_job"))
        self.now = NOW
        self.sent = []
        self.answers = []
        self.statuses = {}
        self.events, self.matches, self.points, self.hierarchy, self.leaf = detection_frames()
        self.parent = self.hierarchy.set_index("node_id")["parent_node_id"][self.leaf]
        self.publish()

    def publish(self, points=None):
        points = self.points if points is None else points
        projections = points.drop_duplicates(["node_id", "kpi"])[["node_id", "kpi"]].assign(
            fiscal_year=2027,
            ytd_actual=1.0,
            remaining_forecast=2.0,
            projected_fy_actual=3.0,
            annual_budget=None,
            projected_variance=None,
        )
        self.store.publish(
            hierarchy=self.hierarchy,
            points=points,
            projections=projections,
            load_id="load-1",
            run_id="run-1",
            closed_month=CLOSED,
            model_version="kpi:1",
            now=self.now,
        )

    def person(self, node=None, *, email=None, active=True, scope=None, threshold=5):
        user = str(uuid4())
        role = f"role-{user}"
        node = node or self.parent
        with self.admin.transaction() as cursor:
            cursor.execute(
                "INSERT kpi.app_user (user_id, display_name, email, active) VALUES (?, ?, ?, ?)",
                (user, "Person", email or f"{user}@example.com", active),
            )
            cursor.execute("INSERT kpi.access_role VALUES (?)", (role,))
            cursor.execute(
                "INSERT kpi.access_role_scope VALUES (?, ?, ?)", (role, scope or node, "*")
            )
            cursor.execute("INSERT kpi.access_role_member VALUES (?, ?)", (role, user))
            cursor.execute(
                """
                INSERT kpi.subscription (subscription_id, user_id, node_id, kpi, description,
                    threshold_percent, direction) VALUES (?, ?, ?, 'Billings', 'Mine', ?, 'either')
                """,
                (str(uuid4()), user, node, threshold),
            )
        return user

    def detect(self, load_id="load-1", events=None, matches=None):
        result = detect(
            self.events if events is None else events,
            self.matches if matches is None else matches,
            self.points,
            self.hierarchy,
            thresholds=THRESHOLDS,
            subscriptions=self.store.subscriptions(),
        )
        counts = self.store.record_detection(
            result, load_id=load_id, now=self.now, cooldown_hours=POLICY.cooldown_hours
        )
        return result, counts

    # The email client that the courier uses.
    def send(self, operation_id, address, email):
        self.sent.append((operation_id, address, email))
        return self.answers.pop(0) if self.answers else SendResult("accepted", "http_202")

    def status(self, operation_id):
        return self.statuses.get(operation_id, "submitted")

    def sleep(self, seconds):
        assert seconds > 0
        self.now += timedelta(seconds=seconds)

    def courier(self, explainer=None, budget=600, policy=POLICY):
        return Courier(
            self.store,
            policy,
            self,
            explainer,
            actor="notebook",
            budget_seconds=budget,
            now=lambda: self.now,
            sleep=self.sleep,
            random=Random(1),
        )

    def states(self):
        return sorted(row[0] for row in self.admin.query("SELECT state FROM kpi.notification"))

    def log(self):
        rows = self.admin.query("SELECT new_state FROM kpi.notification_log ORDER BY log_id")
        return [row[0] for row in rows]


@pytest.fixture
def world(database):
    return World(database)


def test_schema_adds_poll_rotation_to_existing_outbox(world):
    world.person()
    world.detect()
    with world.admin.transaction() as cursor:
        cursor.execute("ALTER TABLE kpi.notification DROP COLUMN status_poll_order")
        cursor.execute("DROP TABLE kpi.notification_poll_turn")
    world.admin.apply_schema()
    world.admin.apply_schema()
    assert world.admin.query("SELECT COUNT(*) FROM kpi.notification")[0][0] == 1
    assert world.store.poll_first() == DeliveryState.UNKNOWN


def test_publication_replaces_only_what_the_portal_shows(world):
    count = world.admin.query("SELECT COUNT(*) FROM kpi.series_point")[0][0]
    assert count == len(world.points)
    paths = world.admin.query("SELECT COUNT(*) FROM kpi.node_path")[0][0]
    levels = world.hierarchy["level"].str[1].astype(int)
    assert paths == levels.sum()
    world.publish(world.points.iloc[:10])
    assert world.admin.query("SELECT COUNT(*) FROM kpi.series_point")[0][0] == 10
    assert world.store.published_load() == "load-1"
    stored = world.admin.query(
        "SELECT actual FROM kpi.series_point WHERE node_id = ? AND kpi = ? AND month_start = ?",
        world.points.iloc[0]["node_id"],
        world.points.iloc[0]["kpi"],
        world.points.iloc[0]["month_start"].date(),
    )[0][0]
    assert stored == world.points.iloc[0]["actual"]


def test_detection_is_recorded_once(world):
    world.person()
    result, counts = world.detect()
    assert counts == (1, 0) and world.store.detected_loads() == {"load-1"}
    before = world.admin.query("SELECT COUNT(*) FROM kpi.anomaly")[0][0]
    assert before == len(result.anomalies)
    with pytest.raises(Exception, match="PRIMARY KEY|duplicate|Violation"):
        world.detect()
    assert world.admin.query("SELECT COUNT(*) FROM kpi.anomaly")[0][0] == before
    assert world.states() == ["queued"]


def test_a_restated_actual_replaces_the_alert_and_respects_the_cooldown(world):
    world.person()
    world.detect()
    events = world.events.assign(
        event_id=[str(uuid4()) for _ in world.events.index],
        available_at=pd.Timestamp(world.now),
    )
    matches = world.matches.drop(columns="event_id").merge(events[["node_id", "kpi", "event_id"]])
    _, counts = world.detect("load-2", events, matches)
    assert counts == (0, 1)
    open_anomalies = world.admin.query(
        "SELECT DISTINCT load_id FROM kpi.anomaly WHERE superseded_at IS NULL"
    )
    assert [row[0] for row in open_anomalies] == ["load-2"]
    world.courier().run()
    # The first figure is wrong now, and the second falls within the quiet period.
    assert world.sent == [] and world.states() == ["suppressed", "suppressed"]


def test_email_is_submitted_with_table_and_shared_text(world):
    world.person()
    world.person()
    world.detect()
    facts = []

    def explainer(value):
        facts.append(value)
        return "One unit explains most of it."

    counts = world.courier(explainer).run()
    assert counts == {"accepted": 2, "submitted": 2, "unconfirmed_submission": 2}
    assert len(facts) == 1 and facts[0].level == "profit centre" and facts[0].children == 2
    email = world.sent[0][2]
    assert "One unit explains most of it." in email.text_body and "<table>" in email.html_body
    assert "Your threshold: 5% (either)" in email.text_body and "Mine" in email.html_body
    assert world.log().count("submitted") == 2
    assert world.courier(explainer).run() == {"unconfirmed_submission": 2}


def test_a_broken_language_model_does_not_stop_the_alert(world):
    world.person()
    world.detect()

    def explainer(value):
        raise RuntimeError("no model")

    counts = world.courier(explainer).run()
    assert counts == {
        "without_llm_text": 1,
        "accepted": 1,
        "submitted": 1,
        "unconfirmed_submission": 1,
    }
    assert world.parent in world.sent[0][2].text_body


def test_permission_is_checked_again_when_sending(world):
    moved, left, foreign = world.person(), world.person(), world.person(email="a@other.com")
    world.person()
    world.detect()
    with world.admin.transaction() as cursor:
        cursor.execute("DELETE kpi.access_role_member WHERE user_id = ?", (moved,))
        cursor.execute("UPDATE kpi.app_user SET active = 0 WHERE user_id = ?", (left,))
    counts = world.courier().run()
    assert counts == {
        "suppressed": 3,
        "accepted": 1,
        "submitted": 1,
        "unconfirmed_submission": 1,
    }
    assert len(world.sent) == 1 and world.sent[0][1] != "a@other.com"
    assert foreign


def test_missing_unknown_operation_is_not_resent(world):
    world.person()
    world.detect()
    world.answers = [SendResult("unknown", "http_0")]
    world.courier().run()
    assert world.states() == ["provider_submission_unknown"] and len(world.sent) == 1
    first = world.sent[0][0]
    world.statuses[first] = "unavailable"
    world.now += timedelta(minutes=5)
    world.courier().run()
    assert len(world.sent) == 1
    world.statuses[first] = "missing"
    world.now += timedelta(minutes=5)
    world.courier().run()
    assert world.states() == ["reconciliation_required"]
    world.now += timedelta(minutes=5)
    world.courier().run()
    assert world.states() == ["reconciliation_required"]
    assert sum(address != "admin@example.com" for _, address, _ in world.sent) == 1


def test_aged_ambiguous_submission_is_escalated_without_resend(world):
    world.person()
    world.detect()
    result = world.courier().run()
    assert result["submitted"] == 1
    assert len(world.sent) == 1


def test_polling_rotates_unknown_and_accepted_across_passes(world):
    for _ in range(17):
        world.person()
    world.detect()
    ids = [row[0] for row in world.admin.query("SELECT notification_id FROM kpi.notification")]
    with world.admin.transaction() as cursor:
        for index, identifier in enumerate(ids):
            cursor.execute(
                """UPDATE kpi.notification SET state = ?, operation_id = NEWID(), updated_at = ?
                   WHERE notification_id = ?""",
                (
                    "provider_submission_unknown" if index < 15 else "accepted",
                    (world.now - timedelta(minutes=2)).replace(tzinfo=None),
                    str(identifier),
                ),
            )
    polled = []

    def status(operation):
        polled.append(operation)
        return "unavailable"

    world.status = status
    courier = world.courier()
    courier.confirm()
    courier.confirm()
    assert len(polled) == 20
    assert len(set(polled)) == 17
    accepted = {
        row[0]
        for row in world.admin.query(
            "SELECT operation_id FROM kpi.notification WHERE state = 'accepted'"
        )
    }
    assert {str(operation).lower() for operation in accepted}.issubset(
        {str(operation) for operation in polled}
    )


def test_one_poll_slot_alternates_states_across_courier_runs(world):
    world.person()
    world.person()
    world.detect()
    ids = [row[0] for row in world.admin.query("SELECT notification_id FROM kpi.notification")]
    with world.admin.transaction() as cursor:
        for state, identifier in zip(("provider_submission_unknown", "accepted"), ids, strict=True):
            cursor.execute(
                """UPDATE kpi.notification SET state = ?, operation_id = NEWID(), updated_at = ?
                   WHERE notification_id = ?""",
                (state, (world.now - timedelta(minutes=2)).replace(tzinfo=None), str(identifier)),
            )
    polled = []

    def slow_status(operation):
        polled.append(operation)
        world.now += timedelta(seconds=5)
        return "unavailable"

    world.status = slow_status
    world.courier(budget=10).confirm()
    world.courier(budget=10).confirm()
    assert len(polled) == len(set(polled)) == 2
    assert (
        world.admin.query(
            "SELECT COUNT(*) FROM kpi.notification WHERE status_poll_order IS NOT NULL"
        )[0][0]
        == 2
    )


def _enqueue_accepted(world, count):
    with world.admin.transaction() as cursor:
        for _ in range(count):
            cursor.execute(
                """
                INSERT kpi.notification
                    (notification_id, anomaly_id, subscription_id, user_id, description,
                     threshold_percent, direction, state, attempts, next_attempt_at, created_at,
                     queued_at, updated_at)
                SELECT TOP (1) NEWID(), anomaly_id, subscription_id, user_id, description,
                    threshold_percent, direction, 'queued', 0, ?, ?, ?, ?
                FROM kpi.notification
                """,
                (world.now.replace(tzinfo=None),) * 4,
            )
    for _ in range(count):
        message = world.store.claim(now=world.now, lease_seconds=600, actor="test")
        assert message is not None
        world.store.move(
            message, DeliveryState.PROCESSING, DeliveryState.ACCEPTED, now=world.now, actor="test"
        )


def test_legacy_unticketed_operations_are_assigned_in_bounded_batches(world):
    for _ in range(3):
        world.person()
    world.detect()
    with world.admin.transaction() as cursor:
        cursor.execute(
            """UPDATE kpi.notification SET state = 'accepted', operation_id = NEWID(),
               status_poll_order = NULL"""
        )
    world.store.assign_missing_poll_orders(1)
    ticketed = world.store.in_state(
        DeliveryState.ACCEPTED, updated_before=world.now, poll_order=True
    )
    assert len(ticketed) == 1
    world.store.assign_missing_poll_orders(1)
    assert (
        len(world.store.in_state(DeliveryState.ACCEPTED, updated_before=world.now, poll_order=True))
        == 2
    )


def test_sustained_new_accepted_operations_do_not_starve_running_operation(world):
    world.person()
    world.detect()
    polled = []

    def status(operation):
        polled.append(operation)
        return "running"

    world.status = status
    world.courier().run()
    old_operation = world.sent[0][0]
    polled.clear()
    for _ in range(4):
        _enqueue_accepted(world, 10)
        world.courier().confirm()
    assert polled.count(old_operation) >= 2


def test_incoming_accepted_tickets_do_not_steal_single_poll_turn(world):
    world.person()
    world.person()
    world.detect()
    ids = [row[0] for row in world.admin.query("SELECT notification_id FROM kpi.notification")]
    with world.admin.transaction() as cursor:
        for state, identifier in zip(("provider_submission_unknown", "accepted"), ids, strict=True):
            cursor.execute(
                """UPDATE kpi.notification SET state = ?, operation_id = NEWID(), updated_at = ?
                   WHERE notification_id = ?""",
                (state, (world.now - timedelta(minutes=2)).replace(tzinfo=None), str(identifier)),
            )
    polled = []

    def slow_status(operation):
        polled.append(operation)
        world.now += timedelta(seconds=5)
        return "unavailable"

    world.status = slow_status
    world.courier(budget=10).confirm()
    _enqueue_accepted(world, 10)
    world.courier(budget=10).confirm()
    accepted = {
        str(row[0]).lower()
        for row in world.admin.query(
            "SELECT operation_id FROM kpi.notification WHERE state = 'accepted'"
        )
    }
    assert len(polled) == 2 and str(polled[1]) in accepted


def test_aged_accepted_is_alerted_without_a_delivery_claim(world):
    for _ in range(2):
        world.person()
    world.detect()
    ids = [row[0] for row in world.admin.query("SELECT notification_id FROM kpi.notification")]
    old = world.now - timedelta(hours=25)
    with world.admin.transaction() as cursor:
        for identifier, at in zip(ids, (old, world.now), strict=True):
            cursor.execute(
                """UPDATE kpi.notification SET state = 'accepted', operation_id = NEWID(),
                   updated_at = ? WHERE notification_id = ?""",
                (at.replace(tzinfo=None), str(identifier)),
            )
    assert world.store.unresolved_delivery_backlog(
        submitted_before=world.now - timedelta(hours=24)
    ) == (1, old)
    assert world.courier().alert_administrators()
    assert world.states() == ["accepted", "accepted"]


def test_aged_submitted_are_alerted_and_escalated_in_bulk(world):
    for _ in range(25):
        world.person()
    world.detect()
    before = world.now - timedelta(hours=25)
    with world.admin.transaction() as cursor:
        cursor.execute(
            "UPDATE kpi.notification SET state = 'submitted', "
            "operation_id = NEWID(), updated_at = ?",
            (before.replace(tzinfo=None),),
        )
    assert (
        world.store.unresolved_delivery_backlog(submitted_before=world.now - timedelta(hours=24))[0]
        == 25
    )
    assert world.courier().alert_administrators()
    result = world.courier().run()
    assert result["reconciliation_required"] == 25
    assert world.store.reconciliation_backlog()[0] == 25
    assert (
        world.store.unresolved_delivery_backlog(submitted_before=world.now - timedelta(hours=24))[1]
        == before
    )
    assert (
        world.admin.query(
            "SELECT COUNT(*) FROM kpi.notification_log WHERE new_state = 'reconciliation_required'"
        )[0][0]
        == 25
    )


def test_reconciliation_backlog_is_retained_without_unsafe_resolution(world):
    user = world.person(email="original@example.com")
    world.detect()
    world.courier().run()
    world.now += timedelta(hours=25)
    world.courier().run()
    item = world.store.reconciliations(10)[0]
    assert item.operation_id == world.sent[0][0]
    with world.admin.transaction() as cursor:
        cursor.execute(
            "UPDATE kpi.app_user SET email = ? WHERE user_id = ?", ("new@example.com", user)
        )
    assert world.store.reconciliations(10)[0].recipient == "new@example.com"
    assert world.store.reconciliation_backlog()[0] == 1
    with pytest.raises(ValueError):
        from pwc_kpi_forecasting.notifications import delivery_transition

        delivery_transition(DeliveryState.RECONCILIATION_REQUIRED, DeliveryState.SUBMITTED)
    world.now += timedelta(hours=25)
    world.courier().run()
    assert world.states() == ["reconciliation_required"]
    assert sum(address != "admin@example.com" for _, address, _ in world.sent) == 1


def test_aged_unknown_status_is_escalated_without_resend(world):
    world.person()
    world.detect()
    world.answers = [SendResult("unknown", "http_0")]
    world.courier().run()
    first = world.sent[0][0]
    world.statuses[first] = "unavailable"
    world.now += timedelta(hours=7)
    result = world.courier().run()
    assert "reconciliation_required" in result
    assert world.states() == ["reconciliation_required"]
    assert sum(address != "admin@example.com" for _, address, _ in world.sent) == 1


def test_an_unknown_outcome_that_arrived_is_never_repeated(world):
    world.person()
    world.detect()
    world.answers = [SendResult("unknown", "http_504")]
    world.courier().run()
    world.now += timedelta(minutes=5)
    assert world.courier().run() == {"submitted": 1, "unconfirmed_submission": 1}
    assert len(world.sent) == 1


def test_a_dead_worker_does_not_lose_or_repeat_an_email(world):
    world.person()
    world.detect()
    message = world.store.claim(now=world.now, lease_seconds=60, actor="dies")
    assert world.store.claim(now=world.now, lease_seconds=60, actor="other") is None
    world.courier().run()
    assert world.states() == ["processing"]
    world.now += timedelta(minutes=2)
    world.statuses[message.operation_id] = "missing"
    world.courier().run()
    world.now += timedelta(minutes=2)
    world.courier().run()
    assert world.states() == ["reconciliation_required"]
    assert all(address == "admin@example.com" for _, address, _ in world.sent)
    with pytest.raises(StoreConflict):
        world.store.move(
            message,
            DeliveryState.PROCESSING,
            DeliveryState.ACCEPTED,
            now=world.now,
            actor="dies",
        )


def test_a_rate_limit_pauses_everything_and_costs_no_attempt(world):
    world.person()
    world.person()
    world.detect()
    world.answers = [SendResult("throttled", "http_429", 30)] * 3
    counts = world.courier().run()
    assert counts["queued"] == 3 and counts["submitted"] == 2
    assert counts["unconfirmed_submission"] == 2
    assert world.now - NOW >= timedelta(seconds=90)
    attempts = world.admin.query("SELECT MAX(attempts) FROM kpi.notification")[0][0]
    assert attempts == 1


def test_a_long_rate_limit_leaves_the_rest_for_the_next_run(world):
    world.person()
    world.detect()
    world.answers = [SendResult("throttled", "http_429", 3600)]
    world.courier().run()
    assert world.now == NOW and world.states() == ["queued"]
    world.now += timedelta(hours=25)
    world.answers = [SendResult("throttled", "http_429", 3600)]
    with pytest.raises(DeliveryError, match="more than a day"):
        world.courier().run()


def test_a_refused_application_fails_the_run_and_keeps_the_queue(world):
    world.person()
    world.person()
    world.detect()
    world.answers = [SendResult("denied", "http_403")]
    with pytest.raises(DeliveryError, match="refused"):
        world.courier().run()
    assert world.states() == ["queued", "queued"] and len(world.sent) == 1


def test_dead_letters_alert_once_and_can_be_retried_or_discarded(world):
    world.person()
    world.person()
    world.detect()
    world.answers = [SendResult("rejected", "http_400")] * 2
    counts = world.courier().run()
    assert counts == {"dead_lettered": 2, "admin_alert": 1}
    address, alert = world.sent[-1][1:]
    assert address == "admin@example.com" and "Billings" not in alert.text_body
    world.now += timedelta(hours=1)
    assert world.courier().run() == {}
    letters = world.store.dead_letters(10)
    assert len(letters) == 2 and letters[0].last_error == "http_400"

    def resolve(letter, target, reason="Fixed the address"):
        return world.store.resolve_dead_letters(
            [letter.notification_id], target=target, actor="ops", reason=reason, now=world.now
        )

    with pytest.raises(ValueError, match="reason"):
        resolve(letters[0], DeliveryState.DISCARDED, " ")
    assert resolve(letters[0], DeliveryState.QUEUED) == 1
    assert resolve(letters[0], DeliveryState.QUEUED) == 0
    assert resolve(letters[1], DeliveryState.DISCARDED) == 1
    world.courier().run()
    assert world.states() == ["discarded", "submitted"]
    audit = world.admin.query("SELECT action, details FROM kpi.audit_log ORDER BY log_id")
    assert [row[0] for row in audit] == ["dead_letter_retry", "dead_letter_discard"]
    assert world.parent in audit[1][1] and "2026-11" in audit[1][1]


def test_an_alert_that_cannot_be_sent_fails_the_run(world):
    world.person()
    world.detect()
    world.answers = [SendResult("rejected", "http_400"), SendResult("rejected", "http_400")]
    with pytest.raises(DeliveryError, match="could not be sent"):
        world.courier().run()
    assert world.store.last_admin_alert() is None


def test_purge_keeps_held_recent_and_unfinished_evidence(world):
    world.person()
    world.detect()
    old = pd.Timestamp.now("UTC").to_pydatetime() - timedelta(days=1, hours=1)

    def purge(held=()):
        return world.store.purge(notifications_before=old, audit_before=old, held=held)

    with world.admin.transaction() as cursor:
        cursor.execute("UPDATE kpi.notification_log SET logged_at = '2020-01-01'")
        cursor.execute("UPDATE kpi.anomaly SET detected_at = '2020-01-01'")
        cursor.execute("UPDATE kpi.notification SET updated_at = '2020-01-01'")
    # The queued email and its anomaly stay; the other anomalies go.
    result = purge()
    assert result["notifications"] == result["log_entries"] == 0 and result["anomalies"] > 0
    assert world.admin.query("SELECT COUNT(*) FROM kpi.anomaly")[0][0] == 1
    with world.admin.transaction() as cursor:
        cursor.execute("UPDATE kpi.notification SET state = 'submitted'")
    assert purge(["load-1"])["notifications"] == 0
    assert purge() == {"notifications": 0, "anomalies": 0, "log_entries": 0}
    with pytest.raises(Exception, match="too short"):
        world.store.purge(
            notifications_before=pd.Timestamp.now("UTC").to_pydatetime(),
            audit_before=old,
            held=[],
        )


@pytest.mark.parametrize("held", ["load-1", "run-1"])
def test_purge_preserves_operator_audit_for_held_notifications(world, held):
    world.person()
    world.detect()
    notification = str(world.admin.query("SELECT notification_id FROM kpi.notification")[0][0])
    other = str(uuid4())
    with world.admin.transaction() as cursor:
        for target in (notification, other):
            for action in ("dead_letter_retry", "dead_letter_discard"):
                cursor.execute(
                    "INSERT kpi.audit_log (logged_at, actor, action, target) VALUES "
                    "('2020-01-01', 'ops', ?, ?)",
                    (action, target),
                )
    old = pd.Timestamp.now("UTC").to_pydatetime() - timedelta(days=2)
    world.store.purge(notifications_before=old, audit_before=old, held=[held])
    rows = world.admin.query("SELECT action, target FROM kpi.audit_log ORDER BY action")
    assert [(row[0], row[1]) for row in rows] == [
        ("dead_letter_discard", notification),
        ("dead_letter_retry", notification),
    ]


def test_the_notebook_role_cannot_rewrite_history(world):
    world.person()
    world.detect()
    for statement in (
        "DELETE kpi.notification_log",
        "UPDATE kpi.notification_log SET actor = 'x'",
        "DELETE kpi.anomaly",
        "UPDATE kpi.anomaly SET actual = 0",
        "UPDATE kpi.app_user SET active = 1",
        "INSERT kpi.access_role VALUES ('x')",
        "DELETE kpi.audit_log",
    ):
        with pytest.raises(Exception, match="permission was denied"):
            with world.store.transaction() as cursor:
                cursor.execute(statement)


def test_the_notebook_jobs_deliver_and_manage_dead_letters(world):
    world.person()
    world.detect()
    settings = notebook_settings().model_copy(update={"notifications": POLICY})
    jobs = Jobs(
        settings,
        SimpleNamespace(
            latest_run=lambda: SimpleNamespace(committed_at=world.store.published_at())
        ),
        None,
        get_token=None,
        rounding={},
        store=lambda: world.store,
        now=lambda: NOW,
    )

    def courier(store, policy, email, explainer, *, actor, budget_seconds):
        assert (store, policy, explainer, actor) == (world.store, POLICY, None, "pipeline")
        assert email.sender == POLICY.sender_address and budget_seconds < 3600
        return world.courier()

    world.answers = [SendResult("rejected", "http_400")]
    with pytest.raises(DeliveryError):
        # The provider refuses the email, and then also the alert to the administrators.
        world.answers.append(SendResult("rejected", "http_400"))
        jobs.deliver("pipeline", courier)
    listed = json.loads(jobs.manage_dead_letters(action="list", reason="", actor="admin"))
    assert [item["error"] for item in listed["items"]] == ["http_400"]
    # The output of a notebook is kept by Fabric, so it holds no names or addresses.
    assert "@" not in json.dumps(listed) and world.parent not in json.dumps(listed)
    with pytest.raises(ValueError, match="reason"):
        jobs.manage_dead_letters(action="retry", reason=" ", actor="admin")
    with pytest.raises(ValueError, match="list, retry or discard"):
        jobs.manage_dead_letters(action="delete", reason="x", actor="admin")
    identifier = listed["items"][0]["notification_id"]
    done = jobs.manage_dead_letters(
        action="retry", reason="Fixed", actor="admin", notification_ids=identifier
    )
    assert json.loads(done)["changed"] == 1 and world.states() == ["queued"]
    world.now += timedelta(days=2)
    assert json.loads(jobs.deliver("pipeline", courier))["event"] == "delivery_finished"
    jobs.settings.fabric.schedule_enabled = True
    published = world.store.published_at()
    jobs.now = lambda: published + timedelta(days=8)
    jobs.deliver("pipeline", courier)
    jobs.now = lambda: published + timedelta(days=8, hours=1)
    with pytest.raises(ForecastOverdue):
        jobs.deliver("pipeline", courier)

    missing = Jobs(
        settings,
        SimpleNamespace(latest_run=lambda: None),
        None,
        get_token=None,
        rounding={},
        store=lambda: world.store,
        now=lambda: jobs.now(),
    )
    with pytest.raises(ForecastOverdue, match="No successful forecast run"):
        missing.deliver("pipeline", courier)


def test_a_failed_pipeline_is_reported_once_even_without_a_database(world):
    settings = notebook_settings().model_copy(update={"notifications": POLICY})
    # The audit log uses the clock of the server.
    world.now = pd.Timestamp.now("UTC").to_pydatetime()

    def jobs(store):
        return Jobs(
            settings,
            None,
            None,
            get_token=None,
            rounding={},
            store=store,
            now=lambda: world.now,
        )

    report = {"pipeline": "KpiWeekly", "step": "Load", "pipeline_run": "r1", "email": world}
    assert "failure_reported" in jobs(lambda: world.store).report_failure(**report)
    assert "already" in jobs(lambda: world.store).report_failure(**report)
    assert [address for _, address, _ in world.sent] == POLICY.admin_recipients
    assert "KpiWeekly" in world.sent[0][2].text_body

    class UnavailableEmail:
        def send(self, *args):
            raise OSError("communications unavailable")

    unavailable_report = {**report, "email": UnavailableEmail()}
    world.now += timedelta(hours=25)
    with pytest.raises(DeliveryError, match="failure report"):
        jobs(lambda: world.store).report_failure(**unavailable_report)

    def offline():
        raise OSError("offline")

    with pytest.raises(OSError):
        jobs(offline).report_failure(**report)
    assert len(world.sent) == 2
    world.now += timedelta(hours=25)
    world.answers = [SendResult("rejected", "http_400")]
    with pytest.raises(DeliveryError, match="failure report"):
        jobs(lambda: world.store).report_failure(**report)
