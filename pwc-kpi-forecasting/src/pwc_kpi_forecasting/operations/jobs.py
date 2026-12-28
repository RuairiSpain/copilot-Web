"""The jobs that the Fabric notebooks run. Each one can be repeated safely."""

import json
import logging
import time
from collections.abc import Callable, Mapping
from datetime import datetime, timedelta
from secrets import token_hex
from typing import Any
from uuid import UUID, uuid4

from pwc_kpi_forecasting.contracts import utc_now
from pwc_kpi_forecasting.environment import NotebookSettings
from pwc_kpi_forecasting.notifications import DeliveryState
from pwc_kpi_forecasting.observability import configure_logging
from pwc_kpi_forecasting.operations.delivery import (
    Courier,
    DeliveryError,
    render_failure_report,
)
from pwc_kpi_forecasting.operations.detection import detect
from pwc_kpi_forecasting.operations.lake import (
    FORECAST_TABLES,
    SOURCE_TABLES,
    Lake,
    LakeError,
    Load,
    oldest_allowed,
)
from pwc_kpi_forecasting.operations.services import (
    ARM_AUDIENCE,
    EmailClient,
    Explainer,
    GetToken,
    notebook_tokens,
)
from pwc_kpi_forecasting.operations.source_load import actual_events, prepare_load
from pwc_kpi_forecasting.operations.store import SQL_AUDIENCE, Store, connect, open_with_retry
from pwc_kpi_forecasting.pipelines import model_name
from pwc_kpi_forecasting.retention import RetainedObject, retention_decision
from pwc_kpi_forecasting.schema import SOURCE_OBSERVATION_COLUMNS
from pwc_kpi_forecasting.scoring_client import NAME, ScoringTarget, run_scoring
from pwc_kpi_forecasting.validation import DataValidationError

LOGGER = logging.getLogger(__name__)
VARIABLE_LIBRARY = "KpiSettings"
PORTAL_MONTHS = 36
# The delivery notebook ends well before its hourly successor starts.
DELIVERY_SECONDS = 40 * 60


class ForecastOverdue(RuntimeError):
    pass


class Jobs:
    def __init__(
        self,
        settings: NotebookSettings,
        lake: Lake,
        fs: Any,
        *,
        get_token: Callable[[], GetToken],
        rounding: Mapping[str, float],
        store: Callable[[], Store] | None = None,
        now: Callable[[], datetime] = utc_now,
        files: str = "Files",
    ) -> None:
        self.settings = settings
        self.lake = lake
        self.fs = fs
        self.rounding = rounding
        self.now = now
        self.files = files
        self._sign_in = get_token
        self._tokens: GetToken | None = None
        self._open_store = store or self._connect
        self._store: Store | None = None

    @classmethod
    def open(cls, spark: Any, notebookutils: Any) -> "Jobs":
        configure_logging()
        library = notebookutils.variableLibrary.getLibrary(VARIABLE_LIBRARY)

        def variable(name: str) -> str:
            return str(getattr(library, name) or "")

        settings = NotebookSettings.from_variables(variable)
        return cls(
            settings,
            Lake(spark),
            notebookutils.fs,
            get_token=lambda: notebook_tokens(settings, notebookutils),
            rounding=json.loads(variable("rounding_units")),
        )

    def token(self, scope: str) -> str:
        if self._tokens is None:
            self._tokens = self._sign_in()
        return self._tokens(scope)

    def _connect(self) -> Store:
        fabric = self.settings.fabric
        if not (fabric.sql_server and fabric.sql_database):
            raise ValueError("The operational SQL database is not configured")
        return Store(
            open_with_retry(
                lambda: connect(fabric.sql_server, fabric.sql_database, self.token(SQL_AUDIENCE)),
                time.sleep,
            )
        )

    @property
    def store(self) -> Store:
        if self._store is None:
            self._store = self._open_store()
        return self._store

    @staticmethod
    def _done(event: str, **details: Any) -> str:
        """Log the result and return it as the exit value of the notebook. Counts only."""
        LOGGER.info("Job finished", extra={"event_code": event})
        return json.dumps({"event": event, **details}, default=str)

    # --- Jobs --------------------------------------------------------------------------

    def load_sources(self, run_id: str) -> str:
        """Copy the latest source data into one validated, immutable load."""
        _require_run_id(run_id)
        fabric = self.settings.fabric
        if not (fabric.source_observations_table and fabric.source_hierarchy_table):
            raise ValueError("The source tables are not configured")
        self.lake.create_tables()
        loads = self.lake.loads()
        existing = next((load for load in loads if load.run_id == run_id), None)
        if existing:
            return self._done("load_exists", load_id=existing.load_id)
        now = self.now()
        load_id = f"{run_id}-{token_hex(3)}"
        try:
            columns = {fabric.source_columns.get(name, name) for name in SOURCE_OBSERVATION_COLUMNS}
            source, version, changed = self.lake.read_source(
                fabric.source_observations_table,
                columns=columns,
                oldest=oldest_allowed(now, fabric.source_max_age_hours),
            )
            nodes, _, _ = self.lake.read_source(
                fabric.source_hierarchy_table, columns=None, oldest=None
            )
            previous = self.lake.previous_actuals(loads[-1].load_id) if loads else None
            observations, hierarchy, closed = prepare_load(
                source,
                nodes,
                columns=fabric.source_columns,
                rounding=self.rounding,
                now=now,
                previous=previous,
            )
        except DataValidationError as error:
            codes = ",".join(sorted({issue.code for issue in error.issues}))
            self.lake.reject_load(load_id=load_id, run_id=run_id, detail=codes, now=now)
            raise
        except LakeError as error:
            self.lake.reject_load(load_id=load_id, run_id=run_id, detail=str(error), now=now)
            raise
        events = actual_events(observations, previous, load_id=load_id, available_at=now)
        self.lake.save_load(
            load_id=load_id,
            run_id=run_id,
            observations=observations,
            hierarchy=hierarchy,
            events=events,
            closed_month=closed,
            source_version=version,
            source_changed_at=changed,
            now=now,
        )
        return self._done("load_accepted", load_id=load_id, changed_actuals=len(events))

    def _load_of(self, run_id: str) -> Load:
        load = next((item for item in self.lake.loads() if item.run_id == run_id), None)
        if load is None:
            raise LakeError("This run has no accepted load")
        return load

    def score(self, run_id: str) -> str:
        """Forecast from the load of this run with the approved model in Azure ML."""
        _require_run_id(run_id)
        load = self._load_of(run_id)
        if self.lake.find_run(run_id):
            return self._done("forecast_exists", forecast_run=run_id)
        azure, fabric = self.settings.azure, self.settings.fabric
        if fabric.snapshot_classification is None:
            raise ValueError("fabric.snapshot_classification is required")
        target = ScoringTarget(
            str(azure.subscription_id or ""),
            azure.resource_group or "",
            azure.workspace_name or "",
            self.settings.environment,
            fabric.scoring_component_version or "",
            model_name(fabric.snapshot_classification),
            fabric.scoring_model_version or "",
        )
        snapshot = f"{self.files}/snapshots/{run_id}"
        marker_path = f"{snapshot}/dataset.json"
        # The marker is written last, so an interrupted export is never scored, and a finished
        # one is never rewritten: a repeated job uses exactly the data it started with.
        if not self.fs.exists(marker_path):
            self.lake.export_snapshot(load.load_id, snapshot)
            marker = {
                "classification": fabric.snapshot_classification,
                "cutoff": load.closed_month.date().isoformat(),
                "load_id": load.load_id,
                "created_at": self.now().isoformat(),
            }
            self.fs.put(marker_path, json.dumps(marker), True)
        created_at = json.loads(self.fs.head(marker_path, 10_000))["created_at"]
        folder = run_scoring(
            target,
            run_id=run_id,
            cutoff=load.closed_month.date(),
            forecast_origin=datetime.fromisoformat(created_at),
            get_token=lambda: self.token(ARM_AUDIENCE),
        )
        path = f"{self.files}/forecasts/{folder}"
        # Written last, and only when the coverage and reconciliation gates pass.
        if not self.fs.exists(f"{path}/run.json"):
            raise LakeError("The scoring run did not publish forecasts")
        manifest = json.loads(self.fs.head(f"{path}/run.json", 1_000_000))
        self.lake.save_forecasts(
            run_id=run_id, load=load, folder=path, manifest=manifest, clock=self.now
        )
        return self._done("forecast_saved", forecast_run=run_id, rows=manifest["monthly_rows"])

    def detect(self) -> str:
        """Refresh the portal and look for anomalies in every load not examined yet."""
        loads = self.lake.loads()
        if not loads:
            raise LakeError("There is no accepted load")
        latest, run = loads[-1], self.lake.latest_run()
        hierarchy = self.lake.hierarchy(latest.load_id)
        points = self.lake.portal_points(latest, run, PORTAL_MONTHS)
        # First, because access rights follow the published hierarchy.
        self.store.publish(
            hierarchy=hierarchy,
            points=points,
            projections=self.lake.projections(run),
            load_id=latest.load_id,
            run_id=run.run_id if run else None,
            closed_month=latest.closed_month,
            model_version=run.model_version if run else None,
            now=self.now(),
        )
        policy = self.settings.notifications
        done = self.store.detected_loads()
        totals = {"anomalies": 0, "queued": 0, "suppressed": 0, "without_forecast": 0}
        for load in loads:
            if load.load_id in done:
                continue
            result = detect(
                self.lake.events(load.load_id),
                self.lake.matches(load.load_id),
                points,
                hierarchy,
                thresholds=policy.anomaly_thresholds,
                subscriptions=self.store.subscriptions(),
            )
            queued, suppressed = self.store.record_detection(
                result, load_id=load.load_id, now=self.now(), cooldown_hours=policy.cooldown_hours
            )
            totals["anomalies"] += len(result.anomalies)
            totals["queued"] += queued
            totals["suppressed"] += suppressed
            totals["without_forecast"] += result.without_forecast
        return self._done("detection_finished", **totals)

    def deliver(self, actor: str, courier: Callable[..., Courier] = Courier) -> str:
        policy = self.settings.notifications
        explainer = None
        if policy.llm_enabled:
            explainer = Explainer(
                policy.llm_endpoint, policy.llm_deployment, policy.llm_timeout_seconds, self.token
            )
        counts = courier(
            self.store,
            policy,
            EmailClient(policy.email_endpoint or "", policy.sender_address or "", self.token),
            explainer,
            actor=actor,
            budget_seconds=DELIVERY_SECONDS,
        ).run()
        self._require_recent_forecast()
        return self._done("delivery_finished", **counts)

    def _require_recent_forecast(self) -> None:
        """A weekly run that never started reports nothing, so the hourly job looks for it."""
        fabric = self.settings.fabric
        if not fabric.schedule_enabled:
            return
        run = self.lake.latest_run()
        if run is None:
            raise ForecastOverdue("No successful forecast run has been recorded")
        limit = timedelta(days=fabric.inference_interval_days + 1)
        if self.now() - run.committed_at > limit:
            raise ForecastOverdue(
                f"No successful forecast run was committed since {run.committed_at:%Y-%m-%d}"
            )

    def manage_dead_letters(
        self, *, action: str, reason: str, actor: str, notification_ids: str = ""
    ) -> str:
        """List, retry or discard dead letters. An empty ID list means the oldest ones."""
        limit = self.settings.notifications.replay_max_items
        if action == "list":
            letters = self.store.dead_letters(limit)
            return self._done(
                "dead_letters_listed",
                items=[
                    {
                        "notification_id": letter.notification_id,
                        "month": letter.month_start,
                        "attempts": letter.attempts,
                        "error": letter.last_error,
                        "since": letter.since,
                    }
                    for letter in letters
                ],
            )
        target = {"retry": DeliveryState.QUEUED, "discard": DeliveryState.DISCARDED}.get(action)
        if target is None:
            raise ValueError("action must be list, retry or discard")
        names = [name.strip() for name in notification_ids.split(",") if name.strip()]
        identifiers = [UUID(name) for name in names] or [
            letter.notification_id for letter in self.store.dead_letters(limit)
        ]
        if len(identifiers) > limit:
            raise ValueError(f"At most {limit} dead letters can be changed at once")
        done = self.store.resolve_dead_letters(
            identifiers, target=target, actor=actor, reason=reason, now=self.now()
        )
        return self._done(f"dead_letters_{action}", changed=done)

    def manage_reconciliation(
        self, *, action: str, reason: str, actor: str, notification_ids: str = ""
    ) -> str:
        """List or safely reconcile ambiguous provider submissions; never resend."""
        limit = self.settings.notifications.replay_max_items
        if action == "list":
            items = self.store.reconciliations(limit)
            return self._done(
                "reconciliation_listed",
                items=[
                    {
                        "notification_id": item.notification_id,
                        "error": item.last_error,
                        "since": item.since,
                    }
                    for item in items
                ],
            )
        target = {
            "submitted": DeliveryState.SUBMITTED,
            "dead_letter": DeliveryState.DEAD_LETTERED,
            "discard": DeliveryState.DISCARDED,
        }.get(action)
        if target is None:
            raise ValueError("action must be list, submitted, dead_letter or discard")
        names = [name.strip() for name in notification_ids.strip().split(",") if name.strip()]
        identifiers = [UUID(name) for name in names] or [
            item.notification_id for item in self.store.reconciliations(limit)
        ]
        if len(identifiers) > limit:
            raise ValueError("At most replay_max_items reconciliations can be changed")
        done = self.store.resolve_reconciliation(
            identifiers,
            target=target,
            actor=actor,
            reason=reason,
            now=self.now(),
        )
        return self._done(f"reconciliation_{action}", changed=done)

    def report_failure(
        self, *, pipeline: str, step: str, pipeline_run: str, email: EmailClient | None = None
    ) -> str:
        """Tell the administrators that a step failed, at most once in each cooldown."""
        policy = self.settings.notifications
        since = self.now() - timedelta(hours=max(policy.cooldown_hours, 1))
        try:
            if self.store.failure_reported_since(pipeline, since):
                return self._done("failure_already_reported")
        except Exception:
            # The database may be what failed. A repeated email is better than none.
            LOGGER.exception("The store did not answer", extra={"event_code": "store_failed"})
        email = email or EmailClient(
            policy.email_endpoint or "", policy.sender_address or "", self.token
        )
        message = render_failure_report(self.settings.environment, pipeline, step, pipeline_run)
        reached = []
        for address in policy.admin_recipients:
            try:
                reached.append(email.send(uuid4(), address, message).kind == "accepted")
            except Exception:
                # The reporting endpoint is not another delivery dependency. Log the
                # failure and let the pipeline/independent monitor observe notebook failure.
                LOGGER.exception(
                    "Failure report delivery failed",
                    extra={"event_code": "failure_report_delivery_failed", "pipeline": pipeline},
                )
                reached.append(False)
        if not any(reached):
            raise DeliveryError("The failure report could not be sent")
        self.store.record_failure_report(pipeline, {"step": step, "run": pipeline_run})
        return self._done("failure_reported")

    def apply_retention(self) -> str:
        """Delete what is expired and neither held nor needed. Unverified policy: nothing."""
        policy = self.settings.retention
        days = {
            "source": policy.source_days,
            "forecast": policy.forecast_days,
            "notification": policy.notification_days,
            "audit": policy.audit_days,
        }
        if not policy.archive_policy_verified or not policy.legal_hold_registry_uri:
            raise PermissionError("Retention policy and legal-hold registry must be verified")
        if None in days.values():
            raise ValueError("Every retention period must be configured")
        held, everything = self.lake.legal_holds(policy.legal_hold_registry_uri)
        if everything:
            return self._done("retention_on_hold")
        now = self.now()
        runs, loads = self.lake.latest_run(), self.lake.loads()
        needed = self.store.referenced_runs()
        needed |= {runs.run_id, runs.load_id} if runs else set()
        needed |= {loads[-1].load_id} if loads else set()
        deleted = 0
        for tables, period in (
            (SOURCE_TABLES, days["source"]),
            (FORECAST_TABLES, days["forecast"]),
        ):
            for table in tables:
                expired = [
                    identifier
                    for identifier, created in self.lake.ages(table).items()
                    if retention_decision(
                        RetainedObject(
                            object_id=identifier,
                            created_at=created,
                            immutable_until=created,
                            legal_hold=identifier in held,
                            referenced=identifier in needed,
                            committed=True,
                        ),
                        now=now,
                        retention_days=period,
                        policy_verified=policy.archive_policy_verified,
                    ).eligible
                ]
                self.lake.delete(table, expired)
                self.lake.vacuum(table, policy.delta_vacuum_hours)
                deleted += len(expired)
        purged = self.store.purge(
            notifications_before=now - timedelta(days=days["notification"]),
            audit_before=now - timedelta(days=days["audit"]),
            held=sorted(held),
        )
        return self._done("retention_applied", partitions=deleted, **purged)


def _require_run_id(run_id: str) -> None:
    if not NAME.fullmatch(run_id):
        raise ValueError("run_id must be a plain name")
