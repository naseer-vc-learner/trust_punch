"""HTTP for employees, contractors and their project assignments.

    /v1/employees                         list, create, get, change
    /v1/employees/{id}/deactivate         a leaver: record kept, account disabled
    /v1/employees/{id}/reactivate         back on the books (the account stays off)
    /v1/employees/{id}/assignments        list, add, change, remove: project + role + job

Reading follows `users.read`: a site admin sees the people at their site, a
team manager their team, a person only themselves. Changing someone is judged
on where they work, never on being the person themselves, so nobody can move
or promote their own record. Someone who works nowhere in particular
(no home site) is for company-wide roles. Anything out of reach looks missing.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid
from app.core.schemas import Code, Day, Name, Page, Phone, Strict
from app.modules.jobs import service as jobs
from app.modules.org import service as org
from app.modules.roles.deps import Access, require
from app.rbac.policy import Resource

from . import service

router = APIRouter(tags=["employees"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Ref = Annotated[str, Field(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]
Kind = Literal["employee", "contractor"]


class Stamped(BaseModel):
    id: str
    version: int
    createdAt: str
    updatedAt: str | None


class EmployeeOut(Stamped):
    code: str
    name: str
    type: str
    agencyId: str | None
    departmentId: str | None
    teamId: str | None
    homeSiteId: str | None
    userId: str | None
    phone: str | None
    status: str
    joinedOn: str | None
    leftOn: str | None


class AssignmentOut(Stamped):
    employeeId: str
    projectId: str
    jobId: str | None
    role: str


class EmployeeCreate(Strict):
    code: Code
    name: Name
    type: Kind = "employee"
    agencyId: Ref | None = None
    departmentId: Ref | None = None
    teamId: Ref | None = None
    homeSiteId: Ref | None = None
    phone: Phone | None = None
    joinedOn: Day | None = None


class EmployeePatch(Strict):
    name: Name | None = None
    agencyId: Ref | None = None
    departmentId: Ref | None = None
    teamId: Ref | None = None
    homeSiteId: Ref | None = None
    userId: Ref | None = None
    phone: Phone | None = None
    joinedOn: Day | None = None
    version: int | None = None


class Leaving(Strict):
    leftOn: Day | None = None  # default: today


class AssignmentCreate(Strict):
    projectId: Ref
    role: Name
    jobId: Ref | None = None


class AssignmentPatch(Strict):
    role: Name | None = None
    jobId: Ref | None = None
    version: int | None = None


_COLUMNS = {
    "agencyId": "agency_id",
    "departmentId": "department_id",
    "teamId": "team_id",
    "homeSiteId": "home_site_id",
    "userId": "user_id",
    "joinedOn": "joined_on",
    "jobId": "job_id",
}


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _employee(r: RowMapping) -> EmployeeOut:
    return EmployeeOut(
        id=r["id"],
        version=r["version"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
        code=r["code"],
        name=r["name"],
        type=r["type"],
        agencyId=r["agency_id"],
        departmentId=r["department_id"],
        teamId=r["team_id"],
        homeSiteId=r["home_site_id"],
        userId=r["user_id"],
        phone=r["phone"],
        status=r["status"],
        joinedOn=r["joined_on"],
        leftOn=r["left_on"],
    )


def _assignment(r: RowMapping) -> AssignmentOut:
    return AssignmentOut(
        id=r["id"],
        version=r["version"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
        employeeId=r["employee_id"],
        projectId=r["project_id"],
        jobId=r["job_id"],
        role=r["role"],
    )


def _changes(body: BaseModel) -> dict[str, object]:
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    return {_COLUMNS.get(k, k): v for k, v in sent.items()}


def _reachable(access: Access, conn: Conn, employee_id: str, *, manage: bool) -> RowMapping:
    """The employee, if the caller's permission reaches them (for changing:
    where they work, never "it's me"); otherwise they look like they don't exist."""
    row = service.get(conn, _tenant(access), employee_id)
    access.check(service.resource(conn, row, owner=not manage))
    return row


def _check_place(access: Access, place: Resource, team_id: str | None) -> None:
    """The place a person is put at must be one the caller manages; a place
    they can't reach looks like one that doesn't exist."""
    if place.site_id is None:
        if not access.reach.tenant:
            raise HTTPException(
                403, "Only company-wide roles may place someone nowhere in particular"
            )
    elif not access.allows(place):
        raise Invalid("There is no such team" if team_id is not None else "There is no such site")


# --------------------------------------------------------------- employees


@router.get("/employees", response_model=Page[EmployeeOut])
def list_employees(
    access: Annotated[Access, require("users.read")],
    conn: Conn,
    siteId: Annotated[str | None, Query(max_length=64)] = None,
    teamId: Annotated[str | None, Query(max_length=64)] = None,
    agencyId: Annotated[str | None, Query(max_length=64)] = None,
    type: Annotated[Kind | None, Query()] = None,
    status: Annotated[Literal["active", "inactive"] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[EmployeeOut]:
    rows, nxt = service.list_employees(
        conn,
        _tenant(access),
        access.reach,
        access.principal.user_id,
        site_id=siteId,
        team_id=teamId,
        agency_id=agencyId,
        kind=type,
        status=status,
        search=q,
        limit=limit,
        cursor=cursor,
    )
    return Page(items=[_employee(r) for r in rows], nextCursor=nxt)


@router.post("/employees", response_model=EmployeeOut, status_code=201)
def create_employee(
    body: EmployeeCreate, access: Annotated[Access, require("users.create")], conn: Conn
) -> EmployeeOut:
    team, _, place = service.place(conn, _tenant(access), body.teamId, body.homeSiteId)
    _check_place(access, place, team)
    row = service.create(
        conn,
        _tenant(access),
        _by(access),
        code=body.code,
        name=body.name,
        type_=body.type,
        agency_id=body.agencyId,
        department_id=body.departmentId,
        team_id=body.teamId,
        home_site_id=body.homeSiteId,
        phone=body.phone,
        joined_on=body.joinedOn,
    )
    return _employee(row)


@router.get("/employees/{employee_id}", response_model=EmployeeOut)
def get_employee(
    employee_id: Id, access: Annotated[Access, require("users.read")], conn: Conn
) -> EmployeeOut:
    return _employee(_reachable(access, conn, employee_id, manage=False))


@router.patch("/employees/{employee_id}", response_model=EmployeeOut)
def update_employee(
    employee_id: Id,
    body: EmployeePatch,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> EmployeeOut:
    current = _reachable(access, conn, employee_id, manage=True)
    changes = _changes(body)
    if "team_id" in changes or "home_site_id" in changes:
        # They must also be able to manage the place the person is moving to.
        team, site, place = service.resulting_place(conn, _tenant(access), current, changes)
        _check_place(access, place, team)
    if "user_id" in changes and not access.reach.tenant:
        raise HTTPException(403, "Only company-wide roles may link or unlink an account")
    row = service.update(conn, _tenant(access), _by(access), employee_id, changes, body.version)
    return _employee(row)


@router.post("/employees/{employee_id}/deactivate", response_model=EmployeeOut)
def deactivate_employee(
    employee_id: Id,
    access: Annotated[Access, require("users.deactivate")],
    conn: Conn,
    body: Leaving | None = None,
) -> EmployeeOut:
    _reachable(access, conn, employee_id, manage=True)
    row = service.deactivate(
        conn, _tenant(access), _by(access), employee_id, body.leftOn if body else None
    )
    return _employee(row)


@router.post("/employees/{employee_id}/reactivate", response_model=EmployeeOut)
def reactivate_employee(
    employee_id: Id, access: Annotated[Access, require("users.deactivate")], conn: Conn
) -> EmployeeOut:
    _reachable(access, conn, employee_id, manage=True)
    return _employee(service.reactivate(conn, _tenant(access), _by(access), employee_id))


# ------------------------------------------------------------ assignments


def _project_in_reach(access: Access, conn: Conn, project_id: str) -> None:
    """The project must be one the caller can see (`jobs.read`); otherwise it
    looks like it doesn't exist."""
    seen = Access(access.principal, access.actor, "jobs.read")
    visible = org.visible_site_ids(conn, _tenant(access), seen.reach)
    if not seen.reach.anything or not jobs.project_visible(conn, project_id, visible):
        raise Invalid("There is no such project")


@router.get("/employees/{employee_id}/assignments", response_model=list[AssignmentOut])
def list_assignments(
    employee_id: Id, access: Annotated[Access, require("users.read")], conn: Conn
) -> list[AssignmentOut]:
    _reachable(access, conn, employee_id, manage=False)
    return [_assignment(r) for r in service.list_assignments(conn, _tenant(access), employee_id)]


@router.post("/employees/{employee_id}/assignments", response_model=AssignmentOut, status_code=201)
def add_assignment(
    employee_id: Id,
    body: AssignmentCreate,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> AssignmentOut:
    _reachable(access, conn, employee_id, manage=True)
    _project_in_reach(access, conn, body.projectId)
    row = service.add_assignment(
        conn,
        _tenant(access),
        _by(access),
        employee_id,
        project_id=body.projectId,
        role=body.role,
        job_id=body.jobId,
    )
    return _assignment(row)


@router.patch("/employees/{employee_id}/assignments/{assignment_id}", response_model=AssignmentOut)
def update_assignment(
    employee_id: Id,
    assignment_id: Id,
    body: AssignmentPatch,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> AssignmentOut:
    _reachable(access, conn, employee_id, manage=True)
    row = service.update_assignment(
        conn, _tenant(access), _by(access), employee_id, assignment_id, _changes(body), body.version
    )
    return _assignment(row)


@router.delete("/employees/{employee_id}/assignments/{assignment_id}", status_code=204)
def remove_assignment(
    employee_id: Id,
    assignment_id: Id,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> Response:
    _reachable(access, conn, employee_id, manage=True)
    service.remove_assignment(conn, _tenant(access), _by(access), employee_id, assignment_id)
    return Response(status_code=204)
