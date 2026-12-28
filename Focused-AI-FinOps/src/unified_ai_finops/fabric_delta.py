"""Spark aggregation of already-curated data; authorization remains external."""

from __future__ import annotations

import json
import os
import posixpath
import re
from collections.abc import Sequence
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit
from uuid import UUID

from .ledger import MAX_INLINE_ARTIFACT_BYTES

if TYPE_CHECKING:
    from pyspark.sql import DataFrame, SparkSession


DIMENSIONS = (
    "tenant_key",
    "resource_key",
    "subscription_key",
    "resource_group_key",
    "project_key",
    "owner_kind",
    "owner_key",
    "cost_center_key",
    "allocation_status",
    "source",
    "series_key",
    "grain",
    "usage_date",
    "measure_kind",
    "measure",
    "unit",
    "currency",
    "rate_snapshot_key",
    "pricing_method",
)

MAX_CURATED_JSONL_RECORD_BYTES = 64 * 1024
MAX_APPROVED_ARTIFACTS_PER_BATCH = 1000
_JSONL_QUANTITY = re.compile(r"(?:0|[1-9][0-9]{0,25})(?:\.[0-9]{1,12})?\Z")


def _parse_curated_jsonl_record(text: str) -> tuple[object, ...]:
    """Decode one exact, minimized JSONL row without numeric coercion."""

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    try:
        if (
            not isinstance(text, str)
            or not text
            or len(text.encode("utf-8")) > MAX_CURATED_JSONL_RECORD_BYTES
            or "\ufffd" in text
        ):
            raise ValueError("invalid text")
        value = json.loads(text, object_pairs_hook=unique_object)
        if not isinstance(value, dict) or set(value) != {*DIMENSIONS, "quantity"}:
            raise ValueError("invalid columns")
        for item in value.values():
            if item is not None and (
                not isinstance(item, str)
                or len(item) > 256
                or any(ord(char) < 32 or ord(char) == 127 for char in item)
            ):
                raise ValueError("invalid string")
            if isinstance(item, str):
                item.encode("utf-8")
        day = date.fromisoformat(value["usage_date"])
        if day.isoformat() != value["usage_date"]:
            raise ValueError("invalid date")
        quantity = value["quantity"]
        if quantity is not None and not _JSONL_QUANTITY.fullmatch(quantity):
            raise ValueError("invalid quantity")
        return tuple(day if name == "usage_date" else value[name] for name in DIMENSIONS) + (
            Decimal(quantity) if quantity is not None else None,
        )
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise ValueError("invalid curated JSONL record") from None


def upgrade_legacy_curated_frame(frame: DataFrame) -> DataFrame:
    """Validate a legacy snapshot and add unknown owner/scope dimensions.

    The caller must pin the input snapshot and separately control the migration
    and publication. This does not write or authorize either table.
    """
    from pyspark.sql import functions as F

    scope_keys = {"subscription_key", "resource_group_key", "project_key"}
    optional_keys = {*scope_keys, "rate_snapshot_key", "pricing_method"}
    expected = {*DIMENSIONS, "quantity"} - {"owner_kind", "owner_key", *optional_keys}
    names = frame.schema.fieldNames()
    with_owner = expected | {"owner_kind", "owner_key"}
    with_scope = with_owner | scope_keys
    has_owner = set(names) in (with_owner, with_scope)
    if len(names) != len(set(names)) or set(names) not in (expected, with_owner, with_scope):
        raise ValueError("input must have exactly the legacy curated measure columns")
    upgraded = frame
    if not has_owner:
        upgraded = upgraded.withColumn("owner_kind", F.lit("unknown")).withColumn(
            "owner_key", F.lit(None).cast("string")
        )
    from pyspark.sql.types import DecimalType

    quantity_type = upgraded.schema["quantity"].dataType
    if quantity_type == DecimalType(28, 6):
        upgraded = upgraded.withColumn("quantity", F.col("quantity").cast(DecimalType(38, 12)))
    elif quantity_type != DecimalType(38, 12):
        raise ValueError("legacy quantity must use a supported exact decimal type")
    for key in (
        "subscription_key",
        "resource_group_key",
        "project_key",
        "rate_snapshot_key",
        "pricing_method",
    ):
        if key not in names:
            upgraded = upgraded.withColumn(key, F.lit(None).cast("string"))
    aggregate_curated_usage(upgraded)
    return upgraded


def _validate_curated_frame(frame: DataFrame) -> None:
    from pyspark.sql import functions as F
    from pyspark.sql.types import DateType, DecimalType, StringType

    names = frame.schema.fieldNames()
    expected = {*DIMENSIONS, "quantity"}
    if len(names) != len(expected) or set(names) != expected:
        raise ValueError("input must have exactly the curated measure columns")
    for field in frame.schema.fields:
        if field.name == "quantity":
            expected_type = DecimalType(38, 12)
        elif field.name == "usage_date":
            expected_type = DateType()
        else:
            expected_type = StringType()
        if field.dataType != expected_type:
            raise ValueError(f"invalid type for {field.name}: expected {expected_type}")

    required = tuple(
        name
        for name in DIMENSIONS
        if name
        not in (
            "currency",
            "cost_center_key",
            "owner_key",
            "usage_date",
            "subscription_key",
            "resource_group_key",
            "project_key",
            "rate_snapshot_key",
            "pricing_method",
        )
    )
    invalid = F.lit(False)
    for name in required:
        invalid = invalid | F.col(name).isNull() | (F.trim(F.col(name)) == "")
    for name in ("subscription_key", "resource_group_key", "project_key"):
        invalid = invalid | (F.col(name).isNotNull() & (F.trim(F.col(name)) == ""))
    invalid = (
        invalid
        | F.col("usage_date").isNull()
        | ~F.col("owner_kind").isin("user", "application", "agent", "unknown")
        | (
            (F.col("owner_kind") != "unknown")
            & (F.col("owner_key").isNull() | (F.trim(F.col("owner_key")) == ""))
        )
        | ((F.col("owner_kind") == "unknown") & F.col("owner_key").isNotNull())
        | ~F.col("allocation_status").isin("allocated", "unallocated", "ambiguous")
        | (
            (F.col("allocation_status") == "allocated")
            & (F.col("cost_center_key").isNull() | (F.trim(F.col("cost_center_key")) == ""))
        )
        | ((F.col("allocation_status") != "allocated") & F.col("cost_center_key").isNotNull())
        | ~F.col("source").isin("foundry", "otel", "github", "m365")
        | ~F.col("measure_kind").isin("usage", "retail_estimate", "reported_amount")
        | (
            (F.col("measure_kind") == "usage")
            & (
                ~F.col("unit").isin(
                    "token", "copilotCredit", "premium_request", "credits", "ai-credits", "requests"
                )
                | F.col("currency").isNotNull()
            )
        )
        | (
            (F.col("measure_kind") == "usage")
            & (
                (F.col("source").isin("foundry", "otel") & (F.col("unit") != "token"))
                | ((F.col("source") == "m365") & (F.col("unit") != "copilotCredit"))
                | (
                    (F.col("source") == "github")
                    & ~F.col("unit").isin(
                        "token", "premium_request", "credits", "ai-credits", "requests"
                    )
                )
            )
        )
        | (
            (F.col("measure_kind") == "usage")
            & (F.col("unit") == "token")
            & (F.col("quantity") != F.floor(F.col("quantity")))
        )
        | ((F.col("measure_kind") == "retail_estimate") & ~F.col("source").isin("foundry", "otel"))
        | (
            (F.col("measure_kind") == "retail_estimate")
            & (
                F.col("rate_snapshot_key").isNull()
                | (F.trim(F.col("rate_snapshot_key")) == "")
                | F.col("pricing_method").isNull()
                | ~F.col("pricing_method").isin("inclusive", "separate_cache")
            )
        )
        | (
            (F.col("measure_kind") != "retail_estimate")
            & (F.col("rate_snapshot_key").isNotNull() | F.col("pricing_method").isNotNull())
        )
        | ((F.col("measure_kind") == "reported_amount") & (F.col("source") != "github"))
        | (
            (F.col("measure_kind") != "usage")
            & (
                (F.col("unit") != "currency")
                | F.col("currency").isNull()
                | ~F.col("currency").rlike(r"^[A-Z]{3}\z")
            )
        )
        | (F.col("quantity") < F.lit(0))
    )
    if frame.where(invalid).limit(1).count():
        raise ValueError("invalid curated measure row")


def aggregate_curated_usage(frame: DataFrame) -> DataFrame:
    """Validate and aggregate curated measures, retaining unknown-value coverage.

    The caller must supply a stable, complete, deduplicated and authorized input
    snapshot with the exact schema documented in docs/05-FABRIC-SNAPSHOT-
    VERTICAL-SLICE.md. Validation executes Spark actions and raises on invalid
    input. Output is a lazy DataFrame; this function never writes it.
    """
    from pyspark.sql import functions as F

    _validate_curated_frame(frame)
    result = (
        frame.groupBy(*DIMENSIONS)
        .agg(
            F.sum("quantity").alias("known_quantity"),
            F.count(F.lit(1)).alias("row_count"),
            F.count("quantity").alias("known_count"),
        )
        .withColumn("missing_count", F.col("row_count") - F.col("known_count"))
    )

    # Spark may return null rather than raise on decimal overflow when ANSI is off.
    if result.where((F.col("known_count") > 0) & F.col("known_quantity").isNull()).limit(1).count():
        raise OverflowError("aggregate decimal overflow")
    return result


def prepare_powerbi_reporting(frame: DataFrame) -> DataFrame:
    """Project one pinned staged aggregate without rounding values for Power BI.

    The caller must enforce source isolation, approval, scope, deduplication and
    immutable batch access independently. This is not a semantic model or an
    authorization boundary.
    """
    from pyspark.sql import functions as F
    from pyspark.sql.types import DecimalType, IntegerType, LongType, StringType

    metadata = ("batch_id", "input_snapshot_id", "input_delta_version")
    counts = ("row_count", "known_count", "missing_count")
    expected = {*DIMENSIONS, *metadata, *counts, "known_quantity"}
    names = frame.schema.fieldNames()
    if len(names) != len(expected) or set(names) != expected:
        raise ValueError("input must have exactly the staged aggregate columns")
    for field in frame.schema.fields:
        if field.name == "known_quantity":
            expected_type = DecimalType(38, 12)
        elif field.name in counts:
            expected_type = LongType()
        elif field.name == "input_delta_version":
            if field.dataType not in (IntegerType(), LongType()):
                raise ValueError(f"invalid type for {field.name}: expected integer or long")
            continue
        elif field.name in ("batch_id", "input_snapshot_id"):
            expected_type = StringType()
        else:
            continue
        if field.dataType != expected_type:
            raise ValueError(f"invalid type for {field.name}: expected {expected_type}")

    uuid = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z"
    nil = "00000000-0000-0000-0000-000000000000"
    invalid = (
        F.col("batch_id").isNull()
        | ~F.col("batch_id").rlike(uuid)
        | (F.col("batch_id") == nil)
        | F.col("input_snapshot_id").isNull()
        | ~F.col("input_snapshot_id").rlike(uuid)
        | (F.col("input_snapshot_id") == nil)
        | F.col("input_delta_version").isNull()
        | (F.col("input_delta_version") < 0)
    )
    for name in counts:
        invalid = (
            invalid | F.col(name).isNull() | (F.col(name) < 0) | (F.col(name) > 9007199254740991)
        )
    invalid = (
        invalid
        | (F.col("row_count") == 0)
        | (F.col("known_count") > F.col("row_count"))
        | (F.col("missing_count") != F.col("row_count") - F.col("known_count"))
        | ((F.col("known_count") == 0) & F.col("known_quantity").isNotNull())
        | ((F.col("known_count") > 0) & F.col("known_quantity").isNull())
    )
    if frame.where(invalid).limit(1).count():
        raise ValueError("invalid staged aggregate coverage or lineage")
    if frame.select(*metadata).distinct().limit(2).count() > 1:
        raise ValueError("reporting input must contain only one batch and input snapshot")
    if frame.groupBy(*DIMENSIONS).count().where(F.col("count") > 1).limit(1).count():
        raise ValueError("reporting input contains duplicate aggregate dimensions")
    encoded_keys = {
        "tenant_key": "tenant_security_key",
        "cost_center_key": "cost_center_security_key",
        "resource_key": "resource_identity_key",
        "subscription_key": "subscription_identity_key",
        "resource_group_key": "resource_group_identity_key",
        "project_key": "project_identity_key",
        "series_key": "series_identity_key",
        "grain": "grain_identity_key",
        "measure": "measure_identity_key",
        "rate_snapshot_key": "rate_snapshot_identity_key",
    }
    invalid_key = F.lit(False)
    for name in encoded_keys:
        encoded = F.encode(F.col(name), "UTF-8")
        invalid_key = invalid_key | (
            F.col(name).isNotNull()
            & ((F.length(F.col(name)) > 256) | (F.decode(encoded, "UTF-8") != F.col(name)))
        )
    if frame.where(invalid_key).limit(1).count():
        raise ValueError("a dimension cannot be encoded as a bounded reporting key")

    aggregate_curated_usage(frame.select(*DIMENSIONS, F.col("known_quantity").alias("quantity")))
    candidate = F.expr("try_cast(known_quantity as decimal(18,4))")
    exact = candidate.isNotNull() & (candidate.cast(DecimalType(38, 12)) == F.col("known_quantity"))
    result = frame.withColumn("input_delta_version", F.col("input_delta_version").cast("long"))
    for source, target in encoded_keys.items():
        result = result.withColumn(
            target,
            F.when(F.col(source).isNotNull(), F.lower(F.hex(F.encode(F.col(source), "UTF-8")))),
        )
    return (
        result.withColumn("known_quantity_text", F.col("known_quantity").cast("string"))
        .withColumn(
            "precision_status",
            F.when(F.col("known_count") == 0, "missing")
            .when(exact, "exact")
            .otherwise("unrepresentable"),
        )
        .withColumn(
            "coverage_status",
            F.when(F.col("known_count") == 0, "missing")
            .when(F.col("missing_count") > 0, "partial")
            .otherwise("complete"),
        )
        .withColumn("known_subtotal", F.when(exact, candidate))
        .withColumn(
            "complete_quantity",
            F.when(exact & (F.col("missing_count") == 0), candidate),
        )
        .drop("known_quantity")
    )


def _storage_path(path: str) -> tuple[str, str]:
    if not isinstance(path, str) or not path.strip():
        raise ValueError("storage path is required")
    if any(character in path for character in ("?", "#", "%", "\\")):
        raise ValueError("storage paths cannot contain escapes, queries, fragments or backslashes")
    parsed = urlsplit(path)
    if (
        parsed.scheme == "abfss"
        and re.fullmatch(r"[A-Za-z0-9._-]+@[A-Za-z0-9.-]+", parsed.netloc)
        and parsed.path.startswith("/")
    ):
        key = posixpath.normpath("/" + parsed.path.lstrip("/")).casefold()
        return f"abfss://{parsed.netloc.casefold()}", key
    if parsed.scheme in ("", "file") and parsed.netloc in ("", "localhost"):
        local_path = parsed.path if parsed.scheme else path
        if os.path.isabs(local_path):
            return "file", os.path.realpath(local_path)
    raise ValueError("storage path must be an absolute local path or an abfss URI")


def _validate_disjoint_paths(input_path: str, output_path: str) -> None:
    input_namespace, input_key = _storage_path(input_path)
    output_namespace, output_key = _storage_path(output_path)
    if input_namespace == output_namespace and (
        input_key == output_key
        or input_key.startswith(output_key.rstrip("/") + "/")
        or output_key.startswith(input_key.rstrip("/") + "/")
    ):
        raise ValueError("input and output storage paths must not overlap")


def _spark_observed_path(path: str) -> tuple[str, str]:
    parsed = urlsplit(path)
    if parsed.query or parsed.fragment:
        raise ValueError("invalid observed artifact path")
    decoded = unquote(parsed.path, encoding="utf-8", errors="strict")
    if parsed.scheme:
        return _storage_path(f"{parsed.scheme}://{parsed.netloc}{decoded}")
    return _storage_path(decoded)


def stage_approved_jsonl(
    *,
    spark: SparkSession,
    approved_path: str,
    expected_approved_path: str,
    output_path: str,
) -> None:
    """Stage one independently approved immutable JSONL artifact as curated Delta."""
    stage_approved_jsonl_batch(
        spark=spark,
        approved_paths=(approved_path,),
        expected_approved_paths=(expected_approved_path,),
        output_path=output_path,
    )


def stage_approved_jsonl_batch(
    *,
    spark: SparkSession,
    approved_paths: Sequence[str],
    expected_approved_paths: Sequence[str],
    output_path: str,
) -> None:
    """Stage independently approved immutable JSONL artifacts as curated Delta.

    All input paths must be trusted, individually approved and immutable. The
    caller must also establish that records across artifacts do not overlap.
    The expected path must come from trusted configuration, not from the
    artifact. Approval, immutability, physical isolation, source completeness,
    deduplication and data minimization are enforced outside this function.
    """
    if isinstance(approved_paths, (str, bytes)) or isinstance(
        expected_approved_paths, (str, bytes)
    ):
        raise TypeError("approved paths must be sequences, not strings")
    paths = tuple(approved_paths)
    if not 1 <= len(paths) <= MAX_APPROVED_ARTIFACTS_PER_BATCH:
        raise ValueError("batch must contain between 1 and 1000 approved artifacts")
    if paths != tuple(expected_approved_paths):
        raise ValueError("approved artifact paths do not match trusted configuration")
    artifact_ids: set[UUID] = set()
    locations: set[tuple[str, str]] = set()
    for approved_path in paths:
        _validate_disjoint_paths(approved_path, output_path)
        if any(char in approved_path for char in "*[]{},"):
            raise ValueError("approved artifact path cannot contain glob metacharacters")
        location = _storage_path(approved_path)
        if location in locations:
            raise ValueError("approved artifact paths must be distinct")
        locations.add(location)
        filename = posixpath.basename(urlsplit(approved_path).path)
        try:
            if not filename.endswith(".json"):
                raise ValueError("invalid suffix")
            artifact_id = UUID(filename.removesuffix(".json"))
            if artifact_id.int == 0 or f"{artifact_id}.json" != filename:
                raise ValueError("invalid artifact ID")
        except (ValueError, TypeError, AttributeError):
            raise ValueError(
                "approved artifact filename must be a canonical non-nil UUID"
            ) from None
        if artifact_id in artifact_ids:
            raise ValueError("approved artifact IDs must be unique")
        artifact_ids.add(artifact_id)
    from pyspark.sql import functions as F
    from pyspark.sql.types import DateType, DecimalType, StringType, StructField, StructType

    schema = StructType(
        [
            StructField(name, DateType() if name == "usage_date" else StringType(), True)
            for name in DIMENSIONS
        ]
        + [StructField("quantity", DecimalType(38, 12), True)]
    )
    configuration = spark.sparkContext._jsc.hadoopConfiguration()
    for path in paths:
        hadoop_path = spark.sparkContext._jvm.org.apache.hadoop.fs.Path(path)
        status = hadoop_path.getFileSystem(configuration).getFileStatus(hadoop_path)
        if not status.isFile() or not 1 <= status.getLen() <= MAX_INLINE_ARTIFACT_BYTES:
            raise ValueError("each approved artifact must be a nonempty file of at most 16 MiB")
    lines = (
        spark.read.option("ignoreMissingFiles", "false")
        .option("ignoreCorruptFiles", "false")
        .text(list(paths))
    )
    tagged_lines = lines.select(F.col("value"), F.input_file_name().alias("_source_path"))
    observed = tagged_lines.select("_source_path").distinct().limit(len(paths) + 1)
    if {_spark_observed_path(row["_source_path"]) for row in observed.collect()} != locations:
        raise ValueError("approved artifact batch has missing or unexpected input files")
    tagged_schema = StructType([StructField("_source_path", StringType(), False), *schema.fields])
    tagged = spark.createDataFrame(
        tagged_lines.rdd.map(
            lambda row: (
                _spark_observed_path(row["_source_path"]),
                *_parse_curated_jsonl_record(row.value),
            )
        ),
        tagged_schema,
    )
    if tagged.groupBy(*DIMENSIONS).count().where(F.col("count") > 1).limit(1).count():
        raise ValueError("duplicate curated records share a dimension tuple")
    curated = tagged.drop("_source_path")
    if curated.limit(1).count() == 0:
        raise ValueError("approved artifact contains no curated records")
    _validate_curated_frame(curated)
    curated.write.format("delta").mode("errorifexists").save(output_path)


def stage_delta_aggregate(
    *,
    spark: SparkSession,
    input_path: str,
    input_version: int,
    input_snapshot_id: str,
    batch_id: str,
    output_path: str,
) -> None:
    """Write a new Delta aggregate from a pinned, independently approved input.

    Storage RBAC and isolation must already be enforced outside this function.
    This stages one table and does not publish a batch or change any pointer.
    """
    _validate_disjoint_paths(input_path, output_path)
    if type(input_version) is not int or not 0 <= input_version <= 2**63 - 1:
        raise ValueError("input_version must be a nonnegative signed 64-bit integer")
    try:
        snapshot_uuid = UUID(input_snapshot_id)
        batch_uuid = UUID(batch_id)
        if snapshot_uuid.int == 0 or batch_uuid.int == 0:
            raise ValueError("nil UUID")
        snapshot_id = str(snapshot_uuid)
        batch = str(batch_uuid)
    except (ValueError, TypeError, AttributeError):
        raise ValueError("input_snapshot_id and batch_id must be non-nil UUIDs") from None
    from pyspark.sql import functions as F

    curated = spark.read.format("delta").option("versionAsOf", input_version).load(input_path)
    aggregate = aggregate_curated_usage(curated)
    aggregate = (
        aggregate.withColumn("input_snapshot_id", F.lit(snapshot_id))
        .withColumn("input_delta_version", F.lit(input_version))
        .withColumn("batch_id", F.lit(batch))
    )
    aggregate.write.format("delta").mode("errorifexists").save(output_path)


def stage_powerbi_reporting(
    *,
    spark: SparkSession,
    aggregate_path: str,
    aggregate_version: int,
    output_path: str,
) -> None:
    """Stage a separate reporting projection from one pinned Delta aggregate.

    The caller must enforce approved data, storage separation and report access.
    This function does not publish the table or configure a semantic model.
    """
    _validate_disjoint_paths(aggregate_path, output_path)
    if type(aggregate_version) is not int or not 0 <= aggregate_version <= 2**63 - 1:
        raise ValueError("aggregate_version must be a nonnegative signed 64-bit integer")
    from pyspark.sql import functions as F

    aggregate = (
        spark.read.format("delta").option("versionAsOf", aggregate_version).load(aggregate_path)
    )
    reporting = prepare_powerbi_reporting(aggregate).withColumn(
        "aggregate_delta_version", F.lit(aggregate_version).cast("long")
    )
    reporting.write.format("delta").mode("errorifexists").save(output_path)
