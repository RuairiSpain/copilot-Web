"""Restricted intake only. Training jobs must consume published Parquet, not workbooks."""

import logging
import os
import shutil
import stat
import zipfile
from collections.abc import Mapping
from pathlib import Path
from uuid import uuid4

import pandas as pd

from pwc_kpi_forecasting.schema import (
    ALL_KPIS,
    EXPECTED_PARTITIONS,
    LAST_CLOSED_MONTH,
    PUBLISHED_HIERARCHY_COLUMNS,
    PUBLISHED_KPI_METADATA_COLUMNS,
    REQUIRED_HIERARCHY_COLUMNS,
    REQUIRED_KPI_METADATA_COLUMNS,
)
from pwc_kpi_forecasting.validation import (
    DEFAULT_ROUNDING_UNIT,
    NUMERIC_COLUMNS,
    ValidationIssue,
    raise_on_errors,
    validate_additive_reconciliation,
    validate_hierarchy,
    validate_observation_hierarchy,
    validate_observations,
    validate_training_cutoff,
    validate_weighted_reconciliation,
)

LOGGER = logging.getLogger(__name__)
PARTITION_RANGES = {
    "train": ("2021-06-01", "2024-05-01"),
    "validation": ("2024-06-01", "2025-05-01"),
    "test": ("2025-06-01", "2026-05-01"),
    "score": ("2026-06-01", "2027-05-01"),
    "holdout_truth": ("2026-12-01", "2027-05-01"),
}
PUBLISHED_PARTITIONS = ("train", "validation", "test", "score")
OBSERVATION_PARTITIONS = (*PUBLISHED_PARTITIONS, "holdout_truth")
MAX_WORKBOOK_BYTES = 250 * 1024**2
MAX_EXPANDED_BYTES = 4 * 1024**3


def _sheet_name(names: list[str], expected: str) -> str:
    matches = [name for name in names if name.casefold() == expected.casefold()]
    if not matches:
        raise ValueError(f"Workbook is missing required worksheet: {expected}")
    return matches[0]


def _check_workbook_size(workbook: Path) -> None:
    if workbook.stat().st_size > MAX_WORKBOOK_BYTES:
        raise ValueError("Workbook exceeds the permitted file size")
    with zipfile.ZipFile(workbook) as archive:
        if sum(entry.file_size for entry in archive.infolist()) > MAX_EXPANDED_BYTES:
            raise ValueError("Workbook exceeds the permitted expanded size")


def _project(
    frame: pd.DataFrame, name: str, required: set[str], published: tuple[str, ...]
) -> pd.DataFrame:
    """Drop columns that are not approved for the training-readable root."""
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"{name} worksheet is missing columns: {', '.join(sorted(missing))}")
    kept = [column for column in published if column in frame.columns]
    dropped = len(frame.columns) - len(kept)
    if dropped:
        _log_warnings(
            name,
            [ValidationIssue("unpublished_columns", "columns dropped", "warning", dropped)],
        )
    return frame[kept].copy()


def _log_warnings(partition: str, issues: list[ValidationIssue]) -> None:
    for issue in issues:
        if issue.severity == "warning":
            LOGGER.warning(
                "Intake validation warning",
                extra={
                    "partition": partition,
                    "issue_code": issue.code,
                    "issue_count": issue.count,
                    "event_code": "intake_validation_warning",
                },
            )


def _check(partition: str, issues: list[ValidationIssue]) -> None:
    raise_on_errors(issues)
    _log_warnings(partition, issues)


def _private_directory(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    details = path.lstat()
    if not stat.S_ISDIR(details.st_mode):
        raise PermissionError("Evaluator root must be a directory")
    if os.name == "posix" and (details.st_uid != os.getuid() or details.st_mode & 0o077):
        raise PermissionError("Evaluator root must be owned by the intake user with mode 0700")


def _write_private_parquet(frame: pd.DataFrame, path: Path) -> None:
    """Create a new owner-only file; never follow a link or replace existing evidence."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(path, flags, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            frame.to_parquet(handle, index=False)
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def ingest_workbook(
    workbook: str | Path,
    data_root: str | Path,
    *,
    restricted_root: str | Path,
    rounding: float | Mapping[str, float] = DEFAULT_ROUNDING_UNIT,
) -> dict[str, Path]:
    """Run only as trusted intake with evaluator access, never as the training identity.

    Path checks prevent accidental colocation, not access by a shared OS identity.
    Azure/Fabric storage roles must enforce isolation in deployed environments.
    The rounding unit, optionally per KPI, is the precision of the source values.
    """
    workbook = Path(workbook).resolve()
    data_root = Path(data_root).resolve()
    restricted_root = Path(restricted_root).resolve()
    if data_root == restricted_root or (
        data_root in restricted_root.parents or restricted_root in data_root.parents
    ):
        raise ValueError("Evaluator and published data roots must be disjoint")
    if data_root in workbook.parents:
        raise ValueError("The full source workbook cannot be under the published data root")
    # Refuse reuse of output roots; a new version cannot overwrite published evidence.
    processed = data_root / "processed"
    if processed.exists() and any(processed.iterdir()):
        raise FileExistsError("Use a new empty publication root for each dataset version")
    holdout = restricted_root / "fy2027_holdout_truth.parquet"
    if holdout.exists() or holdout.is_symlink():
        raise FileExistsError("Use a new evaluator output root for each dataset version")
    # Fail on unsafe permissions before the long read, not after it.
    if restricted_root.exists():
        _private_directory(restricted_root)
    _check_workbook_size(workbook)

    frames: dict[str, pd.DataFrame] = {}
    with pd.ExcelFile(workbook, engine="openpyxl") as sheets:
        for name, sheet in EXPECTED_PARTITIONS.items():
            source = _sheet_name(sheets.sheet_names, sheet)
            frames[name] = pd.read_excel(sheets, sheet_name=source)

    frames["hierarchy"] = _project(
        frames["hierarchy"], "hierarchy", REQUIRED_HIERARCHY_COLUMNS, PUBLISHED_HIERARCHY_COLUMNS
    )
    frames["kpi_metadata"] = _project(
        frames["kpi_metadata"],
        "kpi_metadata",
        REQUIRED_KPI_METADATA_COLUMNS,
        PUBLISHED_KPI_METADATA_COLUMNS,
    )
    if sorted(frames["kpi_metadata"]["kpi"].astype(str)) != sorted(ALL_KPIS):
        raise ValueError("KPI metadata must describe exactly the six supported KPIs")
    raise_on_errors(validate_hierarchy(frames["hierarchy"]))

    for partition in OBSERVATION_PARTITIONS:
        frame = frames[partition]
        _check(partition, validate_observations(frame))
        frame["month_start"] = pd.to_datetime(frame["month_start"])
        for column in NUMERIC_COLUMNS:
            frame[column] = pd.to_numeric(frame[column]).astype(float)
        if set(frame["kpi"]) != ALL_KPIS:
            raise ValueError(f"{partition} does not contain all six KPIs")
        start, end = PARTITION_RANGES[partition]
        if not frame["month_start"].between(start, end).all():
            raise ValueError(f"{partition} contains dates outside its chronological partition")
    validate_training_cutoff(frames["train"])
    score = frames["score"]
    future = score["month_start"].gt(pd.Timestamp(LAST_CLOSED_MONTH))
    if (future & score["actual_value"].notna()).any():
        raise ValueError(
            "Score partition contains actuals after the last closed month (2026-11-01)"
        )
    for partition in OBSERVATION_PARTITIONS:
        frame, hierarchy = frames[partition], frames["hierarchy"]
        _check(partition, validate_observation_hierarchy(frame, hierarchy))
        _check(partition, validate_additive_reconciliation(frame, hierarchy, rounding))
        _check(partition, validate_weighted_reconciliation(frame, hierarchy, rounding))

    outputs = _publish(frames, processed, holdout)
    LOGGER.info(
        "Restricted intake complete",
        extra={"published_partition_count": 6, "event_code": "intake_complete"},
    )
    return outputs


def _publish(frames: dict[str, pd.DataFrame], processed: Path, holdout: Path) -> dict[str, Path]:
    """Stage every published file, then expose the version with one rename.

    The two stores cannot share a transaction, so a failure before the rename
    removes this run's files from both and leaves the version reusable.
    """
    outputs = {
        name: processed / f"{name}.mltable" / f"{name}.parquet" for name in PUBLISHED_PARTITIONS
    }
    outputs |= {name: processed / f"{name}.parquet" for name in ("hierarchy", "kpi_metadata")}
    processed.parent.mkdir(parents=True, exist_ok=True)
    staging = processed.with_name(".processed-" + uuid4().hex)
    staging.mkdir()
    holdout_written = False
    try:
        for name, target in outputs.items():
            staged = staging / target.relative_to(processed)
            staged.parent.mkdir(exist_ok=True)
            frames[name].to_parquet(staged, index=False, coerce_timestamps="us")
            if name in PUBLISHED_PARTITIONS:
                _write_mltable(staged.parent, staged.name)
        _private_directory(holdout.parent)
        _write_private_parquet(frames["holdout_truth"], holdout)
        holdout_written = True
        staging.replace(processed)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        if holdout_written:
            holdout.unlink(missing_ok=True)
        raise
    return outputs | {"holdout_truth": holdout}


def _write_mltable(path: Path, parquet_name: str) -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "MLTable").write_text(
        f"paths:\n  - file: ./{parquet_name}\ntransformations:\n  - read_parquet: {{}}\n",
        encoding="utf-8",
    )
