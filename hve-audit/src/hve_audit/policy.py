"""Policy loading, safe inheritance, and deterministic profile selection."""

from __future__ import annotations

import copy
import fnmatch
import os
import tempfile
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from hve_audit.models import (
    ArtifactKind,
    EffectivePolicy,
    PolicyDocument,
    PolicySettings,
    Profile,
)


class PolicyError(ValueError):
    """Raised when policy input is invalid or attempts an unauthorized override."""


PROFILE_RANK = {
    Profile.MINIMAL: 0,
    Profile.STANDARD: 1,
    Profile.CRITICAL: 2,
}

PROFILE_REQUIREMENTS: dict[Profile, tuple[set[ArtifactKind], set[ArtifactKind]]] = {
    Profile.MINIMAL: (
        {ArtifactKind.WORK_ITEM, ArtifactKind.IMPLEMENTATION_SUMMARY},
        {ArtifactKind.TESTS},
    ),
    Profile.STANDARD: (
        {
            ArtifactKind.WORK_ITEM,
            ArtifactKind.IMPLEMENTATION_SUMMARY,
            ArtifactKind.PLAN,
            ArtifactKind.REVIEW,
            ArtifactKind.TESTS,
        },
        {ArtifactKind.RESEARCH, ArtifactKind.ARCHITECTURE, ArtifactKind.SECURITY},
    ),
    Profile.CRITICAL: (
        {
            ArtifactKind.WORK_ITEM,
            ArtifactKind.IMPLEMENTATION_SUMMARY,
            ArtifactKind.RESEARCH,
            ArtifactKind.PLAN,
            ArtifactKind.ARCHITECTURE,
            ArtifactKind.REVIEW,
            ArtifactKind.SECURITY,
            ArtifactKind.TESTS,
            ArtifactKind.APPROVAL,
        },
        set(),
    ),
}

_REPO_OVERRIDE_PATHS = {
    "enabled",
    "profile",
    "criticality",
    "retention",
    "retention.days",
    "rules",
    "artifact_paths",
    "integrations",
    "required_artifacts",
    "approved_hve_versions",
    "exception_approvers",
    "exception_max_days",
    "approval_roles",
    "require_human_pr_approval",
}


def load_policy(path: Path) -> PolicyDocument:
    """Load a policy YAML file without allowing arbitrary Python object tags."""
    if path.is_symlink():
        raise PolicyError("policy file may not be a symbolic link")
    try:
        if path.stat().st_size > 1_000_000:
            raise PolicyError("policy file exceeds 1 MB limit")
        with path.open(encoding="utf-8") as policy_file:
            data = yaml.safe_load(policy_file)
    except OSError as exc:
        raise PolicyError(f"cannot read policy file {path}: {exc.strerror}") from exc
    except yaml.YAMLError as exc:
        raise PolicyError(
            f"invalid policy YAML in {path}: {getattr(exc, 'problem', 'parse error')}"
        ) from exc
    if not isinstance(data, dict):
        raise PolicyError(f"policy file {path} must contain a YAML object")
    return parse_policy_document(data, source=str(path))


def parse_policy_document(data: Any, *, source: str = "policy content") -> PolicyDocument:
    """Validate a policy document already read from a trusted source."""
    if not isinstance(data, dict):
        raise PolicyError(f"{source} must contain a YAML object")
    try:
        return PolicyDocument.model_validate(data)
    except ValidationError as exc:
        errors = exc.errors(include_input=False)
        details = ", ".join(
            f"{'.'.join(str(part) for part in error['loc'])}: {error['type']}"
            for error in errors[:20]
        )
        raise PolicyError(f"{source} failed validation ({details})") from exc


def load_policy_content(content: bytes, *, source: str = "policy content") -> PolicyDocument:
    """Safely parse a policy document loaded from a Git commit or API response."""
    if len(content) > 1_000_000:
        raise PolicyError(f"{source} exceeds 1 MB limit")
    try:
        data = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        raise PolicyError(
            f"invalid policy YAML in {source}: {getattr(exc, 'problem', 'parse error')}"
        ) from exc
    return parse_policy_document(data, source=source)


def write_policy(path: Path, policy: PolicyDocument, *, force: bool = False) -> None:
    """Write a policy document atomically, refusing to replace by default."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_symlink():
        raise PolicyError("refusing to overwrite a symbolic link as policy")
    if path.exists() and not force:
        raise PolicyError(f"refusing to overwrite existing policy: {path}")
    text = yaml.safe_dump(
        policy.model_dump(mode="json", exclude_none=True, exclude_unset=True),
        sort_keys=False,
        allow_unicode=False,
    )
    temp_name: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=path.parent, delete=False
        ) as temp:
            temp_name = Path(temp.name)
            os.chmod(temp_name, 0o600)
            temp.write(text)
            temp.flush()
            os.fsync(temp.fileno())
        if path.exists() and not force:
            raise PolicyError(f"refusing to overwrite existing policy: {path}")
        os.replace(temp_name, path)
    except PolicyError:
        if temp_name is not None:
            temp_name.unlink(missing_ok=True)
        raise
    except OSError as exc:
        if temp_name is not None:
            temp_name.unlink(missing_ok=True)
        raise PolicyError(f"cannot write policy file {path}: {exc.strerror}") from exc


def _explicit_override_paths(settings: PolicySettings) -> set[str]:
    explicit = set(settings.model_fields_set)
    paths: set[str] = set()
    for field in explicit:
        value = getattr(settings, field)
        if field == "retention":
            paths.update(f"retention.{name}" for name in value.model_fields_set)
            if not value.model_fields_set:
                paths.add("retention")
        elif field == "integrations":
            paths.update(f"integrations.{name}" for name in value.model_fields_set)
            if not value.model_fields_set:
                paths.add("integrations")
        else:
            paths.add(field)
    return paths


def _merge_settings(
    base: PolicySettings,
    overlay: PolicySettings,
    explicit: set[str],
    allowed: set[str] | None = None,
    *,
    repo_layer: bool = False,
) -> PolicySettings:
    merged = base.model_dump(mode="python", exclude_unset=True)
    base_data = base.model_dump(mode="python")
    overlay_data = overlay.model_dump(mode="python")
    for path in sorted(explicit):
        top_level = path.split(".", 1)[0]
        if path not in _REPO_OVERRIDE_PATHS and top_level not in _REPO_OVERRIDE_PATHS:
            raise PolicyError(f"unsupported policy override path: {path}")
        if repo_layer and path in {"exception_approvers", "approval_roles"}:
            raise PolicyError(f"repository policy may not change {path}")
        allowed_by_org = allowed is None or path in allowed or path.split(".", 1)[0] in allowed
        if repo_layer and not allowed_by_org:
            current: Any = base_data
            proposed: Any = overlay_data
            for part in path.split("."):
                current = current.get(part) if isinstance(current, dict) else None
                proposed = proposed.get(part) if isinstance(proposed, dict) else None
            if current != proposed:
                raise PolicyError(f"repository policy may not override {path}")
            continue
        current = merged
        proposed = overlay_data
        parts = path.split(".")
        if repo_layer and path == "rules":
            current_rules = merged.get("rules", [])
            overlay_rules = overlay_data.get("rules", [])
            merged["rules"] = current_rules + [
                rule for rule in overlay_rules if rule not in current_rules
            ]
            continue
        for part in parts[:-1]:
            current = current.setdefault(part, {})
            proposed = proposed.get(part, {})
        current[parts[-1]] = copy.deepcopy(proposed[parts[-1]])
    return PolicySettings.model_validate(merged)


def _matches_rule(
    rule: Any,
    changed_paths: list[str],
    labels: set[str],
    work_item_type: str | None,
    production_impact: bool,
) -> bool:
    path_match = bool(changed_paths) and any(
        fnmatch.fnmatchcase(path.replace("\\", "/"), pattern)
        for path in changed_paths
        for pattern in rule.paths
    )
    label_match = not rule.labels or bool(
        labels.intersection(label.casefold() for label in rule.labels)
    )
    type_match = not rule.work_item_types or (
        work_item_type is not None
        and work_item_type.casefold() in {item.casefold() for item in rule.work_item_types}
    )
    impact_match = rule.production_impact is None or rule.production_impact == production_impact
    return path_match and label_match and type_match and impact_match


class PolicyEngine:
    """Resolve organization, central, and repository policy without silent weakening."""

    def resolve(
        self,
        organization: PolicyDocument,
        central: PolicyDocument | None = None,
        repository: PolicyDocument | None = None,
        *,
        changed_paths: list[str] | None = None,
        labels: list[str] | None = None,
        work_item_type: str | None = None,
        production_impact: bool = False,
    ) -> EffectivePolicy:
        changed_paths = [path.replace("\\", "/") for path in (changed_paths or [])]
        labels_set = {label.casefold() for label in (labels or [])}
        settings = organization.hve_audit
        chain = [organization.organization or "organization-default"]
        allowed = organization.allowed_repo_overrides

        if central is not None:
            settings = _merge_settings(
                settings,
                central.hve_audit,
                _explicit_override_paths(central.hve_audit),
            )
            chain.append(central.organization or "central-policy")

        central_settings = settings
        if repository is not None:
            settings = _merge_settings(
                settings,
                repository.hve_audit,
                _explicit_override_paths(repository.hve_audit),
                allowed,
                repo_layer=True,
            )
            chain.append(f"repository:{repository.organization or 'local'}")

        matching_rules = [
            rule
            for rule in settings.rules
            if _matches_rule(
                rule,
                changed_paths,
                labels_set,
                work_item_type,
                production_impact,
            )
        ]
        if matching_rules:
            matching_rules.sort(
                key=lambda rule: (PROFILE_RANK[rule.profile], rule.priority), reverse=True
            )
            selected = matching_rules[0].profile
            selected_by = f"policy rule priority {matching_rules[0].priority}"
        else:
            selected = settings.profile
            selected_by = "effective policy profile"

        central_profiles = [organization.hve_audit.profile, central_settings.profile]
        for rule in (*organization.hve_audit.rules, *central_settings.rules):
            if _matches_rule(rule, changed_paths, labels_set, work_item_type, production_impact):
                central_profiles.append(rule.profile)
        central_floor = max(central_profiles, key=PROFILE_RANK.__getitem__)
        floor = max([central_floor, settings.profile], key=PROFILE_RANK.__getitem__)
        if PROFILE_RANK[selected] < PROFILE_RANK[floor]:
            selected = floor
            selected_by = "organization or central policy minimum"

        criticality_rank = {"low": 0, "medium": 1, "high": 2, "critical": 3}
        criticality = max(
            (
                organization.hve_audit.criticality,
                central_settings.criticality,
                settings.criticality,
            ),
            key=criticality_rank.__getitem__,
        )
        if production_impact or criticality == "critical":
            selected = Profile.CRITICAL
            selected_by = "production impact or critical repository"
        elif (
            criticality == "high"
            and PROFILE_RANK[selected] < PROFILE_RANK[Profile.STANDARD]
        ):
            selected = Profile.STANDARD
            selected_by = "high repository criticality"

        required, conditional = PROFILE_REQUIREMENTS[selected]
        required = (
            set(required)
            | organization.hve_audit.required_artifacts
            | central_settings.required_artifacts
            | settings.required_artifacts
        )
        conditional = set(conditional) - required
        pr_approval = settings.require_human_pr_approval
        if pr_approval is None:
            pr_approval = selected != Profile.MINIMAL
        for central_policy, central_profile in (
            (organization.hve_audit, organization.hve_audit.profile),
            (central_settings, central_floor),
        ):
            central_approval = central_policy.require_human_pr_approval
            if central_approval is None:
                central_approval = central_profile != Profile.MINIMAL
            pr_approval = pr_approval or central_approval
        if pr_approval:
            required.add(ArtifactKind.APPROVAL)
            conditional.discard(ArtifactKind.APPROVAL)

        return EffectivePolicy(
            enabled=settings.enabled,
            profile=selected,
            criticality=criticality,
            required_artifacts=required,
            conditional_artifacts=conditional,
            retention=settings.retention,
            integrations=settings.integrations,
            artifact_paths=settings.artifact_paths,
            approved_hve_versions=settings.approved_hve_versions,
            exception_approvers=settings.exception_approvers,
            exception_max_days=settings.exception_max_days,
            approval_roles=settings.approval_roles,
            require_human_pr_approval=pr_approval,
            source_chain=chain,
            selected_by=selected_by,
        )
