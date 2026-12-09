"""Another company's data is out of reach, route by route (OWASP API1).

A second company is built with one of everything. Then, signed in as the first
company's most powerful administrator, every route that takes an id is sent the
second company's ids, and every route that takes an id in its body is sent them
too. Each must answer "not found" (or refuse the body), and afterwards **not one
row of the second company may have changed**. The list routes must not show it.

`test_every_route_with_an_id_is_in_the_sweep` fails when a route is added
without being added here, so the sweep can't quietly fall behind.
"""

import re
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.core.access import route_access
from app.core.actor import OPERATOR
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import create_app
from app.modules.agencies import service as agencies
from app.modules.devices import service as devices
from app.modules.employees import service as employees
from app.modules.jobs import service as jobs
from app.modules.org import service as org
from app.modules.policy import service as policy
from app.modules.policy.rules import Rules
from app.modules.privacy import service as privacy
from app.modules.privacy.notices import NOTICES
from app.modules.roles import service as roles
from app.modules.shifts import service as shifts
from app.modules.users import service as users
from tests.helpers import (
    make_employee,
    make_project,
    make_site,
    make_team,
    make_user,
    signed_in,
)

client = TestClient(create_app())
T2 = "t2"

# Tables that hold a company's data, to prove nothing of the other one changed.
TABLES = (
    "regions sites geofences teams departments projects project_sites jobs agencies "
    "agency_documents employees employee_assignments users role_assignments shift_templates "
    "shift_assignments weekly_offs holidays devices consents face_templates user_mfa "
    "sessions pair_codes policies policy_versions attendance_days day_sweeps outbox_jobs corrections overtime_decisions"
).split()


def _world() -> dict[str, str]:
    """One of everything, in the second company."""
    with engine().begin() as conn:
        conn.exec_driver_sql(
            "INSERT INTO tenants (id, name, created_at, locale, version)"
            " VALUES ('t2', 'Other company', 'x', 'en', 1)"
        )
    ids: dict[str, str] = {}
    day = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    with engine().connect() as conn:
        ids["region_id"] = org.create_region(conn, T2, OPERATOR, "Their region")["id"]
        site = org.create_site(
            conn, T2, OPERATOR, name="Their site", code=None, region_id=ids["region_id"],
            timezone="Asia/Dubai", address=None,
        )  # fmt: skip
        ids["site_id"] = site["id"]
        ids["geofence_id"] = org.add_geofence(
            conn, T2, OPERATOR, site["id"], name="Gate", lat=25.2, lng=55.27, radius_m=80,
            max_accuracy_m=None,
        )["id"]  # fmt: skip
        ids["team_id"] = org.create_team(conn, T2, OPERATOR, site["id"], "Their team")["id"]
        ids["department_id"] = org.create_department(conn, T2, OPERATOR, "Their dept")["id"]
        project = jobs.create_project(
            conn, T2, OPERATOR, code="T2P", name="Their project", site_ids=[site["id"]]
        )
        ids["project_id"] = project["id"]
        ids["job_id"] = jobs.create_job(
            conn, T2, OPERATOR, project["id"], code="T2J", name="Their job", cost_code=None
        )["id"]
        ids["agency_id"] = agencies.create(
            conn, T2, OPERATOR, name="Their agency", contact=None, headcount_cap=5
        )["id"]
        ids["document_id"] = agencies.add_document(
            conn, T2, OPERATOR, ids["agency_id"], kind="licence", title="L",
            reference=None, expires_on=None,
        )["id"]  # fmt: skip
        person = employees.create(
            conn, T2, OPERATOR, code="T2E", name="Their person", type_="employee",
            agency_id=None, department_id=ids["department_id"], team_id=ids["team_id"],
            home_site_id=site["id"], phone=None, joined_on=None,
        )  # fmt: skip
        ids["employee_id"] = person["id"]
        ids["work_assignment_id"] = employees.add_assignment(
            conn, T2, OPERATOR, person["id"], project_id=project["id"], role="Mason",
            job_id=ids["job_id"],
        )["id"]  # fmt: skip
        ids["user_id"] = users.create_user(
            conn, T2, "t2.user", "T2 User", "a long throwaway phrase 4471"
        )
        conn.commit()
        ids["role_assignment_id"] = roles.grant(
            conn, None, T2, ids["user_id"], "staff", "tenant", None
        )
        employees.update(conn, T2, OPERATOR, person["id"], {"user_id": ids["user_id"]}, None)
        template = shifts.create_template(
            conn, T2, OPERATOR, site_id=site["id"], name="Their shift", start_time="09:00",
            duration_minutes=480, grace_minutes=10, break_minutes=0, days=[1, 2, 3, 4, 5, 6, 7],
        )  # fmt: skip
        ids["template_id"] = template["id"]
        ids["shift_assignment_id"] = shifts.assign_one(
            conn, T2, OPERATOR, employees.get(conn, T2, person["id"]),
            template_id=template["id"], site_id=site["id"], day=day,
        )["id"]  # fmt: skip
        ids["rule_id"] = shifts.create_weekly_off(
            conn, T2, OPERATOR, site_id=None, team_id=None, name=None, days=[7],
            starts_on="2026-01-01", ends_on=None,
        )["id"]  # fmt: skip
        ids["holiday_id"] = shifts.create_holiday(
            conn, T2, OPERATOR, site_id=None, day="2027-01-01", name="Their day"
        )["id"]
        rules = policy.create(
            conn, T2, OPERATOR, region_id=None, site_id=None, name="Their rules",
            rules=Rules(grace_minutes=99),
        )  # fmt: skip
        ids["policy_id"] = rules["id"]
        policy.publish(
            conn, T2, OPERATOR, rules["id"], effective_from="2027-01-01", version=rules["version"]
        )
        # And a draft waiting, so a publish that got through would show.
        policy.update(
            conn, T2, OPERATOR, rules["id"], name=None, rules=Rules(grace_minutes=98), version=None
        )
        ids["day_id"] = "t2-day"
        conn.exec_driver_sql(
            "INSERT INTO attendance_days (id, tenant_id, employee_id, day, status, worked_minutes,"
            " payable_minutes, overtime_minutes, late_minutes, early_leave_minutes,"
            " break_deducted_minutes, punch_count, state, flags, exceptions, rules_scope,"
            " computed_at, site_id, team_id)"
            " VALUES ('t2-day', 't2', ?, '2026-01-05', 'present', 480, 480, 0, 0, 0, 0, 2, 'off',"
            " 'missing_check_out', 'missing_check_out', 'default', 'x', ?, ?)",
            (person["id"], site["id"], ids["team_id"]),
        )
        ids["correction_id"] = "t2-correction"
        conn.exec_driver_sql(
            "INSERT INTO corrections (id, tenant_id, employee_id, day, type, at_utc,"
            " offset_minutes, place_id, site_id, team_id, reason, status, created_at)"
            " VALUES ('t2-correction', 't2', ?, '2026-01-05', 'checkOut',"
            " '2026-01-05T12:00:00+00:00', 240, ?, ?, ?, 'Forgot to punch out', 'pending', 'x')",
            (person["id"], site["id"], site["id"], ids["team_id"]),
        )
        code, _ = devices.new_pair_code(conn, T2, OPERATOR)
        ids["device_id"], ids["device_token"] = devices.pair_device(
            conn, code, "Their phone", "ios", "sweep"
        )
        row = employees.get(conn, T2, person["id"])
        consent, _ = privacy.record_consent(
            conn, T2, OPERATOR, row, kind="face", text_version=NOTICES["face"].version,
            device_id=None, own=False,
        )  # fmt: skip
        ids["consent_id"] = consent["id"]
        privacy.upload_templates(
            conn, T2, OPERATOR, row, consent_id=consent["id"], model="mobilefacenet-192",
            templates=[(None, None, [((i % 5) - 2) / 10 for i in range(192)])],
        )  # fmt: skip
    return ids


def snapshot() -> dict[str, list]:
    """Every row of the second company, in every table that holds company data."""
    out = {}
    with engine().connect() as conn:
        for table in TABLES:
            cols = [r[1] for r in conn.exec_driver_sql(f"PRAGMA table_info({table})")]  # noqa: S608
            if "tenant_id" in cols:
                out[table] = conn.exec_driver_sql(
                    f"SELECT * FROM {table} WHERE tenant_id = 't2' ORDER BY 1"  # noqa: S608
                ).fetchall()
    return out


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ("admin_l1", "tenant", None))


@pytest.fixture
def theirs():
    ids = _world()
    return ids | {"_before": snapshot()}


def _mine() -> dict[str, str]:
    """Things of the first company, for the bodies that name an id of ours."""
    site = make_site("Mine")
    return {
        "my_site": site,
        "my_project": make_project("MINE", "Mine", [site]),
        "my_employee": make_employee("MINE1", site=site),
        "my_user": make_user("mine.user"),
    }


def sweep(i: dict[str, str]) -> list[tuple[str, str, dict | None]]:
    """(method, route as the app declares it, body). Ids of the second company
    go in the path; where a body names an id it is the second company's too."""
    v = NOTICES["face"].version
    today = datetime.now(UTC).date().isoformat()
    # (written with the ids of the other company; "mine" ids are added in the test)
    return [
        ("GET", "/v1/regions/{region_id}", None),
        ("PATCH", "/v1/regions/{region_id}", {"name": "x"}),
        ("DELETE", "/v1/regions/{region_id}", None),
        ("GET", "/v1/sites/{site_id}", None),
        ("PATCH", "/v1/sites/{site_id}", {"name": "x"}),
        ("DELETE", "/v1/sites/{site_id}", None),
        ("GET", "/v1/sites/{site_id}/geofences", None),
        (
            "POST",
            "/v1/sites/{site_id}/geofences",
            {"name": "g2", "lat": 25.2, "lng": 55.3, "radiusM": 50},
        ),
        ("GET", "/v1/sites/{site_id}/geofences/{geofence_id}", None),
        ("PATCH", "/v1/sites/{site_id}/geofences/{geofence_id}", {"name": "x"}),
        ("DELETE", "/v1/sites/{site_id}/geofences/{geofence_id}", None),
        ("GET", "/v1/teams/{team_id}", None),
        ("PATCH", "/v1/teams/{team_id}", {"name": "x"}),
        ("DELETE", "/v1/teams/{team_id}", None),
        ("GET", "/v1/departments/{department_id}", None),
        ("PATCH", "/v1/departments/{department_id}", {"name": "x"}),
        ("DELETE", "/v1/departments/{department_id}", None),
        ("GET", "/v1/projects/{project_id}", None),
        ("PATCH", "/v1/projects/{project_id}", {"name": "x"}),
        ("DELETE", "/v1/projects/{project_id}", None),
        ("POST", "/v1/projects/{project_id}/sites", {"siteId": i["site_id"]}),
        ("DELETE", "/v1/projects/{project_id}/sites/{site_id}", None),
        ("GET", "/v1/projects/{project_id}/jobs", None),
        ("POST", "/v1/projects/{project_id}/jobs", {"code": "JX", "name": "x"}),
        ("GET", "/v1/projects/{project_id}/jobs/{job_id}", None),
        ("PATCH", "/v1/projects/{project_id}/jobs/{job_id}", {"name": "x"}),
        ("DELETE", "/v1/projects/{project_id}/jobs/{job_id}", None),
        ("GET", "/v1/agencies/{agency_id}", None),
        ("PATCH", "/v1/agencies/{agency_id}", {"name": "x"}),
        ("DELETE", "/v1/agencies/{agency_id}", None),
        ("GET", "/v1/agencies/{agency_id}/documents", None),
        ("POST", "/v1/agencies/{agency_id}/documents", {"kind": "licence", "title": "x"}),
        ("PATCH", "/v1/agencies/{agency_id}/documents/{document_id}", {"title": "x"}),
        ("DELETE", "/v1/agencies/{agency_id}/documents/{document_id}", None),
        ("GET", "/v1/employees/{employee_id}", None),
        ("PATCH", "/v1/employees/{employee_id}", {"name": "x"}),
        ("POST", "/v1/employees/{employee_id}/deactivate", None),
        ("POST", "/v1/employees/{employee_id}/reactivate", None),
        ("GET", "/v1/employees/{employee_id}/assignments", None),
        (
            "POST",
            "/v1/employees/{employee_id}/assignments",
            {"projectId": i["project_id"], "role": "x"},
        ),
        ("PATCH", "/v1/employees/{employee_id}/assignments/{assignment_id}", {"role": "x"}),
        ("DELETE", "/v1/employees/{employee_id}/assignments/{assignment_id}", None),
        ("GET", "/v1/employees/{employee_id}/schedule?from=" + today + "&to=" + today, None),
        ("GET", "/v1/employees/{employee_id}/consents", None),
        ("POST", "/v1/employees/{employee_id}/consents", {"kind": "face", "textVersion": v}),
        ("POST", "/v1/employees/{employee_id}/consents/{consent_id}/withdraw", None),
        ("GET", "/v1/employees/{employee_id}/face-templates", None),
        (
            "POST",
            "/v1/employees/{employee_id}/face-templates",
            {
                "consentId": i["consent_id"],
                "model": "mobilefacenet-192",
                "templates": [{"embedding": [((k % 5) - 2) / 10 for k in range(192)]}],
            },
        ),
        ("DELETE", "/v1/employees/{employee_id}/face-templates", None),
        ("GET", "/v1/users/{user_id}", None),
        ("PATCH", "/v1/users/{user_id}", {"displayName": "x"}),
        ("POST", "/v1/users/{user_id}/disable", None),
        ("POST", "/v1/users/{user_id}/enable", None),
        ("GET", "/v1/users/{user_id}/roles", None),
        ("POST", "/v1/users/{user_id}/roles", {"role": "staff", "scopeType": "tenant"}),
        ("DELETE", "/v1/users/{user_id}/roles/{assignment_id}", None),
        ("GET", "/v1/shifts/{template_id}", None),
        ("PATCH", "/v1/shifts/{template_id}", {"name": "x"}),
        ("DELETE", "/v1/shifts/{template_id}", None),
        ("DELETE", "/v1/shift-assignments/{assignment_id}", None),
        ("POST", "/v1/shift-assignments/{assignment_id}/accept", None),
        ("POST", "/v1/shift-assignments/{assignment_id}/decline", None),
        ("PATCH", "/v1/weekly-offs/{rule_id}", {"days": [1]}),
        ("DELETE", "/v1/weekly-offs/{rule_id}", None),
        ("PATCH", "/v1/holidays/{holiday_id}", {"name": "x"}),
        ("DELETE", "/v1/holidays/{holiday_id}", None),
        ("POST", "/v1/devices/{device_id}/block", None),
        ("POST", "/v1/devices/{device_id}/unblock", None),
        ("POST", "/v1/devices/{device_id}/bind", {"userId": i["user_id"]}),
        ("POST", "/v1/devices/{device_id}/unbind", None),
        ("GET", "/v1/policies/{policy_id}", None),
        ("PATCH", "/v1/policies/{policy_id}", {"name": "x"}),
        ("POST", "/v1/policies/{policy_id}/publish", {"effectiveFrom": "2027-02-01", "version": 3}),
        ("POST", "/v1/attendance/days/{day_id}/verify", {"version": 1, "note": "x"}),
        ("POST", "/v1/corrections/{correction_id}/approve", {"version": 1}),
        ("POST", "/v1/corrections/{correction_id}/reject", {"version": 1, "note": "no"}),
        ("POST", "/v1/corrections/{correction_id}/withdraw", None),
        ("POST", "/v1/overtime/{day_id}/approve", {"version": 1}),
        ("POST", "/v1/overtime/{day_id}/reject", {"version": 1}),
    ]


# Routes with an id that are about the signed-in person, so another company's
# id has no meaning there (it is looked up among their own sessions).
EXEMPT = {
    ("DELETE", "/v1/me/sessions/{session_id}"),
    # Only a supervisor may recommend, so it has its own test below.
    ("POST", "/v1/corrections/{correction_id}/recommend"),
}


def _template_of(method: str, path: str) -> tuple[str, str]:
    return method, path.split("?")[0]


def test_every_route_with_an_id_is_in_the_sweep(theirs):
    walked = route_access(create_app())
    declared = {
        (m, r.path)
        for r in walked
        for m in r.methods
        if "{" in r.path and r.path.startswith("/v1/")
    }
    # The walk must really see the routes, or "nothing missing" would mean nothing.
    assert len(declared) > 50
    covered = {_template_of(m, p) for m, p, _ in sweep(theirs)} | EXEMPT
    missing = sorted(declared - covered)
    assert not missing, f"add these routes to the cross-company sweep: {missing}"


def _fill(path: str, ids: dict[str, str]) -> str:
    """Puts the other company's ids into a route. `{assignment_id}` is three
    different things: a person's work assignment, a rostered shift, or a granted role."""
    which = (
        "shift_assignment_id"
        if path.startswith("/v1/shift-assignments")
        else "role_assignment_id"
        if "/roles/" in path
        else "work_assignment_id"
    )
    values = {**ids, "assignment_id": ids[which]}
    return re.sub(r"\{(\w+)\}", lambda m: values[m.group(1)], path)


def test_the_other_companys_ids_open_nothing(root, theirs):
    before = theirs.pop("_before")
    ids = theirs
    failures = []
    for method, route, body in sweep(ids):
        url = _fill(route, ids)
        r = client.request(method, url, headers=root, json=body)
        if r.status_code != 404:
            failures.append((method, route, r.status_code, r.text[:120]))
    assert not failures, failures
    assert snapshot() == before, "a request changed the other company's data"


def test_naming_the_other_companys_ids_in_a_body_is_refused(root, theirs):
    before = theirs.pop("_before")
    ids = theirs
    mine = _mine()
    refused = [
        ("POST", "/v1/employees", {"code": "X1", "name": "X", "homeSiteId": ids["site_id"]}),
        ("POST", "/v1/employees", {"code": "X2", "name": "X", "teamId": ids["team_id"]}),
        (
            "POST",
            "/v1/employees",
            {"code": "X3", "name": "X", "departmentId": ids["department_id"]},
        ),
        (
            "POST",
            "/v1/employees",
            {"code": "X4", "name": "X", "type": "contractor", "agencyId": ids["agency_id"]},
        ),
        ("PATCH", f"/v1/employees/{mine['my_employee']}", {"userId": ids["user_id"]}),
        ("PATCH", f"/v1/employees/{mine['my_employee']}", {"homeSiteId": ids["site_id"]}),
        (
            "POST",
            f"/v1/employees/{mine['my_employee']}/assignments",
            {"projectId": ids["project_id"], "role": "x"},
        ),
        ("POST", "/v1/projects", {"code": "PX", "name": "x", "siteIds": [ids["site_id"]]}),
        ("POST", f"/v1/projects/{mine['my_project']}/sites", {"siteId": ids["site_id"]}),
        ("POST", "/v1/teams", {"siteId": ids["site_id"], "name": "x"}),
        ("POST", "/v1/sites", {"name": "x", "regionId": ids["region_id"]}),
        (
            "POST",
            "/v1/shifts",
            {"siteId": ids["site_id"], "name": "x", "startTime": "09:00", "durationMinutes": 480},
        ),
        (
            "POST",
            "/v1/shift-assignments",
            {
                "employeeId": ids["employee_id"],
                "templateId": ids["template_id"],
                "siteId": ids["site_id"],
                "day": "2027-06-01",
            },
        ),
        (
            "POST",
            "/v1/shift-assignments",
            {
                "employeeId": mine["my_employee"],
                "templateId": ids["template_id"],
                "siteId": mine["my_site"],
                "day": "2027-06-01",
            },
        ),
        (
            "POST",
            "/v1/shift-assignments:bulk",
            {
                "employeeIds": [ids["employee_id"]],
                "templateId": ids["template_id"],
                "siteId": mine["my_site"],
                "fromDay": "2027-06-01",
                "toDay": "2027-06-02",
            },
        ),
        ("POST", "/v1/weekly-offs", {"siteId": ids["site_id"], "days": [1]}),
        ("POST", "/v1/weekly-offs", {"teamId": ids["team_id"], "days": [1]}),
        ("POST", "/v1/holidays", {"siteId": ids["site_id"], "day": "2027-03-01", "name": "x"}),
        ("POST", "/v1/pair-codes", {"siteId": ids["site_id"]}),
        (
            "POST",
            f"/v1/users/{mine['my_user']}/roles",
            {"role": "staff", "scopeType": "site", "scopeId": ids["site_id"]},
        ),
        (
            "POST",
            "/v1/users",
            {
                "username": "x.y.z",
                "displayName": "x",
                "password": "a long throwaway phrase 4471",
                "employeeId": ids["employee_id"],
            },
        ),
        ("POST", f"/v1/devices/{ids['device_id']}/bind", {"userId": mine["my_user"]}),
        ("POST", "/v1/policies", {"name": "x", "siteId": ids["site_id"]}),
        ("POST", "/v1/policies", {"name": "x", "regionId": ids["region_id"]}),
        (
            "POST",
            "/v1/policies:simulate",
            {"siteId": ids["site_id"], "rules": {}, "from": "2026-01-01", "to": "2026-01-02"},
        ),
        (
            "POST",
            "/v1/policies:simulate",
            {"regionId": ids["region_id"], "rules": {}, "from": "2026-01-01", "to": "2026-01-02"},
        ),
    ]
    failures = []
    for method, url, body in refused:
        r = client.request(method, url, headers=root, json=body)
        if r.status_code not in (404, 422):
            failures.append((method, url, r.status_code, r.text[:120]))
    assert not failures, failures
    assert snapshot() == before, "a request changed the other company's data"


def test_a_supervisor_cannot_recommend_the_other_companys_correction(clock, theirs):
    before = theirs.pop("_before")
    team = make_team("Crew", make_site("Gate"))
    h = signed_in(client, clock, "sup", ("supervisor", "team", team))
    r = client.post(
        f"/v1/corrections/{theirs['correction_id']}/recommend", headers=h, json={"version": 1}
    )
    assert r.status_code == 404
    assert snapshot() == before


def test_lists_do_not_show_the_other_company(root, theirs):
    ids = {v for k, v in theirs.items() if not k.startswith("_")}
    for path in (
        "/v1/regions", "/v1/sites", "/v1/teams", "/v1/departments", "/v1/projects",
        "/v1/agencies", "/v1/agency-documents?withinDays=365", "/v1/employees", "/v1/users",
        "/v1/shifts", "/v1/shift-assignments", "/v1/weekly-offs", "/v1/holidays", "/v1/devices",
        "/v1/audit-events", "/v1/sync/roster", "/v1/privacy/notices", "/v1/tenant",
        "/v1/roles", "/v1/policies", "/v1/sync/config", "/v1/attendance/live",
        "/v1/attendance/exceptions", "/v1/attendance/days?from=2026-01-01&to=2026-01-31",
        "/v1/corrections", "/v1/overtime", "/v1/overtime?state=approved",
    ):  # fmt: skip
        r = client.get(path, headers=root)
        assert r.status_code == 200, (path, r.status_code)
        leaked = [i for i in ids if i in r.text]
        assert not leaked, (path, leaked)
        assert "Their " not in r.text and "T2" not in r.text, path


def test_the_other_companys_rules_and_people_play_no_part_in_ours(root, theirs):
    with engine().connect() as conn:
        assert policy.Book(conn, T1).applied(None, None, "2027-06-01").scope == "default"
        assert policy.Book(conn, T2).applied(None, None, "2027-06-01").scope == "company"
    r = client.post(
        "/v1/policies:simulate",
        headers=root,
        json={"rules": {}, "from": "2026-01-01", "to": "2026-01-02"},
    )
    assert r.status_code == 200 and r.json()["people"] == 0


def test_the_privacy_service_itself_refuses_another_companys_consent(theirs):
    """Not only the routes: the service is what other code (and the operator's
    commands) will call, so it checks the company on its own."""
    from app.core.domain import NotFound

    with engine().connect() as conn:
        person = employees.get(conn, T2, theirs["employee_id"])
        with pytest.raises(NotFound):
            privacy.get_consent(conn, "t1-or-anyone-else", person["id"], theirs["consent_id"])
        with pytest.raises(NotFound):
            privacy.withdraw(conn, "t1-or-anyone-else", OPERATOR, person, theirs["consent_id"])
        with pytest.raises(privacy.ConsentRequired):
            privacy.upload_templates(
                conn, "t1-or-anyone-else", OPERATOR, person, consent_id=theirs["consent_id"],
                model="mobilefacenet-192", templates=[(None, None, [0.1] * 192)],
            )  # fmt: skip


def _day_of(when) -> str:
    return when.astimezone(timezone(timedelta(hours=4))).date().isoformat()


def test_a_phone_of_another_company_sees_none_of_this_companys_punches(theirs):
    from tests.test_punches import _punch, _send, _today, _token

    when = _today(7)
    mine = _punch("checkIn", when, workerId="shared-id")
    assert _send(_token(), [mine]).status_code == 200
    other = {"Authorization": f"Bearer {theirs['device_token']}"}
    answer = client.get(
        f"/v1/devices/me/open-session?workerId=shared-id&day={_day_of(when)}", headers=other
    ).json()
    assert answer == {"open": False, "onThisPhone": False}


def test_another_companys_phone_cannot_reuse_a_punch_id_or_replace_a_punch(theirs):
    from tests.test_punches import _punch, _token

    when = _today_for_other()
    mine = _punch("checkIn", when, workerId="w-mine")
    batch = {"sentAt": datetime.now(UTC).isoformat()}
    ok = client.post(
        "/v1/punches:batch",
        headers={"Authorization": f"Bearer {_token()}"},
        json=batch | {"punches": [mine]},
    )
    assert ok.json()["accepted"] == [mine["id"]]
    theirs_auth = {"Authorization": f"Bearer {theirs['device_token']}"}
    same_id = client.post(
        "/v1/punches:batch", headers=theirs_auth, json=batch | {"punches": [mine]}
    ).json()
    assert same_id["accepted"] == [] and same_id["duplicates"] == []
    assert [r["reason"] for r in same_id["rejected"]] == ["conflict"]
    # A "correction" naming my punch must not touch it either.
    sneaky = _punch("checkIn", when, workerId="w-theirs", replaces=mine["id"], corrected=True)
    client.post("/v1/punches:batch", headers=theirs_auth, json=batch | {"punches": [sneaky]})
    with engine().connect() as conn:
        rows = conn.exec_driver_sql(
            "SELECT tenant_id, superseded_by FROM punches WHERE id = ?", (mine["id"],)
        ).fetchall()
    assert rows == [(T1, None)]


def test_the_other_companys_phone_punches_against_its_own_roster(theirs):
    """The same code that works for this company works for the other, with the
    other's people and sites, and its punches are stored as the other's."""
    from tests.test_punches import _punch, _today

    punch = _punch(
        "checkIn", _today(7), employeeId="T2E", workerId="t2-w", siteId=theirs["site_id"],
        lat=25.2, lng=55.27, distance=0.0, siteLat=25.2, siteLng=55.27,
    )  # fmt: skip
    r = client.post(
        "/v1/punches:batch",
        headers={"Authorization": f"Bearer {theirs['device_token']}"},
        json={"sentAt": datetime.now(UTC).isoformat(), "punches": [punch]},
    ).json()
    assert r["accepted"] == [punch["id"]] and r["flags"] == {}
    with engine().connect() as conn:
        row = conn.exec_driver_sql(
            "SELECT tenant_id, person_id, place_id FROM punches WHERE id = ?", (punch["id"],)
        ).first()
    assert row == (T2, theirs["employee_id"], theirs["site_id"])
    # And this company's code means nothing to them: its person is not on their roster.
    other = _punch("checkIn", _today(8), employeeId="E1", workerId="t2-x")
    r = client.post(
        "/v1/punches:batch",
        headers={"Authorization": f"Bearer {theirs['device_token']}"},
        json={"sentAt": datetime.now(UTC).isoformat(), "punches": [other]},
    ).json()
    assert "unknown_employee" in r["flags"][other["id"]]


def test_another_companys_zone_and_site_id_do_not_place_a_punch(theirs):
    """A phone of this company standing inside the other company's zone, even
    naming the other company's site id, is at none of this company's sites."""
    from tests.test_punches import _punch, _send, _today, _token

    p = _punch(
        "checkIn", _today(7), siteId=theirs["site_id"], lat=25.2, lng=55.27, distance=0.0,
        siteLat=25.2, siteLng=55.27,
    )  # fmt: skip
    answer = _send(_token(), [p]).json()
    assert "unknown_site" in answer["flags"][p["id"]]
    with engine().connect() as conn:
        place = conn.exec_driver_sql(
            "SELECT place_id FROM punches WHERE id = ?", (p["id"],)
        ).scalar()
    assert place is None


def test_a_punch_id_is_the_same_punch_only_for_the_same_company():
    """Device ids are unique, so the company check is a second lock: even if a
    device id were ever reused across companies, the punch would not count as a resend."""
    from app.modules.attendance import service as attendance
    from app.modules.attendance.schemas import PunchIn

    p = PunchIn(**_wire(_today_for_other()))
    row = {
        "tenant_id": T1,
        "device_id": "d1",
        "type": p.type,
        "at_utc": p.at.astimezone(UTC).isoformat(),
        "worker_id": p.workerId,
    }
    assert attendance._is_same(row, T1, "d1", p) is True
    assert attendance._is_same(row, T2, "d1", p) is False


def _wire(when) -> dict:
    from tests.test_punches import _punch

    return _punch("checkIn", when)


def _today_for_other():
    from tests.test_punches import _today

    return _today(8)
