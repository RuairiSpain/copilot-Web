import json
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from pwc_kpi_forecasting.cli import main
from pwc_kpi_forecasting.environment import (
    EnvironmentConfig,
    FabricSettings,
    NotebookSettings,
    NotificationSettings,
    RetentionSettings,
    WorkflowSettings,
    load_environment,
)

PROJECT = Path(__file__).parents[1]


def _path(environment):
    return PROJECT / "config" / "environments" / f"{environment}.yaml"


def _content(environment):
    return yaml.safe_load(_path(environment).read_text(encoding="utf-8"))


@pytest.mark.parametrize("environment", ["dev", "stage", "prod"])
def test_unfilled_template_changes_nothing(environment):
    template = PROJECT / f".env.{environment}.example"
    assert load_environment(
        _path(environment), env_file=template, overrides={}
    ) == load_environment(_path(environment), overrides={})


@pytest.mark.parametrize(
    ("section", "field", "value"),
    [
        ("readiness", "security_review_approved", "true"),
        ("retention", "archive_policy_verified", "true"),
        ("notifications", "financial_email_approved", "true"),
        ("governance", "required_approvals", "1"),
        ("governance", "acceptance_tolerance", "9"),
        ("governance", "bias_limits", "[-9, 9]"),
        ("governance", "promotion_enabled", "true"),
        ("workflows", "promotion_enabled", "true"),
    ],
)
def test_approvals_cannot_be_granted_by_variables(section, field, value):
    name = f"PWC_PROD_{section}_{field}".upper()
    with pytest.raises(ValueError, match="reviewed YAML"):
        load_environment(_path("prod"), overrides={name: value})


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"PWC_PROD_ENVIRONMENT": "dev"}, "does not match"),
        ({"PWC_PROD_FABRIC_WORKSPACE": "x"}, "Unknown environment setting"),
        ({"FORECAST_RETENTION_DAYS": "1"}, "PWC_PROD_RETENTION_FORECAST_DAYS"),
        ({"PWC_PROD_DATA_CLASSIFICATION": "synthetic_only"}, "approved_production"),
    ],
)
def test_wrong_environment_and_misspelt_settings_fail(overrides, message):
    with pytest.raises(ValueError, match=message):
        load_environment(_path("prod"), overrides=overrides)


def test_env_file_for_another_environment_is_rejected(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("PWC_DEV_FABRIC_INFERENCE_INTERVAL_DAYS=1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dev settings"):
        load_environment(_path("prod"), env_file=env_file, overrides={})
    # A shared process environment may legitimately hold several environments.
    load_environment(_path("prod"), overrides={"PWC_DEV_FABRIC_INFERENCE_INTERVAL_DAYS": "1"})


def test_typed_values_are_parsed_and_errors_hide_input():
    config = load_environment(
        _path("prod"),
        overrides={
            "PWC_PROD_AUTOML_COMPONENT_VERSIONS": '{"hts": "1.2"}',
            "PWC_PROD_WORKFLOWS_TRAINING_ENABLED": "TRUE",
            "PWC_PROD_WORKFLOWS_RUNNER_LABELS": "private, linux",
            "PWC_PROD_FABRIC_MAX_CONCURRENT_RUNS": "1",
        },
    )
    assert config.automl.component_versions == {"hts": "1.2"}
    assert config.workflows.training_enabled is True
    assert config.workflows.runner_labels == ["private", "linux"]
    for name in (
        "FABRIC_WORKSPACE_ID",
        "RETENTION_FORECAST_DAYS",
        "AUTOML_COMPONENT_VERSIONS",
        "NOTIFICATIONS_LLM_ENABLED",
        "NOTIFICATIONS_QUEUE_NAME",
        "RETENTION_IMMUTABLE_ARCHIVE_URI",
    ):
        with pytest.raises(ValueError) as caught:
            load_environment(_path("prod"), overrides={f"PWC_PROD_{name}": "s3cret;value"})
        assert "s3cret" not in str(caught.value), name


@pytest.mark.parametrize(
    "uri",
    [
        "https://store.invalid/c?sig=x",
        "https://user@store.invalid/c",
        "https://store.invalid/c#x",
        "abfss://container:key@store.dfs.core.windows.net/p",
        "abfss://store.dfs.core.windows.net/p",
        "https://store.invalid/a\nb",
        "http://store.invalid/c",
        "https:///c",
    ],
)
def test_every_storage_location_rejects_credentials_and_malformed_uris(uri):
    workflow = _content("dev")["workflows"]
    for build in (
        lambda: RetentionSettings(immutable_archive_uri=uri),
        lambda: FabricSettings(source_snapshot_manifest_uri=uri),
        lambda: WorkflowSettings(**{**workflow, "output_storage_uri": uri}),
    ):
        with pytest.raises(ValidationError, match="secretless"):
            build()


def test_valid_locations_and_names_are_accepted():
    RetentionSettings(immutable_archive_uri="abfss://archive@store.dfs.core.windows.net/kpi")
    FabricSettings(
        sql_server="kpi-prod.database.fabric.microsoft.com",
        sql_database="KpiOperations-0f0c",
        source_observations_table="Finance Lake.dbo.kpi_actuals",
    )
    with pytest.raises(ValidationError, match="plain resource name"):
        FabricSettings(sql_database="Server=x;Password=y")
    with pytest.raises(ValidationError, match="plain table name"):
        FabricSettings(source_observations_table="actuals; DROP TABLE x")


def test_alert_settings_must_be_complete_and_stay_inside_approved_domains():
    domains = {"allowed_recipient_domains": ["example.com"]}
    NotificationSettings(**domains, admin_recipients=["ops@example.com"])
    with pytest.raises(ValidationError, match="allowed recipient domain"):
        NotificationSettings(**domains, admin_recipients=["ops@elsewhere.com"])
    with pytest.raises(ValidationError, match="all six KPIs"):
        NotificationSettings(anomaly_thresholds={"Revenue": [1, 2, 3, 4]})


@pytest.mark.parametrize(
    ("archive", "overlaps"),
    [
        ("https://store.blob.core.windows.net/truth/fy27", True),
        ("https://STORE.dfs.core.windows.net/truth", True),
        ("https://store.blob.core.windows.net/other/../truth/fy27/deeper", True),
        ("abfss://archive@store.dfs.core.windows.net/fy27", False),
        ("abfss://truth@other.dfs.core.windows.net/fy27", False),
    ],
)
def test_evaluator_storage_cannot_alias_or_contain_other_locations(archive, overlaps):
    content = _content("prod")
    content["retention"]["evaluator_storage_uri"] = "abfss://truth@store.dfs.core.windows.net/fy27"
    content["retention"]["immutable_archive_uri"] = archive
    with pytest.raises(ValueError, match="Activation blocked") as caught:
        EnvironmentConfig.model_validate(content).require_activation_ready()
    assert ("archive and evaluator storage must be distinct" in str(caught.value)) == overlaps


def test_activation_rejects_floating_asset_versions():
    content = _content("prod")
    content["data"]["train_asset_version"] = "Latest"
    with pytest.raises(ValueError, match="train_asset_version must be pinned"):
        EnvironmentConfig.model_validate(content).require_activation_ready()


def test_notebook_export_omits_evaluator_and_operator_settings():
    content = _content("prod")
    content["retention"]["evaluator_storage_uri"] = "https://store.invalid/evaluator-only"
    content["notifications"]["sender_address"] = "sender@example.invalid"
    content["azure"]["tenant_id"] = "00000000-0000-0000-0000-000000000001"
    config = EnvironmentConfig.model_validate(content)
    parameters = config.notebook_parameters()
    text = json.dumps(parameters)
    for hidden in ("evaluator", "action_group", "holdout", "readiness", "archive_uri"):
        assert hidden not in text
    assert all(isinstance(value, str) for value in parameters.values())
    settings = NotebookSettings.from_variables(parameters.__getitem__)
    assert settings.retention.delta_vacuum_hours == 168
    assert settings.fabric.source_max_age_hours is None
    # The notebooks enforce the same rules as the reviewed files.
    assert settings.notifications == config.notifications


def test_cli_reports_data_failures_without_source_values(tmp_path, capsys):
    import pandas as pd

    source = tmp_path / "bad.parquet"
    pd.DataFrame({"secret-customer": [123456]}).to_parquet(source)
    arguments = ["prepare-automl-data", "--kpi", "secret-kpi", "--output", str(tmp_path / "o")]
    arguments += ["--train", str(source), "--validation", str(source)]
    assert main(arguments) == 1
    error = capsys.readouterr().err
    assert "ValueError at automl.prepare_kpi_data" in error
    assert "secret" not in error
    with pytest.raises(ValueError, match="secret-kpi"):
        main(["--debug", *arguments])

    assert main(["validate-environment", "--config", str(_path("prod")), "--for-activation"]) == 1
    assert "Activation blocked" in capsys.readouterr().err
