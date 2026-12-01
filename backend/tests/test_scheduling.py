"""Rostering many people at once, a person's schedule, weekly offs and holidays."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import make_employee, make_region, make_site, make_team, signed_in
from tests.test_shifts import make_template, next_weekday, plus

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=300, **kw).items


def bulk(h, kit, people=None, **over):
    body = {
        "employeeIds": kit["people"] if people is None else people,
        "templateId": kit["t"],
        "siteId": kit["site"],
        "fromDay": kit["monday"],
        "toDay": plus(kit["monday"], 6),
        **over,
    }
    return client.post("/v1/shift-assignments:bulk", headers=h, json=body)


@pytest.fixture
def kit(root):
    site = make_site("One")
    return {
        "site": site,
        "t": make_template(root, site, "Day", "09:00", 480, days=[1, 2, 3, 4, 5]),
        "people": [make_employee(f"E{i}", site=site) for i in range(3)],
        "monday": next_weekday(1),
    }


class TestBulk:
    def test_rosters_everyone_on_the_shifts_weekdays(self, root, kit):
        r = bulk(root, kit)
        assert r.status_code == 201, r.text
        assert r.json() == {
            "created": 15,
            "skipped": {},
        }  # 3 people x Mon-Fri; the weekend isn't a shift day
        rows = client.get("/v1/shift-assignments?limit=200", headers=root).json()["items"]
        assert len(rows) == 15 and {a["status"] for a in rows} == {"pending"}
        assert {
            client.get(f"/v1/shift-assignments?employeeId={p}", headers=root).json()["items"][0][
                "siteId"
            ]
            for p in kit["people"]
        } == {kit["site"]}

    def test_a_second_run_changes_nothing(self, root, kit):
        bulk(root, kit)
        again = bulk(root, kit)
        assert again.json() == {"created": 0, "skipped": {"already_assigned": 15}}
        assert (
            len(client.get("/v1/shift-assignments?limit=200", headers=root).json()["items"]) == 15
        )

    def test_weekly_offs_and_holidays_are_skipped_unless_asked_for(self, root, kit):
        post(
            root, "/v1/weekly-offs", siteId=kit["site"], days=[5], startsOn=kit["monday"]
        )  # Fridays off
        post(
            root,
            "/v1/holidays",
            siteId=kit["site"],
            day=plus(kit["monday"], 1),
            name="Founders Day",
        )  # Tuesday
        r = bulk(root, kit)
        assert r.json() == {"created": 9, "skipped": {"holiday": 3, "weekly_off": 3}}
        everything = bulk(root, kit, includeOffDays=True)
        assert everything.json() == {"created": 6, "skipped": {"already_assigned": 9}}

    def test_a_team_rule_only_covers_that_team(self, root, kit):
        team = make_team("Crew", kit["site"])
        member = make_employee("T1", site=kit["site"], team=team)
        post(
            root, "/v1/weekly-offs", teamId=team, days=[1, 2, 3, 4, 5, 6, 7], startsOn=kit["monday"]
        )
        r = bulk(root, kit, people=[member, kit["people"][0]])
        assert r.json() == {"created": 5, "skipped": {"weekly_off": 5}}

    def test_overlaps_are_skipped_not_fatal(self, root, kit):
        other = make_template(root, kit["site"], "Mid", "08:00", 120, days=[1, 2, 3, 4, 5])
        post(root, "/v1/shift-assignments", employeeId=kit["people"][0], templateId=other,
             siteId=kit["site"], day=kit["monday"])  # fmt: skip
        r = bulk(root, kit)
        assert r.json() == {"created": 14, "skipped": {"overlaps": 1}}

    def test_the_limits(self, root, kit):
        many = [make_employee(f"X{i}", site=kit["site"]) for i in range(80)]
        # 83 people x ~66 weekdays in 93 days is over 5,000 shifts.
        too_many = bulk(root, kit, people=many + kit["people"], toDay=plus(kit["monday"], 92))
        assert too_many.status_code == 422 and "5000" in too_many.json()["detail"]
        assert bulk(root, kit, toDay=plus(kit["monday"], 93)).status_code == 422  # 94 days
        assert bulk(root, kit, toDay=plus(kit["monday"], -1)).status_code == 422
        saturday = plus(kit["monday"], 5)
        assert (
            bulk(root, kit, fromDay=saturday, toDay=plus(saturday, 1)).status_code == 422
        )  # no shift day
        assert bulk(root, kit, people=[]).status_code == 422
        assert bulk(root, kit, people=[f"p{i}" for i in range(501)]).status_code == 422
        assert client.get("/v1/shift-assignments", headers=root).json()["items"] == []

    def test_nothing_in_the_past_nobody_inactive_nobody_unknown(self, root, kit):
        yesterday = (datetime.now(UTC).date() - timedelta(days=2)).isoformat()
        assert bulk(root, kit, fromDay=yesterday).status_code == 409
        post(root, f"/v1/employees/{kit['people'][1]}/deactivate")
        assert bulk(root, kit).status_code == 409
        assert bulk(root, kit, people=[kit["people"][0], "nope"]).status_code == 422
        # Whatever was refused left nothing behind.
        assert client.get("/v1/shift-assignments", headers=root).json()["items"] == []

    def test_the_same_person_listed_twice_is_rostered_once(self, root, kit):
        p = kit["people"][0]
        assert bulk(root, kit, people=[p, p]).json()["created"] == 5

    def test_one_audit_event_not_thousands(self, root, kit):
        bulk(root, kit)
        events = [
            e
            for e in _events(site_ids=[kit["site"]])
            if e["action"].startswith("shifts.assignment")
        ]
        assert [e["action"] for e in events] == ["shifts.assignment.bulk_created"]
        assert '"created":15' in events[0]["detail"]

    def test_a_site_admin_cannot_roster_people_they_do_not_reach(self, clock, root, kit):
        away = make_employee("A1", site=make_site("Two"))
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", kit["site"]))
        assert bulk(bob, kit).status_code == 201
        refused = bulk(
            bob,
            kit,
            people=[kit["people"][0], away],
            fromDay=plus(kit["monday"], 14),
            toDay=plus(kit["monday"], 20),
        )
        assert refused.status_code == 422
        assert (
            client.get(f"/v1/shift-assignments?employeeId={away}", headers=root).json()["items"]
            == []
        )

    def test_staff_cannot(self, clock, kit):
        sam = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert bulk(sam, kit).status_code == 403
        assert client.post("/v1/shift-assignments:bulk", json={}).status_code == 401


class TestListing:
    @pytest.fixture
    def world(self, root):
        north = make_region("North")
        a, b = make_site("A", north), make_site("B")
        team = make_team("Crew", a)
        ta, tb = make_template(root, a, "A-day"), make_template(root, b, "B-day")
        pa = make_employee("PA", site=a, team=team)
        pa2 = make_employee("PA2", site=a)
        pb = make_employee("PB", site=b)
        monday = next_weekday(1)
        for e, t, s, d in ((pa, ta, a, monday), (pa2, ta, a, plus(monday, 1)), (pb, tb, b, monday)):
            assert (
                post(
                    root, "/v1/shift-assignments", employeeId=e, templateId=t, siteId=s, day=d
                ).status_code
                == 201
            )
        return {
            "north": north,
            "a": a,
            "b": b,
            "team": team,
            "pa": pa,
            "pa2": pa2,
            "pb": pb,
            "monday": monday,
        }

    def people(self, h, query=""):
        r = client.get("/v1/shift-assignments" + query, headers=h)
        assert r.status_code == 200, r.text
        return sorted(a["employeeId"] for a in r.json()["items"])

    def test_who_sees_what(self, clock, root, world):
        w = world
        assert self.people(root) == sorted([w["pa"], w["pa2"], w["pb"]])
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", w["a"]))
        assert self.people(bob) == sorted([w["pa"], w["pa2"]])
        dana = signed_in(client, clock, "dana", ("admin_l2", "region", w["north"]))
        assert self.people(dana) == sorted([w["pa"], w["pa2"]])
        tom = signed_in(client, clock, "tom", ("manager_l3", "team", w["team"]))
        assert self.people(tom) == [w["pa"]]

    def test_a_person_sees_only_their_own(self, clock, root, world):
        sam = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert self.people(sam) == []
        who = client.get("/v1/me", headers=sam).json()["id"]
        patch(root, f"/v1/employees/{world['pb']}", userId=who)
        assert self.people(sam) == [world["pb"]]

    def test_filters_and_paging(self, root, world):
        w = world
        assert self.people(root, f"?siteId={w['b']}") == [w["pb"]]
        assert self.people(root, f"?employeeId={w['pa2']}") == [w["pa2"]]
        assert self.people(root, f"?from={plus(w['monday'], 1)}") == [w["pa2"]]
        assert self.people(root, f"?to={w['monday']}") == sorted([w["pa"], w["pb"]])
        assert self.people(root, "?status=accepted") == []
        assert client.get("/v1/shift-assignments?status=maybe", headers=root).status_code == 422
        assert client.get("/v1/shift-assignments?cursor=junk", headers=root).status_code == 422
        seen, cursor = [], None
        while True:
            url = "/v1/shift-assignments?limit=1" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [(a["day"], a["employeeId"]) for a in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert len(seen) == 3 and seen == sorted(seen, key=lambda x: x[0])


class TestSchedule:
    def test_a_persons_days(self, root, kit):
        person = kit["people"][0]
        post(root, "/v1/weekly-offs", name="Weekend", days=[6, 7], startsOn=kit["monday"])
        post(root, "/v1/holidays", day=plus(kit["monday"], 2), name="Company day")
        post(
            root,
            "/v1/holidays",
            siteId=make_site("Elsewhere"),
            day=plus(kit["monday"], 3),
            name="Not theirs",
        )
        post(
            root,
            "/v1/shift-assignments",
            employeeId=person,
            templateId=kit["t"],
            siteId=kit["site"],
            day=kit["monday"],
        )
        r = client.get(
            f"/v1/employees/{person}/schedule?from={kit['monday']}&to={plus(kit['monday'], 6)}",
            headers=root,
        )
        assert r.status_code == 200, r.text
        days = r.json()
        assert [d["weekday"] for d in days] == [1, 2, 3, 4, 5, 6, 7]
        assert [d["weeklyOff"] for d in days] == [False] * 5 + [True, True]
        assert [d["holiday"] for d in days] == [None, None, "Company day", None, None, None, None]
        assert [len(d["assignments"]) for d in days] == [1, 0, 0, 0, 0, 0, 0]
        assert days[0]["assignments"][0]["templateName"] == "Day"

    def test_rules_apply_only_between_their_dates(self, root, kit):
        person = kit["people"][0]
        post(
            root,
            "/v1/weekly-offs",
            days=[1],
            startsOn=plus(kit["monday"], 7),
            endsOn=plus(kit["monday"], 13),
        )
        two_weeks = client.get(
            f"/v1/employees/{person}/schedule?from={kit['monday']}&to={plus(kit['monday'], 20)}",
            headers=root,
        ).json()
        offs = [d["day"] for d in two_weeks if d["weeklyOff"]]
        assert offs == [plus(kit["monday"], 7)]  # only the second Monday

    def test_site_and_team_rules_reach_only_their_people(self, root, kit):
        team = make_team("Crew", kit["site"])
        member = make_employee("T1", site=kit["site"], team=team)
        other_site_person = make_employee("O1", site=make_site("Two"))
        post(root, "/v1/weekly-offs", siteId=kit["site"], days=[2], startsOn=kit["monday"])
        post(root, "/v1/weekly-offs", teamId=team, days=[3], startsOn=kit["monday"])

        def offs(person):
            r = client.get(
                f"/v1/employees/{person}/schedule?from={kit['monday']}&to={plus(kit['monday'], 6)}",
                headers=root,
            )
            return [d["weekday"] for d in r.json() if d["weeklyOff"]]

        assert offs(kit["people"][0]) == [2]
        assert offs(member) == [2, 3]
        assert offs(other_site_person) == []

    def test_range_and_reach(self, clock, root, kit):
        person = kit["people"][0]
        base = f"/v1/employees/{person}/schedule"
        assert client.get(f"{base}?from={kit['monday']}", headers=root).status_code == 422
        assert (
            client.get(
                f"{base}?from={plus(kit['monday'], 5)}&to={kit['monday']}", headers=root
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"{base}?from={kit['monday']}&to={plus(kit['monday'], 93)}", headers=root
            ).status_code
            == 422
        )
        assert (
            client.get(
                f"{base}?from={kit['monday']}&to={plus(kit['monday'], 92)}", headers=root
            ).status_code
            == 200
        )
        bob_elsewhere = signed_in(client, clock, "bob", ("admin_l3", "site", make_site("Two")))
        assert (
            client.get(
                f"{base}?from={kit['monday']}&to={kit['monday']}", headers=bob_elsewhere
            ).status_code
            == 404
        )
        assert (
            client.get(
                "/v1/employees/nope/schedule?from=2026-12-01&to=2026-12-02", headers=root
            ).status_code
            == 404
        )

    def test_a_person_reads_their_own_schedule(self, clock, root, kit):
        sam = signed_in(client, clock, "sam", ("staff", "tenant", None))
        person = kit["people"][0]
        who = client.get("/v1/me", headers=sam).json()["id"]
        patch(root, f"/v1/employees/{person}", userId=who)
        ok = client.get(
            f"/v1/employees/{person}/schedule?from={kit['monday']}&to={kit['monday']}", headers=sam
        )
        assert ok.status_code == 200
        other = kit["people"][1]
        assert (
            client.get(
                f"/v1/employees/{other}/schedule?from={kit['monday']}&to={kit['monday']}",
                headers=sam,
            ).status_code
            == 404
        )


class TestWeeklyOffs:
    def test_create_change_remove(self, root):
        site = make_site("One")
        made = post(
            root,
            "/v1/weekly-offs",
            siteId=site,
            name=" Friday off ",
            days=[5, 5],
            startsOn="2026-12-01",
        )
        assert made.status_code == 201, made.text
        r = made.json()
        assert (r["name"], r["days"], r["siteId"], r["teamId"], r["endsOn"]) == (
            "Friday off",
            [5],
            site,
            None,
            None,
        )
        changed = patch(root, f"/v1/weekly-offs/{r['id']}", days=[5, 6], endsOn="2027-12-01")
        assert changed.json()["days"] == [5, 6] and changed.json()["version"] == 2
        assert patch(root, f"/v1/weekly-offs/{r['id']}", endsOn="2026-11-30").status_code == 422
        assert patch(root, f"/v1/weekly-offs/{r['id']}", days=None).status_code == 422
        assert (
            patch(root, f"/v1/weekly-offs/{r['id']}", siteId=site).status_code == 422
        )  # where it applies is fixed
        assert client.delete(f"/v1/weekly-offs/{r['id']}", headers=root).status_code == 204
        assert client.delete(f"/v1/weekly-offs/{r['id']}", headers=root).status_code == 404
        assert client.get("/v1/weekly-offs", headers=root).json() == []
        actions = [e["action"] for e in _events(object_id=r["id"])]
        assert actions == [
            "shifts.weekly_off.removed",
            "shifts.weekly_off.updated",
            "shifts.weekly_off.created",
        ]

    def test_a_team_brings_its_site(self, root):
        site = make_site("One")
        team = make_team("Crew", site)
        r = post(root, "/v1/weekly-offs", teamId=team, days=[7]).json()
        assert (r["teamId"], r["siteId"]) == (team, site)
        assert r["startsOn"] == datetime.now(UTC).date().isoformat()
        assert post(root, "/v1/weekly-offs", teamId=team, siteId=site, days=[7]).status_code == 422
        assert post(root, "/v1/weekly-offs", teamId="nope", days=[7]).status_code == 422
        assert post(root, "/v1/weekly-offs", siteId="nope", days=[7]).status_code == 422

    @pytest.mark.parametrize("days", [[], [0], [8], "5", None])
    def test_bad_days(self, root, days):
        assert post(root, "/v1/weekly-offs", days=days).status_code == 422

    def test_who_may_do_what(self, clock, root):
        s1, s2 = make_site("One"), make_site("Two")
        t2 = make_team("Away", s2)
        t1 = make_team("Home", s1)
        company = post(root, "/v1/weekly-offs", days=[7]).json()["id"]
        theirs = post(root, "/v1/weekly-offs", siteId=s2, days=[6]).json()["id"]
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(bob, "/v1/weekly-offs", siteId=s1, days=[5]).status_code == 201
        assert post(bob, "/v1/weekly-offs", teamId=t1, days=[5]).status_code == 201
        assert post(bob, "/v1/weekly-offs", siteId=s2, days=[5]).status_code == 422
        assert post(bob, "/v1/weekly-offs", teamId=t2, days=[5]).status_code == 422
        assert post(bob, "/v1/weekly-offs", days=[5]).status_code == 403  # company-wide
        assert patch(bob, f"/v1/weekly-offs/{company}", days=[1]).status_code == 404
        assert patch(bob, f"/v1/weekly-offs/{theirs}", days=[1]).status_code == 404
        assert client.delete(f"/v1/weekly-offs/{theirs}", headers=bob).status_code == 404
        # Bob reads the company rule and his own site's, not Two's.
        seen = {r["id"] for r in client.get("/v1/weekly-offs", headers=bob).json()}
        assert company in seen and theirs not in seen
        tom = signed_in(client, clock, "tom", ("manager_l3", "team", t1))
        assert client.get("/v1/weekly-offs", headers=tom).status_code == 200
        assert post(tom, "/v1/weekly-offs", teamId=t1, days=[1]).status_code == 403
        assert (
            client.get(
                "/v1/weekly-offs",
                headers=signed_in(client, clock, "sam", ("staff", "tenant", None)),
            ).status_code
            == 403
        )

    def test_filters_and_the_team_delete_guard(self, root):
        s1, s2 = make_site("One"), make_site("Two")
        team = make_team("Crew", s1)
        post(root, "/v1/weekly-offs", days=[7])
        post(root, "/v1/weekly-offs", siteId=s2, days=[6])
        post(root, "/v1/weekly-offs", teamId=team, days=[5])
        assert len(client.get("/v1/weekly-offs", headers=root).json()) == 3
        assert [
            r["siteId"] for r in client.get(f"/v1/weekly-offs?siteId={s2}", headers=root).json()
        ] == [s2]
        assert [
            r["teamId"] for r in client.get(f"/v1/weekly-offs?teamId={team}", headers=root).json()
        ] == [team]
        assert client.delete(f"/v1/teams/{team}", headers=root).status_code == 409


class TestHolidays:
    def test_create_change_remove_and_list(self, root):
        site = make_site("One")
        a = post(root, "/v1/holidays", day="2026-12-02", name=" National   Day ")
        assert a.status_code == 201, a.text
        assert (a.json()["name"], a.json()["siteId"]) == ("National Day", None)
        b = post(root, "/v1/holidays", siteId=site, day="2026-12-25", name="Local").json()
        assert [h["name"] for h in client.get("/v1/holidays", headers=root).json()] == [
            "National Day",
            "Local",
        ]
        assert [
            h["name"]
            for h in client.get("/v1/holidays?from=2026-12-10&to=2026-12-31", headers=root).json()
        ] == ["Local"]
        assert [
            h["name"] for h in client.get(f"/v1/holidays?siteId={site}", headers=root).json()
        ] == ["Local"]
        moved = patch(root, f"/v1/holidays/{b['id']}", day="2026-12-26", name="Local Day")
        assert moved.json()["day"] == "2026-12-26" and moved.json()["version"] == 2
        assert patch(root, f"/v1/holidays/{b['id']}", day=None).status_code == 422
        assert client.delete(f"/v1/holidays/{b['id']}", headers=root).status_code == 204
        assert client.delete(f"/v1/holidays/{b['id']}", headers=root).status_code == 404

    def test_one_holiday_per_day_per_place(self, root):
        site, other = make_site("One"), make_site("Two")
        post(root, "/v1/holidays", day="2026-12-02", name="A")
        assert (
            post(root, "/v1/holidays", day="2026-12-02", name="B").status_code == 409
        )  # company-wide twice
        assert (
            post(root, "/v1/holidays", siteId=site, day="2026-12-02", name="C").status_code == 201
        )
        assert (
            post(root, "/v1/holidays", siteId=site, day="2026-12-02", name="D").status_code == 409
        )
        assert (
            post(root, "/v1/holidays", siteId=other, day="2026-12-02", name="E").status_code == 201
        )
        moving = post(root, "/v1/holidays", day="2026-12-03", name="F").json()["id"]
        assert patch(root, f"/v1/holidays/{moving}", day="2026-12-02").status_code == 409

    @pytest.mark.parametrize(
        "body", [{"day": "2026-02-30"}, {"day": "x"}, {"name": ""}, {"siteId": "nope"}]
    )
    def test_bad_bodies(self, root, body):
        assert (
            post(root, "/v1/holidays", **{"day": "2026-12-02", "name": "H", **body}).status_code
            == 422
        )

    def test_who_may_do_what(self, clock, root):
        s1, s2 = make_site("One"), make_site("Two")
        company = post(root, "/v1/holidays", day="2026-12-02", name="All").json()["id"]
        theirs = post(root, "/v1/holidays", siteId=s2, day="2026-12-03", name="Two only").json()[
            "id"
        ]
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert (
            post(bob, "/v1/holidays", siteId=s1, day="2026-12-04", name="Mine").status_code == 201
        )
        assert post(bob, "/v1/holidays", siteId=s2, day="2026-12-05", name="X").status_code == 422
        assert post(bob, "/v1/holidays", day="2026-12-06", name="X").status_code == 403
        assert patch(bob, f"/v1/holidays/{company}", name="X").status_code == 404
        assert client.delete(f"/v1/holidays/{theirs}", headers=bob).status_code == 404
        assert {h["name"] for h in client.get("/v1/holidays", headers=bob).json()} == {
            "All",
            "Mine",
        }

    def test_events_carry_the_site(self, root):
        site = make_site("One")
        h = post(root, "/v1/holidays", siteId=site, day="2026-12-02", name="Local").json()["id"]
        assert [e["action"] for e in _events(site_ids=[site], object_id=h)] == [
            "shifts.holiday.created"
        ]
