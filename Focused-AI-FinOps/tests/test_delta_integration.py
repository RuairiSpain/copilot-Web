import json
import os
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from unified_ai_finops.fabric_delta import (
    DIMENSIONS,
    aggregate_curated_usage,
    stage_approved_jsonl,
    stage_approved_jsonl_batch,
    stage_delta_aggregate,
    stage_powerbi_reporting,
)
from unified_ai_finops.publication import BatchManifest, TableVersion, load_pinned_tables


@pytest.fixture(scope="module")
def delta_spark():
    pytest.importorskip("pyspark", reason="local PySpark is not installed")
    delta = pytest.importorskip("delta", reason="local Delta Lake is not installed")
    from pyspark.sql import SparkSession

    builder = (
        SparkSession.builder.master("local[1]")
        .appName("curated-finops-delta-test")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config(
            "spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog"
        )
    )
    jars = os.environ.get("FINOPS_TEST_DELTA_JARS")
    if jars:
        session = builder.config("spark.jars", jars).getOrCreate()
    else:
        session = delta.configure_spark_with_delta_pip(builder).getOrCreate()
    yield session
    session.stop()


def test_approved_jsonl_stages_curated_delta_and_pinned_aggregate(delta_spark, tmp_path):
    from pyspark.errors import AnalysisException

    row = dict.fromkeys((*DIMENSIONS, "quantity"))
    row.update(
        tenant_key="tenant",
        resource_key="resource",
        subscription_key="subscription",
        project_key="project",
        owner_kind="unknown",
        allocation_status="unallocated",
        source="foundry",
        series_key="series",
        grain="request",
        usage_date="2026-12-01",
        measure_kind="usage",
        measure="input_tokens",
        unit="token",
        quantity="3",
    )
    artifact = tmp_path / "00000000-0000-0000-0000-000000000001.json"
    artifact.write_text(json.dumps(row) + "\n", encoding="utf-8")
    curated = str(tmp_path / "curated-jsonl")
    aggregate = str(tmp_path / "aggregate-jsonl")
    stage_approved_jsonl(
        spark=delta_spark,
        approved_path=str(artifact),
        expected_approved_path=str(artifact),
        output_path=curated,
    )
    saved_curated = delta_spark.read.format("delta").load(curated)
    assert set(saved_curated.columns) == {*DIMENSIONS, "quantity"}
    assert saved_curated.collect()[0].quantity == Decimal(3)
    with pytest.raises(AnalysisException):
        stage_approved_jsonl(
            spark=delta_spark,
            approved_path=str(artifact),
            expected_approved_path=str(artifact),
            output_path=curated,
        )
    assert delta_spark.read.format("delta").load(curated).count() == 1
    stage_delta_aggregate(
        spark=delta_spark,
        input_path=curated,
        input_version=0,
        input_snapshot_id="00000000-0000-0000-0000-000000000001",
        batch_id="00000000-0000-0000-0000-000000000002",
        output_path=aggregate,
    )
    saved = delta_spark.read.format("delta").load(aggregate).collect()
    assert len(saved) == 1
    assert saved[0].known_quantity == Decimal(3)
    assert saved[0].project_key == "project"
    assert saved[0].subscription_key == "subscription"


def test_approved_jsonl_rejects_bad_later_record_before_writing(delta_spark, tmp_path):
    from py4j.protocol import Py4JJavaError
    from pyspark.errors import PythonException

    row = dict.fromkeys((*DIMENSIONS, "quantity"))
    row.update(
        tenant_key="tenant",
        resource_key="resource",
        owner_kind="unknown",
        allocation_status="unallocated",
        source="foundry",
        series_key="series",
        grain="request",
        usage_date="2026-12-01",
        measure_kind="usage",
        measure="input_tokens",
        unit="token",
        quantity="3",
    )
    artifact = tmp_path / "00000000-0000-0000-0000-000000000001.json"
    invalid = row | {"unexpected": "must-not-be-published"}
    artifact.write_text(json.dumps(row) + "\n" + json.dumps(invalid) + "\n", encoding="utf-8")
    output = tmp_path / "invalid-curated"
    with pytest.raises((PythonException, Py4JJavaError), match="invalid curated JSONL record"):
        stage_approved_jsonl(
            spark=delta_spark,
            approved_path=str(artifact),
            expected_approved_path=str(artifact),
            output_path=str(output),
        )
    assert not output.exists()


def test_approved_jsonl_batch_stages_distinct_sources_and_rejects_empty_file(delta_spark, tmp_path):
    row = dict.fromkeys((*DIMENSIONS, "quantity"))
    row.update(
        tenant_key="tenant",
        resource_key="resource",
        owner_kind="unknown",
        allocation_status="unallocated",
        source="foundry",
        series_key="series",
        grain="request",
        usage_date="2026-12-01",
        measure_kind="usage",
        measure="input_tokens",
        unit="token",
        quantity="3",
    )
    first = tmp_path / "00000000-0000-0000-0000-000000000001.json"
    parent = tmp_path / "space path"
    parent.mkdir()
    second = parent / "00000000-0000-0000-0000-000000000002.json"
    first.write_text(
        "\n".join(
            json.dumps(item) for item in (row, row | {"quantity": "4"}, row | {"quantity": None})
        )
        + "\n",
        encoding="utf-8",
    )
    second.write_text("", encoding="utf-8")
    paths = (str(first), str(second))
    output = tmp_path / "batch"
    with pytest.raises(ValueError, match="nonempty file"):
        stage_approved_jsonl_batch(
            spark=delta_spark,
            approved_paths=paths,
            expected_approved_paths=paths,
            output_path=str(output),
        )
    assert not output.exists()
    second.write_text(
        json.dumps(
            row
            | {
                "source": "github",
                "series_key": "github-series",
                "measure": "requests",
                "unit": "premium_request",
                "quantity": "0.5",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    multi_request_output = tmp_path / "multi-request"
    stage_approved_jsonl_batch(
        spark=delta_spark,
        approved_paths=paths,
        expected_approved_paths=paths,
        output_path=str(multi_request_output),
    )
    multi_request = delta_spark.read.format("delta").load(str(multi_request_output))
    foundry_aggregate = aggregate_curated_usage(multi_request.where("source = 'foundry'")).first()
    assert (
        foundry_aggregate.row_count,
        foundry_aggregate.known_count,
        foundry_aggregate.missing_count,
        foundry_aggregate.known_quantity,
    ) == (3, 2, 1, Decimal(7))
    assert not output.exists()
    github = row | {
        "source": "github",
        "series_key": "github-series",
        "measure": "requests",
        "unit": "premium_request",
        "quantity": "0.5",
    }
    second.write_text(json.dumps(github) + "\n", encoding="utf-8")

    class PartialReader:
        def __init__(self):
            self.options = {}

        def option(self, key, value):
            self.options[key] = value
            return self

        def text(self, supplied):
            return delta_spark.read.text(supplied[:1])

    class PartialSpark:
        sparkContext = delta_spark.sparkContext
        read = PartialReader()

    partial = PartialSpark()
    with pytest.raises(ValueError, match="missing or unexpected"):
        stage_approved_jsonl_batch(
            spark=partial,
            approved_paths=paths,
            expected_approved_paths=paths,
            output_path=str(output),
        )
    assert partial.read.options == {"ignoreMissingFiles": "false", "ignoreCorruptFiles": "false"}
    assert not output.exists()
    stage_approved_jsonl_batch(
        spark=delta_spark,
        approved_paths=paths,
        expected_approved_paths=paths,
        output_path=str(output),
    )
    saved = delta_spark.read.format("delta").load(str(output)).collect()
    assert {(item.source, item.unit, item.quantity) for item in saved} == {
        ("foundry", "token", Decimal(3)),
        ("foundry", "token", Decimal(4)),
        ("foundry", "token", None),
        ("github", "premium_request", Decimal("0.5")),
    }


def test_pinned_input_and_new_output(delta_spark, tmp_path):
    from pyspark.errors import AnalysisException
    from pyspark.sql.types import DateType, DecimalType, StringType, StructField, StructType

    names = (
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
        "quantity",
    )
    schema = StructType(
        [
            StructField(
                name,
                DateType()
                if name == "usage_date"
                else DecimalType(38, 12)
                if name == "quantity"
                else StringType(),
                True,
            )
            for name in names
        ]
    )
    row = (
        "tenant",
        "resource",
        None,
        None,
        None,
        "unknown",
        None,
        None,
        "unallocated",
        "foundry",
        "series",
        "request",
        date(2026, 12, 1),
        "usage",
        "input",
        "token",
        None,
        None,
        None,
        Decimal(3),
    )
    source = str(tmp_path / "curated")
    output = str(tmp_path / "aggregate")
    delta_spark.createDataFrame([row], schema).write.format("delta").save(source)
    delta_spark.createDataFrame([row], schema).write.format("delta").mode("append").save(source)
    stage_delta_aggregate(
        spark=delta_spark,
        input_path=source,
        input_version=0,
        input_snapshot_id="00000000-0000-0000-0000-000000000001",
        batch_id="00000000-0000-0000-0000-000000000002",
        output_path=output,
    )
    saved = delta_spark.read.format("delta").load(output).collect()
    assert len(saved) == 1
    assert saved[0].known_quantity == Decimal(3)
    assert saved[0].row_count == 1
    assert saved[0].input_delta_version == 0
    assert saved[0].input_snapshot_id == "00000000-0000-0000-0000-000000000001"
    assert saved[0].batch_id == "00000000-0000-0000-0000-000000000002"

    table_path = "abfss://workspace@account.dfs.core.windows.net/curated/gold"
    manifest = BatchManifest(
        batch_id=UUID("00000000-0000-0000-0000-000000000002"),
        input_snapshot_id=UUID("00000000-0000-0000-0000-000000000001"),
        input_delta_version=0,
        tables=(TableVersion(name="usage", path=table_path, delta_version=0, schema_version=1),),
    )
    requested_versions = []

    class LocalReader:
        def format(self, value):
            assert value == "delta"
            return self

        def option(self, name, value):
            assert name == "versionAsOf"
            requested_versions.append(value)
            return self

        def load(self, path):
            assert path == table_path
            return (
                delta_spark.read.format("delta")
                .option("versionAsOf", requested_versions[-1])
                .load(output)
            )

    class LocalSpark:
        read = LocalReader()

    schema = delta_spark.read.format("delta").load(output).schema
    tables = load_pinned_tables(
        spark=LocalSpark(),
        manifest=manifest,
        expected_schemas={"usage": (1, schema)},
        expected_paths={"usage": table_path},
    )
    assert tables["usage"].collect()[0].known_quantity == Decimal(3)
    assert requested_versions == [0]
    with pytest.raises(ValueError, match="lineage"):
        load_pinned_tables(
            spark=LocalSpark(),
            manifest=manifest.model_copy(
                update={"input_snapshot_id": UUID("00000000-0000-0000-0000-000000000003")}
            ),
            expected_schemas={"usage": (1, schema)},
            expected_paths={"usage": table_path},
        )
    with pytest.raises(ValueError, match="lineage"):
        load_pinned_tables(
            spark=LocalSpark(),
            manifest=manifest.model_copy(
                update={"batch_id": UUID("00000000-0000-0000-0000-000000000003")}
            ),
            expected_schemas={"usage": (1, schema)},
            expected_paths={"usage": table_path},
        )
    with pytest.raises(ValueError, match="expected tables"):
        load_pinned_tables(
            spark=LocalSpark(), manifest=manifest, expected_schemas={}, expected_paths={}
        )
    with pytest.raises(ValueError, match="schema version"):
        load_pinned_tables(
            spark=LocalSpark(),
            manifest=manifest,
            expected_schemas={"usage": (2, schema)},
            expected_paths={"usage": table_path},
        )
    with pytest.raises(ValueError, match="schema does not match"):
        load_pinned_tables(
            spark=LocalSpark(),
            manifest=manifest,
            expected_schemas={"usage": (1, delta_spark.read.format("delta").load(source).schema)},
            expected_paths={"usage": table_path},
        )
    with pytest.raises(AnalysisException):
        stage_delta_aggregate(
            spark=delta_spark,
            input_path=source,
            input_version=0,
            input_snapshot_id="00000000-0000-0000-0000-000000000001",
            batch_id="00000000-0000-0000-0000-000000000002",
            output_path=output,
        )
    assert delta_spark.read.format("delta").load(output).count() == 1

    aggregate = delta_spark.read.format("delta").load(output)
    aggregate.write.format("delta").mode("append").save(output)
    reporting_path = str(tmp_path / "reporting")
    stage_powerbi_reporting(
        spark=delta_spark,
        aggregate_path=output,
        aggregate_version=0,
        output_path=reporting_path,
    )
    reporting = delta_spark.read.format("delta").load(reporting_path).collect()
    assert len(reporting) == 1
    assert reporting[0].complete_quantity == Decimal("3.0000")
    assert reporting[0].aggregate_delta_version == 0
    with pytest.raises(ValueError, match="duplicate"):
        stage_powerbi_reporting(
            spark=delta_spark,
            aggregate_path=output,
            aggregate_version=1,
            output_path=str(tmp_path / "bad-reporting"),
        )
