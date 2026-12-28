from datetime import timedelta

import pytest

from test_calendar import FakeGraph, T0, event, scheduler
from teams_voice_meeting.calendar_join.graph import GraphError


@pytest.mark.parametrize("changes", [
    {"isCancelled": True},
    {"responseStatus": {"response": "declined"}},
    {"minutes": 5},
])
def test_tracked_event_changes_are_applied_when_discovery_omits_them(tmp_path, changes):
    graph, clock = FakeGraph([event(minutes=120)]), [T0]
    sch = scheduler(tmp_path, graph, clock)
    sch.tick()
    graph.events = [event(**changes)]
    graph.calendar_view = lambda *args: []
    clock[0] += timedelta(minutes=15)
    sch.tick()
    assert graph.deleted == ["call-1"]
    assert next(iter(sch.store.data.values()))["status"] == "left"


def test_failed_postponement_leave_keeps_new_deadline_and_retries(tmp_path):
    graph, clock = FakeGraph([event()]), [T0]
    sch = scheduler(tmp_path, graph, clock)
    sch.tick()
    graph.events = [event(start=T0 + timedelta(hours=3))]
    graph.calendar_view = lambda *args: []
    deleted = graph.delete_call
    def fail_delete(call_id):
        raise GraphError("unavailable", 503)
    graph.delete_call = fail_delete
    graph.keepalive_error = GraphError("call already gone", 404)
    clock[0] += timedelta(minutes=40)
    sch.tick()
    entry = next(iter(sch.store.data.values()))
    assert entry["status"] == "joined"
    assert graph.keepalives == []
    assert entry["end"] == (T0 + timedelta(hours=3, minutes=30)).isoformat()
    graph.delete_call = deleted
    sch.tick()
    assert graph.deleted == ["call-1"]
    assert sch.store.data == {}
    graph.calendar_view = lambda *args: graph.events
    clock[0] = T0 + timedelta(hours=3)
    sch.tick()
    assert len(graph.joined) == 2


def test_maintenance_between_calendar_polls_reconciles_before_keeping_calls_alive(tmp_path):
    graph, clock = FakeGraph([event(minutes=120)]), [T0]
    sch = scheduler(tmp_path, graph, clock, poll_seconds=3600)
    def sleep(seconds):
        clock[0] += timedelta(seconds=seconds)
        if clock[0] > T0 + timedelta(minutes=15):
            raise StopIteration
        graph.events = [event(isCancelled=True)]
    with pytest.raises(StopIteration):
        sch.run(sleep=sleep)
    assert graph.deleted == ["call-1"]
    assert graph.keepalives == []


def test_malformed_tracked_event_does_not_block_reconciliation_of_other_calls(tmp_path):
    graph, clock = FakeGraph([event("first"), event("second")]), [T0]
    sch = scheduler(tmp_path, graph, clock)
    sch.tick()
    malformed = event("first")
    malformed.pop("start")
    graph.events = [malformed, event("second", isCancelled=True)]
    graph.calendar_view = lambda *args: []
    sch.tick()
    assert graph.deleted == ["call-2"]
    assert sch.store.data["second"]["status"] == "left"
