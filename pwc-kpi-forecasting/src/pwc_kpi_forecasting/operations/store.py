"""The operational SQL store. Every statement is fixed text; values travel as parameters."""

import json
import struct
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.resources import files
from itertools import islice
from typing import Any
from uuid import UUID, uuid4

import pandas as pd

from pwc_kpi_forecasting.anomalies import Subscription
from pwc_kpi_forecasting.contracts import Threshold
from pwc_kpi_forecasting.notifications import DeliveryState, delivery_transition
from pwc_kpi_forecasting.operations.detection import Detection, UserSubscription

CHUNK = 20_000
# Drivers accept an Entra token only through this connection attribute.
ACCESS_TOKEN_ATTRIBUTE = 1256
LOGIN_TIMEOUT_ATTRIBUTE = 103
SQL_AUDIENCE = "https://database.windows.net/.default"


class StoreConflict(RuntimeError):
    """Another worker or administrator changed the row first."""


@dataclass(frozen=True)
class Message:
    """One claimed notification with everything needed to authorise and render it."""

    notification_id: UUID
    anomaly_id: UUID
    user_id: UUID
    attempts: int
    operation_id: UUID | None
    created_at: datetime
    description: str
    threshold_percent: Decimal
    direction: str
    email: str
    active: bool
    permitted: bool
    subscribed: bool
    superseded: bool
    node_id: str
    kpi: str
    month_start: Any
    actual: float
    expected: float
    explanation: str
    context: str | None
    forecast_origin: datetime
    updated_at: datetime


@dataclass(frozen=True)
class DeadLetter:
    notification_id: UUID
    recipient: str
    node_id: str
    kpi: str
    month_start: Any
    attempts: int
    last_error: str | None
    since: datetime


@dataclass(frozen=True)
class Reconciliation:
    notification_id: UUID
    operation_id: UUID | None
    recipient: str
    last_error: str | None
    since: datetime


def access_token_attribute(token: str) -> dict[int, bytes]:
    encoded = token.encode("utf-16-le")
    return {ACCESS_TOKEN_ATTRIBUTE: struct.pack(f"<I{len(encoded)}s", len(encoded), encoded)}


def connect(server: str, database: str, token: str, *, driver: Any = None) -> Any:
    """Open an encrypted connection with an Entra token; the store has no SQL logins.

    ``driver`` is ``mssql_python``, which brings its own ODBC driver, or nothing for the
    pyodbc of the Fabric runtime.
    """
    prefix = ""
    if driver is None:
        import pyodbc as driver

        prefix = "Driver={ODBC Driver 18 for SQL Server};"
    return driver.connect(
        f"{prefix}Server={server};Database={database};Encrypt=yes;TrustServerCertificate=no;",
        attrs_before={**access_token_attribute(token), LOGIN_TIMEOUT_ATTRIBUTE: 60},
    )


def _naive(value: datetime) -> datetime:
    return value.astimezone(UTC).replace(tzinfo=None)


def _aware(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC)


def _guid(value: Any) -> UUID:
    return value if isinstance(value, UUID) else UUID(str(value))


def _chunks(rows: Iterable[Sequence]) -> Iterator[str]:
    iterator = iter(rows)
    while chunk := list(islice(iterator, CHUNK)):
        yield json.dumps(chunk, allow_nan=False)


def _records(frame: pd.DataFrame, columns: Sequence[str]) -> Iterable[list]:
    values = []
    for name in columns:
        column = frame[name]
        if pd.api.types.is_datetime64_any_dtype(column):
            column = column.dt.strftime("%Y-%m-%d")
        values.append(column.astype(object).where(column.notna(), None).tolist())
    return (list(row) for row in zip(*values, strict=True))


def _run(cursor: Any, statement: str, *parameters: Any) -> None:
    """Execute a batch and read all its results: drivers report later errors only then."""
    cursor.execute(statement, parameters)
    while cursor.nextset():
        pass


class Store:
    def __init__(self, connection: Any) -> None:
        self.connection = connection
        connection.autocommit = False

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        cursor = self.connection.cursor()
        try:
            yield cursor
        except BaseException:
            self.connection.rollback()
            raise
        else:
            self.connection.commit()
        finally:
            cursor.close()

    def query(self, statement: str, *parameters: Any) -> list[Any]:
        with self.transaction() as cursor:
            return cursor.execute(statement, parameters).fetchall()

    # --- Setup -------------------------------------------------------------------------

    def apply_schema(self) -> None:
        text = files("pwc_kpi_forecasting.operations").joinpath("schema.sql").read_text("utf-8")
        with self.transaction() as cursor:
            for batch in text.replace("\r\n", "\n").split("\nGO\n"):
                if batch.strip():
                    _run(cursor, batch)

    def grant_application(self, name: str, client_id: UUID, role: str) -> None:
        """Create the database user of an application or managed identity.

        The SID form needs no directory lookup, so the caller needs no directory role.
        """
        if role not in {"kpi_job", "kpi_portal"}:
            raise ValueError("Unknown database role")
        with self.transaction() as cursor:
            _run(
                cursor,
                """
                DECLARE @name sysname = ?, @sid varbinary(16) = CAST(CAST(? AS uniqueidentifier)
                    AS varbinary(16)), @role sysname = ?, @statement nvarchar(max);
                IF EXISTS (SELECT 1 FROM sys.database_principals WHERE name = @name AND sid <> @sid)
                BEGIN
                    SET @statement = N'DROP USER ' + QUOTENAME(@name);
                    EXEC sp_executesql @statement;
                END;
                IF DATABASE_PRINCIPAL_ID(@name) IS NULL
                BEGIN
                    SET @statement = N'CREATE USER ' + QUOTENAME(@name) + N' WITH SID = '
                        + CONVERT(nvarchar(100), @sid, 1) + N', TYPE = E';
                    EXEC sp_executesql @statement;
                END;
                SET @statement = N'ALTER ROLE ' + QUOTENAME(@role) + N' ADD MEMBER '
                    + QUOTENAME(@name);
                EXEC sp_executesql @statement;
                """,
                name,
                str(client_id),
                role,
            )

    # --- Portal data -------------------------------------------------------------------

    def published_load(self) -> str | None:
        rows = self.query("SELECT load_id FROM kpi.publication WHERE id = 1")
        return rows[0][0] if rows else None

    def published_at(self) -> datetime | None:
        rows = self.query("SELECT published_at FROM kpi.publication WHERE id = 1")
        return _aware(rows[0][0]) if rows else None

    def publish(
        self,
        *,
        hierarchy: pd.DataFrame,
        points: pd.DataFrame,
        projections: pd.DataFrame,
        load_id: str,
        run_id: str | None,
        closed_month: Any,
        model_version: str | None,
        now: datetime,
    ) -> None:
        """Replace what the portal shows, in one transaction and touching only changed rows."""
        parents = {
            str(row["node_id"]): (
                None if pd.isna(row["parent_node_id"]) else str(row["parent_node_id"])
            )
            for _, row in hierarchy.iterrows()
        }
        paths = []
        for node in parents:
            ancestor = node
            while ancestor:
                paths.append([ancestor, node])
                ancestor = parents[ancestor]
        with self.transaction() as cursor:
            _run(
                cursor,
                """
                SELECT node_id, parent_node_id, level INTO #node FROM kpi.node WHERE 1 = 0;
                SELECT ancestor_id, node_id INTO #path FROM kpi.node_path WHERE 1 = 0;
                SELECT * INTO #point FROM kpi.series_point WHERE 1 = 0;
                SELECT * INTO #projection FROM kpi.projection WHERE 1 = 0;
                """,
            )
            for chunk in _chunks(_records(hierarchy, ("node_id", "parent_node_id", "level"))):
                cursor.execute(
                    """
                    INSERT #node SELECT * FROM OPENJSON(CAST(? AS nvarchar(max))) WITH (
                        node_id nvarchar(200) '$[0]', parent nvarchar(200) '$[1]',
                        level char(2) '$[2]')
                    """,
                    (chunk,),
                )
            for chunk in _chunks(paths):
                cursor.execute(
                    """
                    INSERT #path SELECT * FROM OPENJSON(CAST(? AS nvarchar(max))) WITH (
                        ancestor_id nvarchar(200) '$[0]', node_id nvarchar(200) '$[1]')
                    """,
                    (chunk,),
                )
            names = ("node_id", "kpi", "month_start", "actual", "budget", "expected", "forecast")
            for chunk in _chunks(_records(points, names)):
                cursor.execute(
                    """
                    INSERT #point SELECT * FROM OPENJSON(CAST(? AS nvarchar(max))) WITH (
                        node_id nvarchar(200) '$[0]', kpi varchar(20) '$[1]',
                        month_start date '$[2]', actual float '$[3]', budget float '$[4]',
                        expected float '$[5]', forecast float '$[6]')
                    """,
                    (chunk,),
                )
            names = (
                "node_id",
                "kpi",
                "fiscal_year",
                "ytd_actual",
                "remaining_forecast",
                "projected_fy_actual",
                "annual_budget",
                "projected_variance",
            )
            for chunk in _chunks(_records(projections, names)):
                cursor.execute(
                    """
                    INSERT #projection SELECT * FROM OPENJSON(CAST(? AS nvarchar(max))) WITH (
                        node_id nvarchar(200) '$[0]', kpi varchar(20) '$[1]',
                        fiscal_year int '$[2]', ytd_actual float '$[3]',
                        remaining_forecast float '$[4]', projected_fy_actual float '$[5]',
                        annual_budget float '$[6]', projected_variance float '$[7]')
                    """,
                    (chunk,),
                )
            cursor.execute(
                """
                MERGE kpi.node AS old USING #node AS new ON old.node_id = new.node_id
                WHEN MATCHED AND EXISTS (SELECT old.parent_node_id, old.level
                    EXCEPT SELECT new.parent_node_id, new.level)
                    THEN UPDATE SET parent_node_id = new.parent_node_id, level = new.level
                WHEN NOT MATCHED THEN INSERT VALUES (new.node_id, new.parent_node_id, new.level)
                WHEN NOT MATCHED BY SOURCE THEN DELETE;
                """
            )
            cursor.execute(
                """
                MERGE kpi.node_path AS old USING #path AS new
                    ON old.ancestor_id = new.ancestor_id AND old.node_id = new.node_id
                WHEN NOT MATCHED THEN INSERT VALUES (new.ancestor_id, new.node_id)
                WHEN NOT MATCHED BY SOURCE THEN DELETE;
                """
            )
            cursor.execute(
                """
                MERGE kpi.series_point AS old USING #point AS new
                    ON old.node_id = new.node_id AND old.kpi = new.kpi
                    AND old.month_start = new.month_start
                WHEN MATCHED AND EXISTS (SELECT old.actual, old.budget, old.expected, old.forecast
                    EXCEPT SELECT new.actual, new.budget, new.expected, new.forecast)
                    THEN UPDATE SET actual = new.actual, budget = new.budget,
                        expected = new.expected, forecast = new.forecast
                WHEN NOT MATCHED THEN INSERT VALUES (new.node_id, new.kpi, new.month_start,
                    new.actual, new.budget, new.expected, new.forecast)
                WHEN NOT MATCHED BY SOURCE THEN DELETE;
                """
            )
            _run(
                cursor,
                """
                DELETE FROM kpi.projection;
                INSERT kpi.projection SELECT * FROM #projection;
                DROP TABLE #node, #path, #point, #projection;
                """,
            )
            cursor.execute(
                """
                MERGE kpi.publication AS old
                USING (SELECT 1 AS id, ? AS load_id, ? AS run_id, ? AS closed_month,
                    ? AS model_version, ? AS published_at) AS new ON old.id = new.id
                WHEN MATCHED THEN UPDATE SET load_id = new.load_id, run_id = new.run_id,
                    closed_month = new.closed_month, model_version = new.model_version,
                    published_at = new.published_at
                WHEN NOT MATCHED THEN INSERT VALUES (new.id, new.load_id, new.run_id,
                    new.closed_month, new.model_version, new.published_at);
                """,
                (
                    load_id,
                    run_id,
                    pd.Timestamp(closed_month).date().isoformat(),
                    model_version,
                    _naive(now),
                ),
            )

    # --- Detection ---------------------------------------------------------------------

    def detected_loads(self) -> set[str]:
        return {row[0] for row in self.query("SELECT load_id FROM kpi.detection_run")}

    def subscriptions(self) -> list[UserSubscription]:
        rows = self.query(
            """
            SELECT item.subscription_id, item.user_id, item.node_id, item.kpi, item.version,
                item.threshold_percent, item.direction, item.minimum_delta, item.description,
                CASE WHEN EXISTS (SELECT 1 FROM kpi.visible(item.user_id) AS seen
                    WHERE seen.node_id = item.node_id AND seen.kpi = item.kpi) THEN 1 ELSE 0 END
            FROM kpi.subscription AS item WHERE item.enabled = 1
            """
        )
        return [
            UserSubscription(
                rule=Subscription(
                    subscription_id=_guid(row[0]),
                    subscriber_id=_guid(row[1]),
                    node_id=row[2],
                    kpi=row[3],
                    enabled=True,
                    threshold_version=str(row[4]),
                    threshold=Threshold(
                        value=row[5], direction=row[6], minimum_absolute_delta=row[7]
                    ),
                ),
                description=row[8],
                permitted=bool(row[9]),
            )
            for row in rows
        ]

    def record_detection(
        self, detection: Detection, *, load_id: str, now: datetime, cooldown_hours: int
    ) -> tuple[int, int]:
        """Save anomalies and queue their emails exactly once for each load."""
        at = _naive(now)
        queued = suppressed = 0
        with self.transaction() as cursor:
            # The primary key makes a second, simultaneous detection of the load fail here.
            cursor.execute(
                "INSERT kpi.detection_run VALUES (?, ?, ?, ?, ?, ?)",
                (
                    load_id,
                    at,
                    len(detection.changed),
                    detection.without_forecast,
                    len(detection.anomalies),
                    len(detection.notifications),
                ),
            )
            changed = ([node, kpi, f"{month:%Y-%m-%d}"] for node, kpi, month in detection.changed)
            for chunk in _chunks(changed):
                cursor.execute(
                    """
                    UPDATE old SET superseded_at = ? FROM kpi.anomaly AS old
                    JOIN OPENJSON(CAST(? AS nvarchar(max))) WITH (
                        node_id nvarchar(200) '$[0]', kpi varchar(20) '$[1]',
                        month_start date '$[2]') AS new
                        ON new.node_id COLLATE Latin1_General_100_BIN2 = old.node_id
                        AND new.kpi = old.kpi AND new.month_start = old.month_start
                    WHERE old.superseded_at IS NULL
                    """,
                    (at, chunk),
                )
            for item in detection.anomalies:
                percentage = item.comparison.percentage_change
                cursor.execute(
                    """
                    INSERT kpi.anomaly (anomaly_id, load_id, run_id, node_id, kpi, month_start,
                        actual, expected, percentage_change, organisation_wide, explanation,
                        forecast_origin, detected_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(item.anomaly_id),
                        load_id,
                        item.run_id,
                        item.node_id,
                        item.kpi,
                        item.month_start.date().isoformat(),
                        float(item.comparison.actual),
                        float(item.comparison.expected),
                        None if percentage is None else float(percentage),
                        item.organisation_wide,
                        item.explanation,
                        _naive(item.forecast_origin),
                        at,
                    ),
                )
            months = {item.anomaly_id: item.month_start for item in detection.anomalies}
            for item in detection.notifications:
                rule = item.subscription.rule
                recent = cursor.execute(
                    """
                    SELECT TOP (1) 1 FROM kpi.notification AS sent
                    JOIN kpi.anomaly AS event ON event.anomaly_id = sent.anomaly_id
                    WHERE sent.subscription_id = ? AND sent.created_at > ?
                      AND event.month_start = ? AND sent.state <> 'suppressed'
                    """,
                    (
                        str(rule.subscription_id),
                        _naive(now - timedelta(hours=cooldown_hours)),
                        months[item.anomaly_id].date().isoformat(),
                    ),
                ).fetchone()
                state = DeliveryState.SUPPRESSED if recent else DeliveryState.QUEUED
                queued += not recent
                suppressed += bool(recent)
                cursor.execute(
                    """
                    INSERT kpi.notification (notification_id, anomaly_id, subscription_id, user_id,
                        description, threshold_percent, direction, state, next_attempt_at,
                        created_at, queued_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(item.notification_id),
                        str(item.anomaly_id),
                        str(rule.subscription_id),
                        str(rule.subscriber_id),
                        item.subscription.description,
                        rule.threshold.value,
                        rule.threshold.direction,
                        str(state),
                        at,
                        at,
                        at,
                        at,
                    ),
                )
                self._log(
                    cursor,
                    item.notification_id,
                    None,
                    state,
                    0,
                    "detection",
                    "cooldown" if recent else None,
                )
        return queued, suppressed

    # --- Delivery ----------------------------------------------------------------------

    @staticmethod
    def _log(
        cursor: Any,
        notification_id: UUID,
        old: DeliveryState | None,
        new: DeliveryState,
        attempt: int,
        actor: str,
        reason: str | None,
    ) -> None:
        cursor.execute(
            """
            INSERT kpi.notification_log
                (notification_id, old_state, new_state, attempt, actor, reason)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (str(notification_id), old and str(old), str(new), attempt, actor, reason),
        )

    def claim(self, *, now: datetime, lease_seconds: int, actor: str) -> Message | None:
        """Take the next due email. Two workers never receive the same one."""
        at = _naive(now)
        with self.transaction() as cursor:
            row = cursor.execute(
                """
                WITH due AS (
                    SELECT TOP (1) * FROM kpi.notification WITH (ROWLOCK, UPDLOCK, READPAST)
                    WHERE state = 'queued' AND next_attempt_at <= ? ORDER BY next_attempt_at)
                UPDATE due SET state = 'processing', attempts = attempts + 1, lease_until = ?,
                    operation_id = ?, updated_at = ?, status_poll_order = NULL
                OUTPUT inserted.notification_id, inserted.attempts
                """,
                (at, _naive(now + timedelta(seconds=lease_seconds)), str(uuid4()), at),
            ).fetchone()
            if row is None:
                return None
            self._log(
                cursor,
                _guid(row[0]),
                DeliveryState.QUEUED,
                DeliveryState.PROCESSING,
                row[1],
                actor,
                None,
            )
            return self._messages(cursor, "item.notification_id = ?", str(row[0]))[0]

    def in_state(
        self,
        state: DeliveryState,
        *,
        updated_before: datetime,
        limit: int = 100,
        poll_order: bool = False,
    ) -> list[Message]:
        with self.transaction() as cursor:
            condition = "item.state = ? AND item.updated_at <= ?"
            if poll_order:
                condition += " AND item.status_poll_order IS NOT NULL"
            return self._messages(
                cursor,
                condition,
                str(state),
                _naive(updated_before),
                limit=limit,
                poll_order=poll_order,
            )

    def poll_first(self) -> DeliveryState:
        rows = self.query(
            """
            SELECT state, last_order FROM kpi.notification_poll_turn
            """
        )
        orders = {row[0]: row[1] for row in rows}
        return min(
            (DeliveryState.UNKNOWN, DeliveryState.ACCEPTED),
            key=lambda state: orders.get(str(state), 0),
        )

    def record_poll(self, message: Message, state: DeliveryState) -> bool:
        with self.transaction() as cursor:
            row = cursor.execute(
                """
                UPDATE kpi.notification
                SET status_poll_order = NEXT VALUE FOR kpi.notification_poll_sequence
                OUTPUT inserted.status_poll_order
                WHERE notification_id = ? AND state = ? AND operation_id = ?
                """,
                (str(message.notification_id), str(state), str(message.operation_id)),
            ).fetchone()
            if row is None:
                return False
            cursor.execute(
                """
                UPDATE kpi.notification_poll_turn SET last_order = ?
                WHERE state = ? AND last_order < ?
                """,
                (row[0], str(state), row[0]),
            )
            return True

    def assign_missing_poll_orders(self, limit: int) -> None:
        """Queue a bounded batch of legacy unticketed operations behind existing work."""
        with self.transaction() as cursor:
            cursor.execute(
                """
                WITH missing AS (
                    SELECT TOP (?) * FROM kpi.notification WITH (UPDLOCK, READPAST, ROWLOCK)
                    WHERE state IN ('provider_submission_unknown', 'accepted')
                        AND status_poll_order IS NULL
                    ORDER BY updated_at, notification_id
                )
                UPDATE missing
                SET status_poll_order = NEXT VALUE FOR kpi.notification_poll_sequence
                """,
                (limit,),
            )

    @staticmethod
    def _messages(
        cursor: Any,
        condition: str,
        *parameters: Any,
        limit: int | None = None,
        poll_order: bool = False,
    ) -> list[Message]:
        # ``condition`` comes from this module only.
        top = "TOP (?) " if limit is not None else ""
        order = (
            "item.status_poll_order, item.updated_at, item.notification_id"
            if poll_order
            else "item.updated_at"
        )
        rows = cursor.execute(
            f"""
            SELECT {top}item.notification_id, item.anomaly_id, item.user_id, item.attempts,
                item.operation_id, item.created_at, item.description, item.threshold_percent,
                item.direction, person.email, person.active,
                CASE WHEN EXISTS (SELECT 1 FROM kpi.visible(item.user_id) AS seen
                    WHERE seen.node_id = event.node_id AND seen.kpi = event.kpi)
                    THEN 1 ELSE 0 END,
                CASE WHEN EXISTS (SELECT 1 FROM kpi.subscription AS rule_
                    WHERE rule_.subscription_id = item.subscription_id AND rule_.enabled = 1)
                    THEN 1 ELSE 0 END,
                CASE WHEN event.superseded_at IS NULL THEN 0 ELSE 1 END,
                event.node_id, event.kpi, event.month_start, event.actual, event.expected,
                event.explanation, event.context, event.forecast_origin, item.updated_at
            FROM kpi.notification AS item
            JOIN kpi.anomaly AS event ON event.anomaly_id = item.anomaly_id
            JOIN kpi.app_user AS person ON person.user_id = item.user_id
            WHERE {condition} ORDER BY {order}
            """,
            ((limit,) + parameters) if limit is not None else parameters,
        ).fetchall()
        return [
            Message(
                _guid(row[0]),
                _guid(row[1]),
                _guid(row[2]),
                row[3],
                row[4] and _guid(row[4]),
                _aware(row[5]),
                row[6],
                row[7],
                row[8],
                row[9],
                *(bool(value) for value in row[10:14]),
                *row[14:21],
                _aware(row[21]),
                _aware(row[22]),
            )
            for row in rows
        ]

    def expire_leases(self, *, now: datetime, actor: str) -> int:
        """A worker that died may or may not have sent its email, so ask the provider."""
        with self.transaction() as cursor:
            rows = cursor.execute(
                """
                UPDATE kpi.notification SET state = 'provider_submission_unknown',
                    lease_until = NULL, last_error = 'lease_expired', updated_at = ?,
                    status_poll_order = NEXT VALUE FOR kpi.notification_poll_sequence
                OUTPUT inserted.notification_id, inserted.attempts
                WHERE state = 'processing' AND lease_until < ?
                """,
                (_naive(now), _naive(now)),
            ).fetchall()
            for row in rows:
                self._log(
                    cursor,
                    _guid(row[0]),
                    DeliveryState.PROCESSING,
                    DeliveryState.UNKNOWN,
                    row[1],
                    actor,
                    "lease_expired",
                )
        return len(rows)

    def move(
        self,
        message: Message,
        *states: DeliveryState,
        now: datetime,
        actor: str,
        reason: str | None = None,
        retry_at: datetime | None = None,
        refund_attempt: bool = False,
    ) -> None:
        """Walk through ``states`` (the first is the current one) and log every step."""
        for old, new in zip(states, states[1:], strict=False):
            delivery_transition(old, new)
        attempts = message.attempts - refund_attempt
        with self.transaction() as cursor:
            cursor.execute(
                """
                UPDATE kpi.notification SET state = ?, attempts = ?, lease_until = NULL,
                    last_error = ?, next_attempt_at = COALESCE(?, next_attempt_at), updated_at = ?,
                    status_poll_order = NEXT VALUE FOR kpi.notification_poll_sequence
                WHERE notification_id = ? AND state = ? AND operation_id = ?
                """,
                (
                    str(states[-1]),
                    attempts,
                    reason and reason[:100],
                    retry_at and _naive(retry_at),
                    _naive(now),
                    str(message.notification_id),
                    str(states[0]),
                    str(message.operation_id),
                ),
            )
            if cursor.rowcount != 1:
                raise StoreConflict("The notification changed state")
            for old, new in zip(states, states[1:], strict=False):
                self._log(
                    cursor, message.notification_id, old, new, message.attempts, actor, reason
                )

    def next_due(self) -> datetime | None:
        row = self.query("SELECT MIN(next_attempt_at) FROM kpi.notification WHERE state = 'queued'")
        return _aware(row[0][0]) if row[0][0] else None

    def oldest_queued(self) -> datetime | None:
        row = self.query("SELECT MIN(queued_at) FROM kpi.notification WHERE state = 'queued'")
        return _aware(row[0][0]) if row[0][0] else None

    def child_deltas(self, node_id: str, kpi: str, month_start: Any) -> tuple[str, list[float]]:
        """The level of a node, and actual minus expected for each of its children."""
        level = self.query("SELECT level FROM kpi.node WHERE node_id = ?", node_id)
        rows = self.query(
            """
            SELECT point.actual - point.expected FROM kpi.node AS child
            JOIN kpi.series_point AS point ON point.node_id = child.node_id
            WHERE child.parent_node_id = ? AND point.kpi = ? AND point.month_start = ?
              AND point.actual IS NOT NULL AND point.expected IS NOT NULL
            """,
            node_id,
            kpi,
            month_start,
        )
        return level[0][0] if level else "L4", [row[0] for row in rows]

    def set_context(self, anomaly_id: UUID, context: str) -> None:
        with self.transaction() as cursor:
            cursor.execute(
                "UPDATE kpi.anomaly SET context = ? WHERE anomaly_id = ?",
                (context, str(anomaly_id)),
            )

    # --- Dead letters ------------------------------------------------------------------

    def dead_letters(self, limit: int) -> list[DeadLetter]:
        rows = self.query(
            """
            SELECT TOP (?) item.notification_id, person.email, event.node_id, event.kpi,
                event.month_start, item.attempts, item.last_error, item.updated_at
            FROM kpi.notification AS item
            JOIN kpi.anomaly AS event ON event.anomaly_id = item.anomaly_id
            JOIN kpi.app_user AS person ON person.user_id = item.user_id
            WHERE item.state = 'dead_lettered' ORDER BY item.updated_at
            """,
            limit,
        )
        return [DeadLetter(_guid(row[0]), *row[1:7], _aware(row[7])) for row in rows]

    def dead_letter_backlog(self) -> tuple[int, datetime | None]:
        row = self.query(
            "SELECT COUNT(*), MIN(updated_at) FROM kpi.notification WHERE state = 'dead_lettered'"
        )[0]
        return row[0], _aware(row[1]) if row[1] else None

    def reconciliation_backlog(self) -> tuple[int, datetime | None]:
        row = self.query(
            """
            SELECT COUNT(*), MIN(updated_at)
            FROM kpi.notification
            WHERE state = 'reconciliation_required'
            """
        )[0]
        return row[0], _aware(row[1]) if row[1] else None

    def reconciliations(
        self, limit: int, *, after: tuple[datetime, UUID] | None = None
    ) -> list[Reconciliation]:
        condition = (
            " AND (item.updated_at > ? OR (item.updated_at = ? AND item.notification_id > ?))"
            if after
            else ""
        )
        parameters = (
            (limit, _naive(after[0]), _naive(after[0]), str(after[1])) if after else (limit,)
        )
        rows = self.query(
            f"""
            SELECT TOP (?) item.notification_id, item.operation_id, person.email,
                item.last_error, item.updated_at
            FROM kpi.notification AS item
            JOIN kpi.app_user AS person ON person.user_id = item.user_id
            WHERE item.state = 'reconciliation_required' {condition}
            ORDER BY item.updated_at, item.notification_id
            """,
            *parameters,
        )
        return [
            Reconciliation(
                _guid(row[0]), _guid(row[1]) if row[1] else None, row[2], row[3], _aware(row[4])
            )
            for row in rows
        ]

    def unresolved_delivery_backlog(
        self, *, submitted_before: datetime
    ) -> tuple[int, datetime | None]:
        row = self.query(
            """
            SELECT COUNT(*), MIN(updated_at)
            FROM kpi.notification
            WHERE state IN ('dead_lettered', 'reconciliation_required')
                OR (state IN ('accepted', 'submitted') AND updated_at <= ?)
            """,
            _naive(submitted_before),
        )[0]
        return row[0], _aware(row[1]) if row[1] else None

    def escalate_submitted(self, *, before: datetime, now: datetime, actor: str, limit: int) -> int:
        """Move a bounded oldest batch and write its transition log atomically."""
        with self.transaction() as cursor:
            row = cursor.execute(
                """
                DECLARE @changed TABLE (notification_id uniqueidentifier, attempts int);
                WITH due AS (
                    SELECT TOP (?) * FROM kpi.notification WITH (UPDLOCK, READPAST, ROWLOCK)
                    WHERE state = 'submitted' AND updated_at <= ?
                    ORDER BY updated_at, notification_id
                )
                UPDATE due SET state = 'reconciliation_required',
                    last_error = 'recipient_delivery_unconfirmed'
                OUTPUT inserted.notification_id, inserted.attempts INTO @changed;
                INSERT kpi.notification_log
                    (notification_id, old_state, new_state, attempt, actor, reason, logged_at)
                SELECT notification_id, 'submitted', 'reconciliation_required', attempts, ?,
                    'recipient_delivery_unconfirmed', ? FROM @changed;
                SELECT COUNT(*) FROM @changed;
                """,
                (limit, _naive(before), actor, _naive(now)),
            )
            while row.description is None:
                row.nextset()
            return row.fetchone()[0]

    def resolve_dead_letters(
        self,
        identifiers: Sequence[UUID],
        *,
        target: DeliveryState,
        actor: str,
        reason: str,
        now: datetime,
    ) -> int:
        """Queue dead letters again, or discard them. The log keeps what was missed and why."""
        delivery_transition(DeliveryState.DEAD_LETTERED, target)
        if not reason.strip():
            raise ValueError("A reason is required")
        done = 0
        at = _naive(now)
        with self.transaction() as cursor:
            for identifier in identifiers:
                row = cursor.execute(
                    """
                    UPDATE kpi.notification SET state = ?, attempts = 0, next_attempt_at = ?,
                        operation_id = NULL, queued_at = ?, updated_at = ?
                    OUTPUT deleted.attempts, inserted.anomaly_id, inserted.user_id
                    WHERE notification_id = ? AND state = 'dead_lettered'
                    """,
                    (str(target), at, at, at, str(identifier)),
                ).fetchone()
                if row is None:
                    continue
                self._log(
                    cursor, identifier, DeliveryState.DEAD_LETTERED, target, row[0], actor, reason
                )
                event = cursor.execute(
                    "SELECT node_id, kpi, month_start FROM kpi.anomaly WHERE anomaly_id = ?",
                    (str(row[1]),),
                ).fetchone()
                details = {
                    "user_id": str(row[2]),
                    "node_id": event[0],
                    "kpi": event[1],
                    "month": str(event[2]),
                    "reason": reason,
                }
                action = "retry" if target == DeliveryState.QUEUED else "discard"
                audit(cursor, actor, f"dead_letter_{action}", str(identifier), details)
                done += 1
        return done

    def last_admin_alert(self) -> datetime | None:
        row = self.query("SELECT MAX(sent_at) FROM kpi.admin_alert")
        return _aware(row[0][0]) if row[0][0] else None

    def failure_reported_since(self, pipeline: str, since: datetime) -> bool:
        rows = self.query(
            """
            SELECT 1 FROM kpi.audit_log
            WHERE action = 'failure_reported' AND target = ? AND logged_at > ?
            """,
            pipeline,
            _naive(since),
        )
        return bool(rows)

    def record_failure_report(self, pipeline: str, details: dict[str, str]) -> None:
        with self.transaction() as cursor:
            audit(cursor, "pipeline", "failure_reported", pipeline, details)

    def record_admin_alert(self, *, now: datetime, count: int, oldest_minutes: int) -> None:
        with self.transaction() as cursor:
            cursor.execute(
                "INSERT kpi.admin_alert (sent_at, dead_letters, oldest_age_minutes)"
                " VALUES (?, ?, ?)",
                (_naive(now), count, oldest_minutes),
            )

    # --- Retention ---------------------------------------------------------------------

    def purge(
        self, *, notifications_before: datetime, audit_before: datetime, held: Sequence[str]
    ) -> dict[str, int]:
        with self.transaction() as cursor:
            row = cursor.execute(
                "EXEC kpi.purge_history ?, ?, ?",
                (_naive(notifications_before), _naive(audit_before), json.dumps(list(held))),
            ).fetchone()
        return {"notifications": row[0], "anomalies": row[1], "log_entries": row[2]}

    def referenced_runs(self) -> set[str]:
        """Runs and loads that a retained anomaly still quotes as evidence."""
        rows = self.query("SELECT DISTINCT run_id, load_id FROM kpi.anomaly")
        return {value for row in rows for value in row}


def audit(cursor: Any, actor: str, action: str, target: str, details: dict | None) -> None:
    cursor.execute(
        "INSERT kpi.audit_log (actor, action, target, details) VALUES (?, ?, ?, ?)",
        (actor, action, target, json.dumps(details) if details is not None else None),
    )


def open_with_retry(
    open_connection: Callable[[], Any], sleep: Callable[[float], None], attempts: int = 5
) -> Any:
    """An idle serverless database refuses the first connections while it resumes."""
    for attempt in range(1, attempts + 1):
        try:
            return open_connection()
        except Exception:
            if attempt == attempts:
                raise
            sleep(min(5.0 * attempt, 30.0))
    raise AssertionError("unreachable")
