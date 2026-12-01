"""The roster snapshot a phone keeps, and the ETag that tells it nothing changed."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from tests.helpers import (
    make_employee,
    make_project,
    make_region,
    make_site,
    make_team,
    signed_in,
)
from tests.test_shifts import make_template, next_weekday, plus

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)
ROSTER = "/v1/sync/roster"


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


def roster(h, **headers):
    r = client.get(ROSTER, headers={**h, **headers})
    assert r.status_code == 200, r.text
    return r.json(), r


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


@pytest.fixture
def world(root):
    north = make_region("North")
    a, b = make_site("A", north), make_site("B")
    assert (
        post(
            root, f"/v1/sites/{a}/geofences", name="Gate", lat=25.2, lng=55.27, radiusM=80
        ).status_code
        == 201
    )
    team_a = make_team("A-crew", a)
    day_a = make_template(root, a, "A-day")
    day_b = make_template(root, b, "B-day")
    everywhere = make_template(root, None, "Company")
    pa = make_employee("PA", "Asha", site=a, team=team_a)
    pa2 = make_employee("PA2", "Ben", site=a)
    pb = make_employee("PB", "Cara", site=b)
    project = make_project("P1", "Tower", [a])
    other_project = make_project("P2", "Mall", [b])
    job = post(root, f"/v1/projects/{project}/jobs", code="J1", name="Villa").json()
    post(root, "/v1/holidays", day="2027-01-01", name="New Year")
    post(root, "/v1/holidays", siteId=b, day="2027-02-01", name="B only")
    post(root, "/v1/weekly-offs", days=[7], startsOn="2026-01-01")
    return locals()


def ids(rows):
    return {r["id"] for r in rows}


class TestWhatIsInIt:
    def test_a_company_admin_gets_everything(self, root, world):
        body, r = roster(root)
        w = world
        assert body["schema"] == 1 and body["generatedAt"]
        assert ids(body["sites"]) == {w["a"], w["b"]}
        site_a = next(s for s in body["sites"] if s["id"] == w["a"])
        assert site_a["geofences"][0]["radiusM"] == 80 and site_a["timezone"]
        assert ids(body["teams"]) == {w["team_a"]}
        assert {p["code"] for p in body["people"]} == {"PA", "PA2", "PB"}
        assert ids(body["shiftTemplates"]) == {w["day_a"], w["day_b"], w["everywhere"]}
        assert {h["name"] for h in body["holidays"]} == {"New Year", "B only"}
        assert [x["days"] for x in body["weeklyOffs"]] == [[7]]
        project = next(p for p in body["projects"] if p["id"] == w["project"])
        assert project["jobs"][0]["qrValue"].startswith("TPJ-") and project["siteIds"] == [w["a"]]
        assert body["me"]["username"] == "root" and body["me"]["employeeId"] is None
        assert body["myShifts"] == [] and body["myAssignments"] == []

    def test_no_phone_numbers_of_other_people(self, root, world):
        patch(root, f"/v1/employees/{world['pa']}", phone="+971501234567")
        text = json.dumps(roster(root)[0])
        assert "971501234567" not in text

    def test_inactive_people_and_archived_sites_and_jobs_are_left_out(self, root, world):
        post(root, f"/v1/employees/{world['pa2']}/deactivate")
        client.delete(f"/v1/sites/{world['b']}", headers=root)
        client.delete(f"/v1/projects/{world['project']}/jobs/{world['job']['id']}", headers=root)
        body, _ = roster(root)
        assert {p["code"] for p in body["people"]} == {"PA", "PB"}
        assert ids(body["sites"]) == {world["a"]}
        project = next(p for p in body["projects"] if p["id"] == world["project"])
        assert project["jobs"] == []

    def test_a_site_admin_gets_their_site_only(self, clock, world):
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", world["a"]))
        body, _ = roster(bob)
        w = world
        assert ids(body["sites"]) == {w["a"]}
        assert {p["code"] for p in body["people"]} == {"PA", "PA2"}
        assert ids(body["shiftTemplates"]) == {w["day_a"], w["everywhere"]}
        assert [p["id"] for p in body["projects"]] == [w["project"]]
        assert {h["name"] for h in body["holidays"]} == {"New Year"}  # not B's

    def test_a_team_manager_gets_their_team_only(self, clock, world):
        tom = signed_in(client, clock, "tom", ("manager_l3", "team", world["team_a"]))
        body, _ = roster(tom)
        assert {p["code"] for p in body["people"]} == {"PA"}
        assert world["a"] in ids(body["sites"])  # they can read where their team works

    def test_signed_out(self):
        assert client.get(ROSTER).status_code == 401


class TestAPerson:
    @pytest.fixture
    def sam(self, clock, root, world):
        """Asha, with an account, rostered next week."""
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        who = client.get("/v1/me", headers=h).json()["id"]
        patch(root, f"/v1/employees/{world['pa']}", userId=who)
        monday = next_weekday(1)
        post(root, "/v1/shift-assignments", employeeId=world["pa"], templateId=world["day_a"],
             siteId=world["a"], day=monday)  # fmt: skip
        post(root, f"/v1/employees/{world['pa']}/assignments", projectId=world["project"], role="Mason",
             jobId=world["job"]["id"])  # fmt: skip
        return {"h": h, "monday": monday}

    def test_what_a_person_who_cannot_list_things_still_gets(self, world, sam):
        body, _ = roster(sam["h"])
        w = world
        assert body["me"]["employeeId"] == w["pa"] and body["me"]["employeeName"] == "Asha"
        assert [s["day"] for s in body["myShifts"]] == [sam["monday"]]
        assert body["myShifts"][0]["status"] == "pending"
        # Their site and its zone, their team, the shift's times, their project and job:
        site = next(s for s in body["sites"] if s["id"] == w["a"])
        assert site["geofences"] and ids(body["sites"]) == {w["a"]}
        assert ids(body["teams"]) == {w["team_a"]}
        template = next(t for t in body["shiftTemplates"] if t["id"] == w["day_a"])
        assert (template["startTime"], template["durationMinutes"], template["graceMinutes"]) == (
            "09:00",
            480,
            10,
        )
        mine = body["myAssignments"][0]
        assert (mine["projectName"], mine["role"], mine["jobCode"]) == ("Tower", "Mason", "J1")
        assert mine["jobQrValue"].startswith("TPJ-")
        # The calendars that apply to them, not another site's:
        assert {h["name"] for h in body["holidays"]} <= {"New Year"} and [
            x["days"] for x in body["weeklyOffs"]
        ] == [[7]]
        # Other people, other sites and other projects are not theirs to have.
        assert [p["code"] for p in body["people"]] == ["PA"]
        assert body["projects"] == []

    def test_the_window_around_today(self, root, world, sam):
        today = datetime.now(UTC).date()
        t = world["day_a"]
        with engine().begin() as conn:
            for n, offset in enumerate((-30, -3, 43, 100)):
                conn.exec_driver_sql(
                    "INSERT INTO shift_assignments (id, tenant_id, employee_id, day, template_id,"
                    " site_id, status, created_at, version) VALUES (?, ?, ?, ?, ?, ?, 'pending', 'x', 1)",
                    (
                        f"w{n}",
                        T1,
                        world["pa"],
                        (today + timedelta(days=offset)).isoformat(),
                        t,
                        world["a"],
                    ),
                )
        days = [s["day"] for s in roster(sam["h"])[0]["myShifts"]]
        assert (today - timedelta(days=3)).isoformat() in days
        assert (today - timedelta(days=30)).isoformat() not in days
        assert (today + timedelta(days=43)).isoformat() not in days  # beyond six weeks ahead
        assert days == sorted(days)

    def test_an_account_with_no_employee_gets_the_structure_it_may_read_and_no_shifts(
        self, clock, world
    ):
        h = signed_in(client, clock, "hq.admin", ("admin_l2", "tenant", None))
        body, _ = roster(h)
        assert body["me"]["employeeId"] is None and body["myShifts"] == []
        assert len(body["sites"]) == 2


class TestETag:
    def test_it_comes_back_unchanged_until_something_changes(self, root, world):
        _, first = roster(root)
        tag = first.headers["ETag"]
        assert tag.startswith('"') and first.headers["Cache-Control"] == "private, no-cache"
        again = client.get(ROSTER, headers={**root, "If-None-Match": tag})
        assert again.status_code == 304 and again.content == b"" and again.headers["ETag"] == tag
        # The moment it was made is not part of the fingerprint.
        assert roster(root)[1].headers["ETag"] == tag

        make_site("New site")
        changed = client.get(ROSTER, headers={**root, "If-None-Match": tag})
        assert changed.status_code == 200 and changed.headers["ETag"] != tag

    @pytest.mark.parametrize("wrap", ["W/{}", '"nope", {}', '{}, "other"', "  {}  "])
    def test_weak_marks_and_lists_are_understood(self, root, world, wrap):
        tag = roster(root)[1].headers["ETag"]
        r = client.get(ROSTER, headers={**root, "If-None-Match": wrap.format(tag)})
        assert r.status_code == 304

    @pytest.mark.parametrize("sent", ['"0000"', "junk", "", "*x"])
    def test_a_wrong_tag_gets_the_whole_roster(self, root, world, sent):
        assert client.get(ROSTER, headers={**root, "If-None-Match": sent}).status_code == 200

    def test_each_person_has_their_own_tag(self, clock, root, world):
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", world["a"]))
        assert roster(root)[1].headers["ETag"] != roster(bob)[1].headers["ETag"]
        wrong = client.get(
            ROSTER, headers={**bob, "If-None-Match": roster(root)[1].headers["ETag"]}
        )
        assert wrong.status_code == 200  # someone else's fingerprint proves nothing

    def test_a_change_to_a_persons_own_shift_changes_their_tag(self, clock, root, world):
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        who = client.get("/v1/me", headers=h).json()["id"]
        patch(root, f"/v1/employees/{world['pa']}", userId=who)
        before = roster(h)[1].headers["ETag"]
        a = post(root, "/v1/shift-assignments", employeeId=world["pa"], templateId=world["day_a"],
                 siteId=world["a"], day=plus(next_weekday(1), 1)).json()  # fmt: skip
        mid = roster(h)[1].headers["ETag"]
        assert mid != before
        client.post(f"/v1/shift-assignments/{a['id']}/accept", headers=h)
        assert roster(h)[1].headers["ETag"] != mid


def test_the_forced_password_change_applies(root, world, clock):
    post(root, "/v1/users", username="new.one", displayName="N", password="first password 99",
         employeeId=world["pa"])  # fmt: skip
    login = client.post(
        "/v1/auth/login", json={"username": "new.one", "password": "first password 99"}
    )
    h = {"Authorization": "Bearer " + login.json()["accessToken"]}
    r = client.get(ROSTER, headers=h)
    assert r.status_code == 403 and r.json()["code"] == "password_change_required"
