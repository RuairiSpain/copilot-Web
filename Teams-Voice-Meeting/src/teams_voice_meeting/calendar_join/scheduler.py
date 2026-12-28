"""Poll the agent's calendar, join meetings as they start, leave after they end."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Callable

from . import joiner
from .graph import GraphClient, GraphError
from .meetings import Meeting, meetings_from_events, parse_join_url
from .settings import CalendarSettings

log = logging.getLogger(__name__)
KEEPALIVE_EVERY = timedelta(minutes=15)


class StateStore:
    """JSON file so a restart does not rejoin meetings or forget calls to leave.

    Only a missing file means "no history". A corrupt file stops the run, because treating it as empty would
    rejoin meetings and lose the call IDs needed to leave them.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        try:
            with open(path) as f:
                data = json.load(f)
        except FileNotFoundError:
            data = {}
        except ValueError as exc:
            raise RuntimeError(f"State file {path} is not valid JSON ({exc}). Fix or remove it; it is not ignored.") from exc
        if not isinstance(data, dict):
            raise RuntimeError(f"State file {path} must hold a JSON object")
        self.data: dict[str, dict] = data

    def save(self) -> None:
        # Meeting subjects and call IDs: owner-only, whatever the umask, and also for a stale temporary file.
        tmp = f"{self.path}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            os.fchmod(f.fileno(), 0o600)  # an existing temporary file keeps its old mode otherwise
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)


class CalendarScheduler:
    def __init__(self, settings: CalendarSettings, graph: GraphClient, store: StateStore,
                 now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)) -> None:
        self.s, self.graph, self.store, self.now = settings, graph, store, now

    def upcoming(self, hours: int = 24) -> list[Meeting]:
        now = self.now()
        return meetings_from_events(self.graph.calendar_view(self.s.agent_mailbox, now, now + timedelta(hours=hours)))

    def tick(self) -> None:
        now = self.now()
        lead = timedelta(seconds=self.s.join_lead_seconds)
        horizon = now + lead + timedelta(seconds=self.s.poll_seconds)
        try:
            meetings = meetings_from_events(self.graph.calendar_view(self.s.agent_mailbox, now, horizon))
        except Exception as exc:  # still keep calls alive and leave finished ones below
            log.error("calendar read failed: %s", exc)
            meetings = []
        for m in meetings:
            entry = self.store.data.get(m.key)
            if entry and entry["status"] == "joined":
                entry["end"] = m.end.isoformat()  # the organizer may have extended or moved the meeting
                continue
            # skipped meetings are re-checked each tick, so a changed policy takes effect without clearing state
            retry = entry is None or entry["status"] == "skipped" or (
                entry["status"] == "failed" and entry["attempts"] < self.s.max_join_attempts)
            if retry and m.start - lead <= now < m.end:
                self._join(m, entry["attempts"] if entry else 0)
        self._reconcile_tracked(now)
        self._maintain_calls(now)
        self._leave_finished(now)
        self.store.save()

    def _join(self, m: Meeting, attempts: int) -> None:
        if not self.s.callback_url:
            raise RuntimeError("CALLBACK_URL is required to join: Graph posts call notifications to it")
        try:
            target = parse_join_url(m.join_url, self.s.tenant_id)
            if not self.s.allow_external_meetings and (
                target.chat_info is None or not self.s.tenant_id or target.tenant_id != self.s.tenant_id
            ):
                if m.key not in self.store.data:
                    log.warning("skipped %r: meeting tenant cannot be verified as local", m.subject)
                self.store.data[m.key] = {"status": "skipped", "attempts": attempts, "subject": m.subject,
                                          "end": m.end.isoformat(), "reason": "meeting tenant cannot be verified as local"}
                return
            call_id = joiner.join(self.graph, m.join_url, self.s.callback_url, self.s.tenant_id)
            # A call ID only means Graph accepted the request. _maintain_calls confirms it reaches "established".
            self.store.data[m.key] = {"status": "joined", "call_id": call_id, "subject": m.subject,
                                      "end": m.end.isoformat(), "attempts": attempts + 1, "confirmed": False,
                                      "last_keepalive": self.now().isoformat()}
            log.info("join requested for %r call=%s", m.subject, call_id)
        except Exception as exc:  # keep the loop alive; retry on a later tick
            self.store.data[m.key] = {"status": "failed", "attempts": attempts + 1, "subject": m.subject,
                                      "end": m.end.isoformat(), "error": str(exc)[:300]}
            log.error("join failed for %r (attempt %d): %s", m.subject, attempts + 1, exc)

    def _maintain_calls(self, now: datetime) -> None:
        """Confirm new calls, and ping the others so Graph does not drop them (45 minute limit)."""
        for e in self.store.data.values():
            if e["status"] != "joined" or e.get("leaving"):
                continue
            if not e.get("confirmed"):
                try:
                    state = self.graph.get_call(e["call_id"]).get("state")
                    if state == "established":
                        e["confirmed"] = True
                        log.info("joined %r call=%s", e.get("subject"), e["call_id"])
                    elif state in ("terminating", "terminated"):
                        e.update(status="failed", error=f"call {state} before it was established")
                        log.error("join of %r ended before it was established", e.get("subject"))
                        continue
                except GraphError as exc:
                    if exc.status in (404, 410):
                        e.update(status="failed", error="call no longer exists")
                        log.error("call for %r no longer exists", e.get("subject"))
                        continue
                    log.warning("call %s check failed: %s", e["call_id"], exc)
                except Exception as exc:
                    log.warning("call %s check failed: %s", e["call_id"], exc)
            try:
                last = e.get("last_keepalive")
                if last is None or now - datetime.fromisoformat(last) >= KEEPALIVE_EVERY:
                    self.graph.keep_alive(e["call_id"])
                    e["last_keepalive"] = now.isoformat()
            except GraphError as exc:
                if exc.status in (404, 410):
                    # It was established and is now gone: the organizer removed the bot or the meeting ended.
                    # Terminal on purpose; retries are for calls that never established.
                    e.update(status="ended", error="call ended after it was established")
                    log.warning("call for %r ended after it was established; not rejoining", e.get("subject"))
                else:
                    log.warning("call %s check failed: %s", e["call_id"], exc)
            except Exception as exc:
                log.warning("call %s check failed: %s", e["call_id"], exc)

    def _end_call(self, e: dict, reason: str) -> bool:
        """Leave now. True when the call is gone (also when Graph says it already was)."""
        e["leaving"] = reason
        try:
            self.graph.delete_call(e["call_id"])
        except GraphError as exc:
            if exc.status not in (404, 410):
                log.warning("leave %s failed; will retry: %s", e["call_id"], exc)
                return False
        except Exception as exc:
            log.warning("leave %s: %s", e["call_id"], exc)
            return False
        e["status"] = "left"
        e.pop("leaving", None)
        e["reason"] = reason
        log.info("left %r (%s)", e.get("subject"), reason)
        return True

    def _reconcile_tracked(self, now: datetime) -> None:
        """Re-read each joined meeting by ID, because the short discovery window cannot see it change.

        Cancelled or declined: leave now. Postponed beyond the join lead: leave and forget it, so it is joined
        at the new start. Otherwise take the current end time, so an extension is honoured.
        """
        lead = timedelta(seconds=self.s.join_lead_seconds)
        for key, e in list(self.store.data.items()):
            if e["status"] != "joined":
                continue
            try:
                events = [self.graph.get_event(self.s.agent_mailbox, key)]
            except GraphError as exc:
                if exc.status not in (404, 410):
                    log.warning("could not refresh %r: %s", e.get("subject"), exc)
                    continue
                events = []  # the event was deleted
            except Exception as exc:
                log.warning("could not refresh %r: %s", e.get("subject"), exc)
                continue
            try:
                meetings = meetings_from_events(events)
            except (KeyError, TypeError, ValueError) as exc:
                log.warning("could not parse refreshed meeting %r: %s", e.get("subject"), exc)
                continue
            if not meetings:
                self._end_call(e, "meeting cancelled, declined or deleted")
            else:
                e["end"], e["subject"] = meetings[0].end.isoformat(), meetings[0].subject
                if meetings[0].start - lead > now:
                    if self._end_call(e, "meeting postponed"):
                        del self.store.data[key]
                else:
                    e.pop("leaving", None)

    def _leave_finished(self, now: datetime) -> None:
        grace = timedelta(seconds=self.s.leave_after_end_seconds)
        for key, e in self.store.data.items():
            if e["status"] == "joined" and now >= datetime.fromisoformat(e["end"]) + grace:
                try:
                    self.graph.delete_call(e["call_id"])
                except GraphError as exc:
                    if exc.status not in (404, 410):
                        log.warning("leave %s failed; will retry: %s", e["call_id"], exc)
                        continue
                except Exception as exc:
                    log.warning("leave %s: %s", e["call_id"], exc)
                    continue
                e["status"] = "left"
                log.info("left %r", e.get("subject"))

    def run(self, once: bool = False, sleep: Callable[[float], None] = time.sleep) -> None:
        next_poll = self.now()
        next_maintenance = next_poll + KEEPALIVE_EVERY
        while True:
            now = self.now()
            try:
                if now >= next_poll:
                    next_poll = now + timedelta(seconds=self.s.poll_seconds)
                    self.tick()
                elif now >= next_maintenance:
                    self._reconcile_tracked(now)
                    self._maintain_calls(now)
                    self._leave_finished(now)
                    self.store.save()
            except Exception as exc:
                log.error("tick failed: %s", exc)
            if now >= next_maintenance:
                next_maintenance = now + KEEPALIVE_EVERY
            if once:
                return
            sleep(max(0, (min(next_poll, next_maintenance) - self.now()).total_seconds()))
