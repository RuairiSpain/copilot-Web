"""Typed policy and evidence contracts."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*")
    @classmethod
    def datetime_values_must_include_a_timezone(cls, value: object) -> object:
        if isinstance(value, datetime) and value.utcoffset() is None:
            raise ValueError("datetime values must include a timezone")
        return value


class Profile(StrEnum):
    MINIMAL = "minimal"
    STANDARD = "standard"
    CRITICAL = "critical"


class ArtifactKind(StrEnum):
    WORK_ITEM = "work_item"
    IMPLEMENTATION_SUMMARY = "implementation_summary"
    RESEARCH = "research"
    PLAN = "plan"
    ARCHITECTURE = "architecture"
    REVIEW = "review"
    SECURITY = "security"
    TESTS = "tests"
    APPROVAL = "approval"
    IMPLEMENTATION = "implementation"
    RELEASE = "release"
    EXCEPTION = "exception"
    OPERATION = "operation"


class RetentionSettings(StrictModel):
    days: int = Field(default=365, ge=1, le=36500)
    merged_days: int = Field(default=365, ge=1, le=36500)
    unmerged_days: int = Field(default=90, ge=1, le=36500)
    abandoned_days: int = Field(default=30, ge=1, le=36500)
    failed_days: int = Field(default=90, ge=1, le=36500)
    operational_days: int = Field(default=365, ge=1, le=36500)
    partition: Literal["monthly", "annual", "none"] = "monthly"
    protect_active: bool = True


class IntegrationSettings(StrictModel):
    github_issues: bool = True
    github_projects: bool = False
    azure_devops: bool = False
    actions: bool = True
    releases: bool = True
    code_scanning: bool = False
    secret_scanning: bool = False
    dependabot: bool = False
    audit_log: bool = False
    copilot_usage: bool = False


class PathRule(StrictModel):
    paths: list[str] = Field(min_length=1)
    profile: Profile
    labels: list[str] = Field(default_factory=list)
    work_item_types: list[str] = Field(default_factory=list)
    production_impact: bool | None = None
    priority: int = 0

    @field_validator("paths")
    @classmethod
    def paths_must_be_relative_patterns(cls, paths: list[str]) -> list[str]:
        for pattern in paths:
            if not pattern or pattern.startswith(("/", "\\")) or "\x00" in pattern:
                raise ValueError("rule paths must be non-empty relative patterns")
            if ".." in pattern.replace("\\", "/").split("/"):
                raise ValueError("rule paths may not traverse parent directories")
        return paths


class PolicySettings(StrictModel):
    enabled: bool = True
    profile: Profile = Profile.STANDARD
    criticality: Literal["low", "medium", "high", "critical"] = "medium"
    retention: RetentionSettings = Field(default_factory=RetentionSettings)
    rules: list[PathRule] = Field(default_factory=list)
    artifact_paths: list[str] = Field(
        default_factory=lambda: [".copilot-tracking/**/*.md", ".copilot-tracking/**/*.json"]
    )
    integrations: IntegrationSettings = Field(default_factory=IntegrationSettings)
    approved_hve_versions: list[str] = Field(default_factory=list)
    exception_approvers: set[str] = Field(default_factory=set)
    exception_max_days: int = Field(default=30, ge=1, le=365)
    approval_roles: dict[str, set[str]] = Field(default_factory=dict)
    require_human_pr_approval: bool | None = None
    required_artifacts: set[ArtifactKind] = Field(default_factory=set)

    @field_validator("artifact_paths")
    @classmethod
    def artifact_paths_are_relative_patterns(cls, paths: list[str]) -> list[str]:
        for pattern in paths:
            if not pattern or pattern.startswith(("/", "\\")) or "\x00" in pattern:
                raise ValueError("artifact paths must be non-empty relative patterns")
            if ".." in pattern.replace("\\", "/").split("/"):
                raise ValueError("artifact paths may not traverse parent directories")
        return paths


class PolicyDocument(StrictModel):
    schema_version: Literal[1] = 1
    organization: str | None = None
    parent: str | None = None
    hve_audit: PolicySettings = Field(default_factory=PolicySettings)
    allowed_repo_overrides: set[str] = Field(default_factory=set)

    @field_validator("organization")
    @classmethod
    def normalize_organization(cls, value: str | None) -> str | None:
        return value.casefold() if value else value


class EffectivePolicy(StrictModel):
    enabled: bool
    profile: Profile
    criticality: str
    required_artifacts: set[ArtifactKind]
    conditional_artifacts: set[ArtifactKind]
    retention: RetentionSettings
    integrations: IntegrationSettings
    artifact_paths: list[str]
    approved_hve_versions: list[str]
    exception_approvers: set[str]
    exception_max_days: int
    approval_roles: dict[str, set[str]]
    require_human_pr_approval: bool
    source_chain: list[str]
    selected_by: str


GitObjectId = Annotated[str, Field(pattern=r"^(?:[a-fA-F0-9]{40}|[a-fA-F0-9]{64})$")]
Sha256 = Annotated[str, Field(pattern=r"^[a-fA-F0-9]{64}$")]


class EvidenceSource(StrictModel):
    repository: str
    commit_sha: GitObjectId
    tree_sha: GitObjectId

    @field_validator("repository")
    @classmethod
    def repository_slug(cls, value: str) -> str:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", value):
            raise ValueError("repository must be in owner/name form")
        return value


class EvidenceChange(StrictModel):
    pull_request_number: int | None = Field(default=None, ge=1)
    base_sha: GitObjectId | None = None
    final_head_sha: GitObjectId
    reviewed_commit_sha: GitObjectId | None = None
    test_execution_sha: GitObjectId | None = None
    work_item_ids: list[str] = Field(default_factory=list)
    changed_files: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    work_item_type: str | None = None
    production_impact: bool = False

    @field_validator("changed_files")
    @classmethod
    def changed_paths_are_relative(cls, paths: list[str]) -> list[str]:
        for path in paths:
            if not path or path.startswith(("/", "\\")) or "\x00" in path:
                raise ValueError("changed file paths must be relative")
            if ".." in path.replace("\\", "/").split("/"):
                raise ValueError("changed file paths may not traverse parent directories")
        return paths


class EvidenceArtifact(StrictModel):
    kind: ArtifactKind
    path: str
    sha256: Sha256
    generated_at: datetime

    @field_validator("path")
    @classmethod
    def artifact_path_is_safe(cls, value: str) -> str:
        normalized = value.replace("\\", "/")
        if (
            not normalized
            or normalized.startswith("/")
            or "\x00" in normalized
            or ".." in normalized.split("/")
        ):
            raise ValueError("artifact path must be relative and may not traverse")
        return normalized


class ApprovalRecord(StrictModel):
    approver: str
    role: str
    approved_at: datetime
    artifact_sha256: Sha256
    source_commit_sha: GitObjectId
    pull_request_number: int = Field(ge=1)
    review_state: Literal["approved", "changes_requested", "commented", "dismissed"]
    github_review_id: int | None = None


class ExceptionType(StrEnum):
    EMERGENCY_HOTFIX = "emergency_hotfix"
    AUTOMATED_UPDATE = "automated_update"
    DOCUMENTATION_ONLY = "documentation_only"
    SECURITY_REMEDIATION = "security_remediation"
    GENERATED_CODE = "generated_code"
    LEGACY_MIGRATION = "legacy_migration"
    OTHER = "other"


class ExceptionRecord(StrictModel):
    exception_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    repository: str
    pull_request_number: int | None = Field(default=None, ge=1)
    exception_type: ExceptionType
    reason: str = Field(min_length=8, max_length=2000)
    approved_by: str = Field(min_length=1, max_length=200)
    approved_at: datetime
    expires_at: datetime
    follow_up_required: bool = True
    follow_up_due: datetime | None = None
    artifact_sha256: Sha256 | None = None
    approved_commit_sha: GitObjectId | None = None
    approved_tree_hash: Sha256 | None = None
    github_review_id: int | None = Field(default=None, ge=1)

    @model_validator(mode="after")
    def expiry_must_follow_approval(self) -> ExceptionRecord:
        if self.expires_at <= self.approved_at:
            raise ValueError("exception expiry must be after approval")
        return self


class ExceptionRequest(StrictModel):
    repository: str
    pull_request_number: int = Field(ge=1)
    exception_type: ExceptionType
    reason: str = Field(min_length=8, max_length=2000)
    expires_at: datetime
    follow_up_required: bool = True
    follow_up_due: datetime | None = None

    @model_validator(mode="after")
    def follow_up_must_be_scheduled(self) -> ExceptionRequest:
        if self.follow_up_required and self.follow_up_due is None:
            raise ValueError("required exception follow-up needs a due date")
        if not self.follow_up_required and self.follow_up_due is not None:
            raise ValueError("follow-up due date is not allowed when follow-up is disabled")
        return self


class EvidenceSnapshot(StrictModel):
    schema_version: Literal[1] = 1
    snapshot_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    source: EvidenceSource
    change: EvidenceChange
    generated_at: datetime
    hve_version: str | None = None
    artifacts: list[EvidenceArtifact] = Field(default_factory=list)
    approvals: list[ApprovalRecord] = Field(default_factory=list)
    active: bool = False
    protected: bool = False
    category: Literal["merged", "unmerged", "abandoned", "failed", "operational"] = "unmerged"
    metadata: dict[str, str] = Field(default_factory=dict)
    exception: ExceptionRecord | None = None

    @model_validator(mode="after")
    def source_and_change_heads_must_match(self) -> EvidenceSnapshot:
        if self.source.commit_sha != self.change.final_head_sha:
            raise ValueError("snapshot source commit must match the final PR head")
        return self


class TraceLink(StrictModel):
    link_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    tenant: str
    repository: str
    relation: Literal[
        "requirement",
        "plan",
        "implementation",
        "test",
        "approval",
        "security_finding",
        "pull_request",
        "release",
        "work_item",
    ]
    source_id: str = Field(min_length=1, max_length=500)
    target_id: str = Field(min_length=1, max_length=500)
    source_sha256: Sha256 | None = None
    recorded_at: datetime
    recorded_by: str
    verified: bool = False


class SecurityFinding(StrictModel):
    finding_id: str
    tenant: str
    repository: str
    source: Literal["code_scanning", "secret_scanning", "dependabot", "manual"]
    severity: Literal["critical", "high", "medium", "low", "warning", "unknown"]
    state: Literal["open", "closed", "fixed", "dismissed", "unavailable"]
    title: str
    url: str | None = None
    first_seen: datetime | None = None
    resolved_at: datetime | None = None
    related_pull_requests: list[int] = Field(default_factory=list)

    @field_validator("url")
    @classmethod
    def safe_https_url(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = urlsplit(value)
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username
            or parsed.password
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError(
                "security finding URLs must be HTTPS without credentials or query data"
            )
        return value


class OperationRecord(StrictModel):
    operation_id: str = Field(pattern=r"^[a-f0-9]{24}$")
    operation: str
    tenant: str
    repository: str
    started_at: datetime
    completed_at: datetime | None = None
    state: Literal["pending", "running", "failed", "completed"]
    attempts: int = Field(default=0, ge=0)
    snapshot_id: str | None = None
    audit_repository: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
    error_code: str | None = None
    error_message: str | None = None

    @field_validator("error_message")
    @classmethod
    def error_message_must_not_look_like_a_secret(cls, value: str | None) -> str | None:
        if value and re.search(r"(?i)(token|secret|password)\s*[=:]\s*\S+", value):
            raise ValueError("operation error messages must not contain credential values")
        return value


class ValidationFinding(StrictModel):
    code: str
    message: str
    severity: Literal["error", "warning", "info"] = "error"
    artifact_path: str | None = None


class ValidationReport(StrictModel):
    repository: str
    snapshot_id: str
    checked_at: datetime
    final_head_sha: GitObjectId
    source_tree_hash: Sha256
    valid: bool
    findings: list[ValidationFinding] = Field(default_factory=list)
    required_artifacts: set[ArtifactKind] = Field(default_factory=set)
    present_artifacts: set[ArtifactKind] = Field(default_factory=set)


class RepositoryRegistration(StrictModel):
    tenant: str
    repository: str
    enabled: bool = True
    audit_repository: str | None = None
    policy_sha256: Sha256 | None = None
    onboarded_at: datetime
    offboarded_at: datetime | None = None
    last_archive_at: datetime | None = None
    policy_drift: bool = False
