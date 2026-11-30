"""Employees and contractors: where they work, who can see and change them,
leavers, and the projects they are assigned to."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    make_agency,
    make_department,
    make_employee,
    make_project,
    make_region,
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


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


def listed(h, query: str = "") -> list[str]:
    r = client.get("/v1/employees" + query, headers=h)
    assert r.status_code == 200, r.text
    return [e["code"] for e in r.json()["items"]]


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=200, **kw).items


class TestCreateAndChange:
    def test_create_read_change(self, root):
        site = make_site("One")
        team = make_team("Crew", site)
        dept = make_department("Civil")
        made = post(
            root, "/v1/employees",
            code=" e-1001 ", name="  Asha   Nair ", teamId=team, departmentId=dept,
            phone="+971 50-123 4567", joinedOn="2026-03-01",
        )  # fmt: skip
        assert made.status_code == 201, made.text
        e = made.json()
        assert (e["code"], e["name"], e["type"], e["status"]) == (
            "E-1001",
            "Asha Nair",
            "employee",
            "active",
        )
        assert (e["homeSiteId"], e["teamId"], e["departmentId"]) == (
            site,
            team,
            dept,
        )  # the team fixes the site
        assert (e["phone"], e["joinedOn"], e["version"]) == ("+971501234567", "2026-03-01", 1)
        assert e["userId"] is None and e["agencyId"] is None and e["leftOn"] is None
        assert client.get(f"/v1/employees/{e['id']}", headers=root).json() == e

        changed = patch(root, f"/v1/employees/{e['id']}", name="Asha N.", phone=None)
        assert changed.status_code == 200, changed.text
        assert (changed.json()["name"], changed.json()["phone"], changed.json()["version"]) == (
            "Asha N.",
            None,
            2,
        )

    def test_the_code_and_type_are_fixed(self, root):
        e = make_employee("E1")
        assert patch(root, f"/v1/employees/{e}", code="E2").status_code == 422
        assert patch(root, f"/v1/employees/{e}", type="contractor").status_code == 422

    def test_codes_are_unique_in_the_company(self, root):
        make_employee("E1")
        assert post(root, "/v1/employees", code="e1", name="Dup").status_code == 409

    @pytest.mark.parametrize("code", ["", "has space", "-lead", "x" * 33])
    def test_bad_codes_names_and_fields_are_refused(self, root, code):
        assert post(root, "/v1/employees", code=code, name="A").status_code == 422

    @pytest.mark.parametrize(
        "body",
        [
            {"name": ""},
            {"name": "A", "phone": "12"},
            {"name": "A", "phone": "call me"},
            {"name": "A", "joinedOn": "2026-02-30"},
            {"name": "A", "type": "boss"},
            {"name": "A", "admin": True},
        ],
    )
    def test_bad_bodies(self, root, body):
        assert post(root, "/v1/employees", code="E1", **body).status_code == 422

    def test_only_contractors_have_an_agency(self, root):
        agency = make_agency("Gulf")
        assert post(root, "/v1/employees", code="E1", name="A", agencyId=agency).status_code == 422
        assert (
            post(root, "/v1/employees", code="E2", name="B", type="contractor").status_code == 422
        )
        e = make_employee("E3")
        assert patch(root, f"/v1/employees/{e}", agencyId=agency).status_code == 422
        c = make_employee("C1", agency=agency)
        assert patch(root, f"/v1/employees/{c}", agencyId=None).status_code == 422

    def test_unknown_places_departments_and_projects_are_refused(self, root):
        site = make_site("One")
        other = make_site("Two")
        team = make_team("Crew", site)
        for body in (
            {"homeSiteId": "nope"},
            {"teamId": "nope"},
            {"departmentId": "nope"},
            {"teamId": team, "homeSiteId": other},  # the team works at another site
        ):
            r = post(root, "/v1/employees", code="E1", name="A", **body)
            assert r.status_code == 422, (body, r.text)

    def test_an_archived_site_takes_no_one(self, root):
        site = make_site("Old")
        client.delete(f"/v1/sites/{site}", headers=root)
        assert post(root, "/v1/employees", code="E1", name="A", homeSiteId=site).status_code == 422

    def test_moving_a_person(self, root):
        s1, s2 = make_site("One"), make_site("Two")
        team = make_team("Crew", s1)
        e = make_employee("E1", team=team)
        # Moving the site drops a team that works elsewhere.
        moved = patch(root, f"/v1/employees/{e}", homeSiteId=s2).json()
        assert (moved["homeSiteId"], moved["teamId"]) == (s2, None)
        # A team of the new site fixes it.
        t2 = make_team("Other", s1)
        back = patch(root, f"/v1/employees/{e}", teamId=t2).json()
        assert (back["homeSiteId"], back["teamId"]) == (s1, t2)
        # Clearing the team keeps the site; clearing both makes them company-wide.
        assert patch(root, f"/v1/employees/{e}", teamId=None).json()["homeSiteId"] == s1
        assert patch(root, f"/v1/employees/{e}", homeSiteId=None).json()["homeSiteId"] is None

    def test_a_stale_edit_is_refused(self, root):
        e = make_employee("E1")
        patch(root, f"/v1/employees/{e}", name="A")
        r = patch(root, f"/v1/employees/{e}", name="B", version=1)
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"

    def test_changes_are_audited_at_the_persons_site(self, root):
        site = make_site("One")
        e = post(root, "/v1/employees", code="E1", name="A", homeSiteId=site).json()["id"]
        patch(root, f"/v1/employees/{e}", name="B")
        post(root, f"/v1/employees/{e}/deactivate")
        at_site = [x["action"] for x in _events(site_ids=[site], object_id=e)]
        assert at_site == [
            "employees.employee.deactivated",
            "employees.employee.updated",
            "employees.employee.created",
        ]
        # The phone number is personal: events say what changed, never the value.
        patch(root, f"/v1/employees/{e}", phone="+971501234567")
        assert "971501234567" not in str(_events(object_id=e))


class TestWhoSeesWhom:
    @pytest.fixture
    def org(self):
        north = make_region("North")
        a, b = make_site("A", north), make_site("B", north)
        far = make_site("Far")
        ta, tb = make_team("A-crew", a), make_team("B-crew", b)
        make_employee("EA1", site=a, team=ta)
        make_employee("EA2", site=a)
        make_employee("EB1", site=b, team=tb)
        make_employee("EF1", site=far)
        make_employee("EALL")  # no site: company-wide
        return {"north": north, "a": a, "b": b, "far": far, "ta": ta, "tb": tb}

    def test_company_wide_sees_everyone(self, root, org):
        assert listed(root) == ["EA1", "EA2", "EALL", "EB1", "EF1"]  # by name: Ea1, Ea2 ...

    def test_a_site_admin_sees_their_site_only(self, clock, org):
        h = signed_in(client, clock, "bob", ("admin_l3", "site", org["a"]))
        assert listed(h) == ["EA1", "EA2"]

    def test_a_region_admin_sees_the_regions_sites(self, clock, org):
        h = signed_in(client, clock, "dana", ("admin_l2", "region", org["north"]))
        assert listed(h) == ["EA1", "EA2", "EB1"]

    def test_a_team_manager_sees_their_team_only(self, clock, org):
        h = signed_in(client, clock, "tom", ("manager_l3", "team", org["ta"]))
        assert listed(h) == ["EA1"]

    def test_staff_see_only_themselves(self, clock, org):
        site = org["a"]
        me = make_employee("SELF1", site=site)
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert listed(h) == []  # no record linked yet
        sam = client.get("/v1/me", headers=h).json()["id"]
        with engine().begin() as conn:
            conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (sam, me))
        assert listed(h) == ["SELF1"]
        assert client.get(f"/v1/employees/{me}", headers=h).status_code == 200

    def test_out_of_reach_looks_missing(self, clock, org):
        h = signed_in(client, clock, "bob", ("admin_l3", "site", org["a"]))
        mine = client.get("/v1/employees?q=ea1", headers=h).json()["items"][0]["id"]
        other = make_employee("ZZ9", site=org["far"])
        for path in (f"/v1/employees/{other}", f"/v1/employees/{other}/assignments"):
            assert client.get(path, headers=h).status_code == 404
        assert patch(h, f"/v1/employees/{other}", name="X").status_code == 404
        assert post(h, f"/v1/employees/{other}/deactivate").status_code == 404
        assert client.get(f"/v1/employees/{mine}", headers=h).status_code == 200

    def test_no_one_changes_their_own_record(self, clock):
        site = make_site("One")
        make_employee("E1", site=site)
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        me = client.get("/v1/me", headers=bob).json()["id"]
        mine = make_employee("BOB", site=site)
        with engine().begin() as conn:
            conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (me, mine))
        # Staff's "own record" letters never allow changes; here a site admin may change
        # people at their site, and the staff test below shows the own-only case.
        staff = signed_in(client, clock, "sam", ("staff", "tenant", None))
        sam = client.get("/v1/me", headers=staff).json()["id"]
        theirs = make_employee("SAM", site=site)
        with engine().begin() as conn:
            conn.exec_driver_sql("UPDATE employees SET user_id = ? WHERE id = ?", (sam, theirs))
        assert client.get(f"/v1/employees/{theirs}", headers=staff).status_code == 200
        assert patch(staff, f"/v1/employees/{theirs}", name="Boss").status_code == 404
        assert patch(staff, f"/v1/employees/{theirs}", teamId=None).status_code == 404
        assert client.get(f"/v1/employees/{theirs}", headers=staff).json()["name"] == "Sam"

    def test_filters_and_search(self, root, org):
        agency = make_agency("Gulf")
        make_employee("C1", "Contractor One", agency=agency, site=org["a"])
        assert listed(root, f"?siteId={org['a']}") == ["C1", "EA1", "EA2"]
        assert listed(root, f"?teamId={org['ta']}") == ["EA1"]
        assert listed(root, "?type=contractor") == ["C1"]
        assert listed(root, f"?agencyId={agency}") == ["C1"]
        assert listed(root, "?q=contractor") == ["C1"]
        assert listed(root, "?q=eb1") == ["EB1"]
        assert listed(root, "?q=%25") == []  # a percent sign is text, not a wildcard
        assert listed(root, "?status=inactive") == []
        assert client.get("/v1/employees?type=boss", headers=root).status_code == 422

    def test_paging_by_name(self, root):
        for i in range(5):
            make_employee(f"P{i}", f"Person {chr(69 - i)}")
        seen, cursor = [], None
        while True:
            url = "/v1/employees?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [e["name"] for e in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert seen == [f"Person {c}" for c in "ABCDE"]
        assert client.get("/v1/employees?cursor=junk", headers=root).status_code == 422

    def test_other_companies_people_are_invisible(self, root):
        from sqlalchemy import text

        with engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, created_at, locale, version)"
                    " VALUES ('t2', 'Other', '2026-01-01T00:00:00+00:00', 'en', 1)"
                )
            )
        theirs = make_employee("T2E", tenant="t2")
        assert client.get(f"/v1/employees/{theirs}", headers=root).status_code == 404
        assert "T2E" not in listed(root)


class TestWhoChangesWhom:
    def test_a_site_admin_adds_people_at_their_site_only(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        t2 = make_team("Away", s2)
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(h, "/v1/employees", code="E1", name="A", homeSiteId=s1).status_code == 201
        for body in ({"homeSiteId": s2}, {"teamId": t2}, {"homeSiteId": "nope"}):
            r = post(h, "/v1/employees", code="E2", name="B", **body)
            assert r.status_code == 422, (body, r.text)
        nowhere = post(h, "/v1/employees", code="E3", name="C")
        assert nowhere.status_code == 403  # company-wide only

    def test_a_site_admin_cannot_move_people_to_other_sites_or_nowhere(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        e = make_employee("E1", site=s1)
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert patch(h, f"/v1/employees/{e}", homeSiteId=s2).status_code == 422
        assert patch(h, f"/v1/employees/{e}", homeSiteId=None).status_code == 403
        assert patch(h, f"/v1/employees/{e}", name="Renamed").status_code == 200
        assert client.get(f"/v1/employees/{e}", headers=h).json()["homeSiteId"] == s1

    def test_a_team_manager_and_supervisor_cannot_change_people(self, clock):
        site = make_site("One")
        team = make_team("Crew", site)
        e = make_employee("E1", site=site, team=team)
        for name, grant in (
            ("tom", ("manager_l3", "team", team)),
            ("sup", ("supervisor", "team", team)),
        ):
            h = signed_in(client, clock, name, grant)
            assert client.get(f"/v1/employees/{e}", headers=h).status_code == 200
            assert patch(h, f"/v1/employees/{e}", name="X").status_code == 403, name
            assert post(h, "/v1/employees", code="N1", name="N", homeSiteId=site).status_code == 403
            assert post(h, f"/v1/employees/{e}/deactivate").status_code == 403, name

    def test_linking_an_account_is_for_company_wide_roles(self, clock):
        site = make_site("One")
        e = make_employee("E1", site=site)
        account = make_user("worker1")
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        assert patch(bob, f"/v1/employees/{e}", userId=account).status_code == 403
        root = signed_in(client, clock, "root", ADMIN)
        linked = patch(root, f"/v1/employees/{e}", userId=account)
        assert linked.status_code == 200 and linked.json()["userId"] == account
        # One account, one person.
        other = make_employee("E2", site=site)
        assert patch(root, f"/v1/employees/{other}", userId=account).status_code == 409
        assert patch(root, f"/v1/employees/{other}", userId="nope").status_code == 422
        assert patch(root, f"/v1/employees/{e}", userId=None).json()["userId"] is None
        actions = [x["action"] for x in _events(object_id=e)]
        assert "employees.employee.account_linked" in actions
        assert "employees.employee.account_unlinked" in actions

    def test_signed_out_callers_are_refused(self):
        assert client.get("/v1/employees").status_code == 401
        assert client.post("/v1/employees", json={}).status_code == 401


class TestLeavers:
    def test_deactivate_keeps_the_record_and_reactivate_brings_it_back(self, root):
        e = make_employee("E1")
        out = post(root, f"/v1/employees/{e}/deactivate", leftOn="2026-11-01")
        assert out.status_code == 200, out.text
        assert (out.json()["status"], out.json()["leftOn"]) == ("inactive", "2026-11-01")
        assert listed(root) == ["E1"]
        assert listed(root, "?status=inactive") == ["E1"] and listed(root, "?status=active") == []
        again = post(root, f"/v1/employees/{e}/deactivate", leftOn="2026-11-05")
        assert again.json()["leftOn"] == "2026-11-01"  # already gone: nothing changes
        back = post(root, f"/v1/employees/{e}/reactivate")
        assert (back.json()["status"], back.json()["leftOn"]) == ("active", None)

    def test_the_leaving_day_defaults_to_today_and_cannot_precede_joining(self, root):
        e = post(root, "/v1/employees", code="E1", name="A", joinedOn="2026-06-01").json()["id"]
        assert post(root, f"/v1/employees/{e}/deactivate", leftOn="2026-05-31").status_code == 422
        assert post(root, f"/v1/employees/{e}/deactivate", leftOn="2026-02-30").status_code == 422
        out = post(root, f"/v1/employees/{e}/deactivate")
        assert out.json()["leftOn"] and out.json()["status"] == "inactive"

    def test_the_linked_account_is_switched_off_at_once(self, root, clock):
        e = make_employee("E1")
        worker = signed_in(client, clock, "worker1", ("staff", "tenant", None))
        who = client.get("/v1/me", headers=worker).json()["id"]
        patch(root, f"/v1/employees/{e}", userId=who)
        assert client.get("/v1/me", headers=worker).status_code == 200
        post(root, f"/v1/employees/{e}/deactivate")
        assert client.get("/v1/me", headers=worker).status_code == 401  # the session ends
        # Reactivating the person does not switch the account on again.
        post(root, f"/v1/employees/{e}/reactivate")
        assert client.get("/v1/me", headers=worker).status_code == 401
        users = client.get(f"/v1/users/{who}", headers=root).json()
        assert users["status"] == "disabled" and users["employeeId"] == e
        assert [x["action"] for x in _events(object_id=who)][:1] == ["users.disabled"]

    def test_you_cannot_deactivate_yourself_or_the_last_admin(self, root, clock):
        me = client.get("/v1/me", headers=root).json()["id"]
        mine = make_employee("ROOT1")
        patch(root, f"/v1/employees/{mine}", userId=me)
        assert post(root, f"/v1/employees/{mine}/deactivate").status_code == 409
        # Another company-wide admin may not, either, while this is the last Admin L1.
        other = signed_in(client, clock, "boss2", ("admin_l2", "tenant", None))
        assert post(other, f"/v1/employees/{mine}/deactivate").status_code == 409
        still = client.get(f"/v1/employees/{mine}", headers=root).json()
        assert still["status"] == "active"
        assert client.get("/v1/me", headers=root).status_code == 200

    def test_you_cannot_deactivate_yourself_even_when_another_admin_exists(self, root, clock):
        # Two Admin L1s, so the "last admin" rule is not what stops this.
        signed_in(client, clock, "root2", ADMIN)
        me = client.get("/v1/me", headers=root).json()["id"]
        mine = make_employee("ROOT1")
        patch(root, f"/v1/employees/{mine}", userId=me)
        refused = post(root, f"/v1/employees/{mine}/deactivate")
        assert refused.status_code == 409 and "your own" in refused.json()["detail"]
        assert client.get("/v1/me", headers=root).status_code == 200

    def test_a_site_admin_deactivates_people_at_their_site_only(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        mine, theirs = make_employee("E1", site=s1), make_employee("E2", site=s2)
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(bob, f"/v1/employees/{mine}/deactivate").status_code == 200
        assert post(bob, f"/v1/employees/{theirs}/deactivate").status_code == 404

    def test_deactivated_people_take_no_assignments(self, root):
        project = make_project("P1", "Tower", [make_site("One")])
        e = make_employee("E1")
        post(root, f"/v1/employees/{e}/deactivate")
        r = post(root, f"/v1/employees/{e}/assignments", projectId=project, role="Mason")
        assert r.status_code == 409


class TestAssignments:
    @pytest.fixture
    def kit(self, root):
        site = make_site("One")
        project = make_project("P1", "Tower", [site])
        job = post(root, f"/v1/projects/{project}/jobs", code="J1", name="Villa").json()["id"]
        return {"site": site, "project": project, "job": job, "e": make_employee("E1", site=site)}

    def test_add_change_remove(self, root, kit):
        path = f"/v1/employees/{kit['e']}/assignments"
        made = post(root, path, projectId=kit["project"], role="  Mason ", jobId=kit["job"])
        assert made.status_code == 201, made.text
        a = made.json()
        assert (a["role"], a["projectId"], a["jobId"], a["employeeId"]) == (
            "Mason", kit["project"], kit["job"], kit["e"],
        )  # fmt: skip
        assert client.get(path, headers=root).json() == [a]

        changed = patch(root, f"{path}/{a['id']}", role="Foreman", jobId=None)
        assert changed.status_code == 200, changed.text
        assert (changed.json()["role"], changed.json()["jobId"], changed.json()["version"]) == (
            "Foreman",
            None,
            2,
        )
        assert patch(root, f"{path}/{a['id']}", role=None).status_code == 422
        assert (
            patch(root, f"{path}/{a['id']}", projectId="x").status_code == 422
        )  # a person moves projects by new assignment

        assert client.delete(f"{path}/{a['id']}", headers=root).status_code == 204
        assert client.delete(f"{path}/{a['id']}", headers=root).status_code == 404
        assert client.get(path, headers=root).json() == []
        actions = [e["action"] for e in _events(site_ids=[kit["site"]], object_id=kit["e"])]
        assert actions[:3] == [
            "employees.assignment.removed",
            "employees.assignment.updated",
            "employees.assignment.added",
        ]

    def test_one_assignment_per_project_and_several_projects(self, root, kit):
        path = f"/v1/employees/{kit['e']}/assignments"
        assert post(root, path, projectId=kit["project"], role="Mason").status_code == 201
        assert post(root, path, projectId=kit["project"], role="Other").status_code == 409
        second = make_project("P2", "Mall", [kit["site"]])
        assert post(root, path, projectId=second, role="Carpenter").status_code == 201
        assert len(client.get(path, headers=root).json()) == 2

    def test_unknown_archived_and_foreign_projects_and_jobs(self, root, kit):
        path = f"/v1/employees/{kit['e']}/assignments"
        assert post(root, path, projectId="nope", role="Mason").status_code == 422
        other = make_project("P2", "Other", [kit["site"]])
        # A job of another project can't be used here.
        assert post(root, path, projectId=other, role="M", jobId=kit["job"]).status_code == 422
        assert post(root, path, projectId=kit["project"], role="M", jobId="nope").status_code == 422
        client.delete(f"/v1/projects/{other}", headers=root)
        assert post(root, path, projectId=other, role="M").status_code == 409
        client.delete(f"/v1/projects/{kit['project']}/jobs/{kit['job']}", headers=root)
        assert (
            post(root, path, projectId=kit["project"], role="M", jobId=kit["job"]).status_code
            == 409
        )

    @pytest.mark.parametrize("role", ["", "x" * 101, "bell\x07"])
    def test_bad_roles(self, root, kit, role):
        path = f"/v1/employees/{kit['e']}/assignments"
        assert post(root, path, projectId=kit["project"], role=role).status_code == 422

    def test_a_site_admin_only_assigns_projects_they_can_see(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        mine = make_project("P1", "Mine", [s1])
        theirs = make_project("P2", "Theirs", [s2])
        company = make_project("P3", "Company")
        e = make_employee("E1", site=s1)
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        path = f"/v1/employees/{e}/assignments"
        assert post(h, path, projectId=mine, role="Mason").status_code == 201
        assert post(h, path, projectId=theirs, role="Mason").status_code == 422
        assert post(h, path, projectId=company, role="Mason").status_code == 422

    def test_a_team_manager_reads_assignments_but_cannot_change_them(self, clock, root, kit):
        team = make_team("Crew", kit["site"])
        e = make_employee("E2", site=kit["site"], team=team)
        a = post(root, f"/v1/employees/{e}/assignments", projectId=kit["project"], role="M").json()
        h = signed_in(client, clock, "tom", ("manager_l3", "team", team))
        path = f"/v1/employees/{e}/assignments"
        assert client.get(path, headers=h).json()[0]["id"] == a["id"]
        assert post(h, path, projectId=kit["project"], role="X").status_code == 403
        assert client.delete(f"{path}/{a['id']}", headers=h).status_code == 403


class TestDeletingWhatPeopleBelongTo:
    def test_a_team_or_department_with_people_cannot_be_deleted(self, root):
        site = make_site("One")
        team = make_team("Crew", site)
        dept = make_department("Civil")
        e = make_employee("E1", site=site, team=team, department=dept)
        assert client.delete(f"/v1/teams/{team}", headers=root).status_code == 409
        assert client.delete(f"/v1/departments/{dept}", headers=root).status_code == 409
        patch(root, f"/v1/employees/{e}", teamId=None, departmentId=None)
        assert client.delete(f"/v1/teams/{team}", headers=root).status_code == 204
        assert client.delete(f"/v1/departments/{dept}", headers=root).status_code == 204

    def test_an_unknown_department_is_not_found_not_a_crash(self, root):
        assert client.delete("/v1/departments/nope", headers=root).status_code == 404


def test_a_device_can_still_be_paired_for_a_site_with_people(root):
    site = make_site("One")
    make_employee("E1", site=site)
    assert pair_code(site)
