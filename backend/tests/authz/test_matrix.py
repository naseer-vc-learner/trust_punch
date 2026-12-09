"""The permission matrix, cell by cell, and deny-by-default routing.

For every role x permission, a person holding just that role at its home
scope is checked against four objects: one inside their scope, one elsewhere
in the company, their own record elsewhere, and one in another company. The
expected answer comes from the cell's meaning (T / O / home scope / none),
so every one of the matrix's cells is proven, not just a sample.
"""

import pytest
from fastapi import APIRouter, FastAPI

from app.core.access import route_access, unmarked_routes, verify_routes
from app.main import create_app
from app.modules.roles.deps import require
from app.rbac import policy
from app.rbac.permissions import ASSIGNABLE_AT, HOME, MATRIX, RANK, ROLES
from app.rbac.policy import Actor, Grant, Resource

ME, T1, T2 = "u-me", "tenant-1", "tenant-2"

# Where each home letter is assigned for these tests.
HOME_GRANT = {
    "T": ("tenant", T1),
    "R": ("region", "r1"),
    "S": ("site", "s1"),
    "M": ("team", "m1"),
    "F": ("team", "m1"),
    "O": ("tenant", T1),
}

INSIDE = Resource(T1, region_id="r1", site_id="s1", team_id="m1", owner_user_id="u-other")
ELSEWHERE = Resource(T1, region_id="r2", site_id="s2", team_id="m2", owner_user_id="u-other")
OWN_ELSEWHERE = Resource(T1, region_id="r2", site_id="s2", team_id="m2", owner_user_id=ME)
OTHER_TENANT = Resource(T2, region_id="r1", site_id="s1", team_id="m1", owner_user_id=ME)
OBJECTS = {
    "inside": INSIDE,
    "elsewhere": ELSEWHERE,
    "own": OWN_ELSEWHERE,
    "other_tenant": OTHER_TENANT,
}


def _expected(letter: str | None) -> dict[str, bool]:
    if letter is None:
        return dict.fromkeys(OBJECTS, False)
    if letter == "T":
        return {"inside": True, "elsewhere": True, "own": True, "other_tenant": False}
    if letter == "O":
        return {"inside": False, "elsewhere": False, "own": True, "other_tenant": False}
    return {"inside": True, "elsewhere": False, "own": False, "other_tenant": False}


def _actor(role: str) -> Actor:
    scope_type, scope_id = HOME_GRANT[HOME[role]]
    return Actor(ME, T1, (Grant(role, scope_type, scope_id),))


CELLS = [(role, perm) for perm in sorted(MATRIX) for role in ROLES]


@pytest.mark.parametrize(("role", "permission"), CELLS)
def test_every_cell_means_what_it_says(role, permission):
    actor = _actor(role)
    letter = MATRIX[permission].get(role)
    got = {name: policy.allows(actor, permission, obj) for name, obj in OBJECTS.items()}
    assert got == _expected(letter), (role, permission, letter)
    assert policy.has_permission(actor, permission) is (letter is not None)


@pytest.mark.parametrize(("role", "permission"), CELLS)
def test_every_letter_is_t_o_or_the_roles_own_scope(role, permission):
    letter = MATRIX[permission].get(role)
    assert letter in (None, "T", "O", HOME[role]), (role, permission, letter)


def test_roles_are_consistent():
    assert set(RANK) == set(HOME) == set(ASSIGNABLE_AT) == set(ROLES)
    assert sorted(RANK.values(), reverse=True) == [RANK[r] for r in ROLES]
    # Only supervisors recommend; nobody else holds those two.
    assert set(MATRIX["corrections.recommend"]) == {"supervisor"}
    assert set(MATRIX["leave.recommend"]) == {"supervisor"}
    # Everyone may act on their own punches, leave and timesheets.
    for perm in ("punch.create", "leave.apply", "corrections.request", "activity.submit"):
        assert MATRIX[perm] == dict.fromkeys(ROLES, "O")


def test_a_region_wide_role_assigned_tenant_wide_reaches_everything():
    actor = Actor(ME, T1, (Grant("admin_l2", "tenant", T1),))
    assert policy.allows(actor, "users.read", ELSEWHERE)
    assert not policy.allows(actor, "users.read", OTHER_TENANT)


def test_reach_lists_what_a_person_covers():
    actor = Actor(ME, T1, (Grant("manager_l2", "site", "s1"), Grant("supervisor", "team", "m9")))
    r = policy.reach(actor, "attendance.read")
    assert (r.tenant, r.sites, r.teams, r.own) == (False, {"s1"}, {"m9"}, False)
    assert policy.reach(actor, "corrections.recommend").teams == {"m9"}
    assert not policy.reach(actor, "payroll.run").anything


def test_rank_over_counts_only_grants_reaching_the_target():
    actor = Actor(ME, T1, (Grant("admin_l3", "site", "s1"), Grant("manager_l2", "site", "s2")))
    assert policy.rank_over(actor, "roles.assign", Resource(T1, site_id="s1")) == 80
    assert policy.rank_over(actor, "roles.assign", Resource(T1, site_id="s2")) == 60
    assert policy.rank_over(actor, "roles.assign", Resource(T1, site_id="s3")) == 0


class TestDenyByDefault:
    def test_every_route_declares_who_may_call_it(self):
        app = create_app()
        found = route_access(app)
        # The walk must really see the routes (included routers too), or
        # "nothing unmarked" would mean nothing.
        assert len(found) >= 25
        assert unmarked_routes(app) == []

    def test_an_undeclared_route_stops_the_app_from_starting(self):
        app = FastAPI()

        @app.get("/oops")
        def oops() -> dict:
            return {}

        with pytest.raises(RuntimeError, match="/oops"):
            verify_routes(app)

    def test_an_undeclared_route_in_an_included_router_is_caught(self):
        router = APIRouter()

        @router.get("/hidden")
        def hidden() -> dict:
            return {}

        app = FastAPI()
        app.include_router(router, prefix="/v1")
        with pytest.raises(RuntimeError, match="/v1/hidden"):
            verify_routes(app)

    def test_an_app_with_no_visible_routes_refuses_to_start(self):
        with pytest.raises(RuntimeError, match="No API routes"):
            verify_routes(FastAPI())

    def test_a_misspelt_permission_fails_at_import(self):
        with pytest.raises(ValueError, match="unknown permission"):
            require("users.raed")

    def test_route_access_is_what_we_expect(self):
        kinds = {(r.methods[0], r.path): r.kinds for r in route_access(create_app())}
        assert "public" in kinds[("POST", "/v1/auth/login")]
        assert "device" in kinds[("POST", "/v1/punches:batch")]
        assert "device" in kinds[("GET", "/v1/devices/me/open-session")]
        assert "device" in kinds[("GET", "/v1/devices/me")]
        assert "self" in kinds[("GET", "/v1/me")]
        assert "perm:roles.assign" in kinds[("POST", "/v1/users/{user_id}/roles")]
        assert "perm:users.read" in kinds[("GET", "/v1/users/{user_id}/roles")]
        assert "perm:audit.read" in kinds[("GET", "/v1/audit-events")]
        assert "perm:audit.read" in kinds[("GET", "/v1/audit-events/verify")]
        assert "public" in kinds[("POST", "/v1/auth/mfa/verify")]
        assert "self" in kinds[("POST", "/v1/auth/mfa/step-up")]
        assert "self" in kinds[("POST", "/v1/me/mfa/totp/setup")]
        assert "self" in kinds[("GET", "/v1/me/sessions")]
        assert "self" in kinds[("PATCH", "/v1/me")]
        assert "self" in kinds[("GET", "/v1/privacy/notices")]


class TestDayOneRoutesAreGated:
    """The structure, project and device routes each name the permission they need."""

    EXPECTED = {
        ("GET", "/v1/tenant"): "tenant.read",
        ("PATCH", "/v1/tenant"): "tenant.update",
        ("GET", "/v1/regions"): "sites.read",
        ("POST", "/v1/regions"): "sites.create",
        ("PATCH", "/v1/regions/{region_id}"): "sites.update",
        ("DELETE", "/v1/regions/{region_id}"): "sites.delete",
        ("GET", "/v1/sites"): "sites.read",
        ("POST", "/v1/sites"): "sites.create",
        ("PATCH", "/v1/sites/{site_id}"): "sites.update",
        ("DELETE", "/v1/sites/{site_id}"): "sites.delete",
        ("POST", "/v1/sites/{site_id}/geofences"): "geofences.manage",
        ("GET", "/v1/teams"): "users.read",
        ("POST", "/v1/teams"): "users.create",
        ("GET", "/v1/departments"): "users.read",
        ("POST", "/v1/departments"): "users.create",
        ("GET", "/v1/projects"): "jobs.read",
        ("POST", "/v1/projects"): "jobs.manage",
        ("POST", "/v1/projects/{project_id}/sites"): "jobs.manage",
        ("GET", "/v1/projects/{project_id}/jobs"): "jobs.read",
        ("POST", "/v1/projects/{project_id}/jobs"): "jobs.manage",
        ("POST", "/v1/pair-codes"): "kiosks.manage",
        ("GET", "/v1/devices"): "devices.block",
        ("POST", "/v1/devices/{device_id}/block"): "devices.block",
        ("POST", "/v1/devices/{device_id}/unblock"): "devices.block",
        # Day 7
        ("GET", "/v1/employees"): "users.read",
        ("POST", "/v1/employees"): "users.create",
        ("GET", "/v1/employees/{employee_id}"): "users.read",
        ("PATCH", "/v1/employees/{employee_id}"): "users.update",
        ("POST", "/v1/employees/{employee_id}/deactivate"): "users.deactivate",
        ("POST", "/v1/employees/{employee_id}/reactivate"): "users.deactivate",
        ("GET", "/v1/employees/{employee_id}/assignments"): "users.read",
        ("POST", "/v1/employees/{employee_id}/assignments"): "users.update",
        ("PATCH", "/v1/employees/{employee_id}/assignments/{assignment_id}"): "users.update",
        ("DELETE", "/v1/employees/{employee_id}/assignments/{assignment_id}"): "users.update",
        ("GET", "/v1/agencies"): "users.read",
        ("POST", "/v1/agencies"): "users.create",
        ("PATCH", "/v1/agencies/{agency_id}"): "users.create",
        ("DELETE", "/v1/agencies/{agency_id}"): "users.create",
        ("GET", "/v1/agencies/{agency_id}/documents"): "users.read",
        ("POST", "/v1/agencies/{agency_id}/documents"): "users.update",
        ("DELETE", "/v1/agencies/{agency_id}/documents/{document_id}"): "users.update",
        ("GET", "/v1/agency-documents"): "users.read",
        ("GET", "/v1/users"): "users.read",
        ("POST", "/v1/users"): "users.create",
        ("GET", "/v1/users/{user_id}"): "users.read",
        ("PATCH", "/v1/users/{user_id}"): "users.update",
        ("POST", "/v1/users/{user_id}/disable"): "users.deactivate",
        ("POST", "/v1/users/{user_id}/enable"): "users.deactivate",
        # Day 8
        ("GET", "/v1/shifts"): "shifts.read",
        ("POST", "/v1/shifts"): "shifts.manage",
        ("GET", "/v1/shifts/{template_id}"): "shifts.read",
        ("PATCH", "/v1/shifts/{template_id}"): "shifts.manage",
        ("DELETE", "/v1/shifts/{template_id}"): "shifts.manage",
        ("GET", "/v1/shift-assignments"): "shifts.read",
        ("POST", "/v1/shift-assignments"): "shifts.assign",
        ("POST", "/v1/shift-assignments:bulk"): "shifts.assign",
        ("DELETE", "/v1/shift-assignments/{assignment_id}"): "shifts.assign",
        ("POST", "/v1/shift-assignments/{assignment_id}/accept"): "shifts.respond",
        ("POST", "/v1/shift-assignments/{assignment_id}/decline"): "shifts.respond",
        ("GET", "/v1/employees/{employee_id}/schedule"): "shifts.read",
        ("GET", "/v1/weekly-offs"): "shifts.read",
        ("POST", "/v1/weekly-offs"): "shifts.manage",
        ("PATCH", "/v1/weekly-offs/{rule_id}"): "shifts.manage",
        ("DELETE", "/v1/weekly-offs/{rule_id}"): "shifts.manage",
        ("GET", "/v1/holidays"): "shifts.read",
        ("POST", "/v1/holidays"): "shifts.manage",
        ("PATCH", "/v1/holidays/{holiday_id}"): "shifts.manage",
        ("DELETE", "/v1/holidays/{holiday_id}"): "shifts.manage",
        # Day 9
        ("GET", "/v1/sync/roster"): "sites.read",
        ("GET", "/v1/sync/config"): "sites.read",
        ("GET", "/v1/policies"): "policies.read",
        ("POST", "/v1/policies"): "policies.edit",
        ("GET", "/v1/policies/{policy_id}"): "policies.read",
        ("PATCH", "/v1/policies/{policy_id}"): "policies.edit",
        ("POST", "/v1/policies/{policy_id}/publish"): "policies.publish",
        ("POST", "/v1/policies:simulate"): "policies.edit",
        ("POST", "/v1/devices/{device_id}/bind"): "users.update",
        ("POST", "/v1/devices/{device_id}/unbind"): "users.update",
        # Day 10
        ("GET", "/v1/employees/{employee_id}/consents"): "face.enroll",
        ("POST", "/v1/employees/{employee_id}/consents"): "face.enroll",
        ("POST", "/v1/employees/{employee_id}/consents/{consent_id}/withdraw"): "face.enroll",
        ("GET", "/v1/employees/{employee_id}/face-templates"): "face.enroll",
        ("POST", "/v1/employees/{employee_id}/face-templates"): "face.enroll",
        ("DELETE", "/v1/employees/{employee_id}/face-templates"): "face.delete",
        # Day 13
        ("GET", "/v1/attendance/days"): "attendance.read",
        ("GET", "/v1/attendance/live"): "attendance.live",
        ("GET", "/v1/attendance/exceptions"): "attendance.verify",
        ("POST", "/v1/attendance/days/{day_id}/verify"): "attendance.verify",
        # Day 14
        ("POST", "/v1/corrections"): "corrections.request",
        ("GET", "/v1/corrections"): "attendance.read",
        ("POST", "/v1/corrections/{correction_id}/recommend"): "corrections.recommend",
        ("POST", "/v1/corrections/{correction_id}/approve"): "corrections.approve",
        ("POST", "/v1/corrections/{correction_id}/reject"): "corrections.approve",
        ("POST", "/v1/corrections/{correction_id}/withdraw"): "corrections.request",
        ("GET", "/v1/overtime"): "overtime.approve",
        ("POST", "/v1/overtime/{day_id}/approve"): "overtime.approve",
        ("POST", "/v1/overtime/{day_id}/reject"): "overtime.approve",
    }

    def test_each_route_needs_the_permission_it_should(self):
        kinds = {(r.methods[0], r.path): r.kinds for r in route_access(create_app())}
        for route, permission in self.EXPECTED.items():
            assert route in kinds, f"{route} is not served"
            assert f"perm:{permission}" in kinds[route], route

    def test_nothing_under_the_new_paths_is_public(self):
        prefixes = (
            "/v1/tenant", "/v1/regions", "/v1/sites", "/v1/teams", "/v1/departments",
            "/v1/projects", "/v1/pair-codes", "/v1/employees", "/v1/agencies", "/v1/agency-documents",
            "/v1/users", "/v1/shifts", "/v1/shift-assignments", "/v1/weekly-offs", "/v1/holidays", "/v1/policies",
            "/v1/sync", "/v1/attendance/days", "/v1/attendance/live", "/v1/attendance/exceptions",
            "/v1/corrections", "/v1/overtime",
        )  # fmt: skip
        for r in route_access(create_app()):
            if r.path.startswith(prefixes) or r.path.startswith("/v1/devices/{"):
                assert "public" not in r.kinds, (r.methods, r.path)
