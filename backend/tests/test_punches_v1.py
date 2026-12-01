"""Punches v1: who and where come from the company's roster, a phone that belongs
to one person speaks only for them, the phone's own findings become flags, and a
week of offline punches arrives once, in order, however it is sent."""

import random
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.actor import OPERATOR
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.employees import service as employees
from app.modules.org import service as org
from tests.helpers import make_employee, make_site, make_user, pair_code
from tests.test_punches import SITE, _punch, _send, _today, _token

client = TestClient(app)
AUTH = "Authorization"


def _zone(site: str, lat=SITE["siteLat"], lng=SITE["siteLng"], radius=100.0) -> None:
    with engine().connect() as conn:
        org.add_geofence(
            conn, T1, OPERATOR, site, name="Gate", lat=lat, lng=lng, radius_m=radius,
            max_accuracy_m=None,
        )  # fmt: skip


@pytest.fixture
def site():
    s = make_site("Gate A")
    _zone(s)
    return s


@pytest.fixture
def asha(site):
    return make_employee("E1", "Asha", site=site)


def _stored(punch_id: str) -> dict:
    with engine().connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT person_id, place_id, flags, rooted, mock_location, match_margin, tenant_id"
            " FROM punches WHERE id = ?",
            (punch_id,),
        ).first()
    assert row is not None, "the punch was not stored"
    keys = ("person", "place", "flags", "rooted", "mock", "margin", "tenant")
    return dict(zip(keys, row, strict=True))


def _one(token: str, **over) -> tuple[dict, dict, dict]:
    p = _punch("checkIn", _today(7), **over)
    r = _send(token, [p])
    assert r.status_code == 200, r.text
    return p, r.json(), (_stored(p["id"]) if r.json()["accepted"] else {})


class TestWhoAndWhere:
    def test_a_known_person_at_a_known_place_carries_no_flags(self, asha, site):
        p, answer, stored = _one(_token())
        assert answer["flags"] == {}
        assert stored["person"] == asha and stored["place"] == site and stored["tenant"] == T1

    def test_the_code_is_matched_ignoring_case_and_spaces_and_the_id_works_too(self, asha):
        for ref in ("e1", " E1 ", asha):
            p, _, stored = _one(_token(), employeeId=ref)
            assert stored["person"] == asha, ref

    def test_an_unknown_person_is_kept_and_flagged(self, asha):
        p, answer, stored = _one(_token(), employeeId="NOBODY")
        assert answer["flags"][p["id"]] == ["unknown_employee"]
        assert stored["person"] is None

    def test_a_blank_employee_number_is_unknown_not_a_crash(self, asha):
        p, answer, stored = _one(_token(), employeeId="")
        assert "unknown_employee" in answer["flags"][p["id"]] and stored["person"] is None

    def test_someone_who_has_left_is_flagged(self, asha):
        with engine().connect() as conn:
            employees.deactivate(conn, T1, OPERATOR, asha, None)
        p, answer, stored = _one(_token())
        assert answer["flags"][p["id"]] == ["inactive_employee"]
        assert stored["person"] == asha

    def test_the_phones_own_site_id_is_used_when_the_company_has_it(self, asha, site):
        p, answer, stored = _one(_token(), siteId=site, lat=0.0, lng=0.0, distance=0.0, auto=True)
        assert stored["place"] == site

    def test_a_punch_at_no_site_of_the_company_is_flagged(self, asha):
        p, answer, stored = _one(_token(), lat=10.0, lng=10.0, distance=0.0, auto=True)
        assert "unknown_site" in answer["flags"][p["id"]] and stored["place"] is None

    def test_an_archived_site_is_not_matched_by_position(self, asha, site):
        with engine().connect() as conn:
            org.archive_site(conn, T1, OPERATOR, site)
        p, answer, stored = _one(_token())
        assert "unknown_site" in answer["flags"][p["id"]] and stored["place"] is None

    def test_the_nearest_zone_wins_where_two_overlap(self, asha, site):
        other = make_site("Gate B")
        _zone(other, lat=SITE["siteLat"] + 0.00027, radius=200.0)  # ~30 m north: nearer the punch
        _, _, stored = _one(_token())
        assert stored["place"] == other

    def test_another_companys_person_and_site_are_not_ours(self, asha):
        with engine().begin() as conn:
            conn.exec_driver_sql(
                "INSERT INTO tenants (id, name, created_at, locale, version)"
                " VALUES ('t2', 'Other', 'x', 'en', 1)"
            )
        with engine().connect() as conn:
            employees.create(
                conn, "t2", OPERATOR, code="T2E", name="Theirs", type_="employee", agency_id=None,
                department_id=None, team_id=None, home_site_id=None, phone=None, joined_on=None,
            )  # fmt: skip
        p, answer, stored = _one(_token(), employeeId="T2E")
        assert "unknown_employee" in answer["flags"][p["id"]] and stored["person"] is None


def _own_phone(user: str) -> str:
    """A phone paired and bound to [user]'s account; returns its token."""
    from app.modules.devices import service as devices

    r = client.post(
        "/v1/devices/pair",
        json={"code": pair_code(), "deviceName": "Own", "platform": "ios"},
    ).json()
    with engine().connect() as conn:
        devices.bind(conn, T1, OPERATOR, r["deviceId"], user)
    return r["token"]


class TestBoundPhones:
    def test_a_bound_phone_speaks_for_its_owner_whatever_it_names(self, asha):
        user = make_user("asha.u", ("staff", "tenant", None))
        with engine().connect() as conn:
            employees.update(conn, T1, OPERATOR, asha, {"user_id": user}, None)
        token = _own_phone(user)
        for n, ref in enumerate(("E1", "", "who-knows")):
            # A separate worker each time, so the days don't clash with each other.
            p, answer, stored = _one(token, employeeId=ref, workerId=f"w{n}")
            assert stored["person"] == asha, ref
            assert answer["flags"] == {}, ref

    def test_a_bound_phone_refuses_a_punch_for_someone_else(self, asha):
        user = make_user("asha.u", ("staff", "tenant", None))
        with engine().connect() as conn:
            employees.update(conn, T1, OPERATOR, asha, {"user_id": user}, None)
        make_employee("E2", "Ben")
        token = _own_phone(user)
        p = _punch("checkIn", _today(7), employeeId="E2")
        answer = _send(token, [p]).json()
        assert answer["accepted"] == []
        assert [(r["id"], r["reason"]) for r in answer["rejected"]] == [(p["id"], "wrong_person")]
        with engine().connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM punches").scalar() == 0

    def test_a_bound_phone_whose_owner_has_no_employee_record_stores_nothing(self, asha):
        user = make_user("admin.u", ("staff", "tenant", None))  # no employee linked
        token = _own_phone(user)
        p = _punch("checkIn", _today(7))
        answer = _send(token, [p]).json()
        assert [r["reason"] for r in answer["rejected"]] == ["no_employee_record"]

    def test_a_refusal_does_not_stop_the_rest_of_the_batch(self, asha):
        user = make_user("asha.u", ("staff", "tenant", None))
        with engine().connect() as conn:
            employees.update(conn, T1, OPERATOR, asha, {"user_id": user}, None)
        make_employee("E2", "Ben")
        token = _own_phone(user)
        bad = _punch("checkIn", _today(7), employeeId="E2")
        good = _punch("checkIn", _today(8), employeeId="E1")
        answer = _send(token, [bad, good]).json()
        assert answer["accepted"] == [good["id"]]
        assert [r["id"] for r in answer["rejected"]] == [bad["id"]]

    def test_an_unbound_gate_phone_may_punch_anyone_on_the_roster(self, asha):
        ben = make_employee("E2", "Ben")
        token = _token("Gate")
        _, _, a = _one(token, employeeId="E1")
        _, _, b = _one(token, employeeId="E2")
        assert (a["person"], b["person"]) == (asha, ben)


class TestWhatThePhoneReports:
    @pytest.mark.parametrize(
        ("over", "flag"),
        [
            ({"rooted": True}, "rooted_device"),
            ({"mockLocation": True}, "mock_location"),
            ({"matchMargin": 0.07}, "low_match_margin"),
            ({"matchMargin": 0.0999}, "low_match_margin"),
        ],
    )
    def test_each_report_becomes_a_flag(self, asha, over, flag):
        p, answer, stored = _one(_token(), **over)
        assert answer["flags"][p["id"]] == [flag]

    @pytest.mark.parametrize("over", [{}, {"matchMargin": 0.10}, {"matchMargin": 0.4}])
    def test_nothing_reported_or_a_comfortable_margin_is_no_flag(self, asha, over):
        p, answer, stored = _one(_token(), **over)
        assert answer["flags"] == {}

    def test_what_was_reported_is_kept(self, asha):
        _, _, stored = _one(_token(), rooted=True, mockLocation=True, matchMargin=0.08)
        assert (stored["rooted"], stored["mock"], stored["margin"]) == (1, 1, 0.08)

    def test_all_of_them_together(self, asha):
        p, answer, _ = _one(_token(), rooted=True, mockLocation=True, matchMargin=0.01)
        assert answer["flags"][p["id"]] == ["rooted_device", "mock_location", "low_match_margin"]

    @pytest.mark.parametrize(
        "over", [{"rooted": 1}, {"mockLocation": "yes"}, {"matchMargin": -0.1}, {"matchMargin": 5}]
    )
    def test_nonsense_is_refused_whole(self, asha, over):
        assert _send(_token(), [_punch("checkIn", _today(7), **over)]).status_code == 422


def _week(days: int = 7, start_hour: int = 7) -> list[dict]:
    """In, break, break end, out: each day for [days] days ending yesterday."""
    out = []
    for back in range(days, 0, -1):
        for kind, hour in (("checkIn", 7), ("breakStart", 12), ("breakEnd", 13), ("checkOut", 16)):
            when = _today(hour) - timedelta(days=back - 1)
            out.append(_punch(kind, when))
    return out


class TestAWeekOffline:
    def test_a_week_sent_in_pieces_in_any_order_arrives_once_and_in_order(self, asha):
        token = _token()
        punches = _week(7)
        shuffled = punches[:]
        random.Random(11).shuffle(shuffled)  # noqa: S311 - a test shuffle
        seen = set()
        for i in range(0, len(shuffled), 9):
            r = _send(token, shuffled[i : i + 9]).json()
            assert r["rejected"] == [] and r["duplicates"] == []
            seen |= set(r["accepted"])
        assert seen == {p["id"] for p in punches}
        with engine().connect() as conn:
            rows = conn.exec_driver_sql(
                "SELECT id, type, local_day, flags FROM punches ORDER BY at_utc"
            ).fetchall()
        assert [r[0] for r in rows] == [p["id"] for p in punches], "kept in the order they happened"
        assert len({r[2] for r in rows}) == 7
        # Old punches are not wrong just because they are old, and each day is read
        # whole once all its pieces are in, however they arrived.
        assert {r[3] for r in rows} == {""}

    def test_sending_the_whole_week_again_changes_nothing(self, asha):
        token = _token()
        punches = _week(7)
        first = _send(token, punches).json()
        again = _send(token, punches).json()
        assert len(first["accepted"]) == 28 and again["accepted"] == []
        assert sorted(again["duplicates"]) == sorted(p["id"] for p in punches)
        with engine().connect() as conn:
            assert conn.exec_driver_sql("SELECT COUNT(*) FROM punches").scalar() == 28

    def test_a_resend_overlapping_a_new_piece_is_split_correctly(self, asha):
        token = _token()
        punches = _week(2)
        _send(token, punches[:5])
        r = _send(token, punches[3:]).json()
        assert sorted(r["duplicates"]) == sorted(p["id"] for p in punches[3:5])
        assert sorted(r["accepted"]) == sorted(p["id"] for p in punches[5:])

    def test_the_same_id_with_different_content_is_refused_not_overwritten(self, asha):
        token = _token()
        p = _punch("checkIn", _today(7))
        _send(token, [p])
        changed = dict(p, type="checkOut")
        r = _send(token, [changed]).json()
        assert [x["reason"] for x in r["rejected"]] == ["conflict"]
        assert _stored(p["id"])["flags"] == ""

    def test_a_full_batch_is_accepted_and_one_more_is_not(self, asha):
        token = _token()
        many = [
            _punch("checkIn", _today(7) + timedelta(seconds=i), workerId=f"w{i}")
            for i in range(500)
        ]
        r = _send(token, many)
        assert r.status_code == 200 and len(r.json()["accepted"]) == 500
        extra = _punch("checkIn", _today(8), id=str(uuid.uuid4()))
        assert _send(token, many + [extra]).status_code == 422

    def test_a_week_old_punch_on_a_clock_that_was_wrong_is_flagged_but_kept(self, asha):
        p = _punch("checkIn", _today(7) - timedelta(days=6))
        r = _send(_token(), [p], sent_at=datetime.now(UTC) - timedelta(hours=3)).json()
        assert r["accepted"] == [p["id"]] and "clock_skew" in r["flags"][p["id"]]

    def test_the_open_session_question_sees_a_synced_day(self, asha):
        token = _token()
        _send(token, [_punch("checkIn", _today(7), via="gate")])
        day = (_today(7) + timedelta(hours=4)).date().isoformat()
        r = client.get(
            "/v1/devices/me/open-session",
            params={"workerId": "w1", "day": day},
            headers={AUTH: f"Bearer {token}"},
        )
        assert r.json() == {"open": True, "onThisPhone": True}
