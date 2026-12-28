"""What one person may read and change. Financial reads always go through kpi.visible."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from pwc_kpi_forecasting.operations.store import Store, audit

# How often "last seen" is written, so that reading does not cause constant writes.
LAST_SEEN_MINUTES = 60


class NotVisible(LookupError):
    """The item does not exist, or this person may not see it. Both look the same."""


class SelfGrant(PermissionError):
    """An access administrator tried to change what they can see themselves."""


def _utc(value: datetime | None) -> str | None:
    return f"{value.isoformat(timespec='seconds')}Z" if value else None


class PortalData:
    def __init__(self, store: Store, user_id: UUID) -> None:
        self.store = store
        self.user = str(user_id)

    # --- The person --------------------------------------------------------------------

    def sign_in(self, name: str, email: str) -> bool:
        """Register the person, and return whether an administrator has activated them."""
        rows = self.store.query(
            """
            SELECT active, email, display_name,
                DATEDIFF(minute, last_seen_at, SYSUTCDATETIME())
            FROM kpi.app_user WHERE user_id = ?
            """,
            self.user,
        )
        if rows:
            active, known_email, known_name, idle = rows[0]
            moved = known_email.casefold() != email.casefold()
            if not moved and known_name == name and idle < LAST_SEEN_MINUTES:
                return bool(active)
        with self.store.transaction() as cursor:
            if not rows:
                cursor.execute(
                    """
                    INSERT kpi.app_user (user_id, display_name, email)
                    SELECT ?, ?, ? WHERE NOT EXISTS (
                        SELECT 1 FROM kpi.app_user WITH (UPDLOCK, HOLDLOCK) WHERE user_id = ?)
                    """,
                    (self.user, name, email, self.user),
                )
                return False
            # Alerts would go to the new address, so that needs a new approval.
            cursor.execute(
                """
                UPDATE kpi.app_user SET display_name = ?, email = ?,
                    active = CASE WHEN ? = 1 THEN 0 ELSE active END,
                    last_seen_at = SYSUTCDATETIME()
                WHERE user_id = ?
                """,
                (name, email, int(moved), self.user),
            )
            if moved:
                audit(cursor, self.user, "email_changed", self.user, None)
        return bool(active) and not moved

    def publication(self) -> dict[str, Any] | None:
        rows = self.store.query(
            "SELECT closed_month, published_at, model_version, run_id FROM kpi.publication"
        )
        if not rows:
            return None
        month, published, model, run = rows[0]
        return {
            "closed_month": str(month),
            "published_at": _utc(published),
            "model_version": model,
            "run_id": run,
        }

    # --- Forecasts ---------------------------------------------------------------------

    def start(self) -> dict[str, str] | None:
        """The highest bucket this person may see, with one of its KPIs."""
        rows = self.store.query(
            """
            SELECT TOP (1) node.node_id, seen.kpi FROM kpi.visible(?) AS seen
            JOIN kpi.node AS node ON node.node_id = seen.node_id
            ORDER BY node.level, node.node_id,
                CASE WHEN seen.kpi = 'Revenue' THEN 0 ELSE 1 END, seen.kpi
            """,
            self.user,
        )
        return {"node": rows[0][0], "kpi": rows[0][1]} if rows else None

    def search(self, text: str, kpi: str) -> list[dict[str, str]]:
        rows = self.store.query(
            """
            SELECT TOP (25) node.node_id, node.level FROM kpi.node AS node
            WHERE CHARINDEX(LOWER(?), LOWER(node.node_id)) > 0
              AND EXISTS (
                SELECT 1 FROM kpi.visible(?) AS seen
                WHERE seen.node_id = node.node_id AND seen.kpi = ?
              )
            ORDER BY node.level, node.node_id
            """,
            text,
            self.user,
            kpi,
        )
        return [{"node": row[0], "level": row[1]} for row in rows]

    def series(self, node: str, kpi: str) -> dict[str, Any]:
        """Everything on one dashboard: position in the hierarchy, chart and anomalies."""
        found = self.store.query(
            """
            SELECT node.level, item.unit FROM kpi.visible(?) AS seen
            JOIN kpi.node AS node ON node.node_id = seen.node_id
            JOIN kpi.kpi AS item ON item.kpi = seen.kpi
            WHERE seen.node_id = ? AND seen.kpi = ?
            """,
            self.user,
            node,
            kpi,
        )
        if not found:
            raise NotVisible
        level, unit = found[0]
        points = self.store.query(
            """
            SELECT month_start, actual, budget, expected, forecast FROM kpi.series_point
            WHERE node_id = ? AND kpi = ? ORDER BY month_start
            """,
            node,
            kpi,
        )
        projections = self.store.query(
            """
            SELECT fiscal_year, ytd_actual, remaining_forecast, projected_fy_actual,
                annual_budget, projected_variance
            FROM kpi.projection WHERE node_id = ? AND kpi = ? ORDER BY fiscal_year
            """,
            node,
            kpi,
        )
        names = (
            "fiscal_year",
            "ytd_actual",
            "remaining_forecast",
            "projected_fy_actual",
            "annual_budget",
            "projected_variance",
        )
        return {
            "node": node,
            "level": level,
            "kpi": kpi,
            "unit": unit,
            "path": self._path(node, kpi),
            "children": self._children(node, kpi),
            "kpis": self._kpis(node),
            "points": [
                {
                    "month": str(row[0]),
                    "actual": row[1],
                    "budget": row[2],
                    "expected": row[3],
                    "forecast": row[4],
                }
                for row in points
            ],
            "projections": [dict(zip(names, row, strict=True)) for row in projections],
            "anomalies": self._anomalies(node, kpi),
        }

    def _path(self, node: str, kpi: str) -> list[dict[str, str]]:
        """The visible buckets above this one, from the top, ending with the node itself."""
        rows = self.store.query(
            """
            SELECT node.node_id, node.level FROM kpi.node_path AS path
            JOIN kpi.visible(?) AS seen ON seen.node_id = path.ancestor_id AND seen.kpi = ?
            JOIN kpi.node AS node ON node.node_id = path.ancestor_id
            WHERE path.node_id = ? ORDER BY node.level
            """,
            self.user,
            kpi,
            node,
        )
        return [{"node": row[0], "level": row[1]} for row in rows]

    def _children(self, node: str, kpi: str) -> list[dict[str, Any]]:
        # Whoever sees a bucket for a KPI sees everything below it for that KPI.
        rows = self.store.query(
            """
            SELECT node.node_id, node.level, (
                SELECT COUNT(*) FROM kpi.node_path AS path
                JOIN kpi.anomaly AS event ON event.node_id = path.node_id
                WHERE path.ancestor_id = node.node_id AND event.kpi = ?
                  AND event.superseded_at IS NULL
                  AND event.month_start = (SELECT closed_month FROM kpi.publication))
            FROM kpi.node AS node WHERE node.parent_node_id = ? ORDER BY node.node_id
            """,
            kpi,
            node,
        )
        return [{"node": row[0], "level": row[1], "anomalies": row[2]} for row in rows]

    def _kpis(self, node: str) -> list[str]:
        rows = self.store.query(
            "SELECT kpi FROM kpi.visible(?) WHERE node_id = ? ORDER BY kpi", self.user, node
        )
        return [row[0] for row in rows]

    def _anomalies(self, node: str, kpi: str) -> list[dict[str, Any]]:
        rows = self.store.query(
            """
            SELECT TOP (50) anomaly_id, month_start, actual, expected, percentage_change,
                explanation, context, detected_at
            FROM kpi.anomaly
            WHERE node_id = ? AND kpi = ? AND superseded_at IS NULL
            ORDER BY month_start DESC, detected_at DESC
            """,
            node,
            kpi,
        )
        return [
            {
                "id": str(row[0]).lower(),
                "month": str(row[1]),
                "actual": row[2],
                "expected": row[3],
                "percentage_change": row[4],
                "explanation": row[5],
                "context": row[6],
                "detected_at": _utc(row[7]),
            }
            for row in rows
        ]

    def anomaly(self, identifier: UUID) -> dict[str, Any]:
        """Where a link in an email leads."""
        rows = self.store.query(
            """
            SELECT event.node_id, event.kpi, event.month_start, event.superseded_at
            FROM kpi.anomaly AS event
            JOIN kpi.visible(?) AS seen ON seen.node_id = event.node_id AND seen.kpi = event.kpi
            WHERE event.anomaly_id = ?
            """,
            self.user,
            str(identifier),
        )
        if not rows:
            raise NotVisible
        node, kpi, month, superseded = rows[0]
        return {
            "node": node,
            "kpi": kpi,
            "month": str(month),
            "superseded": superseded is not None,
        }

    # --- Subscriptions -----------------------------------------------------------------

    def subscriptions(self) -> list[dict[str, Any]]:
        rows = self.store.query(
            """
            SELECT item.subscription_id, item.node_id, item.kpi, item.description,
                item.threshold_percent, item.direction, item.minimum_delta, item.enabled,
                CASE WHEN EXISTS (SELECT 1 FROM kpi.visible(item.user_id) AS seen
                    WHERE seen.node_id = item.node_id AND seen.kpi = item.kpi) THEN 1 ELSE 0 END
            FROM kpi.subscription AS item WHERE item.user_id = ?
            ORDER BY item.node_id, item.kpi
            """,
            self.user,
        )
        return [
            {
                "id": str(row[0]).lower(),
                "node": row[1],
                "kpi": row[2],
                "description": row[3],
                "threshold_percent": float(row[4]),
                "direction": row[5],
                "minimum_delta": float(row[6]),
                "enabled": bool(row[7]),
                "permitted": bool(row[8]),
            }
            for row in rows
        ]

    def subscribe(
        self,
        node: str,
        kpi: str,
        *,
        description: str,
        threshold_percent: float,
        direction: str,
        minimum_delta: float,
        enabled: bool,
    ) -> None:
        values = (description, threshold_percent, direction, minimum_delta, int(enabled))
        with self.store.transaction() as cursor:
            seen = cursor.execute(
                "SELECT 1 FROM kpi.visible(?) WHERE node_id = ? AND kpi = ?",
                (self.user, node, kpi),
            ).fetchone()
            if not seen:
                raise NotVisible
            changed = cursor.execute(
                """
                UPDATE kpi.subscription WITH (UPDLOCK, HOLDLOCK)
                SET description = ?, threshold_percent = ?, direction = ?, minimum_delta = ?,
                    enabled = ?, version = version + 1, updated_at = SYSUTCDATETIME()
                OUTPUT inserted.version
                WHERE user_id = ? AND node_id = ? AND kpi = ?
                """,
                (*values, self.user, node, kpi),
            ).fetchone()
            if not changed:
                cursor.execute(
                    """
                    INSERT kpi.subscription (subscription_id, user_id, node_id, kpi, description,
                        threshold_percent, direction, minimum_delta, enabled)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (str(uuid4()), self.user, node, kpi, *values),
                )
            details = {
                "threshold_percent": threshold_percent,
                "direction": direction,
                "minimum_delta": minimum_delta,
                "enabled": enabled,
            }
            audit(cursor, self.user, "subscription_saved", f"{kpi} {node}", details)

    def unsubscribe(self, identifier: UUID) -> None:
        with self.store.transaction() as cursor:
            row = cursor.execute(
                """
                DELETE FROM kpi.subscription OUTPUT deleted.node_id, deleted.kpi
                WHERE subscription_id = ? AND user_id = ?
                """,
                (str(identifier), self.user),
            ).fetchone()
            if row is None:
                raise NotVisible
            audit(cursor, self.user, "subscription_deleted", f"{row[1]} {row[0]}", None)

    # --- Operators ---------------------------------------------------------------------

    def delivery(self, limit: int, *, after: tuple[datetime, UUID] | None = None) -> dict[str, Any]:
        """Dead letters and counts. An operator sees who misses what, but no figures."""
        states = self.store.query(
            """
            SELECT state, COUNT(*) FROM kpi.notification
            WHERE created_at > DATEADD(day, -30, SYSUTCDATETIME())
                OR state IN ('dead_lettered', 'reconciliation_required', 'submitted', 'accepted')
            GROUP BY state ORDER BY state
            """
        )
        letters = self.store.dead_letters(limit)
        reconciliations = self.store.reconciliations(limit + 1, after=after)
        page = reconciliations[:limit]
        next_cursor = None
        if len(reconciliations) > limit:
            last = page[-1]
            next_cursor = {
                "after_since": last.since.isoformat(timespec="milliseconds"),
                "after_id": str(last.notification_id),
            }
        return {
            "states": {row[0]: row[1] for row in states},
            "reconciliation_next": next_cursor,
            "reconciliations": [
                {
                    "id": str(item.notification_id),
                    "operation_id": str(item.operation_id) if item.operation_id else None,
                    "current_recipient": item.recipient,
                    "error": item.last_error,
                    "since": item.since.isoformat(timespec="milliseconds"),
                }
                for item in page
            ],
            "dead_letters": [
                {
                    "id": str(letter.notification_id),
                    "email": letter.recipient,
                    "node": letter.node_id,
                    "kpi": letter.kpi,
                    "month": str(letter.month_start),
                    "attempts": letter.attempts,
                    "last_error": letter.last_error,
                    "since": letter.since.isoformat(timespec="seconds"),
                }
                for letter in letters
            ],
        }

    # --- Access administrators ---------------------------------------------------------

    def access(self) -> dict[str, Any]:
        users = self.store.query(
            """
            SELECT user_id, display_name, email, active, last_seen_at
            FROM kpi.app_user ORDER BY active, display_name
            """
        )
        roles: dict[str, dict[str, Any]] = {
            row[0]: {"name": row[0], "scopes": [], "members": []}
            for row in self.store.query("SELECT role_name FROM kpi.access_role ORDER BY role_name")
        }
        for name, node, kpi in self.store.query(
            "SELECT role_name, node_id, kpi FROM kpi.access_role_scope ORDER BY node_id, kpi"
        ):
            roles[name]["scopes"].append({"node": node, "kpi": kpi})
        for name, user in self.store.query("SELECT role_name, user_id FROM kpi.access_role_member"):
            roles[name]["members"].append(str(user).lower())
        return {
            "users": [
                {
                    "id": str(row[0]).lower(),
                    "name": row[1],
                    "email": row[2],
                    "active": bool(row[3]),
                    "last_seen_at": _utc(row[4]),
                }
                for row in users
            ],
            "roles": list(roles.values()),
        }

    def set_active(self, user: UUID, active: bool) -> None:
        if active and str(user) == self.user:
            raise SelfGrant
        with self.store.transaction() as cursor:
            row = cursor.execute(
                "UPDATE kpi.app_user SET active = ? OUTPUT inserted.email WHERE user_id = ?",
                (int(active), str(user)),
            ).fetchone()
            if row is None:
                raise NotVisible
            action = "user_activated" if active else "user_deactivated"
            audit(cursor, self.user, action, str(user), {"email": row[0]})

    def save_role(
        self, name: str, scopes: Sequence[tuple[str, str]], members: Sequence[UUID]
    ) -> None:
        """Replace a role. Nobody can save a role that they would be a member of."""
        people = {str(member) for member in members}
        if self.user in people:
            raise SelfGrant
        with self.store.transaction() as cursor:
            cursor.execute(
                """
                INSERT kpi.access_role SELECT ? WHERE NOT EXISTS (
                    SELECT 1 FROM kpi.access_role WITH (UPDLOCK, HOLDLOCK) WHERE role_name = ?)
                """,
                (name, name),
            )
            cursor.execute("DELETE FROM kpi.access_role_scope WHERE role_name = ?", (name,))
            cursor.execute("DELETE FROM kpi.access_role_member WHERE role_name = ?", (name,))
            for node, kpi in dict.fromkeys(scopes):
                row = cursor.execute("SELECT 1 FROM kpi.node WHERE node_id = ?", (node,)).fetchone()
                if row is None:
                    raise NotVisible
                cursor.execute("INSERT kpi.access_role_scope VALUES (?, ?, ?)", (name, node, kpi))
            for member in sorted(people):
                row = cursor.execute(
                    "SELECT 1 FROM kpi.app_user WHERE user_id = ?", (member,)
                ).fetchone()
                if row is None:
                    raise NotVisible
                cursor.execute("INSERT kpi.access_role_member VALUES (?, ?)", (name, member))
            details = {
                "scopes": [f"{kpi} {node}" for node, kpi in scopes],
                "members": sorted(people),
            }
            audit(cursor, self.user, "role_saved", name, details)

    def delete_role(self, name: str) -> None:
        with self.store.transaction() as cursor:
            row = cursor.execute(
                "DELETE FROM kpi.access_role OUTPUT deleted.role_name WHERE role_name = ?", (name,)
            ).fetchone()
            if row is None:
                raise NotVisible
            audit(cursor, self.user, "role_deleted", name, None)
