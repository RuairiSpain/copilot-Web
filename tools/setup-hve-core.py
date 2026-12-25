#!/usr/bin/env python3
"""Safely extract the reviewed HVE Core snapshot included at repository root."""

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import tempfile
import zipfile


EXPECTED_SHA256 = "38effa6069964cc9f4b7621ea2b13ddd779eb8536b7e3220f4966c874ed5e51c"
EXPECTED_VERSION = "3.2.2"
ARCHIVE_ROOT = "hve-core-main"
MAX_ENTRIES = 5000
MAX_UNCOMPRESSED_BYTES = 100_000_000


def fail(message):
    raise SystemExit(message)


def safe_members(archive):
    infos = archive.infolist()
    if len(infos) > MAX_ENTRIES:
        fail(f"Archive has too many entries: {len(infos)}")
    total = sum(info.file_size for info in infos)
    if total > MAX_UNCOMPRESSED_BYTES:
        fail(f"Archive exceeds the {MAX_UNCOMPRESSED_BYTES}-byte extraction limit")

    seen = set()
    root = ARCHIVE_ROOT + "/"
    for info in infos:
        path = PurePosixPath(info.filename)
        mode = info.external_attr >> 16
        file_type = stat.S_IFMT(mode)
        if (path.is_absolute() or ".." in path.parts or
                not info.filename.startswith(root) or
                stat.S_ISLNK(mode) or
                (info.is_dir() and file_type not in (0, stat.S_IFDIR)) or
                (not info.is_dir() and file_type not in (0, stat.S_IFREG))):
            fail(f"Unsafe archive entry: {info.filename}")
        relative = PurePosixPath(*path.parts[1:])
        if not relative.parts:
            continue
        normalized = relative.as_posix().rstrip("/")
        if normalized in seen:
            fail(f"Duplicate archive entry: {info.filename}")
        seen.add(normalized)
    return infos


def extract_snapshot(archive_path, destination):
    digest = hashlib.sha256(archive_path.read_bytes()).hexdigest()
    if digest != EXPECTED_SHA256:
        fail(
            "HVE archive checksum mismatch. Expected the reviewed repository "
            f"snapshot {EXPECTED_SHA256}, got {digest}."
        )
    if destination.exists():
        fail(f"Refusing to overwrite existing HVE directory: {destination}")

    destination.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(prefix=".hve-core-stage-", dir=destination.parent))
    try:
        with zipfile.ZipFile(archive_path) as archive:
            members = safe_members(archive)
            for info in members:
                path = PurePosixPath(info.filename)
                relative = Path(*path.parts[1:])
                if not relative.parts:
                    continue
                target = staging / relative
                if not target.resolve().is_relative_to(staging.resolve()):
                    fail(f"Archive path escapes extraction directory: {info.filename}")
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(info) as source, target.open("xb") as output:
                    shutil.copyfileobj(source, output)

        manifest_path = staging / "plugin.json"
        marketplace_path = staging / ".github" / "plugin" / "marketplace.json"
        license_path = staging / "LICENSE"
        for required in (manifest_path, marketplace_path, license_path):
            if not required.is_file():
                fail(f"Required HVE file missing: {required.relative_to(staging)}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        marketplace = json.loads(marketplace_path.read_text(encoding="utf-8"))
        if manifest.get("name") != "hve-core" or manifest.get("version") != EXPECTED_VERSION:
            fail("HVE plugin identity/version differs from the reviewed snapshot.")
        if marketplace.get("name") != "hve-core":
            fail("Unexpected HVE marketplace identity.")
        entry = next((p for p in marketplace.get("plugins", []) if p.get("name") == "hve-core"), None)
        if not entry or entry.get("version") != EXPECTED_VERSION or entry.get("source") != ".":
            fail("HVE marketplace catalog does not match the reviewed root plugin.")
        if entry.get("license") != "MIT":
            fail("Expected the upstream MIT license declaration.")

        (staging / ".race-iq-hve-snapshot.json").write_text(
            json.dumps({"sha256": digest, "version": EXPECTED_VERSION}, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(staging, destination)
    except Exception:
        if staging.exists():
            shutil.rmtree(staging)
        raise


def main():
    repo = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=repo / "hve-core-main.zip")
    parser.add_argument("--destination", type=Path, default=repo / ".hve-core")
    args = parser.parse_args()
    archive_path = args.archive.resolve()
    destination = args.destination.resolve()
    if not archive_path.is_file():
        fail(f"HVE source archive not found: {archive_path}")
    extract_snapshot(archive_path, destination)
    print(f"Extracted HVE Core {EXPECTED_VERSION} to {destination}")
    print("Start a new Copilot session and verify /rpi and /code-review.")


if __name__ == "__main__":
    main()
