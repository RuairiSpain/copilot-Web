from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import pandas as pd
import pytest
import yaml
from pydantic import ValidationError

from pwc_kpi_forecasting.contracts import (
    ForecastValue,
    RunManifest,
    RunState,
    Snapshot,
    Threshold,
    compare_values,
    select_pre_actual_forecast,
)
from pwc_kpi_forecasting.environment import (
    EnvironmentConfig,
    NotificationSettings,
    RetentionSettings,
    load_environment,
)
from pwc_kpi_forecasting.evaluation import baseline_acceptance, wape
from pwc_kpi_forecasting.ingestion import ingest_workbook
from pwc_kpi_forecasting.models import seasonal_naive
from pwc_kpi_forecasting.notifications import (
    DeliveryState,
    NotificationIntent,
    Recipient,
    delivery_transition,
    render_email,
    retry_delay,
    should_alert_dlq,
)
from pwc_kpi_forecasting.observability import EventFormatter
from pwc_kpi_forecasting.reconciliation import (
    bottom_up_additive,
    top_down_allocate,
    weighted_debtor_days,
    weighted_utilisation,
)
from pwc_kpi_forecasting.retention import RetainedObject, retention_decision

PROJECT = Path(__file__).parents[1]
NOW = datetime(2026, 12, 1, tzinfo=UTC)


@pytest.mark.parametrize("environment", ["dev", "stage", "prod"])
def test_environment_templates_validate_but_block_activation(environment):
    config = load_environment(PROJECT / "config" / "environments" / f"{environment}.yaml")
    assert config.notebook_parameters()["fabric_inference_interval_days"] == "7"
    with pytest.raises(ValueError, match="Activation blocked"):
        config.require_activation_ready()


def test_environment_rejects_unknown_fields_and_unsafe_template():
    with (PROJECT / "config" / "environments" / "prod.yaml").open() as handle:
        content = yaml.safe_load(handle)
    content["notifications"]["email_template_mode"] = "financial_table"
    with pytest.raises(ValidationError, match="data-owner approval"):
        EnvironmentConfig.model_validate(content)
    content["notifications"]["financial_email_approved"] = True
    content["notifications"]["max_atempts"] = 2
    with pytest.raises(ValidationError, match="Extra inputs"):
        EnvironmentConfig.model_validate(content)


def test_environment_variables_are_validated_without_approval_bypass():
    path = PROJECT / "config" / "environments" / "dev.yaml"
    config = load_environment(
        path,
        overrides={
            "INFERENCE_INTERVAL_DAYS": "14",
            "FORECAST_RETENTION_DAYS": "90",
            "DLQ_COUNT_THRESHOLD": "0",
        },
    )
    assert config.fabric.inference_interval_days == 14
    assert config.retention.forecast_days == 90
    assert config.notifications.dlq_count_threshold == 0
    with pytest.raises(ValidationError, match="data-owner approval"):
        load_environment(
            path.with_name("stage.yaml"),
            overrides={"PWC_STAGE_NOTIFICATIONS_EMAIL_TEMPLATE_MODE": "financial_table"},
        )
    with pytest.raises(ValidationError):
        load_environment(path, overrides={"FORECAST_RETENTION_DAYS": "-1"})


def test_environment_file_and_process_environment_precedence(tmp_path):
    path = PROJECT / "config" / "environments" / "dev.yaml"
    env_file = tmp_path / ".env.dev"
    env_file.write_text(
        "PWC_DEV_FABRIC_INFERENCE_INTERVAL_DAYS=14\n"
        "PWC_DEV_NOTIFICATIONS_ALLOWED_RECIPIENT_DOMAINS=example.com,contoso.com\n"
        "PWC_DEV_NETWORK_PRIVATE_DNS_ZONE_RESOURCE_IDS=zone1,zone2\n",
        encoding="utf-8",
    )
    config = load_environment(
        path,
        env_file=env_file,
        overrides={"PWC_DEV_FABRIC_INFERENCE_INTERVAL_DAYS": "21"},
    )
    assert config.fabric.inference_interval_days == 21
    assert config.notifications.allowed_recipient_domains == ["example.com", "contoso.com"]
    assert config.network.private_dns_zone_resource_ids == ["zone1", "zone2"]

    env_file.write_text("BROKEN_LINE\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Invalid environment file entry"):
        load_environment(path, env_file=env_file)


def test_exportable_locations_do_not_accept_sas_tokens_or_url_credentials():
    with pytest.raises(ValidationError, match="secretless"):
        RetentionSettings(immutable_archive_uri="https://store.invalid/container?sig=example")
    with pytest.raises(ValidationError, match="secretless"):
        NotificationSettings(dashboard_base_url="https://user:example@portal.invalid")


@pytest.mark.parametrize(
    ("actual", "expected", "kind", "value", "breached", "reason"),
    [
        ("120", "100", "percentage", "10", True, "threshold_exceeded"),
        ("110", "100", "percentage", "10", False, "within_threshold"),
        ("0", "0", "percentage", "10", False, "undefined_percentage"),
        ("1", "0", "percentage", "10", True, "zero_expected_deviation"),
        ("1", "0", "absolute", "0", True, "threshold_exceeded"),
        ("-80", "-100", "percentage", "10", True, "threshold_exceeded"),
        ("0.70", "0.60", "percentage_points", "5", True, "threshold_exceeded"),
    ],
)
def test_threshold_units_and_zero_policy(actual, expected, kind, value, breached, reason):
    comparison = compare_values(
        Decimal(actual), Decimal(expected), Threshold(kind=kind, value=Decimal(value))
    )
    assert comparison.breached == breached
    assert comparison.reason == reason


def test_threshold_direction_and_materiality():
    comparison = compare_values(
        Decimal("101"),
        Decimal("100"),
        Threshold(value=Decimal("0.5"), direction="below"),
    )
    assert not comparison.breached
    comparison = compare_values(
        Decimal("101"),
        Decimal("100"),
        Threshold(value=Decimal("0.5"), minimum_absolute_delta=Decimal("2")),
    )
    assert not comparison.breached
    for rule in (
        Threshold(value=Decimal("10"), direction="below"),
        Threshold(value=Decimal("10"), minimum_absolute_delta=Decimal("2")),
    ):
        assert compare_values(Decimal("1"), Decimal("0"), rule).reason == "within_threshold"
    with pytest.raises(ValueError, match="finite"):
        compare_values(Decimal("NaN"), Decimal("1"), Threshold(value=Decimal("1")))


def _forecast(origin=NOW):
    return ForecastValue(
        run_id=uuid4(),
        node_id="PC-1",
        kpi="Revenue",
        month_start=date(2027, 1, 1),
        forecast_origin=origin,
        forecast_value=Decimal("100"),
        model_version="revenue:1",
    )


def test_actual_comparison_excludes_uncommitted_and_same_origin_forecasts():
    old = _forecast(NOW - timedelta(days=7))
    same = _forecast(NOW)
    uncommitted = _forecast(NOW - timedelta(days=1))
    late = _forecast(NOW - timedelta(days=2))
    options = {
        "node_id": "PC-1",
        "kpi": "Revenue",
        "month_start": date(2027, 1, 1),
        "actual_available_at": NOW,
    }
    committed_at = {
        old.run_id: old.forecast_origin,
        same.run_id: NOW,
        late.run_id: NOW + timedelta(hours=1),
    }
    chosen = select_pre_actual_forecast(
        [old, same, uncommitted, late], committed_at=committed_at, **options
    )
    assert chosen == old
    twin = _forecast(old.forecast_origin)
    with pytest.raises(ValueError, match="Multiple forecasts"):
        select_pre_actual_forecast(
            [old, twin], committed_at={**committed_at, twin.run_id: NOW - timedelta(1)}, **options
        )


def test_publish_requires_coverage_and_archive_before_commit():
    snapshot = Snapshot(
        snapshot_id=uuid4(),
        available_at=NOW,
        closed_month=date(2026, 11, 1),
        hierarchy_version="h1",
        source_versions={"actuals": "12"},
        manifest_uri="snapshot:1",
    )
    run = RunManifest(
        run_id=uuid4(),
        environment="dev",
        forecast_origin=NOW,
        snapshot=snapshot,
        code_version="code:1",
        config_version="cfg:1",
        expected_forecast_rows=10,
        model_versions={
            name: "model:1"
            for name in (
                "Revenue",
                "GrossMargin",
                "ChargeableHours",
                "Billings",
                "Utilisation",
                "DebtorDays",
            )
        },
    )
    with pytest.raises(ValueError, match="Invalid run transition"):
        run.transition(RunState.COMMITTED)
    with pytest.raises(TypeError):
        run.transition(RunState.RUNNING, expected_forecast_rows=1)
    with pytest.raises(ValueError, match="only at archival"):
        run.transition(RunState.RUNNING, archive_receipt_uri="archive:0")
    run = run.transition(RunState.RUNNING)
    with pytest.raises(ValidationError, match="Incomplete forecast coverage"):
        run.transition(RunState.VALIDATED, actual_forecast_rows=9)
    run = run.transition(RunState.VALIDATED, actual_forecast_rows=10)
    with pytest.raises(ValidationError, match="archive receipt"):
        run.transition(RunState.ARCHIVED)
    run = run.transition(RunState.ARCHIVED, archive_receipt_uri="archive:1")
    run = run.transition(RunState.COMMITTED)
    with pytest.raises(ValueError, match="Invalid run transition"):
        run.transition(RunState.RUNNING)


def _notification():
    subject = uuid4()
    intent = NotificationIntent(
        notification_id=uuid4(),
        subscriber_id=subject,
        anomaly_id=uuid4(),
        node_id="<sensitive-node>",
        kpi="Revenue",
        alert_type="actual_vs_forecast",
        origin=NOW,
        comparison=compare_values(
            Decimal("12345"),
            Decimal("10000"),
            Threshold(value=Decimal("10")),
        ),
        template_version="v1",
    )
    recipient = Recipient(
        subject_id=subject, email="viewer@example.invalid", active=True, verified=True
    )
    policy = NotificationSettings(
        allowed_recipient_domains=["example.invalid"],
        dashboard_base_url="https://portal.example.invalid",
    )
    return intent, recipient, policy


@pytest.mark.parametrize(
    "email",
    [
        "a@b.invalid,c@d.invalid",
        "a@b.invalid;c@d.invalid",
        "Name <a@b.invalid>",
        "a@b.invalid\r\nBcc:c@d.invalid",
        "a@b.invalid\u2028",
        "a@localhost",
        "a..b@c.invalid",
        "a" * 65 + "@b.invalid",
        "a@" + "b" * 63 + ".invalid" * 30,
    ],
)
def test_recipient_must_be_exactly_one_plain_address(email):
    with pytest.raises(ValidationError) as caught:
        Recipient(subject_id=uuid4(), email=email, active=True, verified=True)
    assert email not in str(caught.value)


def test_identifiers_cannot_carry_line_breaks():
    with pytest.raises(ValidationError, match="printable"):
        ForecastValue.model_validate({**_forecast().model_dump(), "node_id": "PC\r\nBcc: x"})


def test_minimal_email_contains_no_financial_or_node_information():
    intent, recipient, policy = _notification()
    email = render_email(intent, recipient, {(intent.node_id, intent.kpi)}, policy)
    for sensitive in ("12,345", "10,000", "Revenue", "sensitive-node"):
        assert sensitive not in email.html_body
        assert sensitive not in email.text_body


def test_financial_email_escapes_values_and_rechecks_entitlements():
    intent, recipient, minimal = _notification()
    policy = NotificationSettings.model_validate(
        {
            **minimal.model_dump(),
            "email_template_mode": "financial_table",
            "financial_email_approved": True,
        }
    )
    email = render_email(intent, recipient, {(intent.node_id, intent.kpi)}, policy)
    assert "&lt;sensitive-node&gt;" in email.html_body
    assert "<sensitive-node>" not in email.html_body
    assert "<td>12,345 EUR</td>" in email.html_body
    with pytest.raises(PermissionError, match="no longer has access"):
        render_email(intent, recipient, set(), policy)
    with pytest.raises(PermissionError, match="active and verified"):
        render_email(
            intent,
            Recipient(**{**recipient.model_dump(), "active": False}),
            {(intent.node_id, intent.kpi)},
            policy,
        )


def test_permanent_and_unknown_delivery_cannot_be_automatically_retried():
    with pytest.raises(ValueError, match="Invalid delivery transition"):
        delivery_transition(DeliveryState.UNKNOWN, DeliveryState.QUEUED)
    with pytest.raises(ValueError, match="Invalid delivery transition"):
        delivery_transition(DeliveryState.DELIVERED, DeliveryState.QUEUED)
    delivery_transition(DeliveryState.DEAD_LETTERED, DeliveryState.DISCARDED)


def test_retry_budget_and_provider_throttle():
    policy = NotificationSettings(max_attempts=3)
    assert retry_delay(1, policy, retry_after_seconds=5000) >= 5000
    with pytest.raises(ValueError, match="budget"):
        retry_delay(3, policy)
    policy = NotificationSettings(dlq_count_threshold=0, dlq_oldest_age_minutes=15)
    assert not should_alert_dlq(0, Decimal(0), policy)
    assert should_alert_dlq(1, Decimal(1), policy)


@pytest.mark.parametrize(
    ("override", "expected"),
    [
        ({"legal_hold": True}, "legal_hold"),
        ({"referenced": True}, "referenced"),
        ({"committed": False}, "uncommitted"),
        ({"immutable_until": NOW + timedelta(days=1)}, "immutable"),
        ({}, "expired"),
    ],
)
def test_retention_respects_holds_references_and_archive_locks(override, expected):
    values = {
        "object_id": "archive:1",
        "created_at": NOW - timedelta(days=100),
        "immutable_until": NOW - timedelta(days=1),
        "legal_hold": False,
        "referenced": False,
        "committed": True,
        **override,
    }
    item = RetainedObject(**values)
    decision = retention_decision(item, now=NOW, retention_days=30, policy_verified=True)
    assert decision.reason == expected
    assert decision.eligible == (expected == "expired")
    with pytest.raises(PermissionError, match="must be verified"):
        retention_decision(item, now=NOW, retention_days=30, policy_verified=False)


def test_intake_rejects_colocated_truth_before_opening_workbook(tmp_path):
    with pytest.raises(ValueError, match="disjoint"):
        ingest_workbook(
            tmp_path / "source.xlsx",
            tmp_path / "data",
            restricted_root=tmp_path / "data" / "restricted",
        )
    with pytest.raises(ValueError, match="full source workbook"):
        ingest_workbook(
            tmp_path / "published" / "source.xlsx",
            tmp_path / "published",
            restricted_root=tmp_path / "evaluator",
        )


def test_mltable_resolves_the_published_parquet(tmp_path):
    from pwc_kpi_forecasting.ingestion import _write_mltable

    asset = tmp_path / "train.mltable"
    asset.mkdir()
    parquet = asset / "train.parquet"
    pd.DataFrame({"value": [1]}).to_parquet(parquet)
    _write_mltable(asset, "train.parquet")
    content = yaml.safe_load((asset / "MLTable").read_text())
    referenced = (asset / content["paths"][0]["file"]).resolve()
    assert pd.read_parquet(referenced)["value"].tolist() == [1]


def test_structured_logging_excludes_arbitrary_messages_and_pii():
    import json
    import logging

    record = logging.LogRecord(
        "pwc_kpi_forecasting.delivery",
        logging.ERROR,
        "",
        1,
        "email=private@example.invalid actual=123456",
        (),
        None,
    )
    record.event_code = "delivery_failed"
    record.operation_id = "op-1"
    record.email = "private@example.invalid"
    rendered = EventFormatter().format(record)
    assert "private@example.invalid" not in rendered
    assert "123456" not in rendered
    assert json.loads(rendered)["operation_id"] == "op-1"


def test_seasonal_naive_is_calendar_aligned_and_rejects_gaps():
    history = pd.DataFrame(
        {
            "month_start": pd.date_range("2023-01-01", periods=24, freq="MS"),
            "actual_value": range(24),
        }
    )
    assert seasonal_naive(history, pd.DatetimeIndex(["2025-03-01"])).iloc[0] == 14
    with pytest.raises(ValueError, match="No seasonal observation"):
        seasonal_naive(history.drop(index=14), pd.DatetimeIndex(["2025-03-01"]))


def test_metrics_do_not_ignore_missing_coverage_or_misaligned_keys():
    with pytest.raises(ValueError, match="identical keys"):
        wape(pd.Series([1], index=["a"]), pd.Series([1], index=["b"]))
    with pytest.raises(ValueError, match="finite"):
        wape(pd.Series([1, 2]), pd.Series([1, float("nan")]))
    assert not baseline_acceptance(0.1, 0.2, float("nan"))


def test_reconciliation_rejects_cycles_and_weighted_summation():
    hierarchy = pd.DataFrame(
        {
            "node_id": ["p", "c"],
            "parent_node_id": ["c", "p"],
        }
    )
    forecasts = pd.DataFrame({"node_id": ["c"], "kpi": ["Revenue"], "forecast": [1]})
    with pytest.raises(ValueError, match="cycle"):
        bottom_up_additive(forecasts, hierarchy)
    with pytest.raises(ValueError, match="additive KPIs"):
        bottom_up_additive(forecasts.assign(kpi="Utilisation"), hierarchy)


def test_bottom_up_handles_unbalanced_trees_and_requires_complete_leaves():
    hierarchy = pd.DataFrame(
        [("firm", None), ("pc", "firm"), ("direct", "firm"), ("c1", "pc"), ("c2", "pc")],
        columns=["node_id", "parent_node_id"],
    )
    leaves = pd.DataFrame({"node_id": ["direct", "c1", "c2"], "forecast": [1.0, 10.0, 100.0]})
    totals = bottom_up_additive(leaves, hierarchy).set_index("node_id")["forecast"]
    assert totals["firm"] == 111 and totals["pc"] == 110 and len(totals) == 5

    months = pd.concat([leaves.assign(month=1), leaves.assign(month=2)], ignore_index=True)
    result = bottom_up_additive(months, hierarchy)
    assert result[result["node_id"].eq("firm")]["forecast"].tolist() == [111, 111]
    for broken, message in (
        (months.iloc[1:], "Every hierarchy leaf"),
        (pd.concat([months, months.iloc[:1]]), "duplicate"),
        (months.assign(forecast=float("nan")), "finite"),
        (months.assign(node_id="pc", month=[1, 1, 1, 2, 2, 2]), "Every hierarchy leaf"),
    ):
        with pytest.raises(ValueError, match=message):
            bottom_up_additive(broken, hierarchy)


def test_weighted_aggregation_never_silently_excludes_unavailable_weights():
    with pytest.raises(ValueError, match="complete finite"):
        weighted_debtor_days(pd.Series([30, None]), pd.Series([10, 20]))
    with pytest.raises(ValueError, match="Negative revenue"):
        weighted_debtor_days(pd.Series([30, 40]), pd.Series([10, -5]))
    with pytest.raises(ValueError, match="explicit available hours"):
        weighted_utilisation(pd.Series([0, 40]), pd.Series([0, 0.5]))
    assert weighted_utilisation(
        pd.Series([0, 40]),
        pd.Series([0, 0.5]),
        available_hours=pd.Series([100, 80]),
    ) == pytest.approx(40 / 180)


def test_top_down_supports_multiple_months_without_dropping_missing_parents():
    forecasts = pd.DataFrame(
        {
            "parent_node_id": ["p", "p"],
            "month": [1, 2],
            "forecast": [10, 20],
        }
    )
    shares = pd.DataFrame(
        {
            "parent_node_id": ["p", "p"],
            "node_id": ["a", "b"],
            "share": [0.4, 0.6],
        }
    )
    result = top_down_allocate(forecasts, shares)
    assert result.groupby("month")["forecast"].sum().to_dict() == {1: 10, 2: 20}
    with pytest.raises(ValueError, match="missing"):
        top_down_allocate(forecasts.assign(parent_node_id="unknown"), shares)
