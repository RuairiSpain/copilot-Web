import base64
import json
from datetime import timedelta
from uuid import UUID, uuid4

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient
from operations_data import CLOSED
from test_operations_sql import World

from pwc_kpi_forecasting.operations.services import SendResult
from pwc_kpi_forecasting.operations.store import Store
from pwc_kpi_forecasting.portal.app import ACCESS_ADMIN, OPERATOR, PortalSettings, create_app

TENANT = str(uuid4())
URL = "https://portal.example.com"
SETTINGS = PortalSettings.from_environment(
    {
        "WEBSITE_AUTH_ENABLED": "True",
        "KPI_ENVIRONMENT": "dev",
        "KPI_TENANT_ID": TENANT,
        "KPI_PORTAL_URL": URL,
        "KPI_RECIPIENT_DOMAINS": '["example.com"]',
        "KPI_REPLAY_MAX_ITEMS": "2",
    }
)
WRITE = {"X-KPI-Request": "1"}


def _header(user, *roles, email=None, tenant=TENANT):
    claims = [("oid", user), ("tid", tenant), ("name", "Person")]
    claims += [("preferred_username", email or f"{user}@example.com")]
    claims += [("roles", role) for role in roles]
    principal = {"claims": [{"typ": name, "val": value} for name, value in claims]}
    return {"X-MS-CLIENT-PRINCIPAL": base64.b64encode(json.dumps(principal).encode()).decode()}


def _client(open_store):
    return TestClient(create_app(SETTINGS, open_store), base_url=URL, raise_server_exceptions=False)


@pytest.fixture
def offline():
    def refuse():
        raise OSError("the password is hunter2")

    return _client(refuse)


@pytest.fixture
def world(database):
    return World(database)


@pytest.fixture
def portal(world):
    return _client(lambda: Store(world.connect("kpi_portal")))


def test_the_portal_does_not_start_without_app_service_sign_in():
    with pytest.raises(RuntimeError, match="authentication"):
        PortalSettings.from_environment({})


@pytest.mark.parametrize(
    ("header", "status"),
    [
        ({}, 401),
        ({"X-MS-CLIENT-PRINCIPAL": "nonsense"}, 401),
        ({"X-MS-CLIENT-PRINCIPAL": base64.b64encode(b"[]").decode()}, 401),
        (_header("not-an-id"), 401),
        (_header(str(uuid4()), tenant=str(uuid4())), 403),
        (_header(str(uuid4()), email="guest@other.com"), 403),
    ],
)
def test_unknown_people_are_refused_before_the_database_is_opened(offline, header, status):
    assert offline.get("/api/me", headers=header).status_code == status


def test_errors_and_pages_reveal_nothing_and_carry_security_headers(offline):
    failed = offline.get("/api/me", headers=_header(str(uuid4())))
    assert failed.status_code == 500 and "hunter2" not in failed.text
    page = offline.get("/anomalies/1")
    assert page.status_code == 200 and "<main" in page.text
    for answer in (failed, page, offline.get("/healthz"), offline.get("/static/app.js")):
        assert "default-src 'none'" in answer.headers["content-security-policy"]
        assert answer.headers["cache-control"] == "no-store"
    assert offline.get("/docs").status_code == offline.get("/openapi.json").status_code == 404


def test_other_sites_cannot_send_changes(offline):
    who = _header(str(uuid4()), OPERATOR)
    assert offline.post("/api/dead-letters", headers=who, json={}).status_code == 403
    foreign = {**who, **WRITE, "Origin": "https://evil.example"}
    assert offline.post("/api/dead-letters", headers=foreign, json={}).status_code == 403


def test_people_see_only_their_buckets(world, portal):
    user = world.person()
    who = _header(user)
    firm = world.hierarchy.loc[world.hierarchy["level"].eq("L1"), "node_id"].item()

    me = portal.get("/api/me", headers=who).json()
    assert me["active"] and me["start"] == {"node": world.parent, "kpi": "Revenue"}
    assert me["publication"]["closed_month"] == str(CLOSED.date())

    world.detect()
    seen = portal.get(
        "/api/series", headers=who, params={"node": world.parent, "kpi": "Billings"}
    ).json()
    # The bucket above exists, but is not shown because it is not shared.
    assert [step["node"] for step in seen["path"]] == [world.parent]
    assert {child["node"] for child in seen["children"]} == set(
        world.hierarchy.loc[world.hierarchy["parent_node_id"].eq(world.parent), "node_id"]
    )
    assert seen["points"] and seen["projections"][0]["fiscal_year"] == 2027
    assert len(seen["anomalies"]) == 1 and seen["anomalies"][0]["explanation"]
    anomaly = seen["anomalies"][0]["id"]
    assert portal.get(f"/api/anomalies/{anomaly}", headers=who).json()["node"] == world.parent

    child = portal.get(
        "/api/series", headers=who, params={"node": world.leaf, "kpi": "Billings"}
    ).json()
    assert [step["node"] for step in child["path"]] == [world.parent, world.leaf]

    for node in (firm, "missing"):
        hidden = portal.get("/api/series", headers=who, params={"node": node, "kpi": "Revenue"})
        assert hidden.status_code == 404
        assert hidden.json()["detail"] == "Not found, or not shared with you"
    found = portal.get("/api/search", headers=who, params={"text": "_", "kpi": "Billings"}).json()
    found += portal.get(
        "/api/search", headers=who, params={"text": world.parent, "kpi": "Billings"}
    ).json()
    assert firm not in {item["node"] for item in found}

    other = next(
        node
        for node in world.hierarchy.loc[world.hierarchy["level"].eq("L3"), "node_id"]
        if node != world.parent
    )
    stranger = _header(world.person(other))
    assert portal.get(f"/api/anomalies/{anomaly}", headers=stranger).status_code == 404


def test_a_role_for_one_kpi_hides_the_others(world, portal):
    user = world.person()
    with world.admin.transaction() as cursor:
        cursor.execute(
            "UPDATE kpi.access_role_scope SET kpi = 'Revenue' WHERE role_name = ?",
            (f"role-{user}",),
        )
    who = _header(user)
    params = {"node": world.parent, "kpi": "Revenue"}
    assert portal.get("/api/series", headers=who, params=params).json()["kpis"] == ["Revenue"]
    params["kpi"] = "Billings"
    assert portal.get("/api/series", headers=who, params=params).status_code == 404
    listed = portal.get("/api/subscriptions", headers=who).json()
    assert [item["permitted"] for item in listed] == [False]


def test_new_people_wait_for_an_administrator_and_so_does_a_new_address(world, portal):
    user, admin = str(uuid4()), str(uuid4())
    assert portal.get("/api/me", headers=_header(user)).json()["active"] is False
    params = {"node": world.parent, "kpi": "Revenue"}
    assert portal.get("/api/series", headers=_header(user), params=params).status_code == 403

    boss = {**_header(admin, ACCESS_ADMIN), **WRITE}
    path = f"/api/access/users/{user}"
    refused = portal.put(path, headers={**_header(user), **WRITE}, json={"active": True})
    assert refused.status_code == 403
    assert portal.put(path, headers=boss, json={"active": True}).status_code == 204
    role = {
        "name": "Centre team",
        "scopes": [{"node": world.parent, "kpi": "*"}],
        "members": [user],
    }
    assert portal.put("/api/access/role", headers=boss, json=role).status_code == 204
    assert portal.get("/api/series", headers=_header(user), params=params).status_code == 200

    moved = _header(user, email="new@example.com")
    assert portal.get("/api/series", headers=moved, params=params).status_code == 403
    actions = [row[0] for row in world.admin.query("SELECT action FROM kpi.audit_log")]
    assert actions == ["user_activated", "role_saved", "email_changed"]


def test_access_administrators_cannot_give_themselves_access(world, portal):
    admin = str(uuid4())
    boss = {**_header(admin, ACCESS_ADMIN), **WRITE}
    listed = portal.get("/api/access", headers=boss).json()
    assert [user["id"] for user in listed["users"]] == [admin]
    own = portal.put(f"/api/access/users/{admin}", headers=boss, json={"active": True})
    assert own.status_code == 403
    role = {"name": "Mine", "scopes": [{"node": world.parent, "kpi": "*"}], "members": [admin]}
    assert portal.put("/api/access/role", headers=boss, json=role).status_code == 403
    role = {"name": "Mine", "scopes": [{"node": "missing", "kpi": "*"}], "members": []}
    assert portal.put("/api/access/role", headers=boss, json=role).status_code == 404
    assert portal.get("/api/access", headers=boss).json()["roles"] == []


def test_people_set_their_own_thresholds_only_where_they_have_access(world, portal):
    user = world.person()
    who = {**_header(user), **WRITE}
    body = {
        "node": world.leaf,
        "kpi": "Billings",
        "description": "My customer",
        "threshold_percent": 12.5,
        "direction": "below",
    }
    assert portal.put("/api/subscriptions", headers=who, json=body).status_code == 204
    body["threshold_percent"] = 20
    assert portal.put("/api/subscriptions", headers=who, json=body).status_code == 204
    saved = portal.get("/api/subscriptions", headers=who).json()
    mine = next(item for item in saved if item["node"] == world.leaf)
    assert len(saved) == 2 and mine["threshold_percent"] == 20
    versions = world.admin.query(
        "SELECT version FROM kpi.subscription WHERE node_id = ?", world.leaf
    )
    assert [row[0] for row in versions] == [2]

    assert (
        portal.put(
            "/api/subscriptions", headers=who, json={**body, "threshold_percent": -1}
        ).status_code
        == 422
    )
    injected = {**body, "description": "a\nBcc: x@example.com"}
    assert portal.put("/api/subscriptions", headers=who, json=injected).status_code == 422
    foreign = {**body, "node": "missing"}
    assert portal.put("/api/subscriptions", headers=who, json=foreign).status_code == 404

    path = f"/api/subscriptions/{mine['id']}"
    other = {**_header(world.person()), **WRITE}
    assert portal.delete(path, headers=other).status_code == 404
    assert portal.delete(path, headers=who).status_code == 204


def test_operators_retry_or_discard_dead_letters(world, portal):
    world.person()
    world.person()
    world.detect()
    world.answers = [SendResult("rejected", "http_400"), SendResult("rejected", "http_400")]
    world.courier().run()
    assert world.states() == ["dead_lettered", "dead_lettered"]

    operator = str(uuid4())
    who = {**_header(operator, OPERATOR), **WRITE}
    assert portal.get("/api/delivery", headers=_header(world.person())).status_code == 403
    listed = portal.get("/api/delivery", headers=who).json()
    assert listed["states"] == {"dead_lettered": 2}
    ids = [item["id"] for item in listed["dead_letters"]]
    assert UUID(ids[0]) and "actual" not in listed["dead_letters"][0]

    def resolve(action, chosen, reason="Mailbox repaired"):
        body = {"action": action, "ids": chosen, "reason": reason}
        return portal.post("/api/dead-letters", headers=who, json=body)

    assert resolve("retry", ids, reason="x").status_code == 422
    assert resolve("retry", [*ids, str(uuid4())]).status_code == 422
    assert resolve("retry", ids[:1]).json() == {"changed": 1}
    assert resolve("discard", ids).json() == {"changed": 1}
    assert world.states() == ["discarded", "queued"]
    missed = world.admin.query(
        "SELECT actor, reason FROM kpi.notification_log WHERE new_state = 'discarded'"
    )
    assert [tuple(row) for row in missed] == [(operator, "Mailbox repaired")]


def test_unconfirmed_backlog_is_operator_only_and_cannot_be_resolved(world, portal):
    recipient = world.person(email="original@example.com")
    world.detect()
    world.courier().run()
    operation = world.sent[0][0]
    with world.admin.transaction() as cursor:
        cursor.execute(
            "UPDATE kpi.app_user SET email = ? WHERE user_id = ?", ("new@example.com", recipient)
        )
    world.now += timedelta(hours=25)
    world.courier().run()
    assert portal.get("/api/delivery", headers=_header(recipient)).status_code == 403
    who = {**_header(str(uuid4()), OPERATOR), **WRITE}
    item = portal.get("/api/delivery", headers=who).json()["reconciliations"][0]
    assert item["operation_id"] == str(operation)
    assert item["current_recipient"] == "new@example.com"
    response = portal.post(
        "/api/reconciliations",
        headers=who,
        json={"action": "submitted", "ids": [item["id"]], "reason": "confirmed"},
    )
    assert response.status_code in (404, 405)
    assert world.states() == ["reconciliation_required"]


def test_reconciliation_pages_cover_identical_timestamps(world, portal):
    for _ in range(5):
        world.person()
    world.detect()
    with world.admin.transaction() as cursor:
        cursor.execute(
            """UPDATE kpi.notification SET state = 'reconciliation_required',
               operation_id = NEWID(), updated_at = ?""",
            (world.now.replace(tzinfo=None),),
        )
    who = _header(str(uuid4()), OPERATOR)
    params = {}
    seen = []
    while True:
        response = portal.get("/api/delivery", headers=who, params=params)
        assert response.status_code == 200
        data = response.json()
        seen.extend(item["id"] for item in data["reconciliations"])
        if not data["reconciliation_next"]:
            break
        params = data["reconciliation_next"]
    assert len(seen) == len(set(seen)) == 5
    assert portal.get("/api/delivery", headers=who, params={"after_id": seen[0]}).status_code == 422
    assert (
        portal.get("/api/delivery", headers=_header(world.person()), params=params).status_code
        == 403
    )
