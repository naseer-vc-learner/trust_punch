"""Sign-in accounts managed through the API, and what a person may change about themselves."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    PASSWORD,
    make_employee,
    make_region,
    make_site,
    make_team,
    make_user,
    sign_in,
    signed_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)
FIRST = "first password 99"
OWN = "my own better phrase"


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=200, **kw).items


def usernames(h, query: str = "") -> list[str]:
    r = client.get("/v1/users" + query, headers=h)
    assert r.status_code == 200, r.text
    return [u["username"] for u in r.json()["items"]]


class TestCreating:
    def test_an_account_for_an_employee_must_change_its_first_password(self, root, clock):
        site = make_site("One")
        e = make_employee("E1", "Asha Nair", site=site)
        made = post(root, "/v1/users", username=" Asha.N ", displayName="Asha Nair",
                    email="asha@example.com", password=FIRST, employeeId=e)  # fmt: skip
        assert made.status_code == 201, made.text
        u = made.json()
        assert (u["username"], u["employeeId"], u["status"]) == ("asha.n", e, "active")
        assert u["mustChangePassword"] is True and "password" not in str(u).lower().replace(
            "mustchangepassword", ""
        )
        assert client.get(f"/v1/employees/{e}", headers=root).json()["userId"] == u["id"]

        # Signing in works, but nothing else until the password is the person's own.
        h = sign_in(client, clock, "asha.n", FIRST)
        me = client.get("/v1/me", headers=h).json()
        assert me["passwordChangeRequired"] is True and me["employeeId"] == e
        blocked = client.get("/v1/employees", headers=h)
        assert blocked.status_code == 403 and blocked.json()["code"] == "password_change_required"
        # (Giving them a role now, so the later check shows the gate is what stopped them.)
        with engine().connect() as conn:
            from app.modules.roles import service as roles

            roles.grant(conn, None, T1, u["id"], "staff", "tenant", None)
        changed = post(h, "/v1/me/password", currentPassword=FIRST, newPassword=OWN)
        assert changed.status_code == 204, changed.text
        h2 = sign_in(client, clock, "asha.n", OWN)
        assert client.get("/v1/me", headers=h2).json()["passwordChangeRequired"] is False
        assert client.get("/v1/employees", headers=h2).status_code == 200  # her own record

    def test_the_first_password_follows_the_password_rules(self, root):
        e = make_employee("E1")
        for bad in ("short", "password1234", "aaaaaaaaaaaaaa", "asha.nair1234"):
            r = post(root, "/v1/users", username="asha.nair1234", displayName="A", password=bad,
                     employeeId=e)  # fmt: skip
            assert r.status_code == 422, bad
        assert client.get(f"/v1/employees/{e}", headers=root).json()["userId"] is None

    def test_usernames_are_checked_and_unique(self, root):
        make_user("taken")
        e1, e2 = make_employee("E1"), make_employee("E2")
        assert post(root, "/v1/users", username="Taken", displayName="A", password=FIRST,
                    employeeId=e1).status_code == 409  # fmt: skip
        for bad in ("a", "has space", "-x", "x" * 65):
            assert post(root, "/v1/users", username=bad, displayName="A", password=FIRST,
                        employeeId=e2).status_code == 422, bad  # fmt: skip
        # Nothing was left half-made.
        assert client.get(f"/v1/employees/{e1}", headers=root).json()["userId"] is None

    def test_an_employee_has_one_account_and_it_must_be_active(self, root):
        e = make_employee("E1")
        assert post(root, "/v1/users", username="one.acct", displayName="A", password=FIRST,
                    employeeId=e).status_code == 201  # fmt: skip
        assert post(root, "/v1/users", username="two.acct", displayName="A", password=FIRST,
                    employeeId=e).status_code == 409  # fmt: skip
        gone = make_employee("E2")
        post(root, f"/v1/employees/{gone}/deactivate")
        assert post(root, "/v1/users", username="three.acct", displayName="A", password=FIRST,
                    employeeId=gone).status_code == 409  # fmt: skip
        assert post(root, "/v1/users", username="four.acct", displayName="A", password=FIRST,
                    employeeId="nope").status_code == 404  # fmt: skip

    def test_an_account_for_no_one_is_for_company_wide_roles(self, root, clock):
        made = post(root, "/v1/users", username="hq.admin", displayName="HQ", password=FIRST)
        assert made.status_code == 201 and made.json()["employeeId"] is None
        site = make_site("One")
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        r = post(bob, "/v1/users", username="loose.one", displayName="L", password=FIRST)
        assert r.status_code == 403

    def test_a_site_admin_makes_accounts_for_their_own_people_only(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        mine, theirs = make_employee("E1", site=s1), make_employee("E2", site=s2)
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        ok = post(bob, "/v1/users", username="mine.acct", displayName="M", password=FIRST,
                  employeeId=mine)  # fmt: skip
        assert ok.status_code == 201
        no = post(bob, "/v1/users", username="theirs.acct", displayName="T", password=FIRST,
                  employeeId=theirs)  # fmt: skip
        assert no.status_code == 404
        # The audit event is at the person's site, so Bob can read it.
        created = [e for e in _events(site_ids=[s1]) if e["action"] == "users.created"]
        assert len(created) == 1 and created[0]["actor_label"] == "bob"
        assert FIRST not in str(_events())

    def test_extra_fields_and_signed_out(self, root):
        assert post(root, "/v1/users", username="x.y.z", displayName="A", password=FIRST,
                    admin=True).status_code == 422  # fmt: skip
        assert client.post("/v1/users", json={}).status_code == 401
        assert client.get("/v1/users").status_code == 401


class TestReading:
    @pytest.fixture
    def people(self):
        north = make_region("North")
        a, b = make_site("A", north), make_site("B")
        team = make_team("Crew", a)
        for name, site, tm in (("ann", a, team), ("ben", a, None), ("cat", b, None)):
            e = make_employee(name.upper(), site=site, team=tm)
            uid = make_user(name)
            with engine().begin() as conn:
                conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (uid, e))
        make_user("loner")  # an account with no employee
        return {"north": north, "a": a, "b": b, "team": team}

    def test_company_wide_sees_all(self, root, people):
        assert usernames(root) == ["ann", "ben", "cat", "loner", "root"]

    def test_a_site_admin_sees_the_accounts_of_their_people(self, clock, people):
        h = signed_in(client, clock, "bob", ("admin_l3", "site", people["a"]))
        assert usernames(h) == ["ann", "ben"]

    def test_a_region_admin_and_a_team_manager(self, clock, people):
        d = signed_in(client, clock, "dana", ("admin_l2", "region", people["north"]))
        assert usernames(d) == ["ann", "ben"]
        t = signed_in(client, clock, "tom", ("manager_l3", "team", people["team"]))
        assert usernames(t) == ["ann"]

    def test_staff_see_only_themselves(self, clock, people):
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert usernames(h) == ["sam"]

    def test_unreached_accounts_look_missing(self, clock, people, root):
        h = signed_in(client, clock, "bob", ("admin_l3", "site", people["a"]))
        everyone = {
            u["username"]: u["id"] for u in client.get("/v1/users", headers=root).json()["items"]
        }
        assert client.get(f"/v1/users/{everyone['ann']}", headers=h).status_code == 200
        for name in ("cat", "loner", "root"):
            assert client.get(f"/v1/users/{everyone[name]}", headers=h).status_code == 404, name
            assert client.get(f"/v1/users/{everyone[name]}/roles", headers=h).status_code == 404, (
                name
            )
        assert client.get(f"/v1/users/{everyone['ann']}/roles", headers=h).status_code == 200
        assert patch(h, f"/v1/users/{everyone['cat']}", displayName="X").status_code == 404
        assert post(h, f"/v1/users/{everyone['cat']}/disable").status_code == 404

    def test_the_view_shows_no_secrets(self, root, people):
        text = str(client.get("/v1/users", headers=root).json())
        for word in ("password_hash", "passwordHash", "argon", "failed_logins", "locked"):
            assert word not in text

    def test_filters_and_paging(self, root, people):
        assert usernames(root, "?q=AN") == ["ann"]
        assert usernames(root, "?q=%25") == []
        assert usernames(root, "?status=disabled") == []
        seen, cursor = [], None
        while True:
            url = "/v1/users?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [u["username"] for u in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert seen == ["ann", "ben", "cat", "loner", "root"]


class TestChanging:
    def test_profile(self, root):
        uid = make_user("ann")
        r = patch(root, f"/v1/users/{uid}", displayName="  Ann   Lee ", email="ann@example.com")
        assert r.status_code == 200, r.text
        assert (r.json()["displayName"], r.json()["email"], r.json()["version"]) == (
            "Ann Lee",
            "ann@example.com",
            2,
        )
        assert patch(root, f"/v1/users/{uid}", email=None).json()["email"] is None
        assert patch(root, f"/v1/users/{uid}", displayName=None).status_code == 422
        assert patch(root, f"/v1/users/{uid}", email="not an email").status_code == 422
        assert patch(root, f"/v1/users/{uid}", username="other").status_code == 422
        stale = patch(root, f"/v1/users/{uid}", displayName="B", version=1)
        assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
        assert "users.updated" in [e["action"] for e in _events(object_id=uid)]

    def test_nobody_edits_their_own_profile_here(self, clock):
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        me = client.get("/v1/me", headers=h).json()["id"]
        assert patch(h, f"/v1/users/{me}", displayName="Boss").status_code in (403, 404)
        assert client.get(f"/v1/users/{me}", headers=h).json()["displayName"] == "Sam"

    def test_disable_and_enable_end_the_sessions_at_once(self, root, clock):
        victim = signed_in(client, clock, "vic", ("staff", "tenant", None))
        vid = client.get("/v1/me", headers=victim).json()["id"]
        out = post(root, f"/v1/users/{vid}/disable")
        assert out.status_code == 200 and out.json()["status"] == "disabled"
        assert client.get("/v1/me", headers=victim).status_code == 401
        refused = client.post("/v1/auth/login", json={"username": "vic", "password": PASSWORD})
        assert refused.status_code == 401
        back = post(root, f"/v1/users/{vid}/enable")
        assert back.json()["status"] == "active"
        assert sign_in(client, clock, "vic")
        acted = [e["action"] for e in _events(object_id=vid) if e["action"].startswith("users.")]
        assert acted[:2] == ["users.enabled", "users.disabled"]
        assert usernames(root, "?status=disabled") == []

    def test_you_cannot_disable_yourself_or_the_last_admin(self, root, clock):
        me = client.get("/v1/me", headers=root).json()["id"]
        assert post(root, f"/v1/users/{me}/disable").status_code == 409
        other = signed_in(client, clock, "boss2", ("admin_l2", "tenant", None))
        assert post(other, f"/v1/users/{me}/disable").status_code == 409  # the last Admin L1
        assert client.get("/v1/me", headers=root).status_code == 200

    def test_a_site_admin_disables_their_own_people_but_not_company_accounts(self, clock, root):
        site = make_site("One")
        e = make_employee("E1", site=site)
        uid = post(root, "/v1/users", username="worker.one", displayName="W", password=FIRST,
                   employeeId=e).json()["id"]  # fmt: skip
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        rid = client.get("/v1/me", headers=root).json()["id"]
        assert post(bob, f"/v1/users/{rid}/disable").status_code == 404
        assert post(bob, f"/v1/users/{uid}/disable").status_code == 200

    def test_those_who_cannot_manage_are_refused(self, clock):
        site = make_site("One")
        team = make_team("Crew", site)
        e = make_employee("E1", site=site, team=team)
        uid = make_user("worker.one")
        with engine().begin() as conn:
            conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (uid, e))
        h = signed_in(client, clock, "tom", ("manager_l3", "team", team))
        assert client.get(f"/v1/users/{uid}", headers=h).status_code == 200
        assert patch(h, f"/v1/users/{uid}", displayName="X").status_code == 403
        assert post(h, f"/v1/users/{uid}/disable").status_code == 403
        assert post(h, "/v1/users", username="new.acct", displayName="N", password=FIRST,
                    employeeId=e).status_code == 403  # fmt: skip


class TestMe:
    def test_the_phone_is_the_only_thing_a_person_changes(self, clock):
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        r = client.patch("/v1/me", headers=h, json={"phone": " +971 50-123 4567 "})
        assert r.status_code == 200, r.text
        assert r.json()["phone"] == "+971501234567" and r.json()["username"] == "sam"
        assert client.get("/v1/me", headers=h).json()["phone"] == "+971501234567"
        for body in (
            {"displayName": "Boss"},
            {"username": "x"},
            {"roles": []},
            {"phone": "1", "x": 1},
        ):
            assert client.patch("/v1/me", headers=h, json=body).status_code == 422, body
        for bad in ("12", "call me", "+" + "9" * 16, ""):
            assert client.patch("/v1/me", headers=h, json={"phone": bad}).status_code == 422, bad
        cleared = client.patch("/v1/me", headers=h, json={"phone": None})
        assert cleared.json()["phone"] is None
        assert client.patch("/v1/me", headers=h, json={}).status_code == 422  # say what to change

    def test_the_number_never_reaches_the_audit_log(self, clock):
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        client.patch("/v1/me", headers=h, json={"phone": "+971501234567"})
        events = _events()
        assert "971501234567" not in str(events)
        assert "users.phone_changed" in [e["action"] for e in events]

    def test_signed_out(self):
        assert client.patch("/v1/me", json={"phone": None}).status_code == 401

    def test_a_person_with_the_forced_change_can_still_reach_their_own_pages(self, root, clock):
        e = make_employee("E1")
        post(root, "/v1/users", username="new.one", displayName="N", password=FIRST, employeeId=e)
        h = sign_in(client, clock, "new.one", FIRST)
        assert client.get("/v1/me", headers=h).status_code == 200
        assert client.patch("/v1/me", headers=h, json={"phone": "+971501234567"}).status_code == 200
        assert client.get("/v1/me/sessions", headers=h).status_code == 200
        assert client.get("/v1/roles", headers=h).status_code == 200
