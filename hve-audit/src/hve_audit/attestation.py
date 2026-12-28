"""Detached, administrator-keyed signatures for remote snapshot manifests."""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Literal

from pydantic import Field, ValidationError

from hve_audit.github import GitHubClient, GitHubError
from hve_audit.index import audit_repository_source
from hve_audit.models import EvidenceSnapshot, StrictModel
from hve_audit.security import scan_for_secrets
from hve_audit.storage import StoreError, verify_snapshot_integrity

_ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")
_DOMAIN = b"hve-audit-manifest-signature-v1\0"


class ManifestSignature(StrictModel):
    schema_version: Literal[1] = 1
    algorithm: Literal["ed25519"] = "ed25519"
    key_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    manifest_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    signature: str


def _key_path(path: Path, *, private: bool) -> Path:
    key = path.expanduser()
    if key.is_symlink():
        raise StoreError("signing and verification keys may not be symbolic links")
    try:
        info = key.stat()
    except OSError as exc:
        raise StoreError("signing or verification key is unavailable") from exc
    if not stat.S_ISREG(info.st_mode) or info.st_size > 100_000:
        raise StoreError("signing or verification key must be a small regular file")
    if private and os.name != "nt" and info.st_mode & 0o077:
        raise StoreError("private signing key must not be accessible to group or other users")
    return key.resolve(strict=True)


def _openssl(*args: str) -> bytes:
    env = {key: os.environ[key] for key in ("PATH", "SYSTEMROOT", "WINDIR") if key in os.environ}
    try:
        result = subprocess.run(  # noqa: S603 - fixed executable, controlled arguments, no shell.
            ["openssl", *args],  # noqa: S607
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=env,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise StoreError("OpenSSL signing or verification is unavailable") from exc
    if result.returncode:
        raise StoreError("OpenSSL signing or verification failed")
    return result.stdout


def _public_key_der(path: Path, *, private: bool) -> bytes:
    arguments = ["pkey"]
    if not private:
        arguments.append("-pubin")
    der = _openssl(*arguments, "-in", str(path), "-pubout", "-outform", "DER")
    if len(der) != 44 or not der.startswith(_ED25519_SPKI_PREFIX):
        raise StoreError("signing and verification keys must be Ed25519 keys")
    return der


def trusted_key_id(public_key: Path) -> str:
    key = _key_path(public_key, private=False)
    return hashlib.sha256(_public_key_der(key, private=False)).hexdigest()


def _signed_message(repository: str, snapshot_id: str, manifest: bytes) -> bytes:
    return (
        _DOMAIN
        + repository.casefold().encode("ascii")
        + b"\0"
        + snapshot_id.encode("ascii")
        + b"\0"
        + manifest
    )


def _signature_path(snapshot_id: str, digest: str, key_id: str) -> str:
    return f"signatures/{snapshot_id}/{digest}-{key_id}.json"


def _remote_snapshot(
    client: GitHubClient, repository: str, snapshot_id: str, *, ref: str
) -> tuple[bytes, EvidenceSnapshot, dict[str, bytes]]:
    if not re.fullmatch(r"[a-f0-9]{24}", snapshot_id):
        raise StoreError("snapshot id must be 24 lowercase hexadecimal characters")
    source = audit_repository_source(client, repository)
    manifest = client.get_content(repository, f"snapshots/{snapshot_id}.json", ref=ref)
    try:
        snapshot = EvidenceSnapshot.model_validate_json(manifest)
    except (ValidationError, ValueError) as exc:
        raise StoreError("remote snapshot manifest failed validation") from exc
    if (
        snapshot.snapshot_id != snapshot_id
        or snapshot.source.repository.casefold() != source.casefold()
    ):
        raise StoreError("remote snapshot identity or source is inconsistent")
    objects = {
        digest: client.get_content(repository, f"objects/sha256/{digest[:2]}/{digest}", ref=ref)
        for digest in {artifact.sha256 for artifact in snapshot.artifacts}
    }
    verify_snapshot_integrity(snapshot, objects)
    return manifest, snapshot, objects


def sign_remote_snapshot(
    client: GitHubClient, repository: str, snapshot_id: str, *, private_key: Path
) -> dict[str, str | bool]:
    key = _key_path(private_key, private=True)
    key_id = hashlib.sha256(_public_key_der(key, private=True)).hexdigest()
    ref = client.branch_head(repository)
    manifest, _, objects = _remote_snapshot(client, repository, snapshot_id, ref=ref)
    digest = hashlib.sha256(manifest).hexdigest()
    with tempfile.TemporaryDirectory(prefix="hve-audit-sign-") as directory:
        message = Path(directory) / "message"
        message.write_bytes(_signed_message(repository, snapshot_id, manifest))
        signature = _openssl("pkeyutl", "-sign", "-inkey", str(key), "-rawin", "-in", str(message))
    if len(signature) != 64:
        raise StoreError("OpenSSL returned an invalid Ed25519 signature")
    record = ManifestSignature(
        key_id=key_id,
        manifest_sha256=digest,
        signature=base64.b64encode(signature).decode("ascii"),
    )
    content = json.dumps(
        record.model_dump(mode="json"), sort_keys=True, separators=(",", ":")
    ).encode()
    scan_for_secrets([manifest, *objects.values(), content])
    path = _signature_path(snapshot_id, digest, key_id)
    try:
        existing = client.get_content(repository, path, ref=ref)
    except GitHubError as exc:
        if exc.status != 404:
            raise
    else:
        if existing != content:
            raise StoreError("signature path already exists with conflicting content")
        return {"created": False, "archive_commit": ref, "key_id": key_id}
    commit = client.commit_files(
        repository,
        {path: content},
        f"Sign HVE snapshot {snapshot_id}",
        expected_parent=ref,
    )
    if client.get_content(repository, path, ref=commit) != content:
        raise StoreError("snapshot signature was not persisted")
    current_manifest, _, _ = _remote_snapshot(client, repository, snapshot_id, ref=commit)
    if current_manifest != manifest:
        raise StoreError("snapshot changed while the signature was being published")
    return {"created": True, "archive_commit": commit, "key_id": key_id}


def verify_remote_snapshot(
    client: GitHubClient,
    repository: str,
    snapshot_id: str,
    *,
    public_key: Path,
    ref: str | None = None,
) -> dict[str, str | bool]:
    key = _key_path(public_key, private=False)
    key_id = trusted_key_id(key)
    if ref is None:
        ref = client.branch_head(repository)
    elif not re.fullmatch(r"[a-fA-F0-9]{40}", ref):
        raise StoreError("signature verification ref must be a full archive commit SHA")
    manifest, _, _ = _remote_snapshot(client, repository, snapshot_id, ref=ref)
    digest = hashlib.sha256(manifest).hexdigest()
    path = _signature_path(snapshot_id, digest, key_id)
    try:
        content = client.get_content(repository, path, ref=ref)
    except GitHubError as exc:
        if exc.status == 404:
            raise StoreError("no signature matches the current manifest and trusted key") from exc
        raise
    try:
        record = ManifestSignature.model_validate_json(content)
        signature = base64.b64decode(record.signature, validate=True)
    except (ValidationError, ValueError, binascii.Error) as exc:
        raise StoreError("remote snapshot signature is invalid") from exc
    if record.key_id != key_id or record.manifest_sha256 != digest or len(signature) != 64:
        raise StoreError("remote snapshot signature metadata does not match")
    with tempfile.TemporaryDirectory(prefix="hve-audit-verify-") as directory:
        message = Path(directory) / "message"
        signed = Path(directory) / "signature"
        message.write_bytes(_signed_message(repository, snapshot_id, manifest))
        signed.write_bytes(signature)
        _openssl(
            "pkeyutl",
            "-verify",
            "-pubin",
            "-inkey",
            str(key),
            "-rawin",
            "-in",
            str(message),
            "-sigfile",
            str(signed),
        )
    return {"signature_valid": True, "archive_commit": ref, "key_id": key_id}
