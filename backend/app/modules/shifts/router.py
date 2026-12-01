"""HTTP for scheduling.

    /v1/shifts                       shift templates: list, create, get, change, archive (DELETE)
    /v1/shift-assignments            who works which shift on which day: list, assign one, remove
    /v1/shift-assignments:bulk       roster many people over a range in one go
    /v1/shift-assignments/{id}/accept | decline    the person's answer
    /v1/employees/{id}/schedule      one person's days: shifts, weekly off, holiday
    /v1/weekly-offs                  weekly-off rules (company, site or team)
    /v1/holidays                     holiday calendar (company or site)

Reading follows `shifts.read`: a site admin sees their site's shifts and
rosters, a team manager their team's people, a person their own days. Making
templates, weekly offs and holidays needs `shifts.manage` at the site (or
company-wide for company-wide ones); rostering needs `shifts.assign` over both
the site worked at and the person. Anything out of reach looks missing.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid, NotFound
from app.core.schemas import Day, Name, Page, Strict, TimeOfDay, Weekdays
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.roles.deps import Access, require
from app.rbac.policy import Resource

from . import service

router = APIRouter(tags=["shifts"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Ref = Annotated[str, Field(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]
Status = Literal["pending", "accepted", "declined"]


class Stamped(BaseModel):
    id: str
    version: int
    createdAt: str
    updatedAt: str | None


class TemplateOut(Stamped):
    siteId: str | None
    name: str
    startTime: str
    durationMinutes: int
    endTime: str
    overnight: bool  # ends the next morning
    graceMinutes: int
    breakMinutes: int
    days: list[int]
    archivedAt: str | None


class AssignmentOut(BaseModel):
    id: str
    version: int
    employeeId: str
    day: str
    templateId: str
    templateName: str
    startTime: str
    durationMinutes: int
    siteId: str
    status: str
    respondedAt: str | None
    declineReason: str | None


class WeeklyOffOut(Stamped):
    siteId: str | None
    teamId: str | None
    name: str | None
    days: list[int]
    startsOn: str
    endsOn: str | None


class HolidayOut(Stamped):
    siteId: str | None
    day: str
    name: str


class ScheduleDay(BaseModel):
    day: str
    weekday: int
    weeklyOff: bool
    holiday: str | None
    assignments: list[AssignmentOut]


class BulkResult(BaseModel):
    created: int
    skipped: dict[str, int]


class TemplateCreate(Strict):
    siteId: Ref | None = None  # none: usable at any site (company-wide roles only)
    name: Name
    startTime: TimeOfDay
    durationMinutes: int = Field(ge=service.MIN_DURATION, le=service.MAX_DURATION)
    graceMinutes: int = Field(default=10, ge=0, le=service.MAX_GRACE)
    breakMinutes: int = Field(default=0, ge=0, le=service.MAX_BREAK)
    days: Weekdays = [1, 2, 3, 4, 5]


class TemplatePatch(Strict):
    name: Name | None = None
    startTime: TimeOfDay | None = None
    durationMinutes: int | None = Field(
        default=None, ge=service.MIN_DURATION, le=service.MAX_DURATION
    )
    graceMinutes: int | None = Field(default=None, ge=0, le=service.MAX_GRACE)
    breakMinutes: int | None = Field(default=None, ge=0, le=service.MAX_BREAK)
    days: Weekdays | None = None
    version: int | None = None


class AssignOne(Strict):
    employeeId: Ref
    templateId: Ref
    siteId: Ref
    day: Day


class AssignBulk(Strict):
    employeeIds: list[Ref] = Field(min_length=1, max_length=500)
    templateId: Ref
    siteId: Ref
    fromDay: Day
    toDay: Day
    # Roster people on weekly offs and holidays too (an explicit choice).
    includeOffDays: bool = False


class Answer(Strict):
    reason: Annotated[str, Field(max_length=200)] | None = None


class WeeklyOffCreate(Strict):
    siteId: Ref | None = None
    teamId: Ref | None = None
    name: Name | None = None
    days: Weekdays
    startsOn: Day | None = None  # default: today
    endsOn: Day | None = None


class WeeklyOffPatch(Strict):
    name: Name | None = None
    days: Weekdays | None = None
    startsOn: Day | None = None
    endsOn: Day | None = None
    version: int | None = None


class HolidayCreate(Strict):
    siteId: Ref | None = None
    day: Day
    name: Name


class HolidayPatch(Strict):
    day: Day | None = None
    name: Name | None = None
    version: int | None = None


_COLUMNS = {
    "startTime": "start_time",
    "durationMinutes": "duration_minutes",
    "graceMinutes": "grace_minutes",
    "breakMinutes": "break_minutes",
    "startsOn": "starts_on",
    "endsOn": "ends_on",
}


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _changes(body: BaseModel) -> dict[str, object]:
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    return {_COLUMNS.get(k, k): v for k, v in sent.items()}


def _template(r: RowMapping) -> TemplateOut:
    begin = int(r["start_time"][:2]) * 60 + int(r["start_time"][3:]) + r["duration_minutes"]
    return TemplateOut(
        id=r["id"],
        version=r["version"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
        siteId=r["site_id"],
        name=r["name"],
        startTime=r["start_time"],
        durationMinutes=r["duration_minutes"],
        endTime=f"{(begin // 60) % 24:02d}:{begin % 60:02d}",
        overnight=begin >= 24 * 60,
        graceMinutes=r["grace_minutes"],
        breakMinutes=r["break_minutes"],
        days=service.days_list(r["days"]),
        archivedAt=r["archived_at"],
    )


def _assignment(r: RowMapping) -> AssignmentOut:
    return AssignmentOut(
        id=r["id"],
        version=r["version"],
        employeeId=r["employee_id"],
        day=r["day"],
        templateId=r["template_id"],
        templateName=r["template_name"],
        startTime=r["start_time"],
        durationMinutes=r["duration_minutes"],
        siteId=r["site_id"],
        status=r["status"],
        respondedAt=r["responded_at"],
        declineReason=r["decline_reason"],
    )


def _weekly_off(r: RowMapping) -> WeeklyOffOut:
    return WeeklyOffOut(
        id=r["id"],
        version=r["version"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
        siteId=r["site_id"],
        teamId=r["team_id"],
        name=r["name"],
        days=service.days_list(r["days"]),
        startsOn=r["starts_on"],
        endsOn=r["ends_on"],
    )


def _holiday(r: RowMapping) -> HolidayOut:
    return HolidayOut(
        id=r["id"],
        version=r["version"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
        siteId=r["site_id"],
        day=r["day"],
        name=r["name"],
    )


# ------------------------------------------------------------ who reaches what


def _reads_places(access: Access) -> None:
    """Reading shifts, weekly offs and holidays needs a reach over some place,
    not just over oneself."""
    r = access.reach
    if not (r.tenant or r.regions or r.sites or r.teams):
        raise HTTPException(403, "You don't have permission for this")


def _need_company_wide(access: Access) -> None:
    if not access.reach.tenant:
        raise HTTPException(403, "Only company-wide roles may change company-wide scheduling")


def _site_manageable(access: Access, conn: Conn, site_id: str) -> None:
    """The caller's permission reaches this site, else it looks like there is no such site."""
    try:
        site = org.get_site(conn, _tenant(access), site_id)
    except NotFound:
        raise Invalid("There is no such site") from None
    if not access.allows(org.site_resource(site)):
        raise Invalid("There is no such site")


def _site_readable(access: Access, conn: Conn, site_id: str | None) -> bool:
    if site_id is None:
        return True
    visible = org.visible_site_ids(conn, _tenant(access), access.reach)
    return visible is None or site_id in visible


def _template_for(access: Access, conn: Conn, template_id: str, *, manage: bool) -> RowMapping:
    row = service.get_template(conn, _tenant(access), template_id)
    if manage:
        if row["site_id"] is None:
            if not access.reach.tenant:
                raise HTTPException(404, "Not found")
        else:
            access.check(org.site_resource(org.get_site(conn, _tenant(access), row["site_id"])))
    elif not access.reach.tenant:
        _reads_places(access)
        if not _site_readable(access, conn, row["site_id"]):
            raise HTTPException(404, "Not found")
    return row


def _work_place(conn: Conn, tenant_id: str, site: RowMapping, employee: RowMapping) -> Resource:
    """Where someone would be working: the site, and the team they belong to."""
    return Resource(
        tenant_id, region_id=site["region_id"], site_id=site["id"], team_id=employee["team_id"]
    )


def _may_roster(access: Access, conn: Conn, site: RowMapping, employee: RowMapping) -> bool:
    """Needs both the right over the site they'd work at and over the person."""
    return access.allows(_work_place(conn, _tenant(access), site, employee)) and access.allows(
        employees.resource(conn, employee, owner=False)
    )


# --------------------------------------------------------------- templates


@router.get("/shifts", response_model=Page[TemplateOut])
def list_templates(
    access: Annotated[Access, require("shifts.read")],
    conn: Conn,
    siteId: Annotated[str | None, Query(max_length=64)] = None,
    includeArchived: bool = False,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[TemplateOut]:
    _reads_places(access)
    rows, nxt = service.list_templates(
        conn,
        _tenant(access),
        visible_sites=org.visible_site_ids(conn, _tenant(access), access.reach),
        site_id=siteId,
        include_archived=includeArchived,
        limit=limit,
        cursor=cursor,
    )
    return Page(items=[_template(r) for r in rows], nextCursor=nxt)


@router.post("/shifts", response_model=TemplateOut, status_code=201)
def create_template(
    body: TemplateCreate, access: Annotated[Access, require("shifts.manage")], conn: Conn
) -> TemplateOut:
    if body.siteId is None:
        _need_company_wide(access)
    else:
        _site_manageable(access, conn, body.siteId)
    row = service.create_template(
        conn,
        _tenant(access),
        _by(access),
        site_id=body.siteId,
        name=body.name,
        start_time=body.startTime,
        duration_minutes=body.durationMinutes,
        grace_minutes=body.graceMinutes,
        break_minutes=body.breakMinutes,
        days=body.days,
    )
    return _template(row)


@router.get("/shifts/{template_id}", response_model=TemplateOut)
def get_template(
    template_id: Id, access: Annotated[Access, require("shifts.read")], conn: Conn
) -> TemplateOut:
    return _template(_template_for(access, conn, template_id, manage=False))


@router.patch("/shifts/{template_id}", response_model=TemplateOut)
def update_template(
    template_id: Id,
    body: TemplatePatch,
    access: Annotated[Access, require("shifts.manage")],
    conn: Conn,
) -> TemplateOut:
    _template_for(access, conn, template_id, manage=True)
    changes = _changes(body)
    if any(v is None for v in changes.values()):
        raise Invalid("Nothing here can be emptied")
    row = service.update_template(
        conn, _tenant(access), _by(access), template_id, changes, body.version
    )
    return _template(row)


@router.delete("/shifts/{template_id}", status_code=204)
def archive_template(
    template_id: Id, access: Annotated[Access, require("shifts.manage")], conn: Conn
) -> Response:
    """Archives the shift: nobody new can be rostered on it; what exists stays."""
    _template_for(access, conn, template_id, manage=True)
    service.archive_template(conn, _tenant(access), _by(access), template_id)
    return Response(status_code=204)


# ------------------------------------------------------------- assignments


@router.get("/shift-assignments", response_model=Page[AssignmentOut])
def list_assignments(
    access: Annotated[Access, require("shifts.read")],
    conn: Conn,
    employeeId: Annotated[str | None, Query(max_length=64)] = None,
    siteId: Annotated[str | None, Query(max_length=64)] = None,
    templateId: Annotated[str | None, Query(max_length=64)] = None,
    status: Annotated[Status | None, Query()] = None,
    first: Annotated[Day | None, Query(alias="from")] = None,
    last: Annotated[Day | None, Query(alias="to")] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[AssignmentOut]:
    tenant_id = _tenant(access)
    reach = access.reach
    sites = set(reach.sites) | set(org.site_ids_in_regions(conn, tenant_id, reach.regions))
    people = employees.ids_in_teams(conn, tenant_id, reach.teams)
    if reach.own:
        mine = employees.for_user(conn, tenant_id, access.principal.user_id)
        if mine is not None:
            people.append(mine["id"])
    rows, nxt = service.list_assignments(
        conn,
        tenant_id,
        tenant_wide=reach.tenant,
        site_ids=sites,
        employee_ids=people,
        employee_id=employeeId,
        site_id=siteId,
        template_id=templateId,
        status=status,
        first_day=first,
        last_day=last,
        limit=limit,
        cursor=cursor,
    )
    return Page(items=[_assignment(r) for r in rows], nextCursor=nxt)


@router.post("/shift-assignments", response_model=AssignmentOut, status_code=201)
def assign_one(
    body: AssignOne, access: Annotated[Access, require("shifts.assign")], conn: Conn
) -> AssignmentOut:
    tenant_id = _tenant(access)
    try:
        person = employees.get(conn, tenant_id, body.employeeId)
        site = org.get_site(conn, tenant_id, body.siteId)
    except NotFound:
        raise Invalid("There is no such employee or site") from None
    if not _may_roster(access, conn, site, person):
        raise Invalid("There is no such employee or site")
    row = service.assign_one(
        conn,
        tenant_id,
        _by(access),
        person,
        template_id=body.templateId,
        site_id=body.siteId,
        day=body.day,
    )
    return _assignment(row)


@router.post("/shift-assignments:bulk", response_model=BulkResult, status_code=201)
def assign_bulk(
    body: AssignBulk, access: Annotated[Access, require("shifts.assign")], conn: Conn
) -> BulkResult:
    tenant_id = _tenant(access)
    try:
        site = org.get_site(conn, tenant_id, body.siteId)
    except NotFound:
        raise Invalid("There is no such employee or site") from None
    wanted = list(dict.fromkeys(body.employeeIds))
    found = employees.get_many(conn, tenant_id, wanted)
    usable = [found[i] for i in wanted if i in found and _may_roster(access, conn, site, found[i])]
    if len(usable) != len(wanted):
        raise Invalid(f"{len(wanted) - len(usable)} of those people were not found")
    result = service.assign_bulk(
        conn,
        tenant_id,
        _by(access),
        usable,
        template_id=body.templateId,
        site_id=body.siteId,
        first_day=body.fromDay,
        last_day=body.toDay,
        include_off_days=body.includeOffDays,
    )
    return BulkResult(**result)


def _assignment_for(
    access: Access, conn: Conn, assignment_id: str
) -> tuple[RowMapping, RowMapping]:
    """The shift and its person, if the caller's permission reaches the shift's
    site (or the person's team); otherwise it looks missing."""
    row = service.get_assignment(conn, _tenant(access), assignment_id)
    person = employees.get(conn, _tenant(access), row["employee_id"])
    site = org.get_site(conn, _tenant(access), row["site_id"])
    access.check(_work_place(conn, _tenant(access), site, person))
    return row, person


@router.delete("/shift-assignments/{assignment_id}", status_code=204)
def remove_assignment(
    assignment_id: Id, access: Annotated[Access, require("shifts.assign")], conn: Conn
) -> Response:
    _assignment_for(access, conn, assignment_id)
    service.remove_assignment(conn, _tenant(access), _by(access), assignment_id)
    return Response(status_code=204)


def _answer(
    access: Access, conn: Conn, assignment_id: str, *, accept: bool, reason: str | None
) -> AssignmentOut:
    row = service.get_assignment(conn, _tenant(access), assignment_id)
    person = employees.get(conn, _tenant(access), row["employee_id"])
    if person["user_id"] != access.principal.user_id:  # only the person answers their own shift
        raise HTTPException(404, "Not found")
    updated = service.respond(
        conn, _tenant(access), _by(access), assignment_id, accept=accept, reason=reason
    )
    return _assignment(updated)


@router.post("/shift-assignments/{assignment_id}/accept", response_model=AssignmentOut)
def accept(
    assignment_id: Id, access: Annotated[Access, require("shifts.respond")], conn: Conn
) -> AssignmentOut:
    return _answer(access, conn, assignment_id, accept=True, reason=None)


@router.post("/shift-assignments/{assignment_id}/decline", response_model=AssignmentOut)
def decline(
    assignment_id: Id,
    access: Annotated[Access, require("shifts.respond")],
    conn: Conn,
    body: Answer | None = None,
) -> AssignmentOut:
    return _answer(access, conn, assignment_id, accept=False, reason=body.reason if body else None)


@router.get("/employees/{employee_id}/schedule", response_model=list[ScheduleDay])
def schedule(
    employee_id: Id,
    first: Annotated[Day, Query(alias="from")],
    last: Annotated[Day, Query(alias="to")],
    access: Annotated[Access, require("shifts.read")],
    conn: Conn,
) -> list[ScheduleDay]:
    person = employees.get(conn, _tenant(access), employee_id)
    access.check(employees.resource(conn, person, owner=True))
    days = service.schedule(conn, _tenant(access), person, first, last)
    return [
        ScheduleDay(**{**d, "assignments": [_assignment(a) for a in d["assignments"]]})
        for d in days
    ]


# ------------------------------------------------------------- weekly offs


def _weekly_off_scope(access: Access, conn: Conn, site_id: str | None, team_id: str | None) -> None:
    """May the caller manage rules for this scope? (company, a site, or a team)"""
    tenant_id = _tenant(access)
    if team_id is not None:
        try:
            team = org.get_team(conn, tenant_id, team_id)
        except NotFound:
            raise Invalid("There is no such team") from None
        if not access.allows(org.team_resource(conn, team)):
            raise Invalid("There is no such team")
    elif site_id is not None:
        _site_manageable(access, conn, site_id)
    else:
        _need_company_wide(access)


@router.get("/weekly-offs", response_model=list[WeeklyOffOut])
def list_weekly_offs(
    access: Annotated[Access, require("shifts.read")],
    conn: Conn,
    siteId: Annotated[str | None, Query(max_length=64)] = None,
    teamId: Annotated[str | None, Query(max_length=64)] = None,
) -> list[WeeklyOffOut]:
    _reads_places(access)
    rows = service.list_weekly_offs(
        conn,
        _tenant(access),
        visible_sites=org.visible_site_ids(conn, _tenant(access), access.reach),
        team_ids=access.reach.teams,
        site_id=siteId,
        team_id=teamId,
    )
    return [_weekly_off(r) for r in rows]


@router.post("/weekly-offs", response_model=WeeklyOffOut, status_code=201)
def create_weekly_off(
    body: WeeklyOffCreate, access: Annotated[Access, require("shifts.manage")], conn: Conn
) -> WeeklyOffOut:
    _weekly_off_scope(access, conn, body.siteId, body.teamId)
    row = service.create_weekly_off(
        conn,
        _tenant(access),
        _by(access),
        site_id=body.siteId,
        team_id=body.teamId,
        name=body.name,
        days=body.days,
        starts_on=body.startsOn,
        ends_on=body.endsOn,
    )
    return _weekly_off(row)


def _rule_for(access: Access, conn: Conn, rule_id: str) -> RowMapping:
    row = service.get_weekly_off(conn, _tenant(access), rule_id)
    try:
        _weekly_off_scope(
            access, conn, row["site_id"] if row["team_id"] is None else None, row["team_id"]
        )
    except (Invalid, HTTPException):
        raise HTTPException(404, "Not found") from None
    return row


@router.patch("/weekly-offs/{rule_id}", response_model=WeeklyOffOut)
def update_weekly_off(
    rule_id: Id,
    body: WeeklyOffPatch,
    access: Annotated[Access, require("shifts.manage")],
    conn: Conn,
) -> WeeklyOffOut:
    _rule_for(access, conn, rule_id)
    changes = _changes(body)
    if changes.get("days", "x") is None or changes.get("starts_on", "x") is None:
        raise Invalid("The days and start day can't be emptied")
    row = service.update_weekly_off(
        conn, _tenant(access), _by(access), rule_id, changes, body.version
    )
    return _weekly_off(row)


@router.delete("/weekly-offs/{rule_id}", status_code=204)
def delete_weekly_off(
    rule_id: Id, access: Annotated[Access, require("shifts.manage")], conn: Conn
) -> Response:
    _rule_for(access, conn, rule_id)
    service.delete_weekly_off(conn, _tenant(access), _by(access), rule_id)
    return Response(status_code=204)


# ---------------------------------------------------------------- holidays


@router.get("/holidays", response_model=list[HolidayOut])
def list_holidays(
    access: Annotated[Access, require("shifts.read")],
    conn: Conn,
    siteId: Annotated[str | None, Query(max_length=64)] = None,
    first: Annotated[Day | None, Query(alias="from")] = None,
    last: Annotated[Day | None, Query(alias="to")] = None,
) -> list[HolidayOut]:
    _reads_places(access)
    rows = service.list_holidays(
        conn,
        _tenant(access),
        visible_sites=org.visible_site_ids(conn, _tenant(access), access.reach),
        site_id=siteId,
        first_day=first,
        last_day=last,
    )
    return [_holiday(r) for r in rows]


@router.post("/holidays", response_model=HolidayOut, status_code=201)
def create_holiday(
    body: HolidayCreate, access: Annotated[Access, require("shifts.manage")], conn: Conn
) -> HolidayOut:
    if body.siteId is None:
        _need_company_wide(access)
    else:
        _site_manageable(access, conn, body.siteId)
    row = service.create_holiday(
        conn, _tenant(access), _by(access), site_id=body.siteId, day=body.day, name=body.name
    )
    return _holiday(row)


def _holiday_for(access: Access, conn: Conn, holiday_id: str) -> RowMapping:
    row = service.get_holiday(conn, _tenant(access), holiday_id)
    if row["site_id"] is None:
        if not access.reach.tenant:
            raise HTTPException(404, "Not found")
    else:
        access.check(org.site_resource(org.get_site(conn, _tenant(access), row["site_id"])))
    return row


@router.patch("/holidays/{holiday_id}", response_model=HolidayOut)
def update_holiday(
    holiday_id: Id,
    body: HolidayPatch,
    access: Annotated[Access, require("shifts.manage")],
    conn: Conn,
) -> HolidayOut:
    _holiday_for(access, conn, holiday_id)
    row = service.update_holiday(
        conn, _tenant(access), _by(access), holiday_id, _changes(body), body.version
    )
    return _holiday(row)


@router.delete("/holidays/{holiday_id}", status_code=204)
def delete_holiday(
    holiday_id: Id, access: Annotated[Access, require("shifts.manage")], conn: Conn
) -> Response:
    _holiday_for(access, conn, holiday_id)
    service.delete_holiday(conn, _tenant(access), _by(access), holiday_id)
    return Response(status_code=204)
