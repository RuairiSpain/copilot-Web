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
    """JSON file so a restart does not rejoin meetings or forget calls to leave."""

    def __init__(self, path: str) -> None:
        self.path = path
        try:
            with open(path) as f:
                self.data: dict[str, dict] = json.load(f)
        except (FileNotFoundError, ValueError):
            self.data = {}

    def save(self) -> None:
        tmp = f"{self.path}.tmp"
        with open(tmp, "w") as f:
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
            if e["status"] != "joined":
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
                if exc.status in (404, 410):  # the call is gone
                    e.update(status="failed", error="call no longer exists")
                    log.error("call for %r no longer exists", e.get("subject"))
                else:
                    log.warning("call %s check failed: %s", e["call_id"], exc)
            except Exception as exc:
                log.warning("call %s check failed: %s", e["call_id"], exc)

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
                    self._maintain_calls(now)
                    self.store.save()
            except Exception as exc:
                log.error("tick failed: %s", exc)
            if now >= next_maintenance:
                next_maintenance = now + KEEPALIVE_EVERY
            if once:
                return
            sleep(max(0, (min(next_poll, next_maintenance) - self.now()).total_seconds()))
