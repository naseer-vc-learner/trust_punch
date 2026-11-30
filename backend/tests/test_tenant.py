"""The company's own settings."""

from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import signed_in

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def test_an_admin_reads_and_changes_the_company(clock):
    h = signed_in(client, clock, "root", ADMIN)
    got = client.get("/v1/tenant", headers=h).json()
    assert got["id"] == T1 and got["timezone"] == "Asia/Dubai" and got["locale"] == "en"
    assert got["version"] == 1

    r = client.patch(
        "/v1/tenant",
        headers=h,
        json={"name": "Desert  Group", "timezone": "Asia/Riyadh", "locale": "AR"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["name"], body["timezone"], body["locale"]) == ("Desert Group", "Asia/Riyadh", "ar")
    assert body["version"] == 2

    with engine().connect() as conn:
        event = audit.list_events(conn, T1, limit=5, action_prefix="tenant.").items[0]
    assert event["detail"] == '{"fields":"locale,name,timezone"}'
    assert event["actor_label"] == "root"


def test_an_empty_change_is_a_quiet_no_op(clock):
    h = signed_in(client, clock, "root", ADMIN)
    before = client.get("/v1/tenant", headers=h).json()
    assert client.patch("/v1/tenant", headers=h, json={}).json() == before
    with engine().connect() as conn:
        assert not audit.list_events(conn, T1, limit=5, action_prefix="tenant.").items


def test_bad_values_are_refused(clock):
    h = signed_in(client, clock, "root", ADMIN)
    for bad in (
        {"timezone": "Mars/Olympus"},
        {"timezone": "x" * 80},
        {"locale": "english"},
        {"name": ""},
        {"name": "a\x00b"},
        {"colour": "blue"},
    ):
        assert client.patch("/v1/tenant", headers=h, json=bad).status_code == 422, bad


def test_a_stale_change_is_refused(clock):
    h = signed_in(client, clock, "root", ADMIN)
    assert client.patch("/v1/tenant", headers=h, json={"name": "One"}).status_code == 200
    stale = client.patch("/v1/tenant", headers=h, json={"name": "Two", "version": 1})
    assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
    fresh = client.patch("/v1/tenant", headers=h, json={"name": "Two", "version": 2})
    assert fresh.status_code == 200 and fresh.json()["name"] == "Two"


def test_who_may_read_and_who_may_change(clock):
    # An Admin L2 reads the company's settings but may not change them.
    h2 = signed_in(client, clock, "dana", ("admin_l2", "tenant", None))
    assert client.get("/v1/tenant", headers=h2).status_code == 200
    assert client.patch("/v1/tenant", headers=h2, json={"name": "X"}).status_code == 403
    # Staff and signed-out callers may do neither.
    staff = signed_in(client, clock, "sam", ("staff", "tenant", None))
    assert client.get("/v1/tenant", headers=staff).status_code == 403
    assert client.get("/v1/tenant").status_code == 401
