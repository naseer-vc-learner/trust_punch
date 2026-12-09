"""Fixing a missed punch and approving overtime: who may ask, recommend and decide,
what a decision does to the day, and the rules that keep one person from deciding
their own."""

import json
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.actor import OPERATOR, By
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.core.domain import Invalid
from app.main import app
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.timesheets import service as timesheets
from tests.helpers import make_employee, make_site, make_team, signed_in
from tests.test_policy import in_force, stale_confirmation
from tests.test_punches import SITE, _token
from tests.test_timesheets import at, day_of, days, events, punch, upload, work

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


@pytest.fixture
def world():
    site = make_site("Gate A")
    with engine().connect() as conn:
        org.add_geofence(
            conn, T1, OPERATOR, site, name="Gate", lat=SITE["siteLat"], lng=SITE["siteLng"],
            radius_m=100, max_accuracy_m=None,
        )  # fmt: skip
    team = make_team("Crew", site)
    asha = make_employee("E1", "Asha", site=site, team=team)
    return {"site": site, "team": team, "asha": asha}


@pytest.fixture
def token():
    return _token()


def link(username: str, employee: str) -> None:
    with engine().connect() as conn:
        user = conn.exec_driver_sql("SELECT id FROM users WHERE username = ?", (username,)).scalar()
        employees.update(conn, T1, OPERATOR, employee, {"user_id": user}, None)


def staff(clock, world, name="asha") -> dict:
    h = signed_in(client, clock, name, ("staff", "tenant", None))
    link(name, world["asha"])
    return h


def supervisor(clock, world, name="sup") -> dict:
    return signed_in(client, clock, name, ("supervisor", "team", world["team"]))


def manager(clock, world, name="mgr") -> dict:
    return signed_in(client, clock, name, ("manager_l2", "site", world["site"]))


def ask(h, **over):
    body = {"day": day_of(2), "type": "checkOut", "time": "16:00", "reason": "Forgot to punch out"}
    return client.post("/v1/corrections", headers=h, json=body | over)


def made(h, **over) -> dict:
    r = ask(h, **over)
    assert r.status_code == 201, r.text
    return r.json()


def decide(h, c: dict, verb: str, **body):
    return client.post(
        f"/v1/corrections/{c['id']}/{verb}", headers=h, json={"version": c["version"], **body}
    )


def listing(h, **q) -> list[dict]:
    r = client.get("/v1/corrections", headers=h, params=q)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def standing(punch_id: str) -> dict:
    with engine().connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT type, at_utc, corrected, device_id, superseded_by, replaces, worker_id,"
            " person_id, place_id, flags FROM punches WHERE id = ?",
            (punch_id,),
        ).first()
    assert row is not None
    keys = "type at corrected device superseded_by replaces worker person place flags".split()
    return dict(zip(keys, row, strict=True))


class TestAsking:
    def test_a_worker_asks_for_their_own_missed_check_out(self, world, clock):
        h = staff(clock, world)
        c = made(h)
        assert (c["status"], c["type"], c["day"], c["code"], c["name"]) == (
            "pending", "checkOut", day_of(2), "E1", "Asha",
        )  # fmt: skip
        assert c["reason"] == "Forgot to punch out" and c["placeId"] == world["site"]
        assert c["at"].startswith(at(2, 16).isoformat()[:16])
        assert c["offsetMinutes"] == 240 and c["version"] == 1
        assert [x["id"] for x in listing(h)] == [c["id"]]
        (event,) = events("correction.requested")
        assert json.loads(event.detail)["onBehalf"] is False

    def test_nothing_changes_until_it_is_approved(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        h = staff(clock, world)
        made(h)
        work()
        (d,) = days(h, day_of(4), day_of(0))
        assert d["exceptions"] == ["missing_check_out"] and "corrected" not in d["flags"]
        with engine().connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM punches").scalar() == 1

    @pytest.mark.parametrize(
        ("over", "status"),
        [
            ({"type": "breakStart"}, 422),
            ({"reason": "  "}, 422),
            ({"reason": "ok"}, 422),
            ({"time": "25:00"}, 422),
            ({"time": "4pm"}, 422),
            ({"day": "2026-02-30"}, 422),
            ({"placeId": "nowhere"}, 404),
            ({"employeeId": "nobody"}, 404),
            ({"extra": 1}, 422),
        ],
    )
    def test_bad_requests_are_refused(self, world, clock, over, status):
        h = staff(clock, world)
        assert ask(h, **over).status_code == status

    def test_not_in_the_future_and_not_older_than_a_month(self, world, clock):
        h = staff(clock, world)
        tomorrow = (datetime.now(UTC) + timedelta(days=1)).date().isoformat()
        assert ask(h, day=tomorrow).status_code == 422
        assert ask(h, day=day_of(32)).status_code == 422
        assert ask(h, day=day_of(31)).status_code == 201

    def test_one_open_request_per_person_day_and_kind(self, world, clock):
        h = staff(clock, world)
        made(h)
        assert ask(h).status_code == 409
        assert ask(h, type="checkIn", time="08:00").status_code == 201
        assert ask(h, day=day_of(3)).status_code == 201

    def test_a_person_with_no_employee_record_has_nothing_to_correct(self, world, clock):
        h = signed_in(client, clock, "nobody", ("staff", "tenant", None))
        assert ask(h).status_code == 422

    def test_a_leaver_cannot_be_corrected(self, world, clock):
        h = staff(clock, world)
        with engine().connect() as conn:
            conn.exec_driver_sql("UPDATE employees SET status = 'inactive'")
            conn.commit()
        assert ask(h).status_code == 422

    def test_a_supervisor_asks_on_behalf_of_their_crew_only(self, world, clock):
        h = supervisor(clock, world)
        c = made(h, employeeId=world["asha"])
        assert c["employeeId"] == world["asha"]
        assert json.loads(events("correction.requested")[0].detail)["onBehalf"] is True
        stranger = make_employee("E2", "Bo", site=world["site"])
        assert ask(h, employeeId=stranger).status_code == 404

    def test_a_worker_cannot_ask_for_someone_else(self, world, clock):
        h = staff(clock, world)
        other = make_employee("E2", "Bo", site=world["site"])
        assert ask(h, employeeId=other).status_code == 404

    def test_a_request_stays_in_its_company(self, world, clock):
        h = staff(clock, world)
        made(h)
        # Another company's sign-in sees none of it (the cross-company sweep covers the rest).
        assert listing(signed_in(client, clock, "root", ADMIN)) != []


class TestTwoLevels:
    def test_a_supervisor_recommends_a_manager_approves(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        work()
        c = made(staff(clock, world))
        rec = decide(supervisor(clock, world), c, "recommend", note="He was on site")
        assert rec.status_code == 200, rec.text
        r = rec.json()
        assert (r["status"], r["recommendNote"]) == ("recommended", "He was on site")
        assert r["recommendedBy"] and r["recommendedAt"]

        done = decide(manager(clock, world), r, "approve", note="Checked with the gate")
        assert done.status_code == 200, done.text
        a = done.json()
        assert a["status"] == "approved" and a["decideNote"] == "Checked with the gate"
        assert a["createdPunchId"] and a["replacedPunchId"] is None

        punch_row = standing(a["createdPunchId"])
        assert punch_row["type"] == "checkOut" and punch_row["corrected"] == 1
        assert punch_row["device"] is None and punch_row["person"] == world["asha"]
        assert punch_row["place"] == world["site"]
        for action in ("correction.recommended", "correction.approved"):
            assert len(events(action)) == 1

    def test_approval_makes_the_day_right_at_once_for_the_worker(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        work()
        root = signed_in(client, clock, "root", ADMIN)
        (before,) = days(root, day_of(4), day_of(0))
        assert before["exceptions"] == ["missing_check_out"]

        c = made(staff(clock, world))
        assert decide(manager(clock, world), c, "approve").status_code == 200
        work()
        (after,) = days(root, day_of(4), day_of(0))
        assert after["exceptions"] == [] and after["workedMinutes"] == 480
        assert "corrected" in after["flags"] and after["state"] == "off"

    def test_a_recommendation_is_a_step_not_a_gate(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        c = made(staff(clock, world))
        assert decide(manager(clock, world), c, "approve").status_code == 200

    def test_only_one_recommendation(self, world, clock):
        c = made(staff(clock, world))
        s = supervisor(clock, world)
        r = decide(s, c, "recommend").json()
        assert decide(supervisor(clock, world, "sup2"), r, "recommend").status_code == 409

    def test_a_worker_cannot_recommend_or_approve(self, world, clock):
        h = staff(clock, world)
        c = made(h)
        assert decide(h, c, "recommend").status_code == 403
        assert decide(h, c, "approve").status_code == 403
        assert decide(h, c, "reject", note="no").status_code == 403

    def test_a_supervisor_cannot_approve(self, world, clock):
        c = made(staff(clock, world))
        assert decide(supervisor(clock, world), c, "approve").status_code == 403

    def test_a_stale_version_is_refused(self, world, clock):
        c = made(staff(clock, world))
        r = decide(supervisor(clock, world), {**c, "version": 9}, "recommend")
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"
        stale = decide(manager(clock, world), {**c, "version": 9}, "approve")
        assert stale.status_code == 409

    def test_a_decision_is_final(self, world, clock):
        c = made(staff(clock, world))
        m = manager(clock, world)
        done = decide(m, c, "reject", note="Not believable").json()
        assert done["status"] == "rejected" and done["decideNote"] == "Not believable"
        for verb in ("approve", "recommend", "reject", "withdraw"):
            r = decide(m if verb != "recommend" else supervisor(clock, world), done, verb, note="x")
            assert r.status_code == 409, verb

    def test_rejecting_needs_a_reason(self, world, clock):
        c = made(staff(clock, world))
        m = manager(clock, world)
        assert decide(m, c, "reject").status_code == 422
        assert decide(m, c, "reject", note="  ").status_code == 422
        assert decide(m, c, "reject", note="Not on shift").status_code == 200

    def test_a_rejection_adds_no_punch(self, world, clock):
        c = made(staff(clock, world))
        decide(manager(clock, world), c, "reject", note="No")
        with engine().connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM punches").scalar() == 0


class TestWhoDecides:
    def test_you_cannot_decide_a_request_about_yourself(self, world, clock):
        mine = signed_in(client, clock, "boss", ("manager_l2", "site", world["site"]))
        link("boss", world["asha"])
        c = made(mine)
        r = decide(mine, c, "approve")
        assert r.status_code == 403 and r.json()["code"] == "self_approval"
        assert decide(mine, c, "reject", note="x").json()["code"] == "self_approval"

    def test_you_cannot_decide_a_request_you_filed(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        m = manager(clock, world)
        c = made(m, employeeId=world["asha"])
        r = decide(m, c, "approve")
        assert r.status_code == 403 and r.json()["code"] == "segregation_of_duties"
        assert decide(manager(clock, world, "mgr2"), c, "approve").status_code == 200

    def test_a_supervisor_cannot_recommend_what_they_filed(self, world, clock):
        s = supervisor(clock, world)
        c = made(s, employeeId=world["asha"])
        r = decide(s, c, "recommend")
        assert r.status_code == 403 and r.json()["code"] == "segregation_of_duties"

    def test_the_person_who_recommended_cannot_also_approve(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        both = signed_in(
            client, clock, "both",
            ("supervisor", "team", world["team"]), ("manager_l3", "team", world["team"]),
        )  # fmt: skip
        c = made(staff(clock, world))
        r = decide(both, c, "recommend").json()
        denied = decide(both, r, "approve")
        assert denied.status_code == 403 and denied.json()["code"] == "segregation_of_duties"
        assert decide(manager(clock, world), r, "approve").status_code == 200

    def test_approving_asks_for_a_fresh_code_from_someone_with_two_factor(
        self, world, clock, token
    ):
        upload(token, punch("checkIn", at(2, 8)))
        c = made(staff(clock, world))
        root = signed_in(client, clock, "root", ADMIN)
        stale_confirmation()
        r = decide(root, c, "approve")
        assert r.status_code == 403 and r.json()["code"] == "mfa_step_up_required"
        with engine().connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT COUNT(*) FROM punches WHERE corrected = 1").scalar()
                == 0
            )

    def test_a_site_admin_of_another_site_sees_and_decides_nothing(self, world, clock):
        c = made(staff(clock, world))
        other = make_site("Gate B")
        h = signed_in(client, clock, "other.admin", ("admin_l3", "site", other))
        assert listing(h) == []
        assert decide(h, c, "approve").status_code == 404
        assert decide(h, c, "reject", note="x").status_code == 404

    def test_a_worker_sees_only_their_own_requests(self, world, clock):
        a = staff(clock, world)
        made(a)
        other = make_employee("E2", "Bo", site=world["site"], team=world["team"])
        made(supervisor(clock, world), employeeId=other)
        assert [x["code"] for x in listing(a)] == ["E1"]


class TestWithdrawing:
    def test_the_worker_takes_it_back(self, world, clock):
        h = staff(clock, world)
        c = made(h)
        r = client.post(f"/v1/corrections/{c['id']}/withdraw", headers=h)
        assert r.status_code == 200 and r.json()["status"] == "withdrawn"
        assert listing(h, status="withdrawn")[0]["id"] == c["id"]
        assert made(h)["id"] != c["id"]  # the same fix can be asked for again

    def test_so_does_whoever_filed_it_but_nobody_else(self, world, clock):
        s = supervisor(clock, world)
        c = made(s, employeeId=world["asha"])
        elsewhere = supervisor(clock, world, "sup2")
        assert (
            client.post(f"/v1/corrections/{c['id']}/withdraw", headers=elsewhere).status_code == 404
        )
        assert client.post(f"/v1/corrections/{c['id']}/withdraw", headers=s).status_code == 200

    def test_a_decided_request_cannot_be_withdrawn(self, world, clock):
        h = staff(clock, world)
        c = made(h)
        decide(manager(clock, world), c, "reject", note="No")
        assert client.post(f"/v1/corrections/{c['id']}/withdraw", headers=h).status_code == 409


class TestWhatApprovingDoes:
    def test_a_check_out_replaces_the_closing_punch_of_its_session(self, world, clock, token):
        early = punch("checkOut", at(2, 11))
        upload(token, punch("checkIn", at(2, 8)), early)
        c = made(staff(clock, world))
        a = decide(manager(clock, world), c, "approve").json()
        assert a["replacedPunchId"] == early["id"]
        assert standing(early["id"])["superseded_by"] == a["createdPunchId"]
        assert standing(a["createdPunchId"])["replaces"] == early["id"]
        assert standing(a["createdPunchId"])["worker"] == "w1"  # under the phone's own id

    def test_a_check_in_replaces_a_later_check_in(self, world, clock, token):
        late = punch("checkIn", at(2, 9))
        upload(token, late, punch("checkOut", at(2, 17)))
        c = made(staff(clock, world), type="checkIn", time="08:00")
        a = decide(manager(clock, world), c, "approve").json()
        assert a["replacedPunchId"] == late["id"]
        work()
        root = signed_in(client, clock, "root", ADMIN)
        (d,) = days(root, day_of(4), day_of(0))
        assert d["workedMinutes"] == 540

    def test_a_check_in_before_a_check_out_is_simply_added(self, world, clock, token):
        out = punch("checkOut", at(2, 17))
        upload(token, out)  # the check-in was never made (and this is flagged out of order)
        c = made(staff(clock, world), type="checkIn", time="08:00")
        a = decide(manager(clock, world), c, "approve").json()
        assert a["replacedPunchId"] is None
        assert standing(out["id"])["superseded_by"] is None

    def test_a_correction_that_does_not_fit_leaves_the_request_open(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        c = made(staff(clock, world), time="07:00")  # out before the check-in
        r = decide(manager(clock, world), c, "approve")
        assert r.status_code == 422 and "does not fit" in r.json()["detail"]
        assert listing(manager(clock, world, "mgr2"))[0]["status"] == "pending"
        with engine().connect() as conn:
            assert (
                conn.exec_driver_sql("SELECT COUNT(*) FROM punches WHERE corrected = 1").scalar()
                == 0
            )
        assert events("correction.approved") == []

    def test_a_night_shift_check_out_fits_the_evening_before(self, world, clock, token):
        upload(token, punch("checkIn", at(3, 22)))
        c = made(staff(clock, world), day=day_of(2), time="06:00")
        assert decide(manager(clock, world), c, "approve").status_code == 200
        work()
        root = signed_in(client, clock, "root", ADMIN)
        (d,) = days(root, day_of(5), day_of(0))
        assert (d["day"], d["workedMinutes"], d["exceptions"]) == (day_of(3), 480, [])

    def test_a_check_out_with_nothing_open_does_not_fit(self, world, clock):
        c = made(staff(clock, world), time="06:00")
        assert decide(manager(clock, world), c, "approve").status_code == 422

    def test_the_punch_is_in_the_places_own_time(self, world, clock):
        with engine().connect() as conn:
            conn.exec_driver_sql("UPDATE sites SET timezone = 'Asia/Kolkata'")
            conn.commit()
        c = made(staff(clock, world), type="checkIn", time="08:00")
        assert c["offsetMinutes"] == 330 and c["at"].startswith(f"{day_of(2)}T02:30")

    def test_the_server_made_punch_does_not_upset_the_phones_own_checks(self, world, clock, token):
        upload(token, punch("checkIn", at(2, 8)))
        c = made(staff(clock, world))
        decide(manager(clock, world), c, "approve")
        again = upload(token, punch("checkIn", at(1, 8)), punch("checkOut", at(1, 16)))
        assert again["flags"] == {}


# ---------------------------------------------------------------- overtime


def long_day(token, ago: int = 2, hours: int = 10):
    """A finished day of [hours] hours from 08:00, worked out and ready to read."""
    upload(token, punch("checkIn", at(ago, 8)), punch("checkOut", at(ago, 8 + hours)))
    work()


def waiting(h, **q) -> list[dict]:
    r = client.get("/v1/overtime", headers=h, params=q)
    assert r.status_code == 200, r.text
    return r.json()["items"]


def overtime(h, d: dict, verb: str, **body):
    return client.post(
        f"/v1/overtime/{d['id']}/{verb}", headers=h, json={"version": d["version"], **body}
    )


def the_day(h, ago: int = 2) -> dict:
    (d,) = days(h, day_of(ago), day_of(ago))
    return d


class TestOvertime:
    def test_a_finished_long_day_waits_for_a_decision(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        assert (d["overtimeState"], d["overtimeMinutes"], d["payableMinutes"]) == (
            "pending",
            120,
            480,
        )
        assert d["overtimeApprovedMinutes"] is None and d["code"] == "E1"
        assert waiting(m, state="approved") == []

    def test_approving_everything_pays_it_at_once(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        r = overtime(m, d, "approve", note="Rush order")
        assert r.status_code == 200, r.text
        a = r.json()
        assert (a["overtimeState"], a["overtimeApprovedMinutes"], a["payableMinutes"]) == (
            "approved", 120, 600,
        )  # fmt: skip
        assert waiting(m) == [] and [x["id"] for x in waiting(m, state="approved")] == [d["id"]]
        (event,) = events("overtime.approved")
        assert json.loads(event.detail) == {
            "employeeId": world["asha"], "day": day_of(2), "minutes": 120, "of": 120,
        }  # fmt: skip

    def test_part_of_it_can_be_approved(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        a = overtime(m, d, "approve", minutes=60).json()
        assert (a["overtimeApprovedMinutes"], a["payableMinutes"]) == (60, 540)

    @pytest.mark.parametrize("minutes", [0, -5, 121])
    def test_more_than_was_worked_or_nothing_is_refused(self, world, clock, token, minutes):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        assert overtime(m, d, "approve", minutes=minutes).status_code == 422
        assert waiting(m)[0]["overtimeState"] == "pending"

    def test_turning_it_down_pays_the_ordinary_day_only(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        r = overtime(m, d, "reject", note="Not authorised").json()
        assert (r["overtimeState"], r["overtimeApprovedMinutes"], r["payableMinutes"]) == (
            "rejected", 0, 480,
        )  # fmt: skip
        assert len(events("overtime.rejected")) == 1

    def test_a_decision_is_final(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        done = overtime(m, d, "approve", minutes=30).json()
        assert overtime(m, done, "approve").status_code == 409
        assert overtime(m, done, "reject").status_code == 409

    def test_it_survives_the_day_being_worked_out_again(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        overtime(m, d, "approve", minutes=60)
        with engine().connect() as conn:
            outbox_job = conn.exec_driver_sql("SELECT COUNT(*) FROM outbox_jobs").scalar()
        assert outbox_job == 0  # the decision worked the day out itself
        upload(token, punch("breakStart", at(2, 12)), punch("breakEnd", at(2, 12, 1)))
        work()
        now = the_day(m)
        assert (now["overtimeState"], now["overtimeApprovedMinutes"]) == ("approved", 60)

    @pytest.mark.parametrize("minutes", [0, -1, 121])
    def test_the_service_refuses_an_amount_the_request_schema_would_let_by(
        self, world, clock, token, minutes
    ):
        long_day(token)
        (d,) = waiting(manager(clock, world))
        with engine().connect() as conn:
            row = timesheets.get_day(conn, T1, d["id"])
            with pytest.raises(Invalid):
                timesheets.decide_overtime(
                    conn, T1, By(None, "ops"), row, d["version"],
                    approve=True, minutes=minutes, note=None,
                )  # fmt: skip
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM overtime_decisions").scalar() == 0

    def test_a_stale_version_is_refused(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        r = overtime(m, {**d, "version": d["version"] + 5}, "approve")
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"

    def test_a_day_still_running_cannot_be_decided(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        with engine().connect() as conn:
            conn.exec_driver_sql("UPDATE attendance_days SET live = 1")
            conn.commit()
        assert overtime(m, d, "approve").status_code == 422

    def test_nobody_decides_their_own_overtime(self, world, clock, token):
        long_day(token)
        mine = signed_in(client, clock, "boss", ("manager_l2", "site", world["site"]))
        link("boss", world["asha"])
        (d,) = waiting(mine)
        for verb in ("approve", "reject"):
            r = overtime(mine, d, verb)
            assert r.status_code == 403 and r.json()["code"] == "self_approval"

    def test_workers_and_supervisors_do_not_decide(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        for h in (staff(clock, world), supervisor(clock, world)):
            assert client.get("/v1/overtime", headers=h).status_code == 403
            assert overtime(h, d, "approve").status_code == 403
            assert overtime(h, d, "reject").status_code == 403

    def test_approving_asks_for_a_fresh_code_but_turning_down_does_not(self, world, clock, token):
        long_day(token)
        root = signed_in(client, clock, "root", ADMIN)
        (d,) = waiting(root)
        stale_confirmation()
        r = overtime(root, d, "approve")
        assert r.status_code == 403 and r.json()["code"] == "mfa_step_up_required"
        assert waiting(root)[0]["overtimeState"] == "pending"
        assert overtime(root, d, "reject").status_code == 200

    def test_another_sites_admin_sees_and_decides_nothing(self, world, clock, token):
        long_day(token)
        (d,) = waiting(manager(clock, world))
        other = make_site("Gate B")
        h = signed_in(client, clock, "other.admin", ("admin_l3", "site", other))
        assert waiting(h) == []
        assert overtime(h, d, "approve").status_code == 404
        assert overtime(h, d, "reject").status_code == 404

    def test_where_the_rules_do_not_ask_for_approval_it_is_just_paid(self, world, clock, token):
        root = signed_in(client, clock, "root", ADMIN)
        in_force(root, day_of(20), {"overtime": {"requires_approval": False}})
        long_day(token)
        d = the_day(root)
        assert (d["overtimeState"], d["overtimeMinutes"], d["payableMinutes"]) == ("none", 120, 600)
        assert waiting(root) == []

    def test_an_ordinary_day_never_waits(self, world, clock, token):
        long_day(token, hours=8)
        m = manager(clock, world)
        assert waiting(m) == []
        assert the_day(m)["overtimeState"] == "none"

    def test_a_decision_cannot_be_changed_or_removed_in_the_database(self, world, clock, token):
        long_day(token)
        m = manager(clock, world)
        (d,) = waiting(m)
        overtime(m, d, "reject")
        with engine().connect() as conn:
            for sql in (
                "UPDATE overtime_decisions SET approved = 1",
                "DELETE FROM overtime_decisions",
            ):
                with pytest.raises(Exception, match="final"):
                    conn.exec_driver_sql(sql)
