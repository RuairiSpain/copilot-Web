import json
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import pytest

from teams_voice_meeting.calendar_join.callback import CallRegistry
from teams_voice_meeting.calendar_join.joiner import build_join_request
from teams_voice_meeting.calendar_join.meetings import (
    meetings_from_events, parse_graph_time, parse_join_url)
from teams_voice_meeting.calendar_join.scheduler import CalendarScheduler, StateStore
from teams_voice_meeting.calendar_join.settings import CalendarSettings

T0 = datetime(2026, 11, 12, 10, 0, tzinfo=timezone.utc)
CTX = {"Tid": "tenant-1", "Oid": "organizer-1", "MessageId": "0"}
LONG = ("https://teams.microsoft.com/l/meetup-join/" + quote("19:meeting_abc@thread.v2", safe="") + "/0?context="
        + quote(json.dumps(CTX), safe=""))
SHORT = "https://teams.microsoft.com/meet/123456789?p=ab+c%26d"


def event(id="e1", start=T0, minutes=30, **kw):
    e = {"id": id, "subject": "Standup", "isOnlineMeeting": True, "onlineMeetingProvider": "teamsForBusiness",
         "onlineMeeting": {"joinUrl": LONG}, "responseStatus": {"response": "accepted"},
         "start": {"dateTime": start.strftime("%Y-%m-%dT%H:%M:%S.0000000")},
         "end": {"dateTime": (start + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%S.0000000")}}
    e.update(kw)
    return e


def test_graph_time_with_seven_fraction_digits():
    assert parse_graph_time("2026-11-12T10:00:00.0000000") == T0


def test_event_filtering():
    events = [event("ok"), event("cancelled", isCancelled=True), event("phys", isOnlineMeeting=False),
              event("declined", responseStatus={"response": "declined"}),
              event("skype", onlineMeetingProvider="skypeForBusiness"),
              event("nourl", onlineMeeting=None)]
    assert [m.key.split("|")[0] for m in meetings_from_events(events)] == ["ok"]


def test_long_url_parses_to_chat_and_organizer_info():
    t = parse_join_url(LONG)
    assert t.tenant_id == "tenant-1"
    assert t.chat_info["threadId"] == "19:meeting_abc@thread.v2" and t.chat_info["messageId"] == "0"
    assert t.meeting_info["@odata.type"] == "#microsoft.graph.organizerMeetingInfo"
    assert t.meeting_info["organizer"]["user"]["id"] == "organizer-1"


def test_short_url_keeps_passcode_raw_and_needs_tenant():
    t = parse_join_url(SHORT, "tenant-9")
    assert t.meeting_info == {"@odata.type": "#microsoft.graph.joinMeetingIdMeetingInfo",
                              "joinMeetingId": "123456789", "passcode": "ab+c%26d"}
    assert t.chat_info is None and t.tenant_id == "tenant-9"
    with pytest.raises(ValueError):
        parse_join_url(SHORT)
    with pytest.raises(ValueError):
        parse_join_url("https://example.com/not-teams")


def test_join_request_shape():
    body = build_join_request(parse_join_url(LONG), "https://bot.example/api/calling")
    assert body["callbackUri"] == "https://bot.example/api/calling"
    assert body["mediaConfig"]["@odata.type"] == "#microsoft.graph.serviceHostedMediaConfig"
    assert body["requestedModalities"] == ["audio"] and body["tenantId"] == "tenant-1" and "chatInfo" in body


class FakeGraph:
    def __init__(self, events):
        self.events, self.joined, self.deleted, self.fail = events, [], [], 0
        self.call_state, self.keepalives = "established", []

    def calendar_view(self, mailbox, start, end):
        return [e for e in self.events]

    def join_call(self, body):
        if self.fail:
            self.fail -= 1
            raise RuntimeError("boom")
        self.joined.append(body)
        return {"id": f"call-{len(self.joined)}"}

    def get_call(self, call_id):
        return {"state": self.call_state}

    def keep_alive(self, call_id):
        self.keepalives.append(call_id)

    def delete_call(self, call_id):
        self.deleted.append(call_id)


def scheduler(tmp_path, graph, clock, **kw):
    s = CalendarSettings(agent_mailbox="agent@x.com", callback_url="https://bot/api/calling",
                         tenant_id=kw.pop("tenant_id", "tenant-1"), state_file=str(tmp_path / "state.json"), **kw)
    return CalendarScheduler(s, graph, StateStore(s.state_file), now=lambda: clock[0])


def test_joins_once_at_lead_time_and_leaves_after_end(tmp_path):
    g, clock = FakeGraph([event()]), [T0 - timedelta(minutes=5)]
    sch = scheduler(tmp_path, g, clock)
    sch.tick()
    assert g.joined == []                       # too early
    clock[0] = T0 - timedelta(seconds=30)       # inside the 60 s lead
    sch.tick(); sch.tick()
    assert len(g.joined) == 1                   # not rejoined on the next tick
    clock[0] = T0 + timedelta(minutes=30, seconds=10)
    sch.tick()
    assert g.deleted == []
    clock[0] = T0 + timedelta(minutes=36)
    sch.tick()
    assert g.deleted == ["call-1"]
    assert StateStore(str(tmp_path / "state.json")).data[next(iter(sch.store.data))]["status"] == "left"


def test_restart_does_not_rejoin(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    scheduler(tmp_path, g, clock).tick()
    scheduler(tmp_path, g, clock).tick()        # new scheduler, same state file
    assert len(g.joined) == 1


def test_failed_join_retries_up_to_the_limit(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    g.fail = 10
    sch = scheduler(tmp_path, g, clock, max_join_attempts=3)
    for _ in range(6):
        sch.tick()
    assert next(iter(sch.store.data.values()))["attempts"] == 3 and g.joined == []


def test_notification_registry():
    r = CallRegistry()
    r.update({"value": [{"resourceUrl": "/communications/calls/abc", "resourceData": {"state": "established"}}]})
    assert r.states == {"abc": "established"}


def test_graph_client_paging_headers_and_errors():
    import io
    import urllib.error
    from types import SimpleNamespace as NS
    from teams_voice_meeting.calendar_join.graph import GraphClient, GraphError

    seen = []
    pages = {"1": {"value": [{"id": "a"}], "@odata.nextLink": "https://graph.microsoft.com/next"},
             "2": {"value": [{"id": "b"}]}}

    class Resp:
        def __init__(self, data): self.data = json.dumps(data).encode()
        def read(self): return self.data
        def __enter__(self): return self
        def __exit__(self, *a): pass

    def opener(req, timeout):
        seen.append(req)
        return Resp(pages["2" if req.full_url.endswith("/next") else "1"])

    g = GraphClient(credential=NS(get_token=lambda scope: NS(token="tok")), opener=opener)
    assert [e["id"] for e in g.calendar_view("agent@x.com", T0, T0 + timedelta(hours=1))] == ["a", "b"]
    assert "users/agent%40x.com/calendarView?startDateTime=2026-11-12T10:00:00Z" in seen[0].full_url
    assert seen[0].get_header("Prefer") == 'outlook.timezone="UTC"' and seen[0].get_header("Authorization") == "Bearer tok"

    def failing(req, timeout):
        raise urllib.error.HTTPError(req.full_url, 403, "no", {}, io.BytesIO(b"denied"))
    with pytest.raises(GraphError, match="403") as error:
        GraphClient(credential=NS(get_token=lambda s: NS(token="t")), opener=failing).join_call({})
    assert error.value.status == 403


def test_modes_do_not_import_each_other():
    import pathlib, re
    pkg = pathlib.Path(__file__).parent.parent / "src" / "teams_voice_meeting"
    for f in (pkg / "calendar_join").glob("*.py"):
        assert not re.search(r"^\s*(from|import)\s.*(foundry|consent|azure\.ai|\.\.config)", f.read_text(), re.M), f
    for name in ("foundry.py", "consent.py", "config.py"):
        assert not re.search(r"^\s*(from|import)\s.*calendar_join", (pkg / name).read_text(), re.M), name


def test_run_rejects_unknown_join_mode(monkeypatch):
    from teams_voice_meeting.cli import main
    monkeypatch.setenv("JOIN_MODE", "both")
    with pytest.raises(SystemExit, match="JOIN_MODE"):
        main(["run"])


def test_calendar_outage_still_leaves_finished_calls(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    sch = scheduler(tmp_path, g, clock)
    sch.tick()                                   # joined
    def down(*a): raise RuntimeError("Graph 503")
    g.calendar_view = down
    clock[0] = T0 + timedelta(hours=2)
    sch.tick()                                   # must not raise, must leave
    assert g.deleted == ["call-1"]


def test_meeting_from_another_tenant_is_skipped_unless_allowed(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    scheduler(tmp_path, g, clock, tenant_id="our-tenant").tick()
    assert g.joined == []
    other = tmp_path / "allowed"
    other.mkdir()
    scheduler(other, g, clock, tenant_id="our-tenant", allow_external_meetings=True).tick()
    assert len(g.joined) == 1


def test_short_url_is_skipped_unless_unverifiable_meetings_are_allowed(tmp_path):
    g, clock = FakeGraph([event(onlineMeeting={"joinUrl": SHORT})]), [T0]
    scheduler(tmp_path, g, clock).tick()
    assert g.joined == []
    other = tmp_path / "allowed"
    other.mkdir()
    scheduler(other, g, clock, allow_external_meetings=True).tick()
    assert len(g.joined) == 1


@pytest.mark.parametrize("failure,expected_status", [
    (RuntimeError("network down"), "joined"),
    (503, "joined"),
    (404, "left"),
    (410, "left"),
])
def test_leave_failures_are_retried_except_missing_calls(tmp_path, failure, expected_status):
    from teams_voice_meeting.calendar_join.graph import GraphError

    g, clock = FakeGraph([event()]), [T0]
    sch = scheduler(tmp_path, g, clock)
    sch.tick()
    def fail_delete(call_id):
        raise GraphError("delete failed", failure) if isinstance(failure, int) else failure
    g.delete_call = fail_delete
    clock[0] = T0 + timedelta(hours=2)
    sch.tick()
    assert next(iter(StateStore(str(tmp_path / "state.json")).data.values()))["status"] == expected_status
    if expected_status == "joined":
        g.delete_call = lambda call_id: g.deleted.append(call_id)
        scheduler(tmp_path, g, clock).tick()
        assert g.deleted == ["call-1"]
        assert next(iter(StateStore(str(tmp_path / "state.json")).data.values()))["status"] == "left"


def test_callback_bad_content_length_is_400():
    import http.client, threading
    from teams_voice_meeting.calendar_join.callback import make_server
    srv = make_server("127.0.0.1", 0, CallRegistry())
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=3)
        c.putrequest("POST", "/api/calling"); c.putheader("Content-Length", "abc"); c.endheaders()
        assert c.getresponse().status == 400
    finally:
        srv.shutdown()


def test_env_example_can_be_sourced_by_a_shell():
    import pathlib, shlex
    text = (pathlib.Path(__file__).parent.parent / ".env.example").read_text()
    for line in text.splitlines():
        if line.strip() and not line.startswith("#"):
            assert len(shlex.split(line)) == 1, f"value needs quotes: {line}"


def test_rescheduled_meeting_is_not_joined_twice_and_extension_keeps_the_call(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    sch = scheduler(tmp_path, g, clock)
    sch.tick()
    g.events = [event(start=T0 + timedelta(minutes=10), minutes=120)]   # same event, moved and extended
    clock[0] = T0 + timedelta(minutes=10)
    sch.tick()
    assert len(g.joined) == 1                                           # stable key: no second call
    clock[0] = T0 + timedelta(minutes=95)                               # past the ORIGINAL end + grace
    sch.tick()
    assert g.deleted == []                                              # extended end was picked up
    clock[0] = T0 + timedelta(minutes=140)
    sch.tick()
    assert g.deleted == ["call-1"]


def test_skipped_meeting_is_joined_once_policy_allows_it(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    scheduler(tmp_path, g, clock, tenant_id="our-tenant").tick()
    assert g.joined == []
    scheduler(tmp_path, g, clock, tenant_id="our-tenant", allow_external_meetings=True).tick()  # same state file
    assert len(g.joined) == 1


def test_call_that_never_establishes_is_retried(tmp_path):
    g, clock = FakeGraph([event()]), [T0]
    sch = scheduler(tmp_path, g, clock)
    g.call_state = "terminated"
    sch.tick()                                  # joined, then found terminated
    entry = next(iter(sch.store.data.values()))
    assert entry["status"] == "failed" and "terminated" in entry["error"]
    g.call_state = "established"
    sch.tick()                                  # retried
    assert len(g.joined) == 2 and next(iter(sch.store.data.values()))["confirmed"] is True


def test_established_calls_get_keepalive_every_15_minutes(tmp_path):
    g, clock = FakeGraph([event(minutes=120)]), [T0]
    sch = scheduler(tmp_path, g, clock)
    sch.tick()                                  # joins and confirms
    clock[0] = T0 + timedelta(minutes=10)
    sch.tick()
    assert g.keepalives == []
    clock[0] = T0 + timedelta(minutes=16)
    sch.tick()
    assert g.keepalives == ["call-1"]
    def down(*a): raise RuntimeError("Graph 503")
    g.calendar_view = down                      # calendar outage must not stop keep-alives
    clock[0] = T0 + timedelta(minutes=32)
    sch.tick()
    assert g.keepalives == ["call-1", "call-1"]


def test_preexisting_call_without_keepalive_timestamp_is_pinged_after_restart(tmp_path):
    g, clock = FakeGraph([]), [T0]
    sch = scheduler(tmp_path, g, clock)
    sch.store.data["old"] = {"status": "joined", "call_id": "old-call",
                             "end": (T0 + timedelta(hours=2)).isoformat(), "attempts": 1}
    sch.store.save()
    scheduler(tmp_path, g, clock).tick()
    assert g.keepalives == ["old-call"]
    assert StateStore(str(tmp_path / "state.json")).data["old"]["last_keepalive"] == T0.isoformat()


def test_keepalive_continues_when_call_confirmation_and_calendar_fail(tmp_path):
    g, clock = FakeGraph([event(minutes=120)]), [T0]
    g.call_state = "establishing"
    sch = scheduler(tmp_path, g, clock)
    sch.tick()
    def down(*a): raise RuntimeError("Graph unavailable")
    g.calendar_view = down
    g.get_call = down
    clock[0] += timedelta(minutes=16)
    sch.tick()
    assert g.keepalives == ["call-1"]


def test_failed_keepalive_retries_without_blocking_other_calls(tmp_path):
    g, clock = FakeGraph([]), [T0]
    sch = scheduler(tmp_path, g, clock)
    for call_id in ("first", "second"):
        sch.store.data[call_id] = {"status": "joined", "call_id": call_id, "confirmed": True,
                                   "end": (T0 + timedelta(hours=2)).isoformat(), "attempts": 1,
                                   "last_keepalive": (T0 - timedelta(minutes=16)).isoformat()}
    def keep_alive(call_id):
        if call_id == "first":
            raise RuntimeError("temporary failure")
        g.keepalives.append(call_id)
    g.keep_alive = keep_alive
    sch.tick()
    assert g.keepalives == ["second"]
    assert sch.store.data["first"]["last_keepalive"] == (T0 - timedelta(minutes=16)).isoformat()
    g.keep_alive = g.keepalives.append
    clock[0] += timedelta(seconds=30)
    sch.tick()
    assert g.keepalives == ["second", "first"]


def test_keepalive_runs_between_long_calendar_poll_intervals(tmp_path):
    g, clock = FakeGraph([event(minutes=120)]), [T0]
    polls = []
    def calendar_view(*args):
        polls.append(clock[0])
        return g.events
    g.calendar_view = calendar_view
    sch = scheduler(tmp_path, g, clock, poll_seconds=3600)
    def sleep(seconds):
        clock[0] += timedelta(seconds=seconds)
        if clock[0] >= T0 + timedelta(minutes=31):
            raise StopIteration
    with pytest.raises(StopIteration):
        sch.run(sleep=sleep)
    assert polls == [T0]
    assert g.keepalives == ["call-1", "call-1"]


def test_callback_registry_is_bounded_and_rejects_bad_shapes():
    r = CallRegistry()
    for i in range(CallRegistry.MAX_ENTRIES + 50):
        r.update({"value": [{"resourceUrl": f"/communications/calls/{i}", "resourceData": {"state": "x" * 500}}]})
    assert len(r.states) == CallRegistry.MAX_ENTRIES and max(map(len, r.states.values())) <= CallRegistry.MAX_STATE
    assert "0" not in r.states and str(CallRegistry.MAX_ENTRIES + 49) in r.states      # oldest evicted
    for bad in ([], {"value": 5}, {"value": [1]}, "x"):
        with pytest.raises(ValueError):
            r.update(bad)


def test_callback_server_answers_malformed_json_shapes_with_400_and_times_out_stalled_clients():
    import http.client, threading
    from teams_voice_meeting.calendar_join.callback import make_server
    srv = make_server("127.0.0.1", 0, CallRegistry())
    assert srv.RequestHandlerClass.timeout == 10
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        for body, code in ((b"[]", 400), (b'{"value": 5}', 400), (b"\xff\xfe", 400), (b'{"value": []}', 202)):
            c = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=3)
            c.request("POST", "/api/calling", body=body)
            assert c.getresponse().status == code
    finally:
        srv.shutdown()


def test_calendar_run_fails_fast_without_a_callback_url(monkeypatch):
    from teams_voice_meeting.calendar_join.runner import run_calendar
    monkeypatch.setenv("AGENT_MAILBOX", "agent@x.com")
    monkeypatch.delenv("CALLBACK_URL", raising=False)
    with pytest.raises(RuntimeError, match="CALLBACK_URL"):
        run_calendar()
