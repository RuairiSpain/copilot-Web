import json
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4

import pandas as pd
import pytest
from operations_data import CLOSED, NOW, ROUNDING, restate, source

from pwc_kpi_forecasting.anomalies import Subscription
from pwc_kpi_forecasting.contracts import Threshold
from pwc_kpi_forecasting.operations import services
from pwc_kpi_forecasting.operations.detection import UserSubscription, detect
from pwc_kpi_forecasting.operations.source_load import KEYS, actual_events, prepare_load
from pwc_kpi_forecasting.schema import ALL_KPIS
from pwc_kpi_forecasting.validation import DataValidationError

THRESHOLDS = {kpi: [5, 5, 5, 5] for kpi in ALL_KPIS}


def _load(observations, hierarchy, now=NOW, previous=None, columns=None):
    return prepare_load(
        observations,
        hierarchy,
        columns=columns or {},
        rounding=ROUNDING,
        now=now,
        previous=previous,
    )


def _code(error):
    return {issue.code for issue in error.value.issues}


def test_load_derives_columns_and_hides_the_open_month():
    observations, hierarchy = source()
    open_month = observations["month_start"].eq("2026-12-01")
    observations.loc[open_month, "actual_value"] = 1.0
    renamed = observations.rename(columns={"actual_value": "Amount"})
    loaded, _, closed = _load(renamed, hierarchy, columns={"actual_value": "Amount"})
    assert closed == CLOSED
    assert loaded.loc[loaded["month_start"].gt(CLOSED), "actual_value"].isna().all()
    june = loaded[loaded["month_start"].eq("2026-06-01")]
    assert set(june["fiscal_year"]) == {2027} and set(june["fiscal_month"]) == {1}
    assert set(june["months_to_fy_end"]) == {11}


def test_load_rejects_unusable_sources():
    observations, hierarchy = source()
    text = observations.astype({"actual_value": object})
    text.loc[0, "actual_value"] = "n/a"
    orphan = observations.copy()
    orphan.loc[0, "node_id"] = "unknown"
    firm = hierarchy.loc[hierarchy["level"].eq("L1"), "node_id"].item()
    unbalanced = observations.copy()
    unbalanced.loc[
        unbalanced["node_id"].eq(firm)
        & unbalanced["kpi"].eq("Revenue")
        & unbalanced["month_start"].eq(CLOSED),
        "actual_value",
    ] *= 2
    past = observations[observations["month_start"].le(CLOSED)]
    for frame, code in (
        (observations.drop(columns="budget_value"), "missing_columns"),
        (text, "invalid_numeric_value"),
        (orphan, "unknown_observation_nodes"),
        (past, "no_future_months"),
    ):
        with pytest.raises(DataValidationError) as error:
            _load(frame, hierarchy)
        assert code in _code(error)
    with pytest.raises(DataValidationError):
        _load(unbalanced, hierarchy)


def test_load_rejects_an_older_or_incomplete_extract():
    observations, hierarchy = source()
    loaded, _, _ = _load(observations, hierarchy)
    older = observations.copy()
    older.loc[older["month_start"].eq(CLOSED), "actual_value"] = float("nan")
    with pytest.raises(DataValidationError) as error:
        _load(older, hierarchy, previous=loaded)
    assert _code(error) == {"closed_month_regressed"}
    previous = pd.concat([loaded, loaded.assign(node_id=loaded["node_id"] + "-gone")])
    with pytest.raises(DataValidationError) as error:
        _load(observations, hierarchy, previous=previous)
    assert _code(error) == {"series_missing"}


def test_events_report_only_changes():
    observations, hierarchy = source()
    first, _, _ = _load(observations, hierarchy)
    leaf = hierarchy.loc[hierarchy["level"].eq("L4"), "node_id"].iloc[0]
    changed = restate(observations, hierarchy, leaf, "Billings", CLOSED, 1.5)
    second, _, _ = _load(changed, hierarchy, previous=first)
    events = actual_events(second, first[[*KEYS, "actual_value"]], load_id="b", available_at=NOW)
    assert len(events) == 4 and set(events["kpi"]) == {"Billings"}
    assert events["previous_value"].notna().all()
    assert actual_events(second, second, load_id="c", available_at=NOW).empty
    initial = actual_events(first, None, load_id="a", available_at=NOW)
    assert len(initial) == first["actual_value"].notna().sum()
    withdrawn = actual_events(second[1:], second, load_id="d", available_at=NOW)
    assert withdrawn["actual_value"].isna().all() and len(withdrawn) == 1


def _subscription(node, value="5", direction="either", permitted=True, kpi="Billings"):
    return UserSubscription(
        rule=Subscription(
            subscription_id=uuid4(),
            subscriber_id=uuid4(),
            node_id=node,
            kpi=kpi,
            enabled=True,
            threshold_version="1",
            threshold=Threshold(value=Decimal(value), direction=direction),
        ),
        description="My favourite",
        permitted=permitted,
    )


def detection_frames(factor=1.5):
    """A forecast that expected last week's numbers, then one customer billed much more."""
    observations, hierarchy = source()
    expected = observations[observations["month_start"].eq(CLOSED)][[*KEYS, "actual_value"]]
    leaf = hierarchy.loc[hierarchy["level"].eq("L4"), "node_id"].iloc[0]
    restate(observations, hierarchy, leaf, "Billings", CLOSED, factor)
    loaded, hierarchy, _ = _load(observations, hierarchy)
    events = actual_events(
        loaded[loaded["month_start"].eq(CLOSED)], None, load_id="load-1", available_at=NOW
    )
    matches = events.merge(expected.rename(columns={"actual_value": "forecast_value"}), on=KEYS)
    matches = matches.assign(
        run_id="run-1",
        forecast_origin=pd.Timestamp(NOW - timedelta(days=30)),
        committed_at=pd.Timestamp(NOW - timedelta(days=29)),
        model_version="kpi:1",
    )
    points = matches.rename(columns={"actual_value": "actual", "forecast_value": "expected"})
    points = points[[*KEYS, "actual", "expected"]].assign(budget=None, forecast=None)
    return events, matches, points, hierarchy, leaf


def test_detection_shares_one_anomaly_between_people_and_explains_it():
    events, matches, points, hierarchy, leaf = detection_frames()
    parent = hierarchy.set_index("node_id")["parent_node_id"][leaf]
    people = [
        _subscription(parent),
        _subscription(parent),
        _subscription(parent, direction="below"),
        _subscription(parent, value="500"),
        _subscription(parent, permitted=False),
    ]
    result = detect(events, matches, points, hierarchy, thresholds=THRESHOLDS, subscriptions=people)
    found = {item.node_id: item for item in result.anomalies}
    assert {leaf, parent} <= set(found)
    assert {item.subscription for item in result.notifications} == set(people[:2])
    assert {item.anomaly_id for item in result.notifications} == {found[parent].anomaly_id}
    assert leaf in found[parent].explanation and "above the forecast" in found[parent].explanation
    assert found[parent].organisation_wide and result.without_forecast == 0
    again = detect(events, matches, points, hierarchy, thresholds=THRESHOLDS, subscriptions=people)
    assert again == result


def test_detection_counts_actuals_that_nobody_forecast():
    events, matches, points, hierarchy, leaf = detection_frames()
    missing = matches[matches["node_id"].ne(leaf)]
    result = detect(events, missing, points, hierarchy, thresholds={}, subscriptions=[])
    assert result.anomalies == []
    assert result.without_forecast == len(matches) - len(missing) > 0


FACTS = services.AnomalyFacts.build(
    kpi="Revenue",
    level="L3",
    month="November 2026",
    delta=Decimal(-120),
    percentage=Decimal("-12.4"),
    child_deltas=[-90.0, -30.0, 5.0],
    additive=True,
)


def test_language_model_gets_no_amounts_and_cannot_add_any():
    text = FACTS.describe()
    assert "12% below" in text and "75%" in text and "120" not in text
    good = "Revenue was 12% below the forecast in November 2026, mostly in one unit."
    assert services.accept_context(good, text) == good
    for bad in (
        "Revenue fell by 13%.",
        "See https://example.com",
        "<b>Revenue</b> fell",
        "",
        "word " * 200,
        None,
    ):
        assert services.accept_context(bad, text) is None


def _answer(monkeypatch, status, content=None, retry_after=None):
    sent = []

    def call(method, url, token, **details):
        sent.append((method, url, token, details))
        return services.Response(status, content or {}, retry_after)

    monkeypatch.setattr(services, "call", call)
    return sent


@pytest.mark.parametrize(
    ("status", "kind"),
    [
        (202, "accepted"),
        (429, "throttled"),
        (401, "denied"),
        (403, "denied"),
        (400, "rejected"),
        (302, "rejected"),
        (500, "unknown"),
        (0, "unknown"),
    ],
)
def test_email_answers_are_classified(monkeypatch, status, kind):
    from pwc_kpi_forecasting.notifications import RenderedEmail

    sent = _answer(monkeypatch, status, retry_after=7)
    client = services.EmailClient("https://mail.example/", "from@example.com", lambda scope: scope)
    email = RenderedEmail(subject="s", html_body="h", text_body="t", template_mode="minimal")
    operation = UUID(int=5)
    assert client.send(operation, "to@example.com", email).kind == kind
    assert sent[0][3]["headers"]["Operation-Id"] == str(operation)
    assert sent[0][3]["body"]["recipients"] == {"to": [{"address": "to@example.com"}]}


def test_succeeded_email_operation_is_submission_not_delivery(monkeypatch):
    calls = _answer(monkeypatch, 200, {"status": "Succeeded"})
    client = services.EmailClient("https://mail.example/", "from@example.com", lambda scope: scope)
    assert client.status(UUID(int=6)) == "submitted"
    assert calls[0][3]["timeout"] == 5


def test_polling_is_bounded_and_cannot_starve_sends_or_alerts():
    from pwc_kpi_forecasting.environment import NotificationSettings
    from pwc_kpi_forecasting.notifications import DeliveryState
    from pwc_kpi_forecasting.operations.delivery import Courier

    clock = [NOW]
    messages = [
        SimpleNamespace(notification_id=uuid4(), operation_id=uuid4(), updated_at=NOW)
        for _ in range(50)
    ]
    store = Mock()
    store.in_state.side_effect = lambda state, **kwargs: (
        messages[: kwargs["limit"]] if state == DeliveryState.UNKNOWN else []
    )
    store.oldest_queued.return_value = None
    store.unresolved_delivery_backlog.return_value = (0, None)
    store.record_poll.return_value = True
    store.poll_first.return_value = DeliveryState.UNKNOWN
    store.escalate_submitted.return_value = 0
    email = Mock()

    def slow_status(_operation):
        clock[0] += timedelta(seconds=5)
        return "unavailable"

    email.status.side_effect = slow_status
    policy = NotificationSettings(
        email_endpoint="https://mail.example.com",
        sender_address="from@example.com",
        dashboard_base_url="https://portal.example.com",
        allowed_recipient_domains=["example.com"],
        admin_recipients=["admin@example.com"],
        dlq_count_threshold=1,
        dlq_oldest_age_minutes=60,
    )
    courier = Courier(
        store, policy, email, None, actor="job", budget_seconds=40, now=lambda: clock[0]
    )
    courier._send_queued = Mock()
    courier.run()
    courier._send_queued.assert_called_once()
    store.unresolved_delivery_backlog.assert_called_once()
    assert email.status.call_count == 6
    assert clock[0] < courier.deadline
    assert all(
        call.args[0] != DeliveryState.RECONCILIATION_REQUIRED
        for call in store.in_state.call_args_list
    )


def test_backlog_alert_does_not_instruct_retry_of_ambiguous_submissions():
    from pwc_kpi_forecasting.environment import NotificationSettings
    from pwc_kpi_forecasting.operations.delivery import render_admin_alert

    policy = NotificationSettings(dashboard_base_url="https://portal.example.com")
    alert = render_admin_alert(3, 60, policy)
    assert "https://portal.example.com/dead-letters" in alert.text_body
    assert "cannot currently be resolved or safely retried" in alert.text_body


def test_submission_success_is_terminal_but_not_recipient_delivery():
    from pwc_kpi_forecasting.notifications import DeliveryState, delivery_transition

    delivery_transition(DeliveryState.UNKNOWN, DeliveryState.SUBMITTED)
    delivery_transition(DeliveryState.ACCEPTED, DeliveryState.SUBMITTED)
    delivery_transition(
        DeliveryState.UNKNOWN,
        DeliveryState.RECONCILIATION_REQUIRED,
    )
    delivery_transition(
        DeliveryState.ACCEPTED,
        DeliveryState.RECONCILIATION_REQUIRED,
    )


def test_explainer_ignores_unusable_answers(monkeypatch):
    explain = services.Explainer("https://ai.example", "gpt", 5, lambda scope: "token")
    choice = {"finish_reason": "stop", "message": {"content": "Revenue was well below plan."}}
    _answer(monkeypatch, 200, {"choices": [choice]})
    assert explain(FACTS) == "Revenue was well below plan."
    for content in ({}, {"choices": []}, {"choices": [{**choice, "finish_reason": "length"}]}):
        _answer(monkeypatch, 200, content)
        assert explain(FACTS) is None


def test_real_transport_refuses_redirects_and_survives_bad_answers():
    from http.server import BaseHTTPRequestHandler, HTTPServer
    from threading import Thread

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/redirect":
                self.send_response(302)
                self.send_header("Location", "/ok")
            else:
                self.send_response(200)
            self.end_headers()
            self.wfile.write(json.dumps([1]).encode() if self.path == "/list" else b"not json")

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        Thread(target=server.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{server.server_port}"
        assert services.call("GET", f"{base}/redirect", "t").status == 302
        assert services.call("GET", f"{base}/list", "t") == services.Response(200, {})
        assert services.call("GET", f"{base}/ok", "t") == services.Response(200, {})
        server.shutdown()
    assert services.call("GET", base, "t", timeout=2).status == 0
