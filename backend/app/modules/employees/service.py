"""Employees, contractors and their project assignments.

Rules:
- `code` (the company's own number) is unique in the company and fixed once made.
  A `type` is `employee` or `contractor`, also fixed; only contractors have an agency.
- Where someone works is a home site and optionally a team of that site. A team
  fixes the site; moving the site clears a team that works elsewhere. A person
  with neither is company-wide: only company-wide roles reach them.
- Contractors count against their agency's `headcount_cap` while active. Adding
  one, reactivating one, or moving one to another agency over the cap is refused
  (409 `headcount_cap_reached`).
- Deactivating (a leaver) keeps the record, sets `left_on`, disables the
  linked sign-in account (so the person can no longer sign in), and deletes
  their face templates and ends their privacy agreements. Reactivating does
  not turn the account back on: that is a separate, deliberate step.
- You can't deactivate yourself, nor the last Admin L1's account.
- An assignment puts an active person on an active project in a role, optionally
  on one of its jobs; one assignment per person per project.
- Every change is audited in the same transaction; changes carry the person's
  home site so site admins can read them. Every function commits.
"""

from typing import Any

from sqlalchemy import Connection, RowMapping

from app.core import svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound
from app.core.ids import new_id
from app.modules.agencies import service as agencies
from app.modules.audit import service as audit
from app.modules.jobs import service as jobs
from app.modules.org import service as org
from app.modules.privacy import service as privacy
from app.modules.roles import service as roles
from app.modules.users import service as users
from app.rbac.policy import Reach, Resource

from . import repo
from .models import employee_assignments as assignments
from .models import employees

TYPES = ("employee", "contractor")
STATUSES = ("active", "inactive")


def _record(
    conn: Connection,
    tenant_id: str,
    by: By,
    action: str,
    object_id: str,
    *,
    site_id: str | None,
    detail: dict[str, Any] | None = None,
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        **by.audit(),
        object_type="employee",
        object_id=object_id,
        site_id=site_id,
        detail=detail,
    )


# ------------------------------------------------------------ reading


def get(conn: Connection, tenant_id: str, employee_id: str) -> RowMapping:
    row = repo.get(conn, employees, employee_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def resource(conn: Connection, row: RowMapping, *, owner: bool = True) -> Resource:
    """Where the person sits, for the access rules. With [owner], their own
    account counts as theirs ("O" permissions); without, only the place does,
    which is what changing someone's record is judged on."""
    region_id = None
    if row["home_site_id"] is not None:
        region_id = org.get_site(conn, row["tenant_id"], row["home_site_id"])["region_id"]
    return Resource(
        row["tenant_id"],
        region_id=region_id,
        site_id=row["home_site_id"],
        team_id=row["team_id"],
        owner_user_id=row["user_id"] if owner else None,
    )


def reach_of(conn: Connection, tenant_id: str, reach: Reach, user_id: str) -> repo.Reach:
    """What a permission's reach covers, as people: everyone, those at certain
    sites (a region's sites included) or in certain teams, or only oneself."""
    if reach.tenant:
        return repo.Reach(tenant=True)
    sites = set(reach.sites) | set(org.site_ids_in_regions(conn, tenant_id, reach.regions))
    return repo.Reach(
        site_ids=frozenset(sites),
        team_ids=reach.teams,
        own_user_id=user_id if reach.own else None,
    )


def list_employees(
    conn: Connection,
    tenant_id: str,
    reach: Reach,
    user_id: str,
    *,
    site_id: str | None,
    team_id: str | None,
    agency_id: str | None,
    kind: str | None,
    status: str | None,
    search: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_employees(
        conn,
        tenant_id,
        reach_of(conn, tenant_id, reach, user_id),
        site_id=site_id,
        team_id=team_id,
        agency_id=agency_id,
        kind=kind,
        status=status,
        search=search.strip().lower() if search else None,
        limit=limit,
        after=svc.after(cursor),
    )
    return svc.page(rows, limit)


def ids_in_teams(conn: Connection, tenant_id: str, team_ids: frozenset[str]) -> list[str]:
    """Everyone who belongs to any of these teams."""
    return repo.ids_in_teams(conn, tenant_id, team_ids)


def get_many(conn: Connection, tenant_id: str, employee_ids: list[str]) -> dict[str, RowMapping]:
    """The given employees that exist in this company, by id (others are left out)."""
    return repo.ids_among(conn, tenant_id, employee_ids)


def headcounts(conn: Connection, agency_ids: list[str]) -> dict[str, int]:
    """Active contractors per agency."""
    return repo.active_contractors(conn, agency_ids)


def in_use(conn: Connection, kind: str, row_id: str) -> bool:
    """Whether any employee still belongs to this team or department."""
    column = {"team": "team_id", "department": "department_id"}[kind]
    return repo.count_where(conn, **{column: row_id}) > 0


# ------------------------------------------------- people and accounts


def find_for_punch(conn: Connection, tenant_id: str, ref: str) -> RowMapping | None:
    """Who a phone means by [ref] (an employee code or id), in this company only."""
    ref = ref.strip()
    return repo.find_by_code_or_id(conn, tenant_id, ref) if ref else None


def for_user(conn: Connection, tenant_id: str, user_id: str) -> RowMapping | None:
    row = repo.for_user(conn, user_id)
    return row if row is not None and row["tenant_id"] == tenant_id else None


def user_resource(
    conn: Connection, tenant_id: str, user_id: str, *, owner: bool = True
) -> Resource | None:
    """A sign-in account as an object the access rules can reach: it sits where
    its employee sits; an account with no employee belongs to the whole company.
    None when there is no such account here."""
    user = users.get(conn, user_id)
    if user is None or user["tenant_id"] != tenant_id:
        return None
    person = repo.for_user(conn, user_id)
    if person is not None:
        return resource(conn, person, owner=owner)
    return Resource(tenant_id, owner_user_id=user_id if owner else None)


def user_ids_in_reach(
    conn: Connection, tenant_id: str, reach: Reach, user_id: str
) -> list[str] | None:
    """Accounts a permission reaches; None means all of them (company-wide)."""
    if reach.tenant:
        return None
    ids = repo.user_ids_reached(conn, tenant_id, reach_of(conn, tenant_id, reach, user_id))
    if reach.own and user_id not in ids:
        ids.append(user_id)
    return ids


# ------------------------------------------------------------ places


def place(
    conn: Connection, tenant_id: str, team_id: str | None, home_site_id: str | None
) -> tuple[str | None, str | None, Resource]:
    """Checks a team and/or home site and returns them with the place as an
    object the access rules can reach. A team fixes the site."""
    if team_id is not None:
        try:
            team = org.get_team(conn, tenant_id, team_id)
        except NotFound:
            raise Invalid("There is no such team") from None
        if home_site_id is not None and home_site_id != team["site_id"]:
            raise Invalid("That team works at another site")
        home_site_id = team["site_id"]
    region_id = None
    if home_site_id is not None:
        try:
            site = org.get_site(conn, tenant_id, home_site_id)
        except NotFound:
            raise Invalid("There is no such site") from None
        if site["archived_at"] is not None:
            raise Invalid("That site is archived")
        region_id = site["region_id"]
    return (
        team_id,
        home_site_id,
        Resource(tenant_id, region_id=region_id, site_id=home_site_id, team_id=team_id),
    )


def resulting_place(
    conn: Connection, tenant_id: str, row: RowMapping, changes: dict[str, Any]
) -> tuple[str | None, str | None, Resource]:
    """Where the person will work once [changes] (columns) are made, checked,
    with the place as an object the access rules can reach. Moving the home
    site drops a team that works somewhere else; naming a team alone takes the
    person to that team's site."""
    site = changes["home_site_id"] if "home_site_id" in changes else row["home_site_id"]
    team = changes["team_id"] if "team_id" in changes else row["team_id"]
    if "team_id" in changes and "home_site_id" not in changes and team is not None:
        site = None  # a team of another site moves the person there
    if "home_site_id" in changes and "team_id" not in changes and team is not None:
        if org.get_team(conn, tenant_id, team)["site_id"] != site:
            team = None
    return place(conn, tenant_id, team, site)


def _department(conn: Connection, tenant_id: str, department_id: str | None) -> None:
    if department_id is None:
        return
    try:
        org.get_department(conn, tenant_id, department_id)
    except NotFound:
        raise Invalid("There is no such department") from None


def _take_a_place(conn: Connection, tenant_id: str, agency_id: str) -> None:
    """Locks the agency and refuses if it has no room for one more active contractor."""
    try:
        agency = agencies.open_for_work(conn, tenant_id, agency_id)
    except NotFound:
        raise Invalid("There is no such agency") from None
    active = headcounts(conn, [agency_id]).get(agency_id, 0)
    agencies.require_room(agency, active)


# ----------------------------------------------------------- employees


def create(
    conn: Connection,
    tenant_id: str,
    by: By,
    *,
    code: str,
    name: str,
    type_: str,
    agency_id: str | None,
    department_id: str | None,
    team_id: str | None,
    home_site_id: str | None,
    phone: str | None,
    joined_on: str | None,
) -> RowMapping:
    if type_ not in TYPES:
        raise Invalid("The type must be employee or contractor")
    if type_ == "employee" and agency_id is not None:
        raise Invalid("Only contractors have an agency")
    if type_ == "contractor" and agency_id is None:
        raise Invalid("A contractor needs an agency")
    team_id, home_site_id, _ = place(conn, tenant_id, team_id, home_site_id)
    _department(conn, tenant_id, department_id)
    if agency_id is not None:
        _take_a_place(conn, tenant_id, agency_id)
    employee_id = new_id()
    with svc.unique(conn, "There is already someone with that employee code"):
        repo.insert(
            conn,
            employees,
            {
                "id": employee_id,
                "tenant_id": tenant_id,
                "code": code,
                "name": name,
                "type": type_,
                "agency_id": agency_id,
                "department_id": department_id,
                "team_id": team_id,
                "home_site_id": home_site_id,
                "phone": phone,
                "joined_on": joined_on,
                "created_at": svc.now(),
            },
        )
    _record(
        conn,
        tenant_id,
        by,
        "employees.employee.created",
        employee_id,
        site_id=home_site_id,
        detail={"code": code, "type": type_},
    )
    conn.commit()
    return get(conn, tenant_id, employee_id)


def update(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes] (columns): name, phone, joined_on, department_id, team_id,
    home_site_id, agency_id, user_id. The code and type are fixed."""
    row = get(conn, tenant_id, employee_id)
    fields = dict(changes)
    if fields.get("name", "x") is None:
        raise Invalid("The name can't be empty")

    if "agency_id" in fields:
        if row["type"] != "contractor":
            raise Invalid("Only contractors have an agency")
        if fields["agency_id"] is None:
            raise Invalid("A contractor needs an agency")
        if fields["agency_id"] != row["agency_id"] and row["status"] == "active":
            _take_a_place(conn, tenant_id, fields["agency_id"])
        elif fields["agency_id"] != row["agency_id"]:
            try:
                agencies.open_for_work(conn, tenant_id, fields["agency_id"])
            except NotFound:
                raise Invalid("There is no such agency") from None

    if "team_id" in fields or "home_site_id" in fields:
        fields["team_id"], fields["home_site_id"], _ = resulting_place(conn, tenant_id, row, fields)

    if "department_id" in fields:
        _department(conn, tenant_id, fields["department_id"])

    linked: str | None = None
    unlinked: str | None = None
    if "user_id" in fields:
        new_user = fields["user_id"]
        if new_user is not None:
            account = users.get(conn, new_user)
            if account is None or account["tenant_id"] != tenant_id:
                raise Invalid("There is no such account")
            other = repo.for_user(conn, new_user)
            if other is not None and other["id"] != employee_id:
                raise Conflict("That account belongs to another employee")
            if new_user != row["user_id"]:
                linked = new_user
        if row["user_id"] is not None and new_user != row["user_id"]:
            unlinked = row["user_id"]

    if fields:
        with svc.unique(conn, "That account is already linked to an employee"):
            svc.apply(conn, employees, employee_id, fields, version)
        site_id = fields.get("home_site_id", row["home_site_id"])
        _record(
            conn,
            tenant_id,
            by,
            "employees.employee.updated",
            employee_id,
            site_id=site_id,
            detail={"fields": ",".join(sorted(fields))},
        )
        if unlinked is not None:
            _record(
                conn, tenant_id, by, "employees.employee.account_unlinked", employee_id,
                site_id=site_id, detail={"user_id": unlinked},
            )  # fmt: skip
        if linked is not None:
            _record(
                conn, tenant_id, by, "employees.employee.account_linked", employee_id,
                site_id=site_id, detail={"user_id": linked},
            )  # fmt: skip
        conn.commit()
    return get(conn, tenant_id, employee_id)


def deactivate(
    conn: Connection, tenant_id: str, by: By, employee_id: str, left_on: str | None
) -> RowMapping:
    row = get(conn, tenant_id, employee_id)
    if row["status"] == "inactive":
        return row
    account_id = row["user_id"]
    if account_id is not None:
        if account_id == by.user_id:
            raise Conflict("You can't deactivate your own record")
        if roles.is_last_admin(conn, tenant_id, account_id):
            raise Conflict("That is the last Admin L1; make someone else one first")
    day = left_on or svc.today()
    if row["joined_on"] is not None and day < row["joined_on"]:
        raise Invalid("The leaving day can't be before the joining day")
    svc.apply(conn, employees, employee_id, {"status": "inactive", "left_on": day}, None)
    # Someone who leaves no longer has a face on file, and their agreements end.
    privacy.end_all(conn, tenant_id, by, row)
    if account_id is not None:
        users.set_disabled(
            conn,
            account_id,
            True,
            actor_user_id=by.user_id,
            actor_label=by.label,
            site_id=row["home_site_id"],
        )
    _record(
        conn,
        tenant_id,
        by,
        "employees.employee.deactivated",
        employee_id,
        site_id=row["home_site_id"],
        detail={"left_on": day, "account_disabled": account_id is not None},
    )
    conn.commit()
    return get(conn, tenant_id, employee_id)


def reactivate(conn: Connection, tenant_id: str, by: By, employee_id: str) -> RowMapping:
    row = get(conn, tenant_id, employee_id)
    if row["status"] == "active":
        return row
    if row["agency_id"] is not None:
        _take_a_place(conn, tenant_id, row["agency_id"])
    svc.apply(conn, employees, employee_id, {"status": "active", "left_on": None}, None)
    _record(
        conn,
        tenant_id,
        by,
        "employees.employee.reactivated",
        employee_id,
        site_id=row["home_site_id"],
    )
    conn.commit()
    return get(conn, tenant_id, employee_id)


def create_account(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee_id: str,
    *,
    username: str,
    display_name: str,
    email: str | None,
    password: str,
) -> str:
    """Makes a sign-in account for an active employee, who must change the
    password the first time. Returns the new account's id."""
    row = get(conn, tenant_id, employee_id)
    if row["user_id"] is not None:
        raise Conflict("That employee already has an account")
    if row["status"] != "active":
        raise Conflict("That employee is inactive")
    account_id = users.create_user(
        conn,
        tenant_id,
        username,
        display_name,
        password,
        email,
        actor_user_id=by.user_id,
        actor_label=by.label,
        must_change_password=True,
        site_id=row["home_site_id"],
    )
    with svc.unique(conn, "That employee already has an account"):
        svc.apply(conn, employees, employee_id, {"user_id": account_id}, None)
    _record(
        conn, tenant_id, by, "employees.employee.account_linked", employee_id,
        site_id=row["home_site_id"], detail={"user_id": account_id},
    )  # fmt: skip
    conn.commit()
    return account_id


# --------------------------------------------------------- assignments


def list_assignments(conn: Connection, tenant_id: str, employee_id: str) -> list[RowMapping]:
    get(conn, tenant_id, employee_id)
    return repo.assignments_of(conn, employee_id)


def get_assignment(
    conn: Connection, tenant_id: str, employee_id: str, assignment_id: str
) -> RowMapping:
    row = repo.get_assignment(conn, assignment_id)
    if row is None or row["tenant_id"] != tenant_id or row["employee_id"] != employee_id:
        raise NotFound()
    return row


def _job_of(conn: Connection, tenant_id: str, project_id: str, job_id: str | None) -> None:
    if job_id is None:
        return
    try:
        job = jobs.get_job(conn, tenant_id, project_id, job_id)
    except NotFound:
        raise Invalid("There is no such job in that project") from None
    if job["archived_at"] is not None:
        raise Conflict("That job is archived")


def add_assignment(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee_id: str,
    *,
    project_id: str,
    role: str,
    job_id: str | None,
) -> RowMapping:
    person = get(conn, tenant_id, employee_id)
    if person["status"] != "active":
        raise Conflict("That employee is inactive")
    try:
        project = jobs.get_project(conn, tenant_id, project_id)
    except NotFound:
        raise Invalid("There is no such project") from None
    if project["archived_at"] is not None:
        raise Conflict("That project is archived")
    _job_of(conn, tenant_id, project_id, job_id)
    assignment_id = new_id()
    with svc.unique(conn, "They already work on that project; change the role instead"):
        repo.insert(
            conn,
            assignments,
            {
                "id": assignment_id,
                "tenant_id": tenant_id,
                "employee_id": employee_id,
                "project_id": project_id,
                "job_id": job_id,
                "role": role,
                "created_at": svc.now(),
            },
        )
    _record(
        conn,
        tenant_id,
        by,
        "employees.assignment.added",
        employee_id,
        site_id=person["home_site_id"],
        detail={"project_id": project_id, "role": role},
    )
    conn.commit()
    return get_assignment(conn, tenant_id, employee_id, assignment_id)


def update_assignment(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee_id: str,
    assignment_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes] (columns): role, job_id."""
    person = get(conn, tenant_id, employee_id)
    current = get_assignment(conn, tenant_id, employee_id, assignment_id)
    if "role" in changes and changes["role"] is None:
        raise Invalid("The role can't be empty")
    if "job_id" in changes:
        _job_of(conn, tenant_id, current["project_id"], changes["job_id"])
    if changes:
        svc.apply(conn, assignments, assignment_id, changes, version)
        _record(
            conn,
            tenant_id,
            by,
            "employees.assignment.updated",
            employee_id,
            site_id=person["home_site_id"],
            detail={"project_id": current["project_id"], "fields": ",".join(sorted(changes))},
        )
        conn.commit()
    return get_assignment(conn, tenant_id, employee_id, assignment_id)


def remove_assignment(
    conn: Connection, tenant_id: str, by: By, employee_id: str, assignment_id: str
) -> None:
    person = get(conn, tenant_id, employee_id)
    current = get_assignment(conn, tenant_id, employee_id, assignment_id)
    repo.delete(conn, assignments, assignment_id)
    _record(
        conn,
        tenant_id,
        by,
        "employees.assignment.removed",
        employee_id,
        site_id=person["home_site_id"],
        detail={"project_id": current["project_id"]},
    )
    conn.commit()
