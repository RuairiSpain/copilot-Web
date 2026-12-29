"""Rebuild local evidence indexes from explicitly selected remote archives."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

from pydantic import ValidationError

from hve_audit.github import GitHubClient, GitHubError
from hve_audit.models import EvidenceSnapshot, ValidationReport
from hve_audit.storage import LocalArchive, StoreError


def audit_repository_source(client: GitHubClient, audit_repository: str) -> str:
    details = client.verify_private_audit_repository(audit_repository)
    prefix = "Private HVE Audit evidence for "
    description = details.get("description")
    if not isinstance(description, str) or not description.startswith(prefix):
        raise StoreError("audit repository source description is invalid")
    source = description[len(prefix) :]
    source_owner, _ = client._slug(source)
    audit_owner, _ = client._slug(audit_repository)
    if source_owner.casefold() != audit_owner.casefold():
        raise StoreError("audit and source repository owners do not match")
    return source


def import_audit_repository(
    store: LocalArchive,
    client: GitHubClient,
    audit_repository: str,
    *,
    trusted_signing_key: Path | None = None,
) -> dict[str, int | str | bool]:
    # Kept local because attestation also verifies the audit repository identity.
    from hve_audit.attestation import trusted_key_id, verify_remote_snapshot

    if trusted_signing_key is not None:
        trusted_key_id(trusted_signing_key)
    source = audit_repository_source(client, audit_repository)
    ref = client.branch_head(audit_repository)
    store.mark_remote_index_import(repository=source)
    try:
        entries = client.list_content_entries(audit_repository, "snapshots", ref=ref)
    except GitHubError as exc:
        if exc.status != 404:
            raise
        client.list_content_entries(audit_repository, "", ref=ref)
        entries = []
    if len(entries) >= 1000:
        raise StoreError("remote snapshot listing may be truncated")
    seen: set[str] = set()
    for entry in entries:
        path = entry.get("path")
        if (
            entry.get("type") != "file"
            or not isinstance(path, str)
            or not re.fullmatch(r"snapshots/[a-f0-9]{24}\.json", path)
            or path in seen
        ):
            raise StoreError("remote snapshot listing contains an unexpected entry")
        seen.add(path)
    imported = 0
    existing = 0
    claims = 0
    for path in sorted(seen):
        content = client.get_content(audit_repository, path, ref=ref)
        try:
            snapshot = EvidenceSnapshot.model_validate_json(content)
        except (ValidationError, ValueError) as exc:
            raise StoreError("remote snapshot manifest failed validation") from exc
        if (
            path != f"snapshots/{snapshot.snapshot_id}.json"
            or snapshot.source.repository.casefold() != source.casefold()
        ):
            raise StoreError("remote snapshot identity or source is inconsistent")
        if trusted_signing_key is not None:
            verify_remote_snapshot(
                client,
                audit_repository,
                snapshot.snapshot_id,
                public_key=trusted_signing_key,
                ref=ref,
            )
        objects = {
            digest: client.get_content(
                audit_repository,
                f"objects/sha256/{digest[:2]}/{digest}",
                ref=ref,
            )
            for digest in {artifact.sha256 for artifact in snapshot.artifacts}
        }
        if store.import_snapshot(snapshot, objects):
            imported += 1
        else:
            existing += 1
        report_directory = f"validation-reports/{snapshot.snapshot_id}"
        try:
            report_entries = client.list_content_entries(
                audit_repository, report_directory, ref=ref
            )
        except GitHubError as exc:
            if exc.status != 404:
                raise
            report_entries = []
        if len(report_entries) >= 1000:
            raise StoreError("remote validation report listing may be truncated")
        report_paths: set[str] = set()
        for entry in report_entries:
            report_path = entry.get("path")
            if (
                entry.get("type") != "file"
                or not isinstance(report_path, str)
                or not re.fullmatch(rf"{report_directory}/[a-f0-9]{{64}}\.json", report_path)
                or report_path in report_paths
            ):
                raise StoreError("remote validation report listing contains an unexpected entry")
            report_paths.add(report_path)
        for report_path in sorted(report_paths):
            report_content = client.get_content(audit_repository, report_path, ref=ref)
            if hashlib.sha256(report_content).hexdigest() != report_path.rsplit("/", 1)[
                -1
            ].removesuffix(".json"):
                raise StoreError("remote validation report failed its SHA-256 integrity check")
            try:
                report = ValidationReport.model_validate_json(report_content)
            except (ValidationError, ValueError) as exc:
                raise StoreError("remote validation report failed validation") from exc
            store.import_historical_validation_claim(
                report,
                snapshot=snapshot,
                content=report_content,
                audit_repository=audit_repository,
                archive_commit=ref,
            )
            claims += 1
    return {
        "audit_repository": audit_repository,
        "source_repository": source,
        "archive_commit": ref,
        "signature_verification_required": trusted_signing_key is not None,
        "imported": imported,
        "already_present": existing,
        "historical_validation_claims_seen": claims,
    }
