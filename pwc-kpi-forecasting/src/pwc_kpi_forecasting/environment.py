"""Consumed, fail-closed environment contracts; validation is not authorization."""

import json
import os
import re
from collections.abc import Callable, Mapping
from pathlib import Path
from posixpath import normpath
from typing import Literal, get_args, get_origin
from urllib.parse import unquote, urlsplit
from uuid import UUID

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pwc_kpi_forecasting.contracts import ADDRESS_PATTERN
from pwc_kpi_forecasting.schema import ALL_KPIS, SOURCE_OBSERVATION_COLUMNS

ENVIRONMENTS = ("dev", "stage", "prod")
CLASSIFICATIONS = {
    "dev": "synthetic_only",
    "stage": "synthetic_or_approved",
    "prod": "approved_production",
}
# Approvals are evidence. They change through reviewed YAML, never through variables.
REVIEWED_FIELDS = {
    ("retention", "archive_policy_verified"),
    ("notifications", "financial_email_approved"),
    ("governance", "required_approvals"),
    ("governance", "acceptance_tolerance"),
    ("governance", "bias_limits"),
    ("governance", "promotion_enabled"),
    ("workflows", "promotion_enabled"),
}
DEV_ALIASES = {
    "EMAIL_TEMPLATE_MODE": ("notifications", "email_template_mode"),
    "INFERENCE_INTERVAL_DAYS": ("fabric", "inference_interval_days"),
    "FORECAST_RETENTION_DAYS": ("retention", "forecast_days"),
    "SOURCE_RETENTION_DAYS": ("retention", "source_days"),
    "NOTIFICATION_RETENTION_DAYS": ("retention", "notification_days"),
    "AUDIT_RETENTION_DAYS": ("retention", "audit_days"),
    "DLQ_COUNT_THRESHOLD": ("notifications", "dlq_count_threshold"),
    "DLQ_OLDEST_AGE_MINUTES": ("notifications", "dlq_oldest_age_minutes"),
}
# Operator and evaluator settings stay out of Fabric: only these fields are deployed there.
NOTEBOOK_FIELDS = {
    "azure": ("tenant_id", "subscription_id", "resource_group", "workspace_name"),
    "fabric": (
        "inference_interval_days",
        "source_max_age_hours",
        "source_observations_table",
        "source_hierarchy_table",
        "source_columns",
        "snapshot_classification",
        "scoring_component_version",
        "scoring_model_version",
        "app_client_id",
        "key_vault_url",
        "certificate_name",
        "sql_server",
        "sql_database",
        "schedule_enabled",
    ),
    "retention": (
        "forecast_days",
        "source_days",
        "notification_days",
        "audit_days",
        "delta_vacuum_hours",
        "legal_hold_registry_uri",
        "archive_policy_verified",
    ),
    "notifications": (
        "email_template_mode",
        "financial_email_approved",
        "sender_address",
        "email_endpoint",
        "allowed_recipient_domains",
        "admin_recipients",
        "dashboard_base_url",
        "anomaly_thresholds",
        "max_attempts",
        "retry_base_seconds",
        "retry_max_seconds",
        "dlq_count_threshold",
        "dlq_oldest_age_minutes",
        "replay_max_items",
        "cooldown_hours",
        "llm_enabled",
        "llm_endpoint",
        "llm_deployment",
        "llm_timeout_seconds",
        "delivery_report_queue_url",
    ),
}
HOSTNAME_PATTERN = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*")
RESOURCE_NAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,259}")
# Up to workspace.lakehouse.schema.table; the parts are quoted before use.
TABLE_PATTERN = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_ -]*(\.[A-Za-z0-9_][A-Za-z0-9_ -]*){0,3}")


def _require_secretless_uri(uri: str | None, label: str, schemes: tuple[str, ...]) -> None:
    if uri is None:
        return
    message = f"{label} must be a secretless {'/'.join(schemes).upper()} URI"
    # urlsplit discards some control characters, so inspect the original text.
    if not uri.isprintable() or any(character in uri for character in " \\?#"):
        raise ValueError(message)
    try:
        parsed = urlsplit(uri)
        valid = parsed.scheme in schemes and bool(parsed.hostname) and parsed.port != 0
    except ValueError:
        raise ValueError(message) from None
    # In ABFSS the user part names the container; it is never a credential.
    has_container = parsed.scheme == "abfss" and bool(parsed.username)
    if (
        not valid
        or parsed.password is not None
        or (parsed.username is not None) != has_container
        or (parsed.scheme == "abfss" and not has_container)
    ):
        raise ValueError(message)


def _storage_path(uri: str) -> tuple[str, ...]:
    """Reduce HTTPS and ABFSS forms of one location to (account, container, *path)."""
    parsed = urlsplit(uri)
    host = parsed.hostname or ""
    if ".blob." in host or ".dfs." in host:
        host = host.split(".")[0].removesuffix("-secondary")
    path = f"/{parsed.username or ''}/{unquote(parsed.path)}"
    return (host, *(part for part in normpath(path).casefold().split("/") if part))


def _locations_overlap(first: str, second: str) -> bool:
    left, right = _storage_path(first), _storage_path(second)
    shared = min(len(left), len(right))
    return left[:shared] == right[:shared]


class Settings(BaseModel):
    # Rejected input could be a secret pasted into the wrong setting.
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)


class AzureSettings(Settings):
    tenant_id: UUID | None
    subscription_id: UUID | None
    location: str | None
    resource_group: str | None
    workspace_name: str | None
    storage_account_name: str | None
    container_registry_name: str | None
    key_vault_name: str | None
    application_insights_name: str | None
    log_analytics_workspace_name: str | None
    managed_identity_resource_id: str | None


class NetworkSettings(Settings):
    public_network_access: Literal["disabled"]
    virtual_network_resource_id: str | None
    # Stays empty with an Azure ML managed network, which has no customer subnet.
    compute_subnet_resource_id: str | None
    private_endpoint_subnet_resource_id: str | None
    private_dns_zone_resource_ids: list[str]
    outbound_approval: Literal["required"]


class DataSettings(Settings):
    classification: Literal["synthetic_only", "synthetic_or_approved", "approved_production"]
    local_workbook: str
    train_asset_name: str | None
    train_asset_version: str | None
    validation_asset_name: str | None
    validation_asset_version: str | None
    test_asset_name: str | None
    test_asset_version: str | None
    score_asset_name: str | None
    score_asset_version: str | None
    holdout_asset_name: str | None
    holdout_asset_version: str | None
    holdout_access: Literal["evaluator_only"]


class AutoMLSettings(Settings):
    enabled: bool
    compute_name: str | None
    compute_vm_size: str | None
    compute_max_instances: int | None = Field(ge=1)
    experiment_name_prefix: str | None
    component_versions: dict[str, str]
    config_path: str
    evaluation_config_path: str
    dataset_access_identity_resource_id: str | None


class OIDCSettings(Settings):
    github_environment: Literal["dev", "stage", "prod"]
    github_repository: str | None
    github_branch: str | None
    tenant_id: UUID | None
    client_id: UUID | None
    federated_credential_subject: str | None


class GovernanceSettings(Settings):
    model_registry_name: str | None
    model_name_prefix: str | None
    promotion_enabled: bool
    promotion_target_environment: Literal["stage", "prod"] | None
    required_approvals: int | None = Field(ge=1)
    acceptance_tolerance: float | None = Field(ge=0)
    bias_limits: tuple[float, float] | None


class WorkflowSettings(Settings):
    training_enabled: bool
    evaluation_enabled: bool
    promotion_enabled: bool
    monthly_forecast_enabled: bool
    retraining_enabled: bool
    monthly_schedule_utc: str | None
    retraining_schedule_utc: str | None
    runner_labels: list[str]
    output_storage_uri: str | None

    @model_validator(mode="after")
    def secretless_output(self) -> "WorkflowSettings":
        _require_secretless_uri(
            self.output_storage_uri, "workflows.output_storage_uri", ("https", "abfss")
        )
        return self


class FabricSettings(Settings):
    workspace_id: UUID | None = None
    lakehouse_id: UUID | None = None
    pipeline_id: UUID | None = None
    inference_interval_days: int = Field(default=7, ge=1, le=366)
    source_max_age_hours: int | None = Field(default=None, ge=1)
    max_concurrent_runs: Literal[1] = 1
    source_snapshot_manifest_uri: str | None = None
    # Delta tables with the latest actuals and budgets, and the organisation hierarchy.
    source_observations_table: str | None = None
    source_hierarchy_table: str | None = None
    # Maps our column names to the source's, where they differ.
    source_columns: dict[str, str] = Field(default_factory=dict)
    snapshot_classification: Literal["synthetic", "approved"] | None = None
    scoring_component_version: str | None = None
    scoring_model_version: str | None = None
    # The Entra application that the notebooks use for SQL, email and Azure services.
    app_client_id: UUID | None = None
    key_vault_url: str | None = None
    certificate_name: str | None = None
    # Fabric connection that runs the notebooks as a workspace or service identity.
    notebook_connection_id: UUID | None = None
    sql_server: str | None = None
    sql_database: str | None = None
    schedule_enabled: bool = False

    @model_validator(mode="after")
    def valid_sources(self) -> "FabricSettings":
        for name in ("source_observations_table", "source_hierarchy_table"):
            value = getattr(self, name)
            if value is not None and not TABLE_PATTERN.fullmatch(value):
                raise ValueError(f"fabric.{name} must be a plain table name")
        unknown = set(self.source_columns) - set(SOURCE_OBSERVATION_COLUMNS)
        if unknown:
            raise ValueError("fabric.source_columns maps columns outside the source contract")
        if any(not name.strip() or not name.isprintable() for name in self.source_columns.values()):
            raise ValueError("fabric.source_columns needs printable source names")
        for name in ("scoring_component_version", "scoring_model_version"):
            if (getattr(self, name) or "").lower() == "latest":
                raise ValueError(f"fabric.{name} must be pinned")
        for name, pattern in (
            ("sql_server", HOSTNAME_PATTERN),
            ("sql_database", RESOURCE_NAME_PATTERN),
            ("certificate_name", RESOURCE_NAME_PATTERN),
        ):
            value = getattr(self, name)
            if value is not None and not pattern.fullmatch(value):
                raise ValueError(f"fabric.{name} must be a plain resource name")
        _require_secretless_uri(self.key_vault_url, "fabric.key_vault_url", ("https",))
        return self

    @model_validator(mode="after")
    def secretless_manifest(self) -> "FabricSettings":
        _require_secretless_uri(
            self.source_snapshot_manifest_uri,
            "fabric.source_snapshot_manifest_uri",
            ("https", "abfss"),
        )
        return self


class RetentionSettings(Settings):
    forecast_days: int | None = Field(default=None, ge=1)
    source_days: int | None = Field(default=None, ge=1)
    notification_days: int | None = Field(default=None, ge=1)
    audit_days: int | None = Field(default=None, ge=1)
    delta_vacuum_hours: int = Field(default=168, ge=168)
    immutable_archive_uri: str | None = None
    evaluator_storage_uri: str | None = None
    legal_hold_registry_uri: str | None = None
    archive_policy_verified: bool = False

    @model_validator(mode="after")
    def secretless_locations(self) -> "RetentionSettings":
        for name in ("immutable_archive_uri", "evaluator_storage_uri", "legal_hold_registry_uri"):
            _require_secretless_uri(getattr(self, name), f"retention.{name}", ("https", "abfss"))
        return self


class NotificationSettings(Settings):
    email_template_mode: Literal["minimal", "financial_table"] = "minimal"
    financial_email_approved: bool = False
    sender_address: str | None = None
    allowed_recipient_domains: list[str] = Field(default_factory=list)
    dashboard_base_url: str | None = None
    email_endpoint: str | None = None
    # Receive the dead-letter alert. They must use an allowed domain.
    admin_recipients: list[str] = Field(default_factory=list)
    # Percentage per KPI for levels L1 to L4 that marks an anomaly for the whole organisation.
    anomaly_thresholds: dict[str, list[float]] = Field(default_factory=dict)
    max_attempts: int = Field(default=5, ge=1, le=20)
    retry_base_seconds: int = Field(default=30, ge=1)
    retry_max_seconds: int = Field(default=3600, ge=1)
    dlq_count_threshold: int | None = Field(default=None, ge=0)
    dlq_oldest_age_minutes: int | None = Field(default=None, ge=1)
    independent_action_group_id: str | None = None
    delivery_report_queue_url: str | None = None
    replay_max_items: int = Field(default=100, ge=1, le=1000)
    cooldown_hours: int = Field(default=24, ge=0)
    llm_enabled: bool = False
    llm_endpoint: str | None = None
    llm_deployment: str | None = None
    llm_timeout_seconds: int = Field(default=15, ge=1, le=60)

    @model_validator(mode="after")
    def safe_delivery(self) -> "NotificationSettings":
        if self.email_template_mode == "financial_table" and not self.financial_email_approved:
            raise ValueError("Financial-table email requires explicit data-owner approval")
        if self.retry_max_seconds < self.retry_base_seconds:
            raise ValueError("retry_max_seconds cannot be below retry_base_seconds")
        if self.llm_enabled and not (self.llm_endpoint and self.llm_deployment):
            raise ValueError("LLM enrichment requires an endpoint and deployment")
        for name in ("dashboard_base_url", "llm_endpoint", "email_endpoint"):
            _require_secretless_uri(getattr(self, name), f"notifications.{name}", ("https",))
        domains = {domain.lower() for domain in self.allowed_recipient_domains}
        for address in (*self.admin_recipients, *filter(None, [self.sender_address])):
            if not ADDRESS_PATTERN.fullmatch(address):
                raise ValueError("Sender and admin recipients must be plain email addresses")
        if any(
            address.rsplit("@", 1)[1].lower() not in domains for address in self.admin_recipients
        ):
            raise ValueError("Admin recipients must use an allowed recipient domain")
        if self.anomaly_thresholds and set(self.anomaly_thresholds) != ALL_KPIS:
            raise ValueError("anomaly_thresholds must cover all six KPIs")
        if any(len(levels) != 4 or min(levels) <= 0 for levels in self.anomaly_thresholds.values()):
            raise ValueError("anomaly_thresholds needs a positive percentage for L1 to L4")
        return self


class ReadinessSettings(Settings):
    security_review_approved: bool = False
    private_connectivity_verified: bool = False
    holdout_denial_verified: bool = False
    business_gates_approved: bool = False
    recovery_verified: bool = False


class EnvironmentConfig(Settings):
    environment: Literal["dev", "stage", "prod"]
    azure: AzureSettings
    network: NetworkSettings
    data: DataSettings
    automl: AutoMLSettings
    oidc: OIDCSettings
    governance: GovernanceSettings
    workflows: WorkflowSettings
    fabric: FabricSettings = Field(default_factory=FabricSettings)
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    notifications: NotificationSettings = Field(default_factory=NotificationSettings)
    readiness: ReadinessSettings = Field(default_factory=ReadinessSettings)

    @model_validator(mode="after")
    def consistent_environment(self) -> "EnvironmentConfig":
        if self.oidc.github_environment != self.environment:
            raise ValueError("OIDC environment must match the deployment environment")
        expected = CLASSIFICATIONS[self.environment]
        if self.data.classification != expected:
            raise ValueError(f"{self.environment} requires data classification {expected}")
        required = {"dev": "synthetic", "prod": "approved"}.get(self.environment)
        if required and self.fabric.snapshot_classification not in (None, required):
            raise ValueError(f"{self.environment} scores only {required} data")
        if self.workflows.monthly_forecast_enabled or self.workflows.monthly_schedule_utc:
            raise ValueError(
                "Use the Fabric weekly inference interval, not a second monthly schedule"
            )
        if self.governance.bias_limits:
            lower, upper = self.governance.bias_limits
            if lower > upper:
                raise ValueError("Bias lower limit cannot exceed upper limit")
        return self

    def require_activation_ready(self) -> None:
        """Check configuration prerequisites; deployed evidence is verified separately."""
        missing: list[str] = []
        for section in ("azure", "network", "oidc", "fabric", "retention", "notifications"):
            values = getattr(self, section).model_dump()
            required = {
                "azure": (
                    "tenant_id",
                    "subscription_id",
                    "location",
                    "resource_group",
                    "workspace_name",
                    "storage_account_name",
                    "managed_identity_resource_id",
                ),
                "network": (
                    "virtual_network_resource_id",
                    "private_endpoint_subnet_resource_id",
                    "private_dns_zone_resource_ids",
                ),
                "oidc": (
                    "tenant_id",
                    "client_id",
                    "github_repository",
                    "github_branch",
                    "federated_credential_subject",
                ),
                "fabric": (
                    "workspace_id",
                    "lakehouse_id",
                    "pipeline_id",
                    "source_max_age_hours",
                    "source_snapshot_manifest_uri",
                    "source_observations_table",
                    "source_hierarchy_table",
                    "snapshot_classification",
                    "scoring_component_version",
                    "scoring_model_version",
                    "app_client_id",
                    "key_vault_url",
                    "certificate_name",
                    "notebook_connection_id",
                    "sql_server",
                    "sql_database",
                ),
                "retention": (
                    "forecast_days",
                    "source_days",
                    "notification_days",
                    "audit_days",
                    "immutable_archive_uri",
                    "evaluator_storage_uri",
                    "legal_hold_registry_uri",
                    "archive_policy_verified",
                ),
                "notifications": (
                    "sender_address",
                    "allowed_recipient_domains",
                    "dashboard_base_url",
                    "email_endpoint",
                    "admin_recipients",
                    "anomaly_thresholds",
                    "dlq_count_threshold",
                    "dlq_oldest_age_minutes",
                    "independent_action_group_id",
                ),
            }[section]
            for key in required:
                if values[key] is None or values[key] in ("", [], {}):
                    missing.append(f"{section}.{key}")
        for name, value in self.readiness.model_dump().items():
            if not value:
                missing.append(f"readiness.{name}")
        if not self.retention.archive_policy_verified:
            missing.append("retention.archive_policy_verified")
        for name in ("required_approvals", "acceptance_tolerance", "bias_limits"):
            if getattr(self.governance, name) is None:
                missing.append(f"governance.{name}")
        for name in ("compute_name", "dataset_access_identity_resource_id"):
            if not getattr(self.automl, name):
                missing.append(f"automl.{name}")
        for partition in ("train", "validation", "test", "score"):
            for suffix in ("name", "version"):
                if not getattr(self.data, f"{partition}_asset_{suffix}"):
                    missing.append(f"data.{partition}_asset_{suffix}")
        for partition in ("train", "validation", "test", "score", "holdout"):
            if (getattr(self.data, f"{partition}_asset_version") or "").lower() == "latest":
                missing.append(f"data.{partition}_asset_version must be pinned")
        if any(value.lower() == "latest" for value in self.automl.component_versions.values()):
            missing.append("automl.component_versions must be pinned")
        if self.oidc.tenant_id != self.azure.tenant_id:
            missing.append("oidc.tenant_id must match azure.tenant_id")
        expected_subject = f"repo:{self.oidc.github_repository}:environment:{self.environment}"
        if self.oidc.federated_credential_subject != expected_subject:
            missing.append("oidc.federated_credential_subject must bind the protected environment")
        evaluator = self.retention.evaluator_storage_uri
        for label, location in (
            ("archive", self.retention.immutable_archive_uri),
            ("output", self.workflows.output_storage_uri),
            ("source snapshot", self.fabric.source_snapshot_manifest_uri),
            ("legal hold", self.retention.legal_hold_registry_uri),
        ):
            if evaluator and location and _locations_overlap(evaluator, location):
                missing.append(f"{label} and evaluator storage must be distinct")
        if missing:
            raise ValueError("Activation blocked: " + ", ".join(sorted(set(missing))))

    def notebook_parameters(self) -> dict[str, str]:
        """The Fabric Variable Library: one text variable for each deployed setting."""
        parameters = {"environment": self.environment}
        for section, fields in NOTEBOOK_FIELDS.items():
            for field in fields:
                value = getattr(getattr(self, section), field)
                if value is None or value == [] or value == {}:
                    text = ""
                elif isinstance(value, bool):
                    text = str(value).lower()
                elif isinstance(value, list):
                    text = ",".join(value)
                elif isinstance(value, dict):
                    text = json.dumps(value)
                else:
                    text = str(value)
                parameters[f"{section}_{field}"] = text
        return parameters


class NotebookAzureSettings(Settings):
    tenant_id: UUID
    subscription_id: UUID | None = None
    resource_group: str | None = None
    workspace_name: str | None = None


class NotebookSettings(Settings):
    """What a Fabric notebook knows about its environment."""

    environment: Literal["dev", "stage", "prod"]
    azure: NotebookAzureSettings
    fabric: FabricSettings
    retention: RetentionSettings
    notifications: NotificationSettings

    @classmethod
    def from_variables(cls, get: Callable[[str], str]) -> "NotebookSettings":
        content: dict[str, object] = {"environment": get("environment")}
        for section, fields in NOTEBOOK_FIELDS.items():
            texts = {field: get(f"{section}_{field}") for field in fields}
            # A blank variable means "not set", so the default of the field applies.
            content[section] = {
                field: _parse_env_value(section, field, text)
                for field, text in texts.items()
                if text
            }
        return cls.model_validate(content)


def load_environment(
    path: str | Path,
    *,
    for_activation: bool = False,
    overrides: Mapping[str, str] | None = None,
    env_file: str | Path | None = None,
) -> EnvironmentConfig:
    """Load reviewed YAML, then apply the env file and finally process variables."""
    with Path(path).open(encoding="utf-8") as handle:
        content = yaml.safe_load(handle)
    if not isinstance(content, dict):
        raise ValueError("Environment configuration must be a YAML mapping")
    environment_name = content.get("environment")
    if environment_name not in ENVIRONMENTS:
        raise ValueError("Environment must be dev, stage or prod")
    file_values = {} if env_file is None else _read_env_file(env_file)
    for other in ENVIRONMENTS:
        if other != environment_name and any(
            name.startswith(f"PWC_{other.upper()}_") for name in file_values
        ):
            raise ValueError(f"Environment file contains {other} settings, not {environment_name}")
    process_values = os.environ if overrides is None else overrides
    # A blank entry means "not set here", so an unfilled template keeps the YAML value.
    values = {
        name: value.strip()
        for source in (file_values, process_values)
        for name, value in source.items()
        if value.strip()
    }
    for name, (section, field) in DEV_ALIASES.items():
        if name not in values:
            continue
        prefixed = _variable_name(environment_name, section, field)
        if environment_name != "dev":
            raise ValueError(f"Use {prefixed} instead of {name} in {environment_name}")
        _apply_override(content, section, field, values[name])
    prefix = f"PWC_{environment_name.upper()}_"
    fields = {
        _variable_name(environment_name, section, field): (section, field)
        for section, model in _section_models().items()
        for field in model.model_fields
    }
    for name in sorted(values):
        if not name.startswith(prefix):
            continue
        if name == f"{prefix}ENVIRONMENT":
            if values[name] != environment_name:
                raise ValueError(f"{name} does not match the selected {environment_name} YAML")
        elif name not in fields:
            raise ValueError(f"Unknown environment setting: {name}")
        else:
            _apply_override(content, *fields[name], values[name])
    config = EnvironmentConfig.model_validate(content)
    if for_activation:
        config.require_activation_ready()
    return config


def _section_models() -> dict[str, type[Settings]]:
    return {
        name: field.annotation
        for name, field in EnvironmentConfig.model_fields.items()
        if isinstance(field.annotation, type) and issubclass(field.annotation, Settings)
    }


def _variable_name(environment: str, section: str, field: str) -> str:
    return f"PWC_{environment}_{section}_{field}".upper()


def _apply_override(content: dict, section: str, field: str, raw: str) -> None:
    model = _section_models()[section]
    value = _parse_env_value(section, field, raw)
    settings = content.setdefault(section, {})
    if not isinstance(settings, dict):
        raise ValueError(f"{section} must be a YAML mapping")
    if section == "readiness" or (section, field) in REVIEWED_FIELDS:
        reviewed = settings.get(field, model.model_fields[field].default)
        if value != reviewed:
            raise ValueError(
                f"{section}.{field} records an approval; change it in the reviewed YAML"
            )
        return
    settings[field] = value


def _read_env_file(path: str | Path) -> dict[str, str]:
    values: dict[str, str] = {}
    for line_number, raw_line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f"Invalid environment file entry on line {line_number}")
        name, value = line.split("=", 1)
        name = name.strip()
        if not name:
            raise ValueError(f"Missing variable name on line {line_number}")
        if name in values:
            raise ValueError(f"Duplicate variable name on line {line_number}")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]
        values[name] = value
    return values


def _parse_env_value(section: str, field: str, raw: str) -> object:
    """Convert text using the declared field type; errors never repeat the value."""
    annotation = _section_models()[section].model_fields[field].annotation
    options = (annotation, *get_args(annotation))
    kinds = {get_origin(option) or option for option in options}
    try:
        if dict in kinds:
            return json.loads(raw)
        if list in kinds:
            return [item.strip() for item in raw.split(",") if item.strip()]
        if tuple in kinds:
            value = json.loads(raw)
            return tuple(value) if isinstance(value, list) else value
        if bool in kinds:
            return {"true": True, "false": False}[raw.lower()]
        if int in kinds or any(type(option) is int for option in options):
            return int(raw)
        if float in kinds:
            return float(raw)
    except (KeyError, ValueError):
        raise ValueError(f"{section}.{field} has an invalid value") from None
    return raw


def export_notebook_parameters(config: EnvironmentConfig) -> str:
    return json.dumps(config.notebook_parameters(), indent=2)
