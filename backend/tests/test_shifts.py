"""Shift templates, rostering one person or many, and the person's answer."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    make_employee,
    make_region,
    make_site,
    make_team,
    signed_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


def day(offset: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=offset)).isoformat()


def next_weekday(iso_weekday: int, at_least: int = 3) -> str:
    """The first date at least [at_least] days away that falls on this weekday
    (1 = Monday): safely in the future in any time zone."""
    d = datetime.now(UTC).date() + timedelta(days=at_least)
    while d.isoweekday() != iso_weekday:
        d += timedelta(days=1)
    return d.isoformat()


def plus(iso: str, days: int) -> str:
    return (datetime.fromisoformat(iso) + timedelta(days=days)).date().isoformat()


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def make_template(h, site=None, name="Day", start="09:00", duration=480, **over) -> str:
    body = {"name": name, "startTime": start, "durationMinutes": duration, **over}
    if site is not None:
        body["siteId"] = site
    r = post(h, "/v1/shifts", **body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=300, **kw).items


def _insert_past(employee: str, template: str, site: str, when: str, status="pending") -> str:
    """A shift already in the past, which the API (rightly) won't create."""
    row_id = f"past-{employee[:6]}-{when}"
    with engine().begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO shift_assignments (id, tenant_id, employee_id, day, template_id, site_id,"
            " status, created_at, version) VALUES (?, ?, ?, ?, ?, ?, ?, 'x', 1)",
            (row_id, T1, employee, when, template, site, status),
        )
    return row_id


class TestTemplates:
    def test_create_read_change_archive(self, root):
        site = make_site("One")
        made = post(root, "/v1/shifts", siteId=site, name=" Day  shift ", startTime="09:00",
                    durationMinutes=480, breakMinutes=30, days=[5, 1, 3, 1])  # fmt: skip
        assert made.status_code == 201, made.text
        t = made.json()
        assert (t["name"], t["startTime"], t["endTime"], t["overnight"]) == (
            "Day shift",
            "09:00",
            "17:00",
            False,
        )
        assert (t["graceMinutes"], t["breakMinutes"], t["days"]) == (10, 30, [1, 3, 5])
        assert t["siteId"] == site and t["archivedAt"] is None and t["version"] == 1
        assert client.get(f"/v1/shifts/{t['id']}", headers=root).json() == t

        changed = patch(root, f"/v1/shifts/{t['id']}", name="Morning", days=[1, 2, 3, 4, 5, 6, 7])
        assert changed.status_code == 200, changed.text
        assert (changed.json()["name"], changed.json()["version"]) == ("Morning", 2)
        assert client.delete(f"/v1/shifts/{t['id']}", headers=root).status_code == 204
        assert client.delete(f"/v1/shifts/{t['id']}", headers=root).status_code == 204
        assert client.get("/v1/shifts", headers=root).json()["items"] == []
        shown = client.get("/v1/shifts?includeArchived=true", headers=root).json()["items"]
        assert [x["id"] for x in shown] == [t["id"]] and shown[0]["archivedAt"]
        assert patch(root, f"/v1/shifts/{t['id']}", name="Again").status_code == 409
        assert [e["action"] for e in _events(object_id=t["id"])] == [
            "shifts.template.archived", "shifts.template.updated", "shifts.template.created",
        ]  # fmt: skip

    def test_a_night_shift_is_just_a_long_one(self, root):
        t = post(root, "/v1/shifts", name="Night", startTime="22:00", durationMinutes=480).json()
        assert (t["endTime"], t["overnight"]) == ("06:00", True)
        full = post(
            root, "/v1/shifts", name="Round", startTime="00:00", durationMinutes=1440
        ).json()
        assert (full["endTime"], full["overnight"]) == ("00:00", True)

    @pytest.mark.parametrize(
        "body",
        [
            {"startTime": "24:00"},
            {"startTime": "9:00"},
            {"startTime": "09:60"},
            {"durationMinutes": 29},
            {"durationMinutes": 1441},
            {"graceMinutes": 121},
            {"graceMinutes": -1},
            {"breakMinutes": 241},
            {"breakMinutes": 480},  # as long as the shift
            {"days": []},
            {"days": [0]},
            {"days": [8]},
            {"days": [1, 2, 3, 4, 5, 6, 7, 1]},
            {"name": ""},
            {"extra": 1},
        ],
    )
    def test_bad_bodies(self, root, body):
        good = {"name": "Day", "startTime": "09:00", "durationMinutes": 480}
        assert post(root, "/v1/shifts", **{**good, **body}).status_code == 422, body

    def test_names_are_unique_per_site_and_among_company_wide_shifts(self, root):
        s1, s2 = make_site("One"), make_site("Two")
        make_template(root, s1, "Day")
        # Names are compared exactly: "day" is a different name from "Day".
        assert (
            post(
                root, "/v1/shifts", siteId=s1, name="day", startTime="09:00", durationMinutes=480
            ).status_code
            == 201
        )
        assert (
            post(
                root, "/v1/shifts", siteId=s1, name="Day", startTime="10:00", durationMinutes=480
            ).status_code
            == 409
        )
        make_template(root, s2, "Day")  # another site: fine
        make_template(root, None, "Day")  # company-wide: its own namespace
        assert (
            post(root, "/v1/shifts", name="Day", startTime="10:00", durationMinutes=480).status_code
            == 409
        )
        other = make_template(root, s1, "Other")
        assert patch(root, f"/v1/shifts/{other}", name="Day").status_code == 409

    def test_times_are_fixed_once_anyone_is_rostered(self, root):
        site = make_site("One")
        t = make_template(root, site)
        person = make_employee("E1", site=site)
        post(
            root,
            "/v1/shift-assignments",
            employeeId=person,
            templateId=t,
            siteId=site,
            day=next_weekday(1),
        )
        for change in (
            {"startTime": "10:00"},
            {"durationMinutes": 400},
            {"graceMinutes": 5},
            {"breakMinutes": 15},
        ):
            assert patch(root, f"/v1/shifts/{t}", **change).status_code == 409, change
        # Saying the same thing again, the name and the days are still fine.
        assert patch(root, f"/v1/shifts/{t}", startTime="09:00").status_code == 200
        assert patch(root, f"/v1/shifts/{t}", name="Renamed", days=[1, 2]).status_code == 200

    def test_changed_times_are_checked_together(self, root):
        t = make_template(root, None, duration=60)
        assert patch(root, f"/v1/shifts/{t}", breakMinutes=60).status_code == 422
        assert (
            patch(root, f"/v1/shifts/{t}", durationMinutes=120, breakMinutes=60).status_code == 200
        )

    def test_a_stale_edit_is_refused(self, root):
        t = make_template(root, None)
        patch(root, f"/v1/shifts/{t}", name="A")
        r = patch(root, f"/v1/shifts/{t}", name="B", version=1)
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"
        assert patch(root, f"/v1/shifts/{t}", name=None).status_code == 422

    def test_an_archived_site_takes_no_template(self, root):
        site = make_site("Old")
        client.delete(f"/v1/sites/{site}", headers=root)
        assert (
            post(
                root, "/v1/shifts", siteId=site, name="D", startTime="09:00", durationMinutes=480
            ).status_code
            == 422
        )

    def test_listing_filters_and_pages(self, root):
        s1, s2 = make_site("One"), make_site("Two")
        for name in ("Echo", "Alpha", "Delta"):
            make_template(root, s1, name)
        make_template(root, s2, "Bravo")
        make_template(root, None, "Company")

        def names(q=""):
            return [x["name"] for x in client.get("/v1/shifts" + q, headers=root).json()["items"]]

        assert names() == ["Alpha", "Bravo", "Company", "Delta", "Echo"]
        assert names(f"?siteId={s1}") == ["Alpha", "Delta", "Echo"]
        seen, cursor = [], None
        while True:
            url = "/v1/shifts?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [x["name"] for x in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert seen == ["Alpha", "Bravo", "Company", "Delta", "Echo"]

    def test_who_may_make_and_read_them(self, clock, root):
        s1, s2 = make_site("One"), make_site("Two")
        team = make_team("Crew", s1)
        mine, theirs, company = (
            make_template(root, s1, "Mine"),
            make_template(root, s2, "Theirs"),
            make_template(root, None, "All"),
        )
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert [x["name"] for x in client.get("/v1/shifts", headers=bob).json()["items"]] == [
            "All",
            "Mine",
        ]
        assert client.get(f"/v1/shifts/{theirs}", headers=bob).status_code == 404
        assert client.get(f"/v1/shifts/{company}", headers=bob).status_code == 200
        assert make_template(bob, s1, "Bob's")
        assert (
            post(
                bob, "/v1/shifts", siteId=s2, name="X", startTime="09:00", durationMinutes=480
            ).status_code
            == 422
        )
        assert (
            post(bob, "/v1/shifts", name="X", startTime="09:00", durationMinutes=480).status_code
            == 403
        )
        assert patch(bob, f"/v1/shifts/{mine}", name="Changed").status_code == 200
        assert patch(bob, f"/v1/shifts/{theirs}", name="X").status_code == 404
        assert patch(bob, f"/v1/shifts/{company}", name="X").status_code == 404
        assert client.delete(f"/v1/shifts/{company}", headers=bob).status_code == 404

        tom = signed_in(client, clock, "tom", ("manager_l3", "team", team))
        assert [x["name"] for x in client.get("/v1/shifts", headers=tom).json()["items"]] == [
            "All",
            "Bob's",
            "Changed",
        ]
        assert patch(tom, f"/v1/shifts/{mine}", name="X").status_code == 403
        assert (
            post(
                tom, "/v1/shifts", siteId=s1, name="T", startTime="09:00", durationMinutes=480
            ).status_code
            == 403
        )

        sam = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert client.get("/v1/shifts", headers=sam).status_code == 403

    def test_a_region_admin_reaches_the_regions_sites(self, clock):
        north = make_region("North")
        inside, outside = make_site("In", north), make_site("Out")
        dana = signed_in(client, clock, "dana", ("admin_l2", "region", north))
        assert make_template(dana, inside)
        assert (
            post(
                dana, "/v1/shifts", siteId=outside, name="X", startTime="09:00", durationMinutes=480
            ).status_code
            == 422
        )

    def test_signed_out(self):
        assert client.get("/v1/shifts").status_code == 401
        assert client.post("/v1/shifts", json={}).status_code == 401


class TestRosteringOne:
    @pytest.fixture
    def kit(self, root):
        site = make_site("One")
        return {
            "site": site,
            "day": make_template(root, site, "Day", "09:00", 480),
            "night": make_template(root, site, "Night", "22:00", 480),
            "early": make_template(root, site, "Early", "05:00", 240),
            "e": make_employee("E1", site=site),
            "monday": next_weekday(1),
        }

    def assign(self, h, kit, template="day", when=None, employee=None):
        return post(h, "/v1/shift-assignments", employeeId=employee or kit["e"],
                    templateId=kit[template], siteId=kit["site"], day=when or kit["monday"])  # fmt: skip

    def test_assign_and_read_it_back(self, root, kit):
        r = self.assign(root, kit)
        assert r.status_code == 201, r.text
        a = r.json()
        assert (a["status"], a["day"], a["templateName"], a["startTime"]) == (
            "pending",
            kit["monday"],
            "Day",
            "09:00",
        )
        assert (a["siteId"], a["employeeId"], a["respondedAt"]) == (kit["site"], kit["e"], None)
        listed = client.get("/v1/shift-assignments", headers=root).json()["items"]
        assert listed == [a]
        events = [
            e for e in _events(site_ids=[kit["site"]]) if e["action"] == "shifts.assignment.created"
        ]
        assert len(events) == 1

    def test_the_same_shift_twice_and_overlaps_are_refused(self, root, kit):
        assert self.assign(root, kit).status_code == 201
        assert self.assign(root, kit).status_code == 409
        clash = self.assign(
            root, kit, "early", when=kit["monday"]
        )  # 05:00-09:00 touches 09:00: fine
        assert clash.status_code == 201
        other = make_template(root, kit["site"], "Mid", "08:00", 120)
        kit["mid"] = other
        overlapping = self.assign(root, kit, "mid")
        assert overlapping.status_code == 409 and "overlaps" in overlapping.json()["detail"]

    def test_a_night_shift_runs_into_the_next_morning(self, root, kit):
        assert self.assign(root, kit, "night").status_code == 201  # Monday 22:00 - Tuesday 06:00
        tuesday = plus(kit["monday"], 1)
        r = self.assign(root, kit, "early", when=tuesday)  # Tuesday 05:00-09:00
        assert r.status_code == 409 and "overlaps" in r.json()["detail"]
        assert (
            self.assign(root, kit, "day", when=tuesday).status_code == 201
        )  # 09:00 is after 06:00
        # And the other way round: a morning shift blocks the night before running into it.
        wednesday = plus(kit["monday"], 2)
        assert self.assign(root, kit, "early", when=wednesday).status_code == 201
        assert self.assign(root, kit, "night", when=plus(wednesday, -1)).status_code == 409

    def test_nothing_in_the_past_nobody_inactive_nothing_archived(self, root, kit):
        assert self.assign(root, kit, when=day(-2)).status_code == 409
        post(root, f"/v1/employees/{kit['e']}/deactivate")
        assert self.assign(root, kit).status_code == 409
        post(root, f"/v1/employees/{kit['e']}/reactivate")
        client.delete(f"/v1/shifts/{kit['day']}", headers=root)
        assert self.assign(root, kit).status_code == 409

    def test_unknown_things_and_the_wrong_site(self, root, kit):
        other_site = make_site("Two")
        away = make_template(root, other_site, "Away")
        for body in (
            {"employeeId": "nope"},
            {"siteId": "nope"},
            {"templateId": "nope"},
            {"templateId": away},  # that shift belongs to another site
            {"day": "2026-02-30"},
        ):
            good = {
                "employeeId": kit["e"],
                "templateId": kit["day"],
                "siteId": kit["site"],
                "day": kit["monday"],
            }
            assert post(root, "/v1/shift-assignments", **{**good, **body}).status_code == 422, body
        company = make_template(root, None, "Company")
        r = post(root, "/v1/shift-assignments", employeeId=kit["e"], templateId=company,
                 siteId=other_site, day=kit["monday"])  # fmt: skip
        assert r.status_code == 201  # a company-wide shift fits any site

    def test_remove(self, root, kit):
        a = self.assign(root, kit).json()
        assert client.delete(f"/v1/shift-assignments/{a['id']}", headers=root).status_code == 204
        assert client.delete(f"/v1/shift-assignments/{a['id']}", headers=root).status_code == 404
        assert client.get("/v1/shift-assignments", headers=root).json()["items"] == []
        old = _insert_past(kit["e"], kit["day"], kit["site"], day(-5))
        assert client.delete(f"/v1/shift-assignments/{old}", headers=root).status_code == 409

    def test_a_site_admin_rosters_their_own_people_at_their_site(self, clock, root, kit):
        other = make_site("Two")
        away_person = make_employee("E2", site=other)
        away_template = make_template(root, other, "Away")
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", kit["site"]))
        assert self.assign(bob, kit).status_code == 201
        assert (
            self.assign(bob, kit, employee=away_person, when=plus(kit["monday"], 1)).status_code
            == 422
        )
        kit["away"] = away_template
        elsewhere = post(bob, "/v1/shift-assignments", employeeId=kit["e"], templateId=away_template,
                         siteId=other, day=kit["monday"])  # fmt: skip
        assert elsewhere.status_code == 422
        nowhere = make_employee("E3")  # company-wide person
        assert (
            self.assign(bob, kit, employee=nowhere, when=plus(kit["monday"], 2)).status_code == 422
        )

    def test_team_managers_and_supervisors_roster_their_own_team(self, clock, root, kit):
        team = make_team("Crew", kit["site"])
        mine = make_employee("E2", site=kit["site"], team=team)
        outsider = make_employee("E3", site=kit["site"])
        for i, (name, grant) in enumerate(
            (("tom", ("manager_l3", "team", team)), ("sup", ("supervisor", "team", team)))
        ):
            h = signed_in(client, clock, name, grant)
            when = plus(kit["monday"], i)
            assert self.assign(h, kit, employee=mine, when=when).status_code == 201, name
            assert self.assign(h, kit, employee=outsider, when=when).status_code == 422, name
        # They may not make templates, and they can remove what they rostered.
        a = client.get(f"/v1/shift-assignments?employeeId={mine}", headers=h).json()["items"][0]
        assert client.delete(f"/v1/shift-assignments/{a['id']}", headers=h).status_code == 204

    def test_staff_cannot_roster(self, clock, kit):
        sam = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert self.assign(sam, kit).status_code == 403
        assert client.post("/v1/shift-assignments", json={}).status_code == 401

    def test_other_companies_people_are_invisible(self, root, kit):
        from sqlalchemy import text

        with engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, created_at, locale, version) VALUES ('t2', 'Other', 'x', 'en', 1)"
                )
            )
        theirs = make_employee("T2E", tenant="t2")
        assert self.assign(root, kit, employee=theirs).status_code == 422


class TestAnswering:
    @pytest.fixture
    def kit(self, root, clock):
        site = make_site("One")
        t = make_template(root, site)
        e = make_employee("E1", site=site)
        sam = signed_in(client, clock, "sam", ("staff", "tenant", None))
        who = client.get("/v1/me", headers=sam).json()["id"]
        patch(root, f"/v1/employees/{e}", userId=who)
        a = post(root, "/v1/shift-assignments", employeeId=e, templateId=t, siteId=site,
                 day=next_weekday(1)).json()  # fmt: skip
        return {"site": site, "t": t, "e": e, "sam": sam, "a": a["id"]}

    def test_accept_then_change_mind(self, root, kit):
        path = f"/v1/shift-assignments/{kit['a']}"
        ok = client.post(f"{path}/accept", headers=kit["sam"])
        assert (
            ok.status_code == 200 and ok.json()["status"] == "accepted" and ok.json()["respondedAt"]
        )
        no = client.post(f"{path}/decline", headers=kit["sam"], json={"reason": "  family "})
        assert no.json()["status"] == "declined" and no.json()["declineReason"] == "  family "
        back = client.post(f"{path}/accept", headers=kit["sam"])
        assert back.json()["status"] == "accepted" and back.json()["declineReason"] is None
        acts = [
            e["action"]
            for e in _events(site_ids=[kit["site"]])
            if "accepted" in e["action"] or "declined" in e["action"]
        ]
        assert acts == [
            "shifts.assignment.accepted",
            "shifts.assignment.declined",
            "shifts.assignment.accepted",
        ]

    def test_answering_the_same_thing_twice_logs_nothing_new(self, kit):
        path = f"/v1/shift-assignments/{kit['a']}"
        client.post(f"{path}/accept", headers=kit["sam"])
        before = len(_events())
        assert client.post(f"{path}/accept", headers=kit["sam"]).status_code == 200
        assert len(_events()) == before

    def test_a_decline_needs_no_body_and_a_long_reason_is_refused(self, kit):
        path = f"/v1/shift-assignments/{kit['a']}/decline"
        assert client.post(path, headers=kit["sam"]).status_code == 200
        assert client.post(path, headers=kit["sam"], json={"reason": "x" * 201}).status_code == 422
        assert (
            client.post(path, headers=kit["sam"], json={"reason": "r", "x": 1}).status_code == 422
        )

    def test_only_the_person_answers_their_own_shift(self, clock, root, kit):
        path = f"/v1/shift-assignments/{kit['a']}"
        for h in (root, signed_in(client, clock, "bob", ("admin_l3", "site", kit["site"])),
                  signed_in(client, clock, "eve", ("staff", "tenant", None))):  # fmt: skip
            assert client.post(f"{path}/accept", headers=h).status_code == 404
            assert client.post(f"{path}/decline", headers=h).status_code == 404
        assert (
            client.get("/v1/shift-assignments", headers=root).json()["items"][0]["status"]
            == "pending"
        )

    def test_a_shift_that_has_started_cannot_be_answered(self, kit):
        old = _insert_past(kit["e"], kit["t"], kit["site"], day(-5))
        assert (
            client.post(f"/v1/shift-assignments/{old}/accept", headers=kit["sam"]).status_code
            == 409
        )

    def test_unknown_and_signed_out(self, kit):
        assert (
            client.post("/v1/shift-assignments/nope/accept", headers=kit["sam"]).status_code == 404
        )
        assert client.post(f"/v1/shift-assignments/{kit['a']}/accept").status_code == 401

    def test_a_person_sees_only_their_own_shifts(self, root, clock, kit):
        other = make_employee("E2", site=kit["site"])
        post(
            root,
            "/v1/shift-assignments",
            employeeId=other,
            templateId=kit["t"],
            siteId=kit["site"],
            day=next_weekday(2),
        )
        mine = client.get("/v1/shift-assignments", headers=kit["sam"]).json()["items"]
        assert [a["employeeId"] for a in mine] == [kit["e"]]
