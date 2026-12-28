import os
from datetime import date
from decimal import Decimal
from uuid import UUID

import pytest

from unified_ai_finops.fabric_delta import stage_delta_aggregate, stage_powerbi_reporting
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
        spark=LocalSpark(), manifest=manifest, expected_schemas={"usage": (1, schema)}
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
        )
    with pytest.raises(ValueError, match="lineage"):
        load_pinned_tables(
            spark=LocalSpark(),
            manifest=manifest.model_copy(
                update={"batch_id": UUID("00000000-0000-0000-0000-000000000003")}
            ),
            expected_schemas={"usage": (1, schema)},
        )
    with pytest.raises(ValueError, match="expected tables"):
        load_pinned_tables(spark=LocalSpark(), manifest=manifest, expected_schemas={})
    with pytest.raises(ValueError, match="schema version"):
        load_pinned_tables(
            spark=LocalSpark(), manifest=manifest, expected_schemas={"usage": (2, schema)}
        )
    with pytest.raises(ValueError, match="schema does not match"):
        load_pinned_tables(
            spark=LocalSpark(),
            manifest=manifest,
            expected_schemas={"usage": (1, delta_spark.read.format("delta").load(source).schema)},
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
