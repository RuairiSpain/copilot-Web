import importlib.util
import json
import os
from datetime import date
from decimal import Decimal

import pytest

from unified_ai_finops.fabric_delta import (
    DIMENSIONS,
    _parse_curated_jsonl_record,
    aggregate_curated_usage,
    prepare_powerbi_reporting,
    stage_approved_jsonl,
    stage_approved_jsonl_batch,
    stage_delta_aggregate,
    upgrade_legacy_curated_frame,
)


def curated_jsonl_row():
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
    return row


def test_curated_jsonl_requires_exact_strings_and_preserves_decimal():
    row = curated_jsonl_row()
    parsed = _parse_curated_jsonl_record(json.dumps(row))
    assert parsed[-1] == Decimal(3)
    assert parsed[DIMENSIONS.index("usage_date")] == date(2026, 12, 1)
    row["quantity"] = None
    assert _parse_curated_jsonl_record(json.dumps(row))[-1] is None

    for quantity in (3, -1, True, float("nan"), "1e2", "0.0000000000001", "1" * 27):
        row["quantity"] = quantity
        with pytest.raises(ValueError, match="invalid curated JSONL"):
            _parse_curated_jsonl_record(json.dumps(row))
    quantity = "9" * 26 + ".123456789012"
    row["quantity"] = quantity
    assert _parse_curated_jsonl_record(json.dumps(row))[-1] == Decimal(quantity)
    row["quantity"] = "3"
    row["unexpected"] = "private"
    with pytest.raises(ValueError, match="invalid curated JSONL"):
        _parse_curated_jsonl_record(json.dumps(row))
    row.pop("unexpected")
    encoded = json.dumps(row)
    with pytest.raises(ValueError, match="invalid curated JSONL"):
        _parse_curated_jsonl_record(encoded[:-1] + ', "source":"github"}')
    row["usage_date"] = "20261201"
    with pytest.raises(ValueError, match="invalid curated JSONL"):
        _parse_curated_jsonl_record(json.dumps(row))
    row["usage_date"] = "2026-12-01"
    for invalid in ("\ud800", "\t", "x" * 257):
        row["resource_key"] = invalid
        with pytest.raises(ValueError, match="invalid curated JSONL"):
            _parse_curated_jsonl_record(json.dumps(row))


def test_jsonl_staging_checks_expected_file_before_spark_access(tmp_path):
    source = str(tmp_path / "00000000-0000-0000-0000-000000000001.json")
    with pytest.raises(ValueError, match="trusted configuration"):
        stage_approved_jsonl(
            spark=None,
            approved_path=source,
            expected_approved_path=source + "x",
            output_path="/out",
        )
    with pytest.raises(ValueError, match="canonical non-nil UUID"):
        stage_approved_jsonl(
            spark=None,
            approved_path=str(tmp_path / "not-uuid.json"),
            expected_approved_path=str(tmp_path / "not-uuid.json"),
            output_path="/out",
        )
    for segment in ("*", "[abc]", "{a,b}"):
        globbed = str(tmp_path / segment / "00000000-0000-0000-0000-000000000001.json")
        with pytest.raises(ValueError, match="glob metacharacters"):
            stage_approved_jsonl(
                spark=None,
                approved_path=globbed,
                expected_approved_path=globbed,
                output_path="/out",
            )
    with pytest.raises(ValueError, match="paths must be distinct"):
        stage_approved_jsonl_batch(
            spark=None,
            approved_paths=(source, source),
            expected_approved_paths=(source, source),
            output_path="/out",
        )
    original = tmp_path / "00000000-0000-0000-0000-000000000001.json"
    alias = tmp_path / "00000000-0000-0000-0000-000000000002.json"
    original.write_text("{}", encoding="utf-8")
    alias.symlink_to(original)
    with pytest.raises(ValueError, match="paths must be distinct"):
        stage_approved_jsonl_batch(
            spark=None,
            approved_paths=(str(original), str(alias)),
            expected_approved_paths=(str(original), str(alias)),
            output_path="/out",
        )


@pytest.fixture(scope="module")
def spark():
    pytest.importorskip("pyspark", reason="local PySpark is not installed")
    from pyspark.sql import SparkSession

    builder = SparkSession.builder.master("local[1]").appName("curated-finops-test")
    jars = os.environ.get("FINOPS_TEST_DELTA_JARS")
    if jars:
        builder = builder.config("spark.jars", jars)
    elif importlib.util.find_spec("delta"):
        import delta

        builder = delta.configure_spark_with_delta_pip(builder)
    session = builder.getOrCreate()
    yield session
    session.stop()


@pytest.fixture
def schema():
    pytest.importorskip("pyspark", reason="local PySpark is not installed")
    from pyspark.sql.types import DateType, DecimalType, StringType, StructField, StructType

    fields = (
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
    )
    remaining = (
        "measure_kind",
        "measure",
        "unit",
        "currency",
        "rate_snapshot_key",
        "pricing_method",
    )
    return StructType(
        [StructField(field, StringType(), True) for field in fields]
        + [StructField("usage_date", DateType(), True)]
        + [StructField(field, StringType(), True) for field in remaining]
        + [StructField("quantity", DecimalType(38, 12), True)]
    )


def row(
    quantity,
    *,
    source="foundry",
    series="series-a",
    measure="input",
    kind="usage",
    unit="token",
    currency=None,
    usage_date=date(2026, 12, 1),
    allocation_status="unallocated",
    cost_center_key=None,
    owner_kind="unknown",
    owner_key=None,
    subscription_key=None,
    resource_group_key=None,
    project_key=None,
    rate_snapshot_key=None,
    pricing_method=None,
):
    return (
        "tenant-a",
        "resource-a",
        subscription_key,
        resource_group_key,
        project_key,
        owner_kind,
        owner_key,
        cost_center_key,
        allocation_status,
        source,
        series,
        "request",
        usage_date,
        kind,
        measure,
        unit,
        currency,
        rate_snapshot_key,
        pricing_method,
        quantity,
    )


def test_null_zero_and_coverage(spark, schema):
    rows = [
        row(None),
        row(Decimal(0)),
        row(Decimal(2)),
        row(None, measure="output"),
    ]
    result = {
        r.measure: r for r in aggregate_curated_usage(spark.createDataFrame(rows, schema)).collect()
    }
    assert result["input"].known_quantity == Decimal(2)
    assert (
        result["input"].row_count,
        result["input"].known_count,
        result["input"].missing_count,
    ) == (3, 2, 1)
    assert result["output"].known_quantity is None
    assert result["output"].missing_count == 1


def staged(spark, schema, rows):
    from pyspark.sql import functions as F

    return (
        aggregate_curated_usage(spark.createDataFrame(rows, schema))
        .withColumn("batch_id", F.lit("00000000-0000-0000-0000-000000000001"))
        .withColumn("input_snapshot_id", F.lit("00000000-0000-0000-0000-000000000002"))
        .withColumn("input_delta_version", F.lit(1).cast("long"))
    )


def test_powerbi_projection_preserves_missing_partial_and_exact_values(spark, schema):
    rows = [
        row(Decimal("10.1234"), source="github", unit="credits", measure="exact"),
        row(Decimal("1.2500"), source="github", unit="credits", measure="partial"),
        row(None, source="github", unit="credits", measure="partial"),
        row(None, source="github", unit="credits", measure="missing"),
        row(Decimal("0.000000000001"), source="github", unit="credits", measure="precise"),
        row(Decimal(100000000000000), source="github", unit="credits", measure="large"),
        row(Decimal(0), source="github", unit="credits", measure="zero"),
        row(
            Decimal(1),
            measure="center-upper",
            allocation_status="allocated",
            cost_center_key="Finance",
        ),
        row(
            Decimal(1),
            measure="center-lower",
            allocation_status="allocated",
            cost_center_key="finance",
        ),
        row(Decimal(1), measure="upper-series", series="Feed"),
        row(Decimal(1), measure="lower-series", series="feed"),
        row(
            Decimal(1),
            measure="unicode",
            allocation_status="allocated",
            cost_center_key="财务",
            subscription_key="Sub",
            resource_group_key="rg",
            project_key="project",
        ),
    ]
    frame = staged(spark, schema, rows)
    previous = spark.conf.get("spark.sql.ansi.enabled")
    try:
        for ansi in ("true", "false"):
            spark.conf.set("spark.sql.ansi.enabled", ansi)
            projected = {r.measure: r for r in prepare_powerbi_reporting(frame).collect()}
            assert projected["exact"].complete_quantity == Decimal("10.1234")
            assert projected["exact"].coverage_status == "complete"
            assert projected["partial"].known_subtotal == Decimal("1.2500")
            assert projected["partial"].complete_quantity is None
            assert projected["partial"].coverage_status == "partial"
            assert projected["missing"].known_quantity_text is None
            assert projected["missing"].precision_status == "missing"
            assert projected["zero"].complete_quantity == Decimal(0)
            assert projected["zero"].tenant_security_key == b"tenant-a".hex()
            assert projected["zero"].cost_center_security_key is None
            assert projected["center-upper"].cost_center_security_key == b"Finance".hex()
            assert projected["center-lower"].cost_center_security_key == b"finance".hex()
            assert projected["upper-series"].series_identity_key == b"Feed".hex()
            assert projected["lower-series"].series_identity_key == b"feed".hex()
            assert projected["unicode"].cost_center_security_key == "财务".encode().hex()
            assert projected["unicode"].measure_identity_key == b"unicode".hex()
            assert projected["unicode"].grain_identity_key == b"request".hex()
            assert projected["unicode"].resource_identity_key == b"resource-a".hex()
            assert projected["unicode"].subscription_identity_key == b"Sub".hex()
            assert projected["unicode"].resource_group_identity_key == b"rg".hex()
            assert projected["unicode"].project_identity_key == b"project".hex()
            assert projected["zero"].subscription_identity_key is None
            assert projected["zero"].resource_group_identity_key is None
            assert projected["zero"].project_identity_key is None
            assert projected["unicode"].rate_snapshot_identity_key is None
            assert Decimal(projected["precise"].known_quantity_text) == Decimal("0.000000000001")
            for name in ("precise", "large"):
                assert projected[name].precision_status == "unrepresentable"
                assert projected[name].known_subtotal is None
                assert projected[name].complete_quantity is None
    finally:
        spark.conf.set("spark.sql.ansi.enabled", previous)


def test_powerbi_projection_rejects_bad_coverage_duplicate_groups_and_mixed_batches(spark, schema):
    from pyspark.sql import functions as F

    frame = staged(spark, schema, [row(Decimal(1))]).cache()
    with pytest.raises(ValueError, match="coverage"):
        prepare_powerbi_reporting(frame.withColumn("missing_count", F.lit(1).cast("long")))
    with pytest.raises(ValueError, match="duplicate"):
        prepare_powerbi_reporting(frame.unionByName(frame))
    with pytest.raises(ValueError, match="bounded reporting key"):
        prepare_powerbi_reporting(frame.withColumn("resource_key", F.lit("a" * 257)))
    other_batch = frame.withColumn("batch_id", F.lit("00000000-0000-0000-0000-000000000003"))
    with pytest.raises(ValueError, match="one batch"):
        prepare_powerbi_reporting(frame.unionByName(other_batch))
    frame.unpersist()


def test_decimal_overflow_is_not_mistaken_for_unknown_quantity(spark, schema):
    previous = spark.conf.get("spark.sql.ansi.enabled")
    spark.conf.set("spark.sql.ansi.enabled", "false")
    try:
        frame = spark.createDataFrame(
            [row(Decimal(99999999999999999999999999)), row(Decimal(1))], schema
        )
        with pytest.raises(OverflowError, match="overflow"):
            aggregate_curated_usage(frame)
    finally:
        spark.conf.set("spark.sql.ansi.enabled", previous)


def test_legacy_migration_adds_only_unknown_owners_and_validates_input(spark, schema):
    legacy = spark.createDataFrame([row(Decimal(4))], schema).drop(
        "owner_kind",
        "owner_key",
        "subscription_key",
        "resource_group_key",
        "project_key",
        "rate_snapshot_key",
        "pricing_method",
    )
    migrated = upgrade_legacy_curated_frame(legacy)
    result = aggregate_curated_usage(migrated).collect()
    assert len(result) == 1
    assert (result[0].owner_kind, result[0].owner_key, result[0].known_quantity) == (
        "unknown",
        None,
        Decimal(4),
    )
    assert (result[0].subscription_key, result[0].resource_group_key, result[0].project_key) == (
        None,
        None,
        None,
    )
    owner_legacy = spark.createDataFrame(
        [row(Decimal(4), owner_kind="user", owner_key="user-a")], schema
    ).drop(
        "subscription_key",
        "resource_group_key",
        "project_key",
        "rate_snapshot_key",
        "pricing_method",
    )
    owner_result = aggregate_curated_usage(upgrade_legacy_curated_frame(owner_legacy)).collect()[0]
    assert (owner_result.owner_kind, owner_result.owner_key) == ("user", "user-a")
    scope_legacy = spark.createDataFrame([row(Decimal(4), project_key="project-a")], schema).drop(
        "rate_snapshot_key", "pricing_method"
    )
    scope_result = aggregate_curated_usage(upgrade_legacy_curated_frame(scope_legacy)).collect()[0]
    assert scope_result.project_key == "project-a"
    legacy_retail = spark.createDataFrame(
        [row(Decimal(1), kind="retail_estimate", unit="currency", currency="USD")], schema
    ).drop("rate_snapshot_key", "pricing_method")
    with pytest.raises(ValueError, match="invalid curated"):
        upgrade_legacy_curated_frame(legacy_retail)
    old_decimal = legacy.withColumn("quantity", legacy.quantity.cast("decimal(28,6)"))
    assert aggregate_curated_usage(upgrade_legacy_curated_frame(old_decimal)).collect()[
        0
    ].known_quantity == Decimal(4)
    with pytest.raises(ValueError, match="legacy"):
        upgrade_legacy_curated_frame(migrated)
    invalid = spark.createDataFrame([row(Decimal(-1))], schema).drop(
        "owner_kind",
        "owner_key",
        "subscription_key",
        "resource_group_key",
        "project_key",
        "rate_snapshot_key",
        "pricing_method",
    )
    with pytest.raises(ValueError, match="invalid curated"):
        upgrade_legacy_curated_frame(invalid)


def test_curated_multisource_output_matches_aggregation_schema(spark, schema):
    from dataclasses import asdict, replace
    from datetime import UTC, datetime

    from unified_ai_finops.curated import (
        ReportingContext,
        curate_foundry_showback,
        curate_github_report_row,
        curate_m365_user_credit,
        curate_token_observation,
    )
    from unified_ai_finops.models import (
        IdentityRef,
        M365CreditUsage,
        RetailRate,
        SourceScope,
        UsageObservation,
    )

    item = UsageObservation(
        scope=SourceScope(
            tenant_id="source-tenant", resource_id="source-resource", source="foundry"
        ),
        native_id="source-id",
        observed_at=datetime(2026, 12, 1, tzinfo=UTC),
        model="model",
        rule_id="test",
        rule_version="1",
        input_tokens=10,
        output_tokens=0,
    )
    context = ReportingContext(
        tenant_key="tenant-key",
        resource_key="resource-key",
        owner_kind="user",
        owner_key="user-key",
        cost_center_key="center-key",
        allocation_status="allocated",
        series_key="series-key",
        grain="request",
        subscription_key="subscription-key",
        resource_group_key="group-key",
        project_key="project-key",
    )
    credit = M365CreditUsage(
        reporting_day=date(2026, 12, 1),
        identity=IdentityRef(
            tenant_id="tenant", namespace="entra", kind="user", subject_id="user-id"
        ),
        quantity=Decimal("1.25"),
        unit="copilotCredit",
        session_count=None,
    )
    rate = RetailRate(
        rate_id="input-rate",
        model="model",
        region="region",
        sku="input-sku",
        category="input",
        currency="USD",
        amount=Decimal("0.01"),
        tokens_per_unit=1_000_000,
        effective_from=datetime(2026, 12, 1, tzinfo=UTC),
        effective_to=datetime(2026, 12, 2, tzinfo=UTC),
        snapshot_id="snapshot",
    )
    github = {
        "unitType": "credits",
        "grossQuantity": 3,
        "discountQuantity": 1,
        "netQuantity": 2,
        "grossAmount": Decimal("3.5"),
        "discountAmount": Decimal("1.0"),
        "netAmount": Decimal("2.5"),
        "tokenUsageStatus": "not_reported",
    }
    inputs = [
        *curate_token_observation(item, context),
        *curate_foundry_showback(
            observation=item,
            context=replace(context, series_key="retail-snapshot-series"),
            region="region",
            skus={"input": "input-sku"},
            input_metering="inclusive",
            snapshot_id="snapshot",
            rates=[rate],
        ),
        curate_m365_user_credit(
            credit,
            replace(
                context,
                series_key="m365-user-series",
                subscription_key=None,
                resource_group_key=None,
                project_key=None,
            ),
        ),
        *curate_github_report_row(
            row=github,
            reporting_day=date(2026, 12, 1),
            report="ai_credit",
            verified_currency="USD",
            context=replace(
                context,
                owner_kind="unknown",
                owner_key=None,
                series_key="github-sku-series",
                subscription_key=None,
                resource_group_key=None,
                project_key=None,
            ),
        ),
    ]
    frame = spark.createDataFrame([asdict(row) for row in inputs], schema)
    result = {(row.source, row.measure): row for row in aggregate_curated_usage(frame).collect()}
    assert result["foundry", "input_tokens"].known_quantity == Decimal(10)
    assert result["foundry", "output_tokens"].known_quantity == Decimal(0)
    assert result["foundry", "cache_read_tokens"].missing_count == 1
    assert result["foundry", "input_tokens"].owner_key == "user-key"
    assert result["foundry", "input_tokens"].project_key == "project-key"
    assert result["foundry", "input_retail_estimate"].known_quantity == Decimal("0.0000001")
    assert result["m365", "copilot_credits"].known_quantity == Decimal("1.25")
    assert result["github", "net_quantity"].known_quantity == Decimal(2)
    assert result["github", "net_reported_amount"].known_quantity == Decimal("2.5")
    assert result["github", "input_tokens"].known_quantity is None


def test_sources_series_units_and_currencies_do_not_mix(spark, schema):
    rows = [
        row(Decimal(1)),
        row(Decimal(2), source="otel"),
        row(Decimal(3), series="series-b"),
        row(Decimal(4), source="github", unit="premium_request"),
        row(
            Decimal(5),
            kind="retail_estimate",
            unit="currency",
            currency="USD",
            rate_snapshot_key="rate-a",
            pricing_method="inclusive",
        ),
        row(
            Decimal(6),
            kind="retail_estimate",
            unit="currency",
            currency="EUR",
            rate_snapshot_key="rate-a",
            pricing_method="inclusive",
        ),
        row(Decimal(7), source="github", kind="reported_amount", unit="currency", currency="USD"),
        row(Decimal(8), usage_date=date(2026, 12, 2)),
        row(Decimal(9), allocation_status="allocated", cost_center_key="cc-a"),
        row(Decimal(10), owner_kind="user", owner_key="user-a"),
        row(Decimal(11), owner_kind="agent", owner_key="agent-a"),
        row(Decimal(12), owner_kind="application", owner_key="application-a"),
        row(Decimal(13), subscription_key="subscription-a"),
        row(Decimal(14), resource_group_key="group-a"),
        row(Decimal(15), project_key="project-a"),
        row(
            Decimal(16),
            kind="retail_estimate",
            unit="currency",
            currency="USD",
            rate_snapshot_key="rate-b",
            pricing_method="inclusive",
        ),
        row(
            Decimal(17),
            kind="retail_estimate",
            unit="currency",
            currency="USD",
            rate_snapshot_key="rate-a",
            pricing_method="separate_cache",
        ),
    ]
    result = aggregate_curated_usage(spark.createDataFrame(rows, schema)).collect()
    assert len(result) == len(rows)
    assert {r.known_quantity for r in result} == {Decimal(i) for i in range(1, 18)}


@pytest.mark.parametrize(
    "bad",
    [
        row(Decimal(-1)),
        row(Decimal(1), currency="USD"),
        row(Decimal(1), kind="retail_estimate", unit="currency"),
        row(Decimal(1), kind="retail_estimate", unit="currency", currency="usd"),
        row(Decimal(1), kind="retail_estimate", unit="currency", currency="USD\n"),
        row(Decimal(1), kind="retail_estimate", unit="currency", currency="USD"),
        row(Decimal(1), rate_snapshot_key="unexpected"),
        row(Decimal(1), source="unknown"),
        row(Decimal(1), unit="dollars"),
        row(Decimal(1), series=""),
        row(Decimal("1.5")),
        row(Decimal(1), source="m365", unit="token"),
        row(Decimal(1), allocation_status="allocated"),
        row(Decimal(1), owner_kind="user"),
        row(Decimal(1), owner_key="user-a"),
        row(Decimal(1), owner_kind="invalid", owner_key="owner-a"),
        row(Decimal(1), project_key=" "),
        row(Decimal(1), cost_center_key="cc-a"),
        row(Decimal(1), usage_date=None),
        row(Decimal(1), kind="reported_amount", unit="currency", currency="USD"),
    ],
)
def test_invalid_rows_fail_closed(spark, schema, bad):
    with pytest.raises(ValueError, match="invalid curated measure"):
        aggregate_curated_usage(spark.createDataFrame([bad], schema))


def test_unexpected_columns_and_types_fail(spark, schema):
    frame = spark.createDataFrame([row(Decimal(1))], schema)
    with pytest.raises(ValueError, match="exactly"):
        aggregate_curated_usage(frame.withColumnRenamed("quantity", "raw_identity"))
    with pytest.raises(ValueError, match="invalid type"):
        aggregate_curated_usage(frame.withColumn("quantity", frame.quantity.cast("double")))


@pytest.mark.parametrize(
    ("source", "target"),
    [
        ("/data/input", "/data/input/output"),
        ("/data/input/nested", "/data/input"),
        ("/data/input", "/data/input/../input"),
        ("abfss://workspace@account/curated", "abfss://workspace@account/curated/output"),
        ("abfss://workspace@account/curated", "abfss://workspace@account//curated/output"),
        ("abfss://workspace@account/curated", "abfss://user:password@account/output"),
        ("/data/input", "/data/output?token=redacted"),
        ("/data/input", "/data/%2e%2e/input"),
    ],
)
def test_unsafe_staging_paths_rejected_before_access(source, target):
    with pytest.raises(ValueError):
        stage_delta_aggregate(
            spark=None,
            input_path=source,
            input_version=0,
            input_snapshot_id="00000000-0000-0000-0000-000000000001",
            batch_id="00000000-0000-0000-0000-000000000002",
            output_path=target,
        )


def test_local_symlink_alias_is_not_a_separate_staging_path(tmp_path):
    source = tmp_path / "curated"
    source.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(source, target_is_directory=True)
    with pytest.raises(ValueError, match="overlap"):
        stage_delta_aggregate(
            spark=None,
            input_path=str(source),
            input_version=0,
            input_snapshot_id="00000000-0000-0000-0000-000000000001",
            batch_id="00000000-0000-0000-0000-000000000002",
            output_path=str(alias / "staging"),
        )
