"""Computed days, the live board, the exception queue and the worker that keeps
them current: from a punch arriving to a verified day, including night shifts,
forgotten check-outs, who may see what and what happens when a job fails."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app import worker
from app.core.actor import OPERATOR
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.outbox import service as outbox
from app.modules.timesheets import service as timesheets
from tests.helpers import make_employee, make_region, make_site, make_team, signed_in
from tests.test_punches import SITE, _punch, _send, _token

client = TestClient(app)
DUBAI = timezone(timedelta(hours=4))
ADMIN = ("admin_l1", "tenant", None)


def at(days_ago: int, h: int, m: int = 0) -> datetime:
    """That many days ago (Dubai) at h:m, as UTC."""
    day = (datetime.now(DUBAI) - timedelta(days=days_ago)).date()
    return datetime(day.year, day.month, day.day, h, m, tzinfo=DUBAI).astimezone(UTC)


def day_of(days_ago: int) -> str:
    return (datetime.now(DUBAI) - timedelta(days=days_ago)).date().isoformat()


def punch(kind: str, when: datetime, **over) -> dict:
    return _punch(kind, when, **over)


def upload(token: str, *punches: dict) -> dict:
    r = _send(token, list(punches))
    assert r.status_code == 200, r.text
    return r.json()


def work(**kw) -> dict:
    with engine().connect() as conn:
        return timesheets.work(conn, **kw)


def jobs() -> list[dict]:
    with engine().connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT kind, employee_id, scope, first_day, last_day, attempts, last_error,"
            " failed_at, run_after FROM outbox_jobs ORDER BY created_at, id"
        )
        return [dict(r._mapping) for r in rows]


def days(h, first: str, last: str, **query) -> list[dict]:
    r = client.get("/v1/attendance/days", headers=h, params={"from": first, "to": last, **query})
    assert r.status_code == 200, r.text
    return r.json()["items"]


def events(action: str) -> list:
    with engine().connect() as conn:
        return [e for e in audit.list_events(conn, T1, limit=300).items if e.action == action]


def rostered(employee: str, site: str, when: str, start: str = "09:00") -> None:
    """A shift on a day, written straight in (the API refuses past days)."""
    with engine().begin() as conn:
        conn.exec_driver_sql(
            "INSERT OR IGNORE INTO shift_templates (id, tenant_id, site_id, name, start_time,"
            " duration_minutes, grace_minutes, break_minutes, days, created_at, version)"
            " VALUES ('tpl', ?, ?, 'Day', ?, 480, 10, 0, '1,2,3,4,5,6,7', 'x', 1)",
            (T1, site, start),
        )
        conn.exec_driver_sql(
            "INSERT INTO shift_assignments (id, tenant_id, employee_id, day, template_id,"
            " site_id, status, created_at, version) VALUES (?, ?, ?, ?, 'tpl', ?, 'accepted',"
            " 'x', 1)",
            (f"sa-{employee[:6]}-{when}", T1, employee, when, site),
        )


@pytest.fixture
def place():
    site = make_site("Gate A")
    with engine().connect() as conn:
        org.add_geofence(
            conn, T1, OPERATOR, site, name="Gate", lat=SITE["siteLat"], lng=SITE["siteLng"],
            radius_m=100, max_accuracy_m=None,
        )  # fmt: skip
    return site


@pytest.fixture
def asha(place):
    return make_employee("E1", "Asha", site=place)


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


@pytest.fixture
def token():
    return _token()


class TestWorkingOutADay:
    def test_a_punch_queues_a_job_and_the_worker_writes_the_day(self, asha, root, token):
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 17)))
        assert [j["kind"] for j in jobs()] == ["employee"]
        assert days(root, day_of(3), day_of(0)) == []  # nothing until the worker has run

        work()
        (d,) = days(root, day_of(3), day_of(0))
        assert (d["day"], d["employeeId"], d["code"], d["name"]) == (day_of(1), asha, "E1", "Asha")
        assert (d["status"], d["workedMinutes"], d["punchCount"], d["state"]) == (
            "present", 540, 2, "off",
        )  # fmt: skip
        assert d["overtimeMinutes"] == 60 and "overtime" in d["flags"] and d["exceptions"] == []
        assert d["rulesScope"] == "default" and d["live"] is False and d["verified"] is False
        assert jobs() == []

    def test_punches_that_arrive_before_the_worker_runs_share_one_job(self, asha, token):
        upload(token, punch("checkIn", at(2, 8)))
        upload(token, punch("checkOut", at(2, 16)))
        upload(token, punch("checkIn", at(1, 8)))
        (job,) = [j for j in jobs() if j["kind"] == "employee"]
        assert job["employee_id"] == asha
        assert job["first_day"] <= day_of(3) and job["last_day"] >= day_of(0)

    def test_a_night_shift_is_one_day_on_the_evening_it_began(self, asha, root, token):
        answer = upload(token, punch("checkIn", at(3, 22)), punch("checkOut", at(2, 6)))
        assert answer["flags"] == {}  # the morning check-out is not "out of order"
        work()
        (d,) = days(root, day_of(5), day_of(0))
        assert (d["day"], d["workedMinutes"], d["status"]) == (day_of(3), 480, "present")
        assert d["lastOut"] is not None and d["exceptions"] == []

    def test_a_check_out_with_nothing_open_is_still_out_of_order(self, asha, token):
        p = punch("checkOut", at(2, 6))
        assert upload(token, p)["flags"][p["id"]] == ["out_of_order"]

    def test_a_check_out_the_morning_after_a_long_gap_is_out_of_order(self, asha, token):
        upload(token, punch("checkIn", at(3, 6)))
        p = punch("checkOut", at(2, 8))  # 26 hours later: that session was abandoned
        assert upload(token, p)["flags"][p["id"]] == ["out_of_order"]

    def test_a_forgotten_check_out_is_an_exception_until_it_arrives(self, asha, root, token):
        upload(token, punch("checkIn", at(2, 8)))
        work()
        (d,) = days(root, day_of(4), day_of(0))
        assert "missing_check_out" in d["flags"] and d["exceptions"] == ["missing_check_out"]
        assert d["status"] == "present" and d["state"] == "working" and d["live"] is False

        # The phone had it all along and now delivers the check-out.
        upload(token, punch("checkOut", at(2, 16)))
        work()
        (d,) = days(root, day_of(4), day_of(0))
        assert d["exceptions"] == [] and d["workedMinutes"] == 480 and d["state"] == "off"

    def test_a_rostered_day_nobody_punched_on_becomes_absent(self, asha, place, root):
        rostered(asha, place, day_of(1))
        work()
        (d,) = days(root, day_of(3), day_of(0))
        assert (d["day"], d["status"], d["punchCount"]) == (day_of(1), "absent", 0)
        assert d["exceptions"] == ["absent"]

    def test_a_day_nobody_was_expected_and_nothing_happened_has_no_record(self, asha, root):
        work()
        assert days(root, day_of(5), day_of(0)) == []

    def test_working_out_again_changes_nothing_that_was_already_right(self, asha, root, token):
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        work()
        (first,) = days(root, day_of(3), day_of(0))
        with engine().connect() as conn:
            timesheets.recompute_employee(conn, T1, asha, day_of(3), day_of(0))
            conn.commit()
        (again,) = days(root, day_of(3), day_of(0))
        assert {k: v for k, v in again.items() if k != "computedAt"} == {
            k: v for k, v in first.items() if k != "computedAt"
        }

    def test_the_operator_can_ask_for_a_range_again(self, asha, root, token):
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        work()
        with engine().connect() as conn:
            conn.exec_driver_sql("DELETE FROM attendance_days")
            conn.commit()
            timesheets.enqueue_range(conn, T1, day_of(3), day_of(0))
        assert days(root, day_of(3), day_of(0)) == []
        work()
        assert len(days(root, day_of(3), day_of(0))) == 1

    def test_the_range_to_redo_is_limited(self):
        with engine().connect() as conn, pytest.raises(Exception, match="At most"):
            timesheets.enqueue_range(conn, T1, day_of(200), day_of(0))


class TestPublishing:
    def _company_rules(self, root):
        r = client.post(
            "/v1/policies", headers=root, json={"name": "Rules", "rules": {"grace_minutes": 30}}
        )
        assert r.status_code == 201, r.text
        return r.json()

    def test_rules_starting_today_queue_everyone_to_be_worked_out_again(self, root):
        p = self._company_rules(root)
        today = datetime.now(DUBAI).date().isoformat()
        r = client.post(
            f"/v1/policies/{p['id']}/publish",
            headers=root,
            json={"effectiveFrom": today, "version": p["version"]},
        )
        assert r.status_code == 200, r.text
        (job,) = jobs()
        assert (job["kind"], job["scope"], job["last_day"]) == ("scope", "company", today)

    def test_rules_starting_later_queue_nothing(self, root):
        p = self._company_rules(root)
        later = (datetime.now(DUBAI) + timedelta(days=3)).date().isoformat()
        r = client.post(
            f"/v1/policies/{p['id']}/publish",
            headers=root,
            json={"effectiveFrom": later, "version": p["version"]},
        )
        assert r.status_code == 200, r.text
        assert jobs() == []

    def test_a_region_job_reaches_only_the_people_in_that_region(self, root, token):
        north, south = make_region("North"), make_region("South")
        a, b = make_site("A", north), make_site("B", south)
        ana, bo = make_employee("E1", "Ana", site=a), make_employee("E2", "Bo", site=b)
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        upload(
            token,
            punch("checkIn", at(1, 8), employeeId="E2"),
            punch("checkOut", at(1, 16), employeeId="E2"),
        )
        with engine().connect() as conn:
            conn.exec_driver_sql("DELETE FROM outbox_jobs")
            conn.commit()
            outbox.enqueue_scope(conn, T1, f"region:{north}", day_of(3), day_of(0))
            (job,) = outbox.claim(conn)
            timesheets.process_job(conn, job)
        assert [d["employeeId"] for d in days(root, day_of(3), day_of(0))] == [ana]
        assert bo not in json.dumps(days(root, day_of(3), day_of(0)))


class TestVerifying:
    def _missing(self, asha, token) -> None:
        upload(token, punch("checkIn", at(2, 8)))
        work()

    def _only(self, root) -> dict:
        (d,) = days(root, day_of(4), day_of(0))
        return d

    def _verify(self, h, d: dict, **body):
        return client.post(
            f"/v1/attendance/days/{d['id']}/verify",
            headers=h,
            json={"version": d["version"], "note": "Rang the site; he left at 16:00", **body},
        )

    def test_the_queue_lists_what_needs_a_look_and_verifying_clears_it(self, asha, root, token):
        self._missing(asha, token)
        d = self._only(root)
        q = client.get("/v1/attendance/exceptions", headers=root).json()["items"]
        assert [x["id"] for x in q] == [d["id"]]

        r = self._verify(root, d)
        assert r.status_code == 200, r.text
        done = r.json()
        assert done["verified"] and done["verifiedAt"] and done["verifiedBy"]
        assert done["verifyNote"] == "Rang the site; he left at 16:00"
        assert client.get("/v1/attendance/exceptions", headers=root).json()["items"] == []
        (event,) = events("attendance.day_verified")
        assert "missing_check_out" in json.dumps(event.detail)

    def test_a_verified_day_that_then_changes_is_reopened(self, asha, root, token):
        self._missing(asha, token)
        d = self._only(root)
        assert self._verify(root, d).status_code == 200

        upload(token, punch("checkOut", at(2, 16)))  # the missing punch arrives late
        work()
        again = self._only(root)
        assert again["verified"] is False and again["verifyNote"] is None
        assert again["reopenedAt"] is not None and again["exceptions"] == []
        assert len(events("attendance.day_reopened")) == 1

    def test_a_verified_day_that_works_out_the_same_stays_verified(self, asha, root, token):
        self._missing(asha, token)
        d = self._only(root)
        self._verify(root, d)
        work()
        with engine().connect() as conn:
            timesheets.recompute_employee(conn, T1, asha, day_of(4), day_of(0))
            conn.commit()
        assert self._only(root)["verified"] is True
        assert events("attendance.day_reopened") == []

    def test_a_day_is_verified_once(self, asha, root, token):
        self._missing(asha, token)
        d = self._only(root)
        assert self._verify(root, d).status_code == 200
        r = self._verify(root, self._only(root))
        assert r.status_code == 422

    def test_a_stale_version_is_refused(self, asha, root, token):
        self._missing(asha, token)
        d = self._only(root)
        r = client.post(
            f"/v1/attendance/days/{d['id']}/verify",
            headers=root,
            json={"version": d["version"] + 5},
        )
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"
        assert self._only(root)["verified"] is False

    def test_a_day_still_running_cannot_be_verified(self, asha, root, token):
        upload(token, punch("checkIn", datetime.now(UTC) - timedelta(minutes=5)))
        work()
        (d,) = days(root, day_of(2), day_of(0))
        assert d["live"] is True and d["status"] == "in_progress"
        assert self._verify(root, d).status_code == 422

    def test_nobody_verifies_their_own_day(self, asha, place, clock, token):
        self._missing(asha, token)
        me = signed_in(client, clock, "asha.admin", ADMIN)
        with engine().connect() as conn:
            user = conn.exec_driver_sql(
                "SELECT id FROM users WHERE username = 'asha.admin'"
            ).scalar()
            employees.update(conn, T1, OPERATOR, asha, {"user_id": user}, None)
        d = self._only(me)
        r = self._verify(me, d)
        assert r.status_code == 403 and r.json()["code"] == "self_verification"
        assert self._only(me)["verified"] is False

    def test_the_note_is_optional_and_short(self, asha, root, token):
        self._missing(asha, token)
        d = self._only(root)
        long = client.post(
            f"/v1/attendance/days/{d['id']}/verify",
            headers=root,
            json={"version": d["version"], "note": "x" * 501},
        )
        assert long.status_code == 422
        bare = client.post(
            f"/v1/attendance/days/{d['id']}/verify", headers=root, json={"version": d["version"]}
        )
        assert bare.status_code == 200 and bare.json()["verifyNote"] is None


class TestWhoSeesWhat:
    @pytest.fixture
    def two_sites(self, place, token):
        other = make_site("Gate B")
        ana = make_employee("E1", "Ana", site=place)
        bo = make_employee("E2", "Bo", site=other)
        upload(token, punch("checkIn", at(2, 8)), punch("checkOut", at(2, 16)))
        upload(
            token,
            punch("checkIn", at(2, 8), employeeId="E2"),
            punch("checkOut", at(2, 15), employeeId="E2"),
        )
        work()
        return {"a": place, "b": other, "ana": ana, "bo": bo}

    def test_a_site_admin_sees_their_site_and_nothing_else(self, two_sites, clock):
        h = signed_in(client, clock, "site.admin", ("admin_l3", "site", two_sites["a"]))
        got = days(h, day_of(4), day_of(0))
        assert [d["employeeId"] for d in got] == [two_sites["ana"]]
        assert days(h, day_of(4), day_of(0), employeeId=two_sites["bo"]) == []
        assert days(h, day_of(4), day_of(0), siteId=two_sites["b"]) == []

    def test_another_sites_day_looks_missing_to_verify(self, two_sites, clock, root):
        h = signed_in(client, clock, "site.admin", ("admin_l3", "site", two_sites["a"]))
        (theirs,) = days(root, day_of(4), day_of(0), employeeId=two_sites["bo"])
        r = client.post(
            f"/v1/attendance/days/{theirs['id']}/verify",
            headers=h,
            json={"version": theirs["version"]},
        )
        assert r.status_code == 404

    def test_a_team_lead_sees_their_team(self, place, token, clock):
        team = make_team("Crew", place)
        in_team = make_employee("E1", "Ana", site=place, team=team)
        make_employee("E2", "Bo", site=place)
        upload(token, punch("checkIn", at(2, 8)), punch("checkOut", at(2, 16)))
        upload(
            token,
            punch("checkIn", at(2, 8), employeeId="E2"),
            punch("checkOut", at(2, 16), employeeId="E2"),
        )
        work()
        h = signed_in(client, clock, "lead", ("supervisor", "team", team))
        assert [d["employeeId"] for d in days(h, day_of(4), day_of(0))] == [in_team]

    def test_a_worker_sees_only_their_own_days(self, two_sites, clock):
        h = signed_in(client, clock, "ana.staff", ("staff", "tenant", None))
        with engine().connect() as conn:
            user = conn.exec_driver_sql(
                "SELECT id FROM users WHERE username = 'ana.staff'"
            ).scalar()
            employees.update(conn, T1, OPERATOR, two_sites["ana"], {"user_id": user}, None)
        assert [d["employeeId"] for d in days(h, day_of(4), day_of(0))] == [two_sites["ana"]]
        # Their own day, but a worker is not who looks at the board or the queue.
        assert client.get("/v1/attendance/live", headers=h).status_code == 403
        assert client.get("/v1/attendance/exceptions", headers=h).status_code == 403

    def test_someone_with_no_employee_record_who_is_staff_sees_nothing(self, two_sites, clock):
        h = signed_in(client, clock, "nobody", ("staff", "tenant", None))
        assert days(h, day_of(4), day_of(0)) == []

    def test_the_other_companys_days_are_not_there(self, two_sites, root):
        # (the cross-company sweep covers this in depth; this is the plain read)
        assert len(days(root, day_of(4), day_of(0))) == 2

    def test_the_queue_follows_reach_too(self, place, token, clock):
        other = make_site("Gate B")
        make_employee("E1", "Ana", site=place)
        make_employee("E2", "Bo", site=other)
        upload(token, punch("checkIn", at(2, 8)))
        upload(token, punch("checkIn", at(2, 8), employeeId="E2"))
        work()
        h = signed_in(client, clock, "site.admin", ("admin_l3", "site", other))
        q = client.get("/v1/attendance/exceptions", headers=h).json()["items"]
        assert [x["code"] for x in q] == ["E2"]


class TestListing:
    def test_filters_and_paging(self, asha, root, token):
        for n in (1, 2, 3):
            upload(token, punch("checkIn", at(n, 8)), punch("checkOut", at(n, 16)))
        work()
        everything = days(root, day_of(5), day_of(0))
        assert [d["day"] for d in everything] == [day_of(1), day_of(2), day_of(3)]  # newest first

        r = client.get(
            "/v1/attendance/days",
            headers=root,
            params={"from": day_of(5), "to": day_of(0), "limit": 2},
        ).json()
        assert [d["day"] for d in r["items"]] == [day_of(1), day_of(2)] and r["nextCursor"]
        rest = client.get(
            "/v1/attendance/days",
            headers=root,
            params={"from": day_of(5), "to": day_of(0), "limit": 2, "cursor": r["nextCursor"]},
        ).json()
        assert [d["day"] for d in rest["items"]] == [day_of(3)] and rest["nextCursor"] is None

        assert len(days(root, day_of(2), day_of(2))) == 1
        assert days(root, day_of(5), day_of(0), status="absent") == []
        assert len(days(root, day_of(5), day_of(0), status="present")) == 3
        assert len(days(root, day_of(5), day_of(0), verified="false")) == 3
        assert days(root, day_of(5), day_of(0), verified="true") == []
        assert days(root, day_of(5), day_of(0), withExceptions="true") == []

    @pytest.mark.parametrize(
        "params",
        [
            {"from": "2027-02-01", "to": "2027-01-01"},
            {"from": "2027-01-01", "to": "2027-06-01"},
            {"from": "not-a-day", "to": "2027-01-01"},
            {"from": "2027-01-01", "to": "2027-01-02", "status": "weird"},
            {"from": "2027-01-01", "to": "2027-01-02", "limit": 0},
            {"from": "2027-01-01", "to": "2027-01-02", "cursor": "%%%"},
        ],
    )
    def test_bad_questions_are_refused(self, root, params):
        assert client.get("/v1/attendance/days", headers=root, params=params).status_code == 422

    def test_the_dates_are_needed(self, root):
        assert client.get("/v1/attendance/days", headers=root).status_code == 422


class TestLiveBoard:
    def test_who_is_working_who_is_on_break_who_has_finished_who_has_not_come(
        self, place, root, token
    ):
        now = datetime.now(UTC)
        ana = make_employee("E1", "Ana", site=place)
        make_employee("E2", "Bo", site=place)
        cy = make_employee("E3", "Cy", site=place)
        di = make_employee("E4", "Di", site=place)
        today = datetime.now(DUBAI).date().isoformat()
        rostered(di, place, today)
        started = now - timedelta(minutes=50)
        upload(token, punch("checkIn", started))
        upload(
            token,
            punch("checkIn", started, employeeId="E2"),
            punch("breakStart", now - timedelta(minutes=10), employeeId="E2"),
        )
        upload(
            token,
            punch("checkIn", started, employeeId="E3"),
            punch("checkOut", now - timedelta(minutes=5), employeeId="E3"),
        )
        work()

        board = client.get("/v1/attendance/live", headers=root).json()
        assert board["day"] == today
        assert board["counts"] == {"working": 1, "break": 1, "done": 1, "expected": 1, "absent": 0}
        by_name = {p["name"]: p for p in board["people"]}
        assert by_name["Ana"]["state"] == "working" and by_name["Ana"]["employeeId"] == ana
        assert by_name["Bo"]["state"] == "break" and by_name["Cy"]["state"] == "done"
        assert by_name["Di"]["state"] == "expected" and by_name["Di"]["employeeId"] == di
        assert by_name["Cy"]["employeeId"] == cy and by_name["Ana"]["siteId"] == place
        assert by_name["Ana"]["workedMinutes"] >= 45 and by_name["Ana"]["since"]

    def test_the_board_can_be_narrowed_to_a_site_and_follows_reach(self, place, root, token, clock):
        other = make_site("Gate B")
        make_employee("E1", "Ana", site=place)
        make_employee("E2", "Bo", site=other)
        started = datetime.now(UTC) - timedelta(minutes=30)
        upload(token, punch("checkIn", started))
        upload(token, punch("checkIn", started, employeeId="E2"))
        work()
        names = lambda b: sorted(p["name"] for p in b["people"])  # noqa: E731
        assert names(client.get("/v1/attendance/live", headers=root).json()) == ["Ana", "Bo"]
        narrow = client.get("/v1/attendance/live", headers=root, params={"siteId": other}).json()
        assert names(narrow) == ["Bo"]
        h = signed_in(client, clock, "site.admin", ("admin_l3", "site", place))
        assert names(client.get("/v1/attendance/live", headers=h).json()) == ["Ana"]

    def test_a_night_shift_still_running_is_on_the_board(self, asha, root, token):
        now = datetime.now(UTC)
        upload(token, punch("checkIn", now - timedelta(hours=6)))
        work()
        board = client.get("/v1/attendance/live", headers=root).json()
        assert board["counts"]["working"] == 1
        assert board["people"][0]["workedMinutes"] >= 355

    def test_a_day_finished_yesterday_is_not_on_today_s_board(self, asha, root, token):
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        work()
        board = client.get("/v1/attendance/live", headers=root).json()
        assert board["counts"]["done"] == 0 and board["people"] == []

    def test_a_forgotten_session_from_days_ago_is_not_on_the_board(self, asha, root, token):
        upload(token, punch("checkIn", at(3, 8)))
        work()
        board = client.get("/v1/attendance/live", headers=root).json()
        assert board["counts"]["working"] == 0 and board["people"] == []

    def test_an_empty_company_has_an_empty_board(self, root):
        board = client.get("/v1/attendance/live", headers=root).json()
        assert board["people"] == [] and sum(board["counts"].values()) == 0


class TestTheWorker:
    def _fail_every_job(self, monkeypatch, message="Asha was not found"):
        def boom(*a, **k):
            raise RuntimeError(message)

        monkeypatch.setattr(timesheets, "process_job", boom)

    def test_a_job_that_fails_is_tried_again_later_with_longer_waits(
        self, asha, token, monkeypatch
    ):
        upload(token, punch("checkIn", at(1, 8)))
        self._fail_every_job(monkeypatch)
        t = datetime.now(UTC)
        waits = []
        for _ in range(7):
            assert work(now=t)["failed"] == 2  # the punch's job and the day's sweep
            (job,) = [j for j in jobs() if j["kind"] == "employee"]
            waits.append((datetime.fromisoformat(job["run_after"]) - t).total_seconds())
            assert work(now=t + timedelta(seconds=waits[-1] - 1))["failed"] == 0  # not yet
            t += timedelta(seconds=waits[-1] + 1)
        assert waits == [30, 60, 120, 240, 480, 960, 1920]
        (job,) = [j for j in jobs() if j["kind"] == "employee"]
        assert job["attempts"] == 7 and job["failed_at"] is None

    def test_after_eight_tries_the_job_is_given_up_on_and_counted(self, asha, token, monkeypatch):
        upload(token, punch("checkIn", at(1, 8)))
        self._fail_every_job(monkeypatch)
        t = datetime.now(UTC)
        for _ in range(8):
            work(now=t)
            t += timedelta(hours=2)
        assert all(j["failed_at"] is not None and j["attempts"] == 8 for j in jobs())
        assert work(now=t)["failed"] == 0  # given up: not picked up again
        with engine().connect() as conn:
            assert outbox.counts(conn)["failed"] == 2

    def test_only_the_kind_of_error_is_kept_never_its_message(self, asha, token, monkeypatch):
        upload(token, punch("checkIn", at(1, 8)))
        self._fail_every_job(monkeypatch, "Asha was not found in E1")
        work()
        assert {j["last_error"] for j in jobs()} == {"RuntimeError"}
        assert "Asha" not in json.dumps(jobs())

    def test_one_failing_job_does_not_stop_the_others(self, asha, place, token, root, monkeypatch):
        make_employee("E2", "Bo", site=place)
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        upload(
            token,
            punch("checkIn", at(1, 8), employeeId="E2"),
            punch("checkOut", at(1, 16), employeeId="E2"),
        )
        real = timesheets.process_job

        def picky(conn, job, **kw):
            if job["kind"] == "scope" or job["employee_id"] == asha:
                raise RuntimeError("no")
            return real(conn, job, **kw)

        monkeypatch.setattr(timesheets, "process_job", picky)
        result = work()
        assert result["failed"] >= 1 and result["done"] >= 1
        assert [d["name"] for d in days(root, day_of(3), day_of(0))] == ["Bo"]

    def test_a_worker_that_died_holding_a_job_does_not_lose_it(self, asha, token):
        upload(token, punch("checkIn", at(1, 8)))
        now = datetime.now(UTC)
        with engine().connect() as conn:
            assert len(outbox.claim(conn, now=now)) == 1
            assert outbox.claim(conn, now=now + timedelta(minutes=5)) == []  # still held
            assert len(outbox.claim(conn, now=now + timedelta(minutes=11))) == 1

    def test_a_job_a_worker_is_already_running_is_not_stretched(self, asha, token):
        upload(token, punch("checkIn", at(2, 8)))
        with engine().connect() as conn:
            assert len(outbox.claim(conn)) == 1  # a worker has it and has read its days
        upload(token, punch("checkOut", at(2, 16)))
        assert [j["kind"] for j in jobs()] == ["employee", "employee"]

    def test_the_command_does_what_is_due_and_stops(self, asha, root, token, capsys):
        upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        assert worker.main(["--once"]) == 0
        assert len(days(root, day_of(3), day_of(0))) == 1
        assert jobs() == []
        assert "jobs done" in capsys.readouterr().err

    def test_the_interval_must_be_positive(self):
        with pytest.raises(SystemExit):
            worker.main(["--once", "--interval", "0"])

    def test_the_command_to_redo_a_range_queues_it(self, asha, capsys):
        from app import cli

        assert cli.main(["recompute-days", day_of(3), day_of(0)]) == 0
        assert [j["scope"] for j in jobs()] == ["company"]
        assert cli.main(["recompute-days", "yesterday", day_of(0)]) == 1
        assert cli.main(["recompute-days", day_of(300), day_of(0)]) == 1

    def test_the_sweep_catches_up_after_the_worker_was_down(self, asha, place, root):
        rostered(asha, place, day_of(3))
        with engine().connect() as conn:
            conn.exec_driver_sql(
                "INSERT INTO day_sweeps (tenant_id, swept_through) VALUES (?, ?)", (T1, day_of(5))
            )
            conn.commit()
        work()
        assert [d["day"] for d in days(root, day_of(6), day_of(0))] == [day_of(3)]
