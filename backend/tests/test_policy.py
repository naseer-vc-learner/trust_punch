"""Attendance rules over the API: drafting, publishing from a day, who may do
what, which rules apply to a person, and trying a draft on past days."""

import json
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
import sqlalchemy as sa
from fastapi.testclient import TestClient

from app.core.actor import OPERATOR
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.core.ids import new_id
from app.main import app
from app.modules.audit import service as audit
from app.modules.org import service as org
from app.modules.policy import repo, service
from app.modules.policy.rules import Rules
from app.modules.shifts import repo as shifts_repo
from tests.helpers import (
    make_employee,
    make_region,
    make_site,
    make_user,
    sign_in,
    signed_in,
)
from tests.test_punches import _punch, _send, _token
from tests.test_shifts import make_template

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)
BREAK = {"breaks": [{"after_worked_minutes": 360, "deduct_minutes": 30}]}


def day(offset: int = 0, zone: str = "Asia/Dubai") -> str:
    return (datetime.now(ZoneInfo(zone)).date() + timedelta(days=offset)).isoformat()


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


@pytest.fixture
def places():
    north, south = make_region("North"), make_region("South")
    return {
        "north": north,
        "south": south,
        "a": make_site("A", north),
        "b": make_site("B", south),
    }


def create(h, **body):
    return client.post("/v1/policies", headers=h, json={"name": "Rules", **body})


def made(h, **body) -> dict:
    r = create(h, **body)
    assert r.status_code == 201, r.text
    return r.json()


def publish(h, policy: dict, start: str | None = None, version: int | None = None):
    return client.post(
        f"/v1/policies/{policy['id']}/publish",
        headers=h,
        json={"effectiveFrom": start or day(), "version": version or policy["version"]},
    )


def in_force(h, start: str, rules: dict | None = None, **place) -> dict:
    """A published rule set that started on [start], even in the past (the API
    cannot publish backwards, so the test writes the version itself)."""
    policy = made(h, **place)
    with engine().connect() as conn:
        repo.insert_version(
            conn,
            {
                "id": new_id(),
                "tenant_id": T1,
                "policy_id": policy["id"],
                "number": 1,
                "rules": json.dumps(Rules.model_validate(rules or {}).model_dump()),
                "effective_from": start,
                "published_at": datetime.now(UTC).isoformat(),
                "published_by": None,
            },
        )
        conn.commit()
    return policy


def stale_confirmation() -> None:
    """Every session last confirmed its two-factor code eleven minutes ago."""
    old = (datetime.now(UTC) - timedelta(minutes=11)).isoformat()
    with engine().connect() as conn:
        conn.exec_driver_sql("UPDATE sessions SET mfa_verified_at = ?", (old,))
        conn.commit()


def events(action: str) -> list:
    with engine().connect() as conn:
        return [e for e in audit.list_events(conn, T1, limit=300).items if e.action == action]


class TestDrafting:
    def test_a_new_rule_set_is_a_draft_with_the_defaults(self, root):
        r = create(root)
        assert r.status_code == 201, r.text
        body = r.json()
        assert r.headers["Location"] == f"/v1/policies/{body['id']}"
        assert body["published"] == [] and body["regionId"] is None and body["siteId"] is None
        assert body["draft"] == Rules().model_dump()
        assert len(events("policy.created")) == 1

    def test_one_rule_set_per_place(self, root, places):
        made(root)
        made(root, regionId=places["north"])
        made(root, siteId=places["a"])
        for place in ({}, {"regionId": places["north"]}, {"siteId": places["a"]}):
            assert create(root, **place).status_code == 409

    @pytest.mark.parametrize(
        "body",
        [
            {"siteId": "nowhere"},
            {"regionId": "nowhere"},
            {"rules": {"grace_minutes": -1}},
            {"rules": {"surprise": True}},
            {"name": ""},
            {"extra": 1},
        ],
    )
    def test_nonsense_is_refused(self, root, body):
        assert create(root, **body).status_code == 422

    def test_a_region_and_a_site_at_once_is_refused(self, root, places):
        assert create(root, regionId=places["north"], siteId=places["a"]).status_code == 422

    def test_changing_the_draft(self, root):
        policy = made(root)
        url = f"/v1/policies/{policy['id']}"
        changed = client.patch(url, headers=root, json={"rules": BREAK, "version": 1})
        assert changed.status_code == 200, changed.text
        assert changed.json()["draft"]["breaks"][0]["deduct_minutes"] == 30
        assert changed.json()["version"] == 2
        stale = client.patch(url, headers=root, json={"name": "Other", "version": 1})
        assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"
        same = client.patch(url, headers=root, json={"rules": BREAK, "version": 2})
        assert same.json()["version"] == 2
        assert len(events("policy.drafted")) == 1

    def test_the_list_pages_by_name(self, root, places):
        for name, place in [("b", {}), ("a", {"siteId": places["a"]})]:
            made(root, name=name, **place)
        first = client.get("/v1/policies?limit=1", headers=root).json()
        rest = client.get(f"/v1/policies?limit=1&cursor={first['nextCursor']}", headers=root).json()
        assert [p["name"] for p in first["items"] + rest["items"]] == ["a", "b"]
        assert rest["nextCursor"] is None


class TestPublishing:
    def test_publishing_freezes_the_draft_as_a_version(self, root):
        policy = made(root, rules=BREAK)
        r = publish(root, policy)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["draft"] is None and body["version"] == 2
        [version] = body["published"]
        assert version["number"] == 1 and version["effectiveFrom"] == day()
        assert version["rules"]["breaks"][0]["after_worked_minutes"] == 360
        assert version["publishedBy"]
        [event] = events("policy.published")
        assert event.object_id == policy["id"]

    def test_there_must_be_a_draft(self, root):
        policy = publish(root, made(root)).json()
        again = publish(root, policy)
        assert again.status_code == 409 and "no draft" in again.json()["detail"]

    def test_only_the_draft_that_was_read(self, root):
        policy = made(root)
        client.patch(f"/v1/policies/{policy['id']}", headers=root, json={"rules": BREAK})
        r = publish(root, policy)  # still holding version 1
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"
        now = client.get(f"/v1/policies/{policy['id']}", headers=root).json()
        assert now["published"] == [] and now["draft"] is not None

    def test_never_into_the_past(self, root):
        policy = made(root)
        assert publish(root, policy, day(-1)).status_code == 422
        assert publish(root, policy, day()).status_code == 200

    def test_today_is_the_sites_own_today(self, root):
        # Kiritimati is always a day or two ahead of Pago Pago.
        east, west = "Pacific/Kiritimati", "Pacific/Pago_Pago"
        sites = {}
        for zone in (east, west):
            with engine().connect() as conn:
                sites[zone] = org.create_site(
                    conn, T1, OPERATOR, name=zone, code=None, region_id=None, timezone=zone,
                    address=None,
                )["id"]  # fmt: skip
        late = publish(root, made(root, siteId=sites[east]), day(0, west))
        assert late.status_code == 422
        assert publish(root, made(root, siteId=sites[west]), day(0, west)).status_code == 200

    def test_a_new_version_cannot_start_before_the_last(self, root):
        policy = publish(root, made(root), day(10)).json()
        url = f"/v1/policies/{policy['id']}"
        policy = client.patch(url, headers=root, json={"rules": BREAK}).json()
        early = publish(root, policy, day(5))
        assert early.status_code == 409 and day(10) in early.json()["detail"]
        second = publish(root, policy, day(10))
        assert second.status_code == 200
        assert [v["number"] for v in second.json()["published"]] == [2, 1]

    def test_the_database_refuses_to_change_a_published_version(self, root):
        publish(root, made(root))
        for statement in ("UPDATE policy_versions SET rules = '{}'", "DELETE FROM policy_versions"):
            with engine().connect() as conn, pytest.raises(sa.exc.IntegrityError):
                conn.exec_driver_sql(statement)

    def test_publishing_asks_for_a_fresh_two_factor_code(self, root):
        policy = made(root)
        stale_confirmation()
        r = publish(root, policy)
        assert r.status_code == 403 and r.json()["code"] == "mfa_step_up_required"


class TestWhoMay:
    def test_a_site_admin_reads_what_applies_there_and_writes_nothing(self, root, clock, places):
        company = made(root, name="company")
        north = made(root, name="north", regionId=places["north"])
        a = made(root, name="a", siteId=places["a"])
        south = made(root, name="south", regionId=places["south"])
        b = made(root, name="b", siteId=places["b"])
        h = signed_in(client, clock, "siteadmin", ("admin_l3", "site", places["a"]))
        listed = {p["name"] for p in client.get("/v1/policies", headers=h).json()["items"]}
        assert listed == {"company", "north", "a"}
        for policy, status in [(company, 200), (north, 200), (a, 200), (south, 404), (b, 404)]:
            r = client.get(f"/v1/policies/{policy['id']}", headers=h)
            assert r.status_code == status, policy["name"]
        assert create(h, siteId=places["a"]).status_code == 403
        assert publish(h, a).status_code == 403

    def test_a_region_admin_writes_their_region_only(self, root, clock, places):
        company = made(root, name="company")
        other = made(root, name="b", siteId=places["b"])
        h = signed_in(client, clock, "north", ("admin_l2", "region", places["north"]))
        mine = made(h, name="north", regionId=places["north"])
        assert publish(h, mine).status_code == 200
        assert publish(h, made(h, name="a", siteId=places["a"])).status_code == 200
        assert create(h).status_code == 403
        assert create(h, regionId=places["south"]).status_code == 422
        assert create(h, siteId=places["b"]).status_code == 422
        assert publish(h, company).status_code == 403
        assert publish(h, other).status_code == 404
        assert client.get(f"/v1/policies/{other['id']}", headers=h).status_code == 404
        url = f"/v1/policies/{other['id']}"
        assert client.patch(url, headers=h, json={"name": "x"}).status_code == 404

    @pytest.mark.parametrize("role", ["staff", "supervisor", "manager_l3"])
    def test_others_do_not_read_the_rule_sets(self, clock, places, role):
        from tests.helpers import make_team

        grant = (
            (role, "tenant", None)
            if role == "staff"
            else (role, "team", make_team("T", places["a"]))
        )
        h = signed_in(client, clock, "someone", grant)
        assert client.get("/v1/policies", headers=h).status_code == 403

    def test_a_region_with_rules_cannot_be_deleted(self, root):
        region = make_region("Empty")
        made(root, regionId=region)
        r = client.delete(f"/v1/regions/{region}", headers=root)
        assert r.status_code == 409 and "rules" in r.json()["detail"]


def worker(code: str, site: str | None, clock) -> tuple[str, dict]:
    """An employee with their own account, signed in."""
    employee = make_employee(code, site=site)
    user = make_user(code.lower() + "x", ("staff", "tenant", None))
    with engine().connect() as conn:
        conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (user, employee))
        conn.commit()
    return employee, sign_in(client, clock, code.lower() + "x")


def config(h) -> dict:
    r = client.get("/v1/sync/config", headers=h)
    assert r.status_code == 200, r.text
    return r.json()


class TestWhatApplies:
    def test_the_most_specific_place_wins(self, root, clock, places):
        _, h = worker("E1", places["a"], clock)
        assert config(h)["policy"] == {
            "policyId": None,
            "scope": "default",
            "number": None,
            "effectiveFrom": None,
            "rules": Rules().model_dump(),
        }
        for scope, grace, place in [
            ("company", 1, {}),
            ("region", 2, {"regionId": places["north"]}),
            ("site", 3, {"siteId": places["a"]}),
        ]:
            policy = made(root, rules={"grace_minutes": grace}, **place)
            assert config(h)["policy"]["rules"]["grace_minutes"] != grace  # only a draft
            publish(root, policy)
            now = config(h)["policy"]
            assert (now["scope"], now["number"], now["rules"]["grace_minutes"]) == (
                scope,
                1,
                grace,
            )

    def test_another_places_rules_do_not_apply(self, root, clock, places):
        _, h = worker("E1", places["a"], clock)
        publish(root, made(root, regionId=places["south"]))
        publish(root, made(root, siteId=places["b"]))
        assert config(h)["policy"]["scope"] == "default"

    def test_a_version_to_come_is_announced(self, root, clock, places):
        _, h = worker("E1", places["a"], clock)
        policy = publish(root, made(root, rules={"grace_minutes": 1})).json()
        url = f"/v1/policies/{policy['id']}"
        policy = client.patch(url, headers=root, json={"rules": {"grace_minutes": 2}}).json()
        publish(root, policy, day(7))
        body = config(h)
        assert body["policy"]["number"] == 1
        assert (body["next"]["number"], body["next"]["effectiveFrom"]) == (2, day(7))

    def test_a_change_hidden_by_more_specific_rules_is_not_announced(self, root, clock, places):
        _, h = worker("E1", places["a"], clock)
        publish(root, made(root, siteId=places["a"]))
        publish(root, made(root), day(7))
        assert config(h)["next"] is None

    def test_the_book_judges_each_day_by_the_version_then_in_force(self, root):
        policy = publish(root, made(root, rules={"grace_minutes": 1}), day()).json()
        url = f"/v1/policies/{policy['id']}"
        policy = client.patch(url, headers=root, json={"rules": {"grace_minutes": 2}}).json()
        publish(root, policy, day(7))
        with engine().connect() as conn:
            book = service.Book(conn, T1)
        graces = [book.applied(None, None, day(n)).rules.grace_minutes for n in (-1, 0, 6, 7)]
        assert graces == [10, 1, 1, 2]

    def test_my_holidays_and_nobody_elses(self, root, clock, places):
        _, h = worker("E1", places["a"], clock)
        for name, site, offset in [
            ("everyone", None, 3),
            ("mine", places["a"], 4),
            ("theirs", places["b"], 5),
            ("long ago", None, -30),
        ]:
            body = {"day": day(offset), "name": name}
            if site:
                body["siteId"] = site
            assert client.post("/v1/holidays", headers=root, json=body).status_code == 201
        assert [h["name"] for h in config(h)["holidays"]] == ["everyone", "mine"]

    def test_without_an_employee_record_the_company_rules(self, root):
        publish(root, made(root))
        body = config(root)
        assert body["policy"]["scope"] == "company" and body["holidays"] == []

    def test_nothing_changed_is_answered_with_304(self, root):
        tag = client.get("/v1/sync/config", headers=root).headers["ETag"]
        again = client.get("/v1/sync/config", headers={**root, "If-None-Match": tag})
        assert again.status_code == 304 and again.content == b""
        publish(root, made(root))
        after = client.get("/v1/sync/config", headers={**root, "If-None-Match": tag})
        assert after.status_code == 200 and after.headers["ETag"] != tag

    def test_signed_out_gets_nothing(self):
        assert client.get("/v1/sync/config").status_code == 401


def clock_in(token: str, code: str, on: str, *times: tuple[str, str], offset: int = 240) -> list:
    """Uploads punches made at local clock times on a day."""
    punches = []
    for kind, at in times:
        local = datetime.fromisoformat(f"{on}T{at}")
        punches.append(
            _punch(
                kind,
                (local - timedelta(minutes=offset)).replace(tzinfo=UTC),
                employeeId=code,
                workerId=code,
                offsetMinutes=offset,
            )
        )
    r = _send(token, punches)
    assert r.status_code == 200 and len(r.json()["accepted"]) == len(punches), r.text
    return punches


def roster_on(employee: str, template: str, site: str, on: str, status: str = "pending") -> None:
    """A shift on a past day, which the API (rightly) will not create."""
    with engine().connect() as conn:
        shifts_repo.insert_many(
            conn,
            [
                {
                    "id": new_id(),
                    "tenant_id": T1,
                    "employee_id": employee,
                    "day": on,
                    "template_id": template,
                    "site_id": site,
                    "status": status,
                    "created_at": datetime.now(UTC).isoformat(),
                }
            ],
        )
        conn.commit()


def simulate(h, rules: dict, first: str | None = None, last: str | None = None, **place):
    body = {"rules": rules, "from": first or day(-3), "to": last or day(-3), **place}
    return client.post("/v1/policies:simulate", headers=h, json=body)


def tried(h, rules: dict, first: str | None = None, last: str | None = None, **place) -> dict:
    r = simulate(h, rules, first, last, **place)
    assert r.status_code == 200, r.text
    return r.json()


NINE_TO_FIVE = (("checkIn", "09:00"), ("checkOut", "17:00"))


class TestSimulate:
    @pytest.fixture
    def asha(self, places):
        return make_employee("E1", "Asha", site=places["a"])

    def test_shows_what_would_have_been_different_and_writes_nothing(self, root, asha):
        clock_in(_token(), "E1", day(-3), *NINE_TO_FIVE)
        body = tried(root, BREAK)
        assert (body["people"], body["daysCompared"], body["daysChanged"]) == (1, 1, 1)
        assert body["before"]["payableMinutes"] == 480
        assert body["after"]["payableMinutes"] == 450
        [change] = body["changes"]
        assert (change["code"], change["day"]) == ("E1", day(-3))
        assert change["before"]["breakDeductedMinutes"] == 0
        assert change["after"]["breakDeductedMinutes"] == 30
        assert client.get("/v1/policies", headers=root).json()["items"] == []
        assert not [e for e in events("policy.created") + events("policy.published")]

    def test_rules_that_change_nothing(self, root, asha):
        clock_in(_token(), "E1", day(-3), *NINE_TO_FIVE)
        body = tried(root, {})
        assert (body["daysCompared"], body["daysChanged"], body["changes"]) == (1, 0, [])

    def test_the_phones_clock_offset_places_the_punches(self, root, asha, places):
        t = make_template(root, places["a"], "Day", "09:00", 480)
        roster_on(asha, t, places["a"], day(-3))
        clock_in(_token(), "E1", day(-3), ("checkIn", "09:20"), ("checkOut", "17:00"), offset=-300)
        body = tried(root, {"half_day_below_minutes": 480})
        assert body["changes"][0]["before"]["lateMinutes"] == 20

    def test_the_rostered_shift_decides_lateness_with_its_own_grace(self, root, asha, places):
        t = make_template(root, places["a"], "Day", "09:00", 480, graceMinutes=15)
        roster_on(asha, t, places["a"], day(-3))
        clock_in(_token(), "E1", day(-3), ("checkIn", "09:16"), ("checkOut", "17:00"))
        body = tried(root, {"grace_minutes": 60})
        assert body["before"]["lateDays"] == body["after"]["lateDays"] == 1

    def test_two_shifts_in_a_day_run_from_the_first_start_to_the_last_end(self, root, asha, places):
        morning = make_template(root, places["a"], "Morning", "08:00", 240)
        evening = make_template(root, places["a"], "Evening", "14:00", 240)
        for t in (evening, morning):
            roster_on(asha, t, places["a"], day(-3))
        clock_in(_token(), "E1", day(-3), ("checkIn", "08:00"), ("checkOut", "17:00"))
        [change] = tried(root, BREAK)["changes"]
        assert change["before"]["lateMinutes"] == 0
        assert change["before"]["earlyLeaveMinutes"] == 60

    def test_rostered_and_never_came_is_absent_and_a_declined_shift_is_not(
        self, root, asha, places
    ):
        t = make_template(root, places["a"], "Day", "09:00", 480)
        roster_on(asha, t, places["a"], day(-3))
        roster_on(asha, t, places["a"], day(-4), status="declined")
        body = tried(root, {}, day(-4), day(-3))
        assert (body["daysCompared"], body["before"]["absentDays"]) == (1, 1)

    def test_a_replaced_punch_is_not_counted(self, root, asha):
        token = _token()
        punches = clock_in(token, "E1", day(-3), *NINE_TO_FIVE)
        fixed = _punch(  # the check-in was really at eleven
            "checkIn",
            datetime.fromisoformat(f"{day(-3)}T11:00+04:00"),
            employeeId="E1",
            workerId="E1",
            corrected=True,
            replaces=punches[0]["id"],
        )
        assert _send(token, [fixed]).status_code == 200
        assert tried(root, BREAK)["before"]["workedMinutes"] == 360

    def test_work_on_a_holiday(self, root, asha):
        client.post("/v1/holidays", headers=root, json={"day": day(-3), "name": "Eid"})
        clock_in(_token(), "E1", day(-3), *NINE_TO_FIVE)
        body = tried(root, {"off_day_work_is_overtime": True})
        assert body["after"]["overtimeMinutes"] == 480
        assert body["after"]["payableMinutes"] == 0

    def test_a_place_with_its_own_rules_is_left_alone(self, root, asha, places):
        clock_in(_token(), "E1", day(-3), *NINE_TO_FIVE)
        in_force(root, day(-30), siteId=places["a"])
        for place in ({}, {"regionId": places["north"]}):
            body = tried(root, BREAK, **place)
            assert (body["daysOverridden"], body["daysCompared"]) == (1, 0), place
        body = tried(root, BREAK, siteId=places["a"])
        assert (body["daysOverridden"], body["daysChanged"]) == (0, 1)

    def test_it_is_compared_with_the_rules_in_force_then(self, root, asha, places):
        clock_in(_token(), "E1", day(-3), *NINE_TO_FIVE)
        in_force(root, day(-30), BREAK)
        body = tried(root, {}, siteId=places["a"])
        assert body["before"]["payableMinutes"] == 450
        assert body["after"]["payableMinutes"] == 480

    def test_only_the_people_of_that_place(self, root, asha, places):
        make_employee("E2", "Bilal", site=places["b"])
        assert tried(root, {}, siteId=places["b"])["people"] == 1
        assert tried(root, {}, regionId=places["north"])["people"] == 1
        assert tried(root, {})["people"] == 2

    def test_a_region_admin_tries_their_region_only(self, clock, asha, places):
        h = signed_in(client, clock, "north", ("admin_l2", "region", places["north"]))
        assert simulate(h, {}, regionId=places["north"]).status_code == 200
        assert simulate(h, {}, siteId=places["a"]).status_code == 200
        assert simulate(h, {}).status_code == 403
        assert simulate(h, {}, regionId=places["south"]).status_code == 422
        assert simulate(h, {}, siteId=places["b"]).status_code == 422

    @pytest.mark.parametrize("first,last", [(-1, 0), (-1, 1), (-2, -3), (-40, -1)])
    def test_only_past_days_and_not_too_many(self, root, first, last):
        assert simulate(root, {}, day(first), day(last)).status_code == 422

    def test_a_whole_month_is_allowed(self, root):
        assert simulate(root, {}, day(-31), day(-1)).status_code == 200

    def test_too_much_at_once_is_refused(self, root, asha, monkeypatch):
        monkeypatch.setattr(service, "MAX_SIMULATE_PERSON_DAYS", 2)
        assert simulate(root, {}, day(-2), day(-1)).status_code == 200
        assert simulate(root, {}, day(-3), day(-1)).status_code == 422

    def test_a_long_list_of_changes_is_cut_and_says_so(self, root, asha, monkeypatch):
        monkeypatch.setattr(service, "MAX_SIMULATE_CHANGES", 1)
        token = _token()
        for n in (-3, -2):
            clock_in(token, "E1", day(n), *NINE_TO_FIVE)
        body = tried(root, BREAK, day(-3), day(-2))
        assert (body["daysChanged"], len(body["changes"]), body["truncated"]) == (2, 1, True)

    def test_two_factor_is_not_asked_just_to_try(self, root):
        stale_confirmation()
        assert simulate(root, {}).status_code == 200
