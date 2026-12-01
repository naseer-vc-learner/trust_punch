"""Making a phone one person's own phone."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    make_employee,
    make_site,
    make_team,
    make_user,
    pair_code,
    signed_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def _device(site: str | None = None) -> str:
    r = client.post(
        "/v1/devices/pair",
        json={"code": pair_code(site), "deviceName": "Phone", "platform": "ios"},
    )
    assert r.status_code == 200, r.text
    return r.json()["deviceId"]


def _person(site: str | None, name: str = "worker.one") -> str:
    """An account linked to an employee at [site]."""
    uid = make_user(name)
    employee = make_employee(name.upper(), site=site)
    with engine().begin() as conn:
        conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (uid, employee))
    return uid


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=200, **kw).items


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def bound(h, device):
    items = client.get("/v1/devices", headers=h).json()["items"]
    return next(d["boundUserId"] for d in items if d["id"] == device)


class TestBinding:
    def test_bind_and_unbind(self, root):
        site = make_site("One")
        device, person = _device(site), _person(site)
        r = post(root, f"/v1/devices/{device}/bind", userId=person)
        assert r.status_code == 200 and r.json()["boundUserId"] == person
        assert bound(root, device) == person
        gone = post(root, f"/v1/devices/{device}/unbind")
        assert gone.status_code == 200 and gone.json()["boundUserId"] is None
        assert [e["action"] for e in _events(site_ids=[site], object_id=device)][:2] == [
            "devices.unbound",
            "devices.bound",
        ]

    def test_repeating_either_changes_and_logs_nothing(self, root):
        device, person = _device(), _person(None)
        post(root, f"/v1/devices/{device}/bind", userId=person)
        post(root, f"/v1/devices/{device}/bind", userId=person)
        post(root, f"/v1/devices/{device}/unbind")
        post(root, f"/v1/devices/{device}/unbind")
        actions = [e["action"] for e in _events(object_id=device)]
        assert actions.count("devices.bound") == 1 and actions.count("devices.unbound") == 1

    def test_a_phone_belongs_to_one_person_at_a_time(self, root):
        device = _device()
        first, second = _person(None, "first.one"), _person(None, "second.one")
        post(root, f"/v1/devices/{device}/bind", userId=first)
        r = post(root, f"/v1/devices/{device}/bind", userId=second)
        assert r.status_code == 409 and bound(root, device) == first
        post(root, f"/v1/devices/{device}/unbind")
        assert post(root, f"/v1/devices/{device}/bind", userId=second).status_code == 200

    def test_a_person_may_have_more_than_one_phone(self, root):
        person = _person(None)
        a, b = _device(), _device()
        assert post(root, f"/v1/devices/{a}/bind", userId=person).status_code == 200
        assert post(root, f"/v1/devices/{b}/bind", userId=person).status_code == 200

    def test_unknown_things_and_bad_bodies(self, root):
        device = _device()
        assert post(root, f"/v1/devices/{device}/bind", userId="nope").status_code == 422
        assert post(root, "/v1/devices/nope/bind", userId="x").status_code == 404
        assert post(root, "/v1/devices/nope/unbind").status_code == 404
        assert post(root, f"/v1/devices/{device}/bind").status_code == 422
        assert post(root, f"/v1/devices/{device}/bind", userId="x", admin=True).status_code == 422

    def test_a_site_admin_binds_their_own_phones_to_their_own_people(self, clock, root):
        s1, s2 = make_site("One"), make_site("Two")
        mine, theirs = _device(s1), _device(s2)
        company_phone = _device()
        near, far = _person(s1, "near.one"), _person(s2, "far.one")
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(bob, f"/v1/devices/{mine}/bind", userId=near).status_code == 200
        assert post(bob, f"/v1/devices/{mine}/unbind").status_code == 200
        assert (
            post(bob, f"/v1/devices/{mine}/bind", userId=far).status_code == 422
        )  # not their person
        assert (
            post(bob, f"/v1/devices/{theirs}/bind", userId=near).status_code == 404
        )  # not their phone
        assert post(bob, f"/v1/devices/{company_phone}/bind", userId=near).status_code == 404
        assert post(bob, f"/v1/devices/{theirs}/unbind").status_code == 404

    def test_someone_else_bound_phone_cannot_be_unbound_from_out_of_reach(self, clock, root):
        s1, s2 = make_site("One"), make_site("Two")
        device, person = _device(s1), _person(s2, "far.one")
        post(root, f"/v1/devices/{device}/bind", userId=person)
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(bob, f"/v1/devices/{device}/unbind").status_code == 404
        assert bound(root, device) == person

    def test_others_cannot_bind(self, clock, root):
        site = make_site("One")
        team = make_team("Crew", site)
        device, person = _device(site), _person(site)
        # Managers hold no right to do this (403). Staff hold "own records only", which
        # lets them reach the route, but the phone and the person aren't theirs (404).
        for name, grant, expected in (
            ("tom", ("manager_l3", "team", team), 403),
            ("sup", ("supervisor", "team", team), 403),
            ("sam", ("staff", "tenant", None), 404),
        ):
            h = signed_in(client, clock, name, grant)
            assert post(h, f"/v1/devices/{device}/bind", userId=person).status_code == expected, (
                name
            )
            assert post(h, f"/v1/devices/{device}/unbind").status_code == expected, name
        assert bound(root, device) is None
        assert client.post(f"/v1/devices/{device}/bind", json={"userId": person}).status_code == 401

    def test_other_companies_phones_and_people_are_invisible(self, root):
        from sqlalchemy import text

        from app.core.actor import OPERATOR
        from app.modules.devices import service as devices

        with engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, created_at, locale, version)"
                    " VALUES ('t2', 'Other', 'x', 'en', 1)"
                )
            )
        with engine().connect() as conn:
            code, _ = devices.new_pair_code(conn, "t2", OPERATOR)
        theirs = client.post(
            "/v1/devices/pair", json={"code": code, "deviceName": "P", "platform": "ios"}
        ).json()["deviceId"]
        assert post(root, f"/v1/devices/{theirs}/bind", userId=_person(None)).status_code == 404
