"""The append-only Delta tables of the lakehouse.

Every load and every forecast run writes its record last. Readers start from those records,
so rows of an interrupted attempt are never used.
"""

import json
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from pwc_kpi_forecasting.schema import PUBLISHED_HIERARCHY_COLUMNS

SOURCE_TABLES = ("kpi_source_observations", "kpi_source_hierarchy", "kpi_actual_events")
FORECAST_TABLES = ("monthly_kpi_forecast", "financial_year_projection")
_KEYS = "node_id STRING, kpi STRING, month_start DATE"
_HIERARCHY = ", ".join(f"{name} STRING" for name in PUBLISHED_HIERARCHY_COLUMNS)
TABLES = {
    "kpi_source_observations": (
        f"{_KEYS}, actual_value DOUBLE, budget_value DOUBLE, budget_fy_total DOUBLE, "
        f"{_HIERARCHY.replace('node_id STRING, ', '', 1)}, fiscal_year INT, fiscal_month INT, "
        "months_to_fy_end INT, calendar_month INT, unit STRING, series_id STRING, "
        "load_id STRING, loaded_at TIMESTAMP",
        "load_id",
    ),
    "kpi_source_hierarchy": (f"{_HIERARCHY}, load_id STRING, loaded_at TIMESTAMP", "load_id"),
    "kpi_actual_events": (
        f"event_id STRING, {_KEYS}, actual_value DOUBLE, previous_value DOUBLE, "
        "available_at TIMESTAMP, load_id STRING, loaded_at TIMESTAMP",
        "load_id",
    ),
    "kpi_source_load": (
        "load_id STRING, run_id STRING, status STRING, closed_month DATE, "
        "source_version BIGINT, source_changed_at TIMESTAMP, observation_rows BIGINT, "
        "changed_actuals BIGINT, detail STRING, loaded_at TIMESTAMP",
        None,
    ),
    "monthly_kpi_forecast": (
        f"{_KEYS}, forecast_origin TIMESTAMP, actual_value DOUBLE, budget_value DOUBLE, "
        "forecast_value DOUBLE, variance DOUBLE, model_version STRING, forecast_source STRING, "
        "run_id STRING, loaded_at TIMESTAMP",
        "run_id",
    ),
    "financial_year_projection": (
        "node_id STRING, kpi STRING, fiscal_year INT, forecast_origin TIMESTAMP, "
        "ytd_actual DOUBLE, remaining_forecast DOUBLE, projected_fy_actual DOUBLE, "
        "annual_budget DOUBLE, projected_variance DOUBLE, model_version STRING, "
        "run_id STRING, loaded_at TIMESTAMP",
        "run_id",
    ),
    "kpi_forecast_run": (
        "run_id STRING, load_id STRING, closed_month DATE, forecast_origin TIMESTAMP, "
        "model_version STRING, manifest STRING, committed_at TIMESTAMP",
        None,
    ),
}
# Maintenance does not make old data fresh.
MAINTENANCE = ("OPTIMIZE", "VACUUM START", "VACUUM END", "SET TBLPROPERTIES", "REORG")


class LakeError(RuntimeError):
    """The lakehouse does not hold what a job needs."""


@dataclass(frozen=True)
class Load:
    load_id: str
    run_id: str
    closed_month: pd.Timestamp
    loaded_at: datetime


@dataclass(frozen=True)
class ForecastRun:
    run_id: str
    load_id: str
    model_version: str
    committed_at: datetime


def quote_table(name: str) -> str:
    return ".".join(f"`{part.replace('`', '``')}`" for part in name.split("."))


def _utc(value: datetime) -> datetime:
    """Collected rows hold naive times in the zone of the Python process, not of the session."""
    return value.astimezone(UTC)


class Lake:
    def __init__(self, spark: Any) -> None:
        self.spark = spark
        # Without this, timestamps shift by the time zone of the workspace.
        spark.conf.set("spark.sql.session.timeZone", "UTC")
        spark.conf.set("spark.sql.execution.arrow.pyspark.enabled", "true")

    def create_tables(self) -> None:
        for name, (columns, partition) in TABLES.items():
            self.spark.sql(
                f"CREATE TABLE IF NOT EXISTS {name} ({columns}) USING DELTA "
                + (f"PARTITIONED BY ({partition}) " if partition else "")
                + "TBLPROPERTIES ('delta.appendOnly' = 'true')"
            )

    def _append(self, name: str, frame: pd.DataFrame, **constants: Any) -> None:
        frame = frame.assign(**constants)
        types = [column.rsplit(" ", 1) for column in TABLES[name][0].split(", ")]
        columns = {}
        for column, kind in types:
            values = frame[column]
            if kind == "DATE":
                values = pd.to_datetime(values).dt.date
            elif kind == "TIMESTAMP":
                values = pd.to_datetime(values, utc=True)
            elif kind == "DOUBLE":
                # Spark tells NaN from NULL, and only NULL means "no value".
                values = values.astype(float).astype(object).where(values.notna(), None)
            elif kind == "STRING":
                values = values.astype(object).where(values.notna(), None)
            columns[column] = values
        rows = self.spark.createDataFrame(pd.DataFrame(columns), schema=TABLES[name][0])
        rows.write.format("delta").mode("append").saveAsTable(name)

    def _frame(self, statement: str, **parameters: Any) -> pd.DataFrame:
        frame = self.spark.sql(statement, args=parameters).toPandas()
        if "month_start" in frame:
            frame["month_start"] = pd.to_datetime(frame["month_start"])
        for name in ("available_at", "forecast_origin", "committed_at"):
            if name in frame:
                frame[name] = pd.to_datetime(frame[name]).dt.tz_localize("UTC")
        return frame

    # --- Sources -----------------------------------------------------------------------

    def read_source(
        self, name: str, *, columns: Iterable[str] | None, oldest: datetime | None
    ) -> tuple[pd.DataFrame, int, datetime]:
        """Read one fixed version of a source table and refuse it when it is stale."""
        table = quote_table(name)
        history = [
            row
            for row in self.spark.sql(f"DESCRIBE HISTORY {table}").collect()
            if row["operation"] not in MAINTENANCE
        ]
        if not history:
            raise LakeError(f"{name} has no recorded data change")
        latest = max(history, key=lambda row: row["version"])
        changed = _utc(latest["timestamp"])
        if oldest and changed < oldest:
            raise LakeError(f"{name} was last updated at {changed.isoformat()}")
        rows = self.spark.sql(f"SELECT * FROM {table} VERSION AS OF {int(latest['version'])}")
        if columns is not None:
            wanted = set(columns)
            rows = rows.select([f"`{name}`" for name in rows.columns if name in wanted])
        return rows.toPandas(), int(latest["version"]), changed

    def loads(self) -> list[Load]:
        rows = self.spark.sql(
            "SELECT * FROM kpi_source_load WHERE status = 'accepted' ORDER BY loaded_at"
        ).collect()
        return [
            Load(
                row["load_id"],
                row["run_id"],
                pd.Timestamp(row["closed_month"]),
                _utc(row["loaded_at"]),
            )
            for row in rows
        ]

    def previous_actuals(self, load_id: str) -> pd.DataFrame:
        return self._frame(
            "SELECT node_id, kpi, month_start, actual_value FROM kpi_source_observations "
            "WHERE load_id = :load_id",
            load_id=load_id,
        )

    def save_load(
        self,
        *,
        load_id: str,
        run_id: str,
        observations: pd.DataFrame,
        hierarchy: pd.DataFrame,
        events: pd.DataFrame,
        closed_month: pd.Timestamp,
        source_version: int,
        source_changed_at: datetime,
        now: datetime,
    ) -> None:
        self._append("kpi_source_observations", observations, load_id=load_id, loaded_at=now)
        self._append("kpi_source_hierarchy", hierarchy, load_id=load_id, loaded_at=now)
        if not events.empty:
            self._append("kpi_actual_events", events, loaded_at=now)
        self._record_load(
            load_id,
            run_id,
            "accepted",
            now,
            closed_month=closed_month,
            source_version=source_version,
            source_changed_at=source_changed_at,
            observation_rows=len(observations),
            changed_actuals=len(events),
        )

    def reject_load(self, *, load_id: str, run_id: str, detail: str, now: datetime) -> None:
        self._record_load(load_id, run_id, "rejected", now, detail=detail)

    def _record_load(
        self, load_id: str, run_id: str, status: str, now: datetime, **values: Any
    ) -> None:
        columns = {name.split(" ")[0]: None for name in TABLES["kpi_source_load"][0].split(", ")}
        row = {**columns, "load_id": load_id, "run_id": run_id, "status": status, "loaded_at": now}
        row |= values
        if row["closed_month"] is not None:
            row["closed_month"] = pd.Timestamp(row["closed_month"]).date()
        self._record("kpi_source_load", row)

    def _record(self, name: str, row: dict[str, Any]) -> None:
        rows = self.spark.createDataFrame([tuple(row.values())], schema=TABLES[name][0])
        rows.write.format("delta").mode("append").saveAsTable(name)

    # --- Scoring -----------------------------------------------------------------------

    def export_snapshot(self, load_id: str, folder: str) -> None:
        for table, name in (
            ("kpi_source_observations", "observations"),
            ("kpi_source_hierarchy", "hierarchy.parquet"),
        ):
            rows = self.spark.sql(
                f"SELECT * FROM {table} WHERE load_id = :load_id", args={"load_id": load_id}
            ).drop("load_id", "loaded_at")
            rows.coalesce(1).write.mode("overwrite").parquet(f"{folder}/{name}")

    def latest_run(self) -> ForecastRun | None:
        rows = self.spark.sql(
            "SELECT * FROM kpi_forecast_run ORDER BY committed_at DESC LIMIT 1"
        ).collect()
        return self._run(rows[0]) if rows else None

    def find_run(self, run_id: str) -> ForecastRun | None:
        rows = self.spark.sql(
            "SELECT * FROM kpi_forecast_run WHERE run_id = :run_id", args={"run_id": run_id}
        ).collect()
        return self._run(rows[0]) if rows else None

    @staticmethod
    def _run(row: Any) -> ForecastRun:
        return ForecastRun(
            row["run_id"], row["load_id"], row["model_version"], _utc(row["committed_at"])
        )

    def save_forecasts(
        self,
        *,
        run_id: str,
        load: Load,
        folder: str,
        manifest: dict[str, Any],
        clock: Callable[[], datetime],
    ) -> None:
        """Append the forecasts of a run after checking that they are what the run wrote."""
        if pd.Timestamp(manifest["cutoff"]) != load.closed_month:
            raise LakeError("The forecasts belong to another closed month")
        hashes = {
            row["path"].rsplit("/", 1)[1]: row["digest"]
            for row in self.spark.read.format("binaryFile")
            .load(f"{folder}/*.parquet")
            .selectExpr("path", "sha2(content, 256) AS digest")
            .collect()
        }
        for table, count in (
            ("monthly_kpi_forecast", manifest["monthly_rows"]),
            ("financial_year_projection", manifest["projection_rows"]),
        ):
            file = f"{table}.parquet"
            if hashes.get(file) != manifest["files"].get(file) or file not in hashes:
                raise LakeError(f"{file} differs from the file that the scoring run wrote")
            present = self.spark.table(table).where(f"run_id = '{run_id}'").count()
            if present == count:
                continue  # An earlier attempt stopped after this append.
            if present:
                raise LakeError(f"{table} holds an unexpected number of rows for this run")
            names = [column.split(" ")[0] for column in TABLES[table][0].split(", ")]
            kinds = dict(column.rsplit(" ", 1) for column in TABLES[table][0].split(", "))
            constants = {
                "run_id": f"'{run_id}'",
                "loaded_at": f"TIMESTAMP '{clock():%Y-%m-%d %H:%M:%S}'",
            }
            rows = self.spark.read.parquet(f"{folder}/{file}").selectExpr(
                *(
                    f"CAST({constants.get(name, name)} AS {kinds[name]}) AS {name}"
                    if kinds[name] != "DOUBLE"
                    else f"NULLIF(CAST({name} AS DOUBLE), DOUBLE('NaN')) AS {name}"
                    for name in names
                )
            )
            if rows.count() != count:
                raise LakeError(f"{file} does not have the recorded number of rows")
            rows.write.format("delta").mode("append").saveAsTable(table)
        self._record(
            "kpi_forecast_run",
            {
                "run_id": run_id,
                "load_id": load.load_id,
                "closed_month": load.closed_month.date(),
                "forecast_origin": datetime.fromisoformat(manifest["forecast_origin"]),
                "model_version": manifest["model_version"],
                "manifest": json.dumps(manifest, sort_keys=True),
                # Read after the appends: a forecast counts from when it could be seen.
                "committed_at": clock(),
            },
        )

    # --- Detection ---------------------------------------------------------------------

    def hierarchy(self, load_id: str) -> pd.DataFrame:
        frame = self._frame(
            "SELECT * FROM kpi_source_hierarchy WHERE load_id = :load_id", load_id=load_id
        ).drop(columns=["load_id", "loaded_at"])
        return frame.astype(object).where(frame.notna(), None)

    def events(self, load_id: str) -> pd.DataFrame:
        return self._frame(
            "SELECT event_id, node_id, kpi, month_start, actual_value, available_at "
            "FROM kpi_actual_events WHERE load_id = :load_id",
            load_id=load_id,
        )

    # The forecast that people had before the actual arrived: latest origin, already committed.
    _MATCH = """
        SELECT event_id, node_id, kpi, month_start, actual_value, available_at, run_id,
            forecast_origin, forecast_value, model_version, committed_at
        FROM (
            SELECT event.event_id, event.node_id, event.kpi, event.month_start,
                event.actual_value, event.available_at, run.run_id, run.forecast_origin,
                forecast.forecast_value, run.model_version, run.committed_at,
                RANK() OVER (PARTITION BY event.event_id ORDER BY run.forecast_origin DESC)
                    AS position
            FROM ({events}) AS event
            JOIN monthly_kpi_forecast AS forecast ON forecast.node_id = event.node_id
                AND forecast.kpi = event.kpi AND forecast.month_start = event.month_start
            JOIN kpi_forecast_run AS run ON run.run_id = forecast.run_id
            WHERE forecast.forecast_value IS NOT NULL
                AND run.forecast_origin <= run.committed_at
                AND run.committed_at < event.available_at)
        WHERE position = 1
    """

    def matches(self, load_id: str) -> pd.DataFrame:
        events = "SELECT * FROM kpi_actual_events WHERE load_id = :load_id"
        return self._frame(self._MATCH.format(events=events), load_id=load_id)

    def portal_points(self, load: Load, run: ForecastRun | None, months: int) -> pd.DataFrame:
        """Actual, budget, earlier expectation and current forecast of every series."""
        latest_events = """
            SELECT * FROM (
                SELECT event.*, ROW_NUMBER() OVER (
                    PARTITION BY event.node_id, event.kpi, event.month_start
                    ORDER BY event.available_at DESC) AS recent
                FROM kpi_actual_events AS event
                JOIN kpi_source_load AS source ON source.load_id = event.load_id
                    AND source.status = 'accepted')
            WHERE recent = 1 AND month_start >= :first
        """
        return self._frame(
            f"""
            WITH expected AS (
                SELECT node_id, kpi, month_start, MAX(forecast_value) AS expected
                FROM ({self._MATCH.format(events=latest_events)})
                GROUP BY node_id, kpi, month_start HAVING COUNT(*) = 1),
            forecast AS (
                SELECT node_id, kpi, month_start, forecast_value AS forecast
                FROM monthly_kpi_forecast
                WHERE run_id = :run_id AND month_start > :closed)
            SELECT node_id, kpi, month_start, source.actual_value AS actual,
                source.budget_value AS budget, expected.expected, forecast.forecast
            FROM (SELECT * FROM kpi_source_observations
                WHERE load_id = :load_id AND month_start >= :first) AS source
            FULL JOIN forecast USING (node_id, kpi, month_start)
            LEFT JOIN expected USING (node_id, kpi, month_start)
            """,
            load_id=load.load_id,
            run_id=run.run_id if run else "",
            closed=load.closed_month.date(),
            first=(load.closed_month - pd.DateOffset(months=months)).date(),
        )

    def projections(self, run: ForecastRun | None) -> pd.DataFrame:
        return self._frame(
            "SELECT node_id, kpi, fiscal_year, ytd_actual, remaining_forecast, "
            "projected_fy_actual, annual_budget, projected_variance "
            "FROM financial_year_projection WHERE run_id = :run_id",
            run_id=run.run_id if run else "",
        )

    # --- Retention ---------------------------------------------------------------------

    def ages(self, table: str) -> dict[str, datetime]:
        key = TABLES[table][1]
        rows = self.spark.sql(
            f"SELECT {key} AS id, MIN(loaded_at) AS at FROM {table} GROUP BY {key}"
        ).collect()
        return {row["id"]: _utc(row["at"]) for row in rows}

    def legal_holds(self, uri: str) -> tuple[set[str], bool]:
        """Return the held loads and runs, and whether everything is on hold."""
        rows = self.spark.read.format("delta").load(uri).select("scope", "id", "active").collect()
        active = [row for row in rows if row["active"] is not False]
        unknown = {row["scope"] for row in active} - {"load", "run", "all"}
        if unknown:
            raise LakeError("The legal-hold registry has unknown scopes")
        return {row["id"] for row in active if row["id"]}, any(
            row["scope"] == "all" or not row["id"] for row in active
        )

    def delete(self, table: str, identifiers: Iterable[str]) -> None:
        """Remove approved partitions. The table is append-only again whatever happens."""
        values = sorted(identifiers)
        if not values:
            return
        key = TABLES[table][1]
        self.spark.sql(f"ALTER TABLE {table} SET TBLPROPERTIES ('delta.appendOnly' = 'false')")
        try:
            names = [f"id_{index}" for index in range(len(values))]
            self.spark.sql(
                f"DELETE FROM {table} WHERE {key} IN ({', '.join(':' + n for n in names)})",
                args=dict(zip(names, values, strict=True)),
            )
        finally:
            self.spark.sql(f"ALTER TABLE {table} SET TBLPROPERTIES ('delta.appendOnly' = 'true')")

    def vacuum(self, table: str, hours: int) -> None:
        self.spark.sql(f"VACUUM {table} RETAIN {int(hours)} HOURS")


def oldest_allowed(now: datetime, hours: int | None) -> datetime | None:
    return now - timedelta(hours=hours) if hours else None
