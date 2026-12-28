"""The whole Fabric flow on local Spark, Delta and SQL Server; Azure ML and email are stubs."""

import hashlib
import json
import sys
import time
from datetime import timedelta
from pathlib import Path

import pandas as pd
import pytest
from operations_data import NOW, ROUNDING, notebook_settings, restate, source

from pwc_kpi_forecasting.operations import jobs as jobs_module
from pwc_kpi_forecasting.operations.jobs import Jobs
from pwc_kpi_forecasting.operations.lake import TABLES, LakeError
from pwc_kpi_forecasting.operations.store import Store
from pwc_kpi_forecasting.pipeline_steps import load_dataset
from pwc_kpi_forecasting.validation import DataValidationError

DECEMBER = pd.Timestamp("2026-12-01")


@pytest.fixture(scope="session")
def spark(tmp_path_factory):
    pyspark = pytest.importorskip("pyspark")
    delta = pytest.importorskip("delta")
    root = tmp_path_factory.mktemp("spark")
    patch = pytest.MonkeyPatch()
    patch.setenv("PYSPARK_PYTHON", sys.executable)
    # A workspace may run in any zone; the stored times must not depend on it.
    patch.setenv("TZ", "America/New_York")
    time.tzset()
    builder = (
        pyspark.sql.SparkSession.builder.master("local[2]")
        .config("spark.sql.extensions", "io.delta.sql.DeltaSparkSessionExtension")
        .config(
            "spark.sql.catalog.spark_catalog", "org.apache.spark.sql.delta.catalog.DeltaCatalog"
        )
        .config("spark.sql.warehouse.dir", str(root / "warehouse"))
        .config("spark.driver.extraJavaOptions", f"-Dderby.system.home={root}")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.databricks.delta.snapshotPartitions", "2")
        .config("spark.sql.sources.parallelPartitionDiscovery.parallelism", "2")
        .config("spark.ui.enabled", "false")
    )
    session = delta.configure_spark_with_delta_pip(builder).getOrCreate()
    yield session
    session.stop()
    patch.undo()
    time.tzset()


class Files:
    """The part of notebookutils.fs that the jobs use."""

    def exists(self, path):
        return Path(path).exists()

    def put(self, path, text, overwrite):
        assert overwrite or not Path(path).exists()
        Path(path).write_text(text)

    def head(self, path, limit):
        return Path(path).read_text()[:limit]


class Fabric:
    def __init__(self, spark, connect, root, monkeypatch):
        self.spark = spark
        self.now = NOW
        self.root = root
        self.factor = 1.0
        for name in [*TABLES, "erp_actuals", "erp_hierarchy", "holds"]:
            spark.sql(f"DROP TABLE IF EXISTS {name}")
        self.settings = notebook_settings()
        self.admin = Store(connect())
        self.jobs = Jobs(
            self.settings,
            jobs_module.Lake(spark),
            Files(),
            get_token=lambda: lambda scope: "token",
            rounding=ROUNDING,
            store=lambda: Store(connect("kpi_job")),
            now=lambda: self.now,
            files=str(root),
        )
        monkeypatch.setattr(jobs_module, "run_scoring", self.run_scoring)

    def write_source(self, observations, hierarchy):
        rows = observations.rename(columns={"actual_value": "Amount"}).assign(other="ignored")
        rows["month_start"] = rows["month_start"].dt.date
        self.spark.createDataFrame(rows).write.format("delta").mode("overwrite").saveAsTable(
            "erp_actuals"
        )
        self.spark.createDataFrame(
            hierarchy.astype(object).where(hierarchy.notna(), None)
        ).write.format("delta").mode("overwrite").saveAsTable("erp_hierarchy")

    def run_scoring(self, target, *, run_id, cutoff, forecast_origin, get_token):
        """Forecast the budget, from the snapshot that Azure ML would read."""
        assert target.model_name == "kpi-forecast-synthetic"
        assert target.model_version == "7" and get_token() == "token"
        observations, _, classification = load_dataset(self.root / "snapshots" / run_id)
        assert classification == "synthetic"
        folder = self.root / "forecasts" / "runs" / run_id
        folder.mkdir(parents=True)
        future = observations[observations["month_start"].gt(pd.Timestamp(cutoff))]
        monthly = future[["node_id", "kpi", "month_start", "budget_value"]].assign(
            forecast_origin=pd.Timestamp(forecast_origin),
            actual_value=float("nan"),
            forecast_value=future["budget_value"] * self.factor,
            variance=0.0,
            model_version="kpi-forecast-approved:7",
            forecast_source="automl",
        )
        projection = (
            monthly[["node_id", "kpi", "forecast_origin", "model_version"]]
            .drop_duplicates()
            .assign(
                fiscal_year=2027,
                ytd_actual=1.0,
                remaining_forecast=2.0,
                projected_fy_actual=3.0,
                annual_budget=4.0,
                projected_variance=-1.0,
            )
        )
        monthly.to_parquet(
            folder / "monthly_kpi_forecast.parquet", index=False, coerce_timestamps="us"
        )
        projection.to_parquet(
            folder / "financial_year_projection.parquet", index=False, coerce_timestamps="us"
        )
        manifest = {
            "cutoff": cutoff.isoformat(),
            "forecast_origin": forecast_origin.isoformat(),
            "model_version": "kpi-forecast-approved:7",
            "monthly_rows": len(monthly),
            "projection_rows": len(projection),
            "files": {
                path.name: hashlib.sha256(path.read_bytes()).hexdigest()
                for path in folder.glob("*.parquet")
            },
        }
        (folder / "run.json").write_text(json.dumps(manifest))
        return f"runs/{run_id}"

    def count(self, table):
        return self.spark.table(table).count()


@pytest.fixture
def fabric(spark, database, tmp_path, monkeypatch):
    return Fabric(spark, database, tmp_path, monkeypatch)


def test_two_weeks_from_source_to_anomaly(fabric):
    observations, hierarchy = source()
    december = observations["month_start"].eq(DECEMBER)
    # A ratio that is equal everywhere is its own weighted average, whatever the weights.
    for kpi, value in (("DebtorDays", 45.0), ("Utilisation", 0.7)):
        observations.loc[december & observations["kpi"].eq(kpi), "budget_value"] = value
    fabric.write_source(observations, hierarchy)
    fabric.now = pd.Timestamp.now("UTC").to_pydatetime()
    jobs = fabric.jobs
    first = json.loads(jobs.load_sources("week-1"))
    assert first["event"] == "load_accepted"
    assert json.loads(jobs.load_sources("week-1"))["event"] == "load_exists"
    assert json.loads(jobs.score("week-1"))["event"] == "forecast_saved"
    assert json.loads(jobs.score("week-1"))["event"] == "forecast_exists"
    # History is not news: nobody had forecast it.
    result = json.loads(jobs.detect())
    assert result["anomalies"] == 0 and result["without_forecast"] > 0
    forecasts = fabric.count("monthly_kpi_forecast")
    published = fabric.admin.query(
        "SELECT COUNT(actual), COUNT(forecast), COUNT(expected) FROM kpi.series_point"
    )[0]
    assert published[0] > 0 and published[1] == forecasts and published[2] == 0

    # A month later the December actuals equal the budget, except for one customer.
    leaf = hierarchy.loc[hierarchy["level"].eq("L4"), "node_id"].iloc[0]
    observations.loc[december, "actual_value"] = observations.loc[december, "budget_value"]
    restate(observations, hierarchy, leaf, "Revenue", DECEMBER, 3)
    fabric.write_source(observations, hierarchy)
    fabric.now = pd.Timestamp("2027-01-05T06:00:00Z").to_pydatetime()
    second = json.loads(jobs.load_sources("week-5"))
    assert second["changed_actuals"] == december.sum()
    fabric.factor = 1.1
    jobs.score("week-5")
    result = json.loads(jobs.detect())
    assert result["without_forecast"] == 0 and result["anomalies"] >= 2
    rows = fabric.admin.query("SELECT DISTINCT node_id, kpi, month_start, run_id FROM kpi.anomaly")
    # Compared with the forecast of week 1, although week 5 has forecasts too.
    assert {(row[1], str(row[2]), row[3]) for row in rows} == {("Revenue", "2026-12-01", "week-1")}
    assert leaf in {row[0] for row in rows}
    expected = fabric.admin.query(
        "SELECT COUNT(*) FROM kpi.series_point WHERE expected IS NOT NULL AND forecast IS NULL"
        " AND month_start = '2026-12-01'"
    )[0][0]
    assert expected == december.sum()
    # Nothing new: the job may run again without a second alert.
    assert json.loads(jobs.detect())["anomalies"] == 0


def test_a_bad_or_stale_source_is_recorded_and_changes_nothing(fabric):
    observations, hierarchy = source()
    broken = observations.assign(node_id="nobody")
    fabric.write_source(broken, hierarchy)
    with pytest.raises(DataValidationError):
        fabric.jobs.load_sources("bad")
    fabric.jobs.settings = fabric.settings.model_copy(
        update={"fabric": fabric.settings.fabric.model_copy(update={"source_max_age_hours": 1})}
    )
    fabric.now = pd.Timestamp.now("UTC").to_pydatetime() + timedelta(hours=3)
    with pytest.raises(LakeError, match="last updated"):
        fabric.jobs.load_sources("stale")
    records = fabric.spark.table("kpi_source_load").collect()
    assert {(row["run_id"], row["status"]) for row in records} == {
        ("bad", "rejected"),
        ("stale", "rejected"),
    }
    assert fabric.count("kpi_source_observations") == 0
    with pytest.raises(LakeError, match="no accepted load"):
        fabric.jobs.score("bad")


def test_forecasts_that_changed_after_scoring_are_refused(fabric, monkeypatch):
    fabric.write_source(*source())
    fabric.jobs.load_sources("week-1")
    honest = fabric.run_scoring

    def tampered(*args, **details):
        folder = honest(*args, **details)
        path = fabric.root / "forecasts" / folder / "monthly_kpi_forecast.parquet"
        pd.read_parquet(path).assign(forecast_value=0.0).to_parquet(
            path, index=False, coerce_timestamps="us"
        )
        return folder

    monkeypatch.setattr(jobs_module, "run_scoring", tampered)
    with pytest.raises(LakeError, match="differs"):
        fabric.jobs.score("week-1")
    assert fabric.count("monthly_kpi_forecast") == fabric.count("kpi_forecast_run") == 0


def test_retention_keeps_held_needed_and_recent_data(fabric):
    fabric.write_source(*source())
    lake = fabric.jobs.lake
    for week, run_id in enumerate(("held", "old", "referenced", "last")):
        fabric.now = pd.Timestamp("2026-12-02T06:00:00Z").to_pydatetime() + timedelta(days=week)
        fabric.jobs.load_sources(run_id)
        fabric.jobs.score(run_id)
    loads = {load.run_id: load.load_id for load in lake.loads()}
    holds = fabric.root / "holds"
    rows = [("run", "held", True), ("load", loads["held"], True), ("load", loads["old"], False)]
    fabric.spark.createDataFrame(rows, "scope STRING, id STRING, active BOOLEAN").write.format(
        "delta"
    ).save(str(holds))
    retention = fabric.settings.retention.model_copy(
        update={
            "source_days": 30,
            "forecast_days": 30,
            "notification_days": 30,
            "audit_days": 30,
            "legal_hold_registry_uri": str(holds),
        }
    )
    fabric.jobs.settings = fabric.settings.model_copy(update={"retention": retention})
    with pytest.raises(PermissionError, match="verified"):
        fabric.jobs.apply_retention()
    verified = retention.model_copy(update={"archive_policy_verified": True})
    fabric.jobs.settings = fabric.settings.model_copy(update={"retention": verified})
    fabric.jobs.store.referenced_runs = lambda: {"referenced", loads["referenced"]}
    # SQL Server uses the real clock, so its purge must look back from today.
    today = pd.Timestamp.now("UTC").to_pydatetime()
    purge = fabric.jobs.store.purge
    fabric.jobs.store.purge = lambda **details: purge(
        notifications_before=today - timedelta(days=30),
        audit_before=today - timedelta(days=30),
        held=details["held"],
    )
    fabric.now = pd.Timestamp("2026-12-10T06:00:00Z").to_pydatetime()
    assert json.loads(fabric.jobs.apply_retention())["partitions"] == 0
    fabric.now += timedelta(days=60)
    json.loads(fabric.jobs.apply_retention())
    kept = set(lake.ages("monthly_kpi_forecast"))
    assert kept == {"held", "referenced", "last"}
    assert set(lake.ages("kpi_source_observations")) == {loads[name] for name in kept}
    with pytest.raises(Exception, match="append|DELTA_CANNOT_MODIFY_APPEND_ONLY"):
        fabric.spark.sql("DELETE FROM monthly_kpi_forecast")
    rows = [("all", "", True)]
    fabric.spark.createDataFrame(rows, "scope STRING, id STRING, active BOOLEAN").write.format(
        "delta"
    ).mode("append").save(str(holds))
    assert json.loads(fabric.jobs.apply_retention()) == {"event": "retention_on_hold"}
