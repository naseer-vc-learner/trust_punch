"""HTTP for missed-punch corrections.

    POST /v1/corrections                    ask for one (for yourself, or for someone you look after)
    GET  /v1/corrections                    the requests in your reach, newest first
    POST /v1/corrections/{id}/recommend     a supervisor backs it
    POST /v1/corrections/{id}/approve       a manager or admin makes it so (fresh two-factor code)
    POST /v1/corrections/{id}/reject        a manager or admin turns it down (a reason is needed)
    POST /v1/corrections/{id}/withdraw      whoever asked takes it back while it is undecided

Reading follows `attendance.read`. Filing for someone else needs
`corrections.request_for` over them. Nobody decides a request about themselves,
one they filed, or (to approve) one they recommended. Anything out of reach
looks missing.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, Field, StringConstraints
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid, NotFound
from app.core.schemas import Day, Page, Strict, TimeOfDay
from app.modules.employees import service as employees
from app.modules.roles.deps import Access, require
from app.rbac import policy

from . import service

router = APIRouter(tags=["corrections"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Ref = Annotated[str, Field(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]
DayParam = Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Status = Literal["pending", "recommended", "approved", "rejected", "withdrawn"]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=500)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CorrectionOut(BaseModel):
    id: str
    version: int  # send it back when deciding
    employeeId: str
    code: str
    name: str
    day: str
    type: str
    at: str  # when it really happened (UTC)
    offsetMinutes: int
    placeId: str
    siteId: str | None
    reason: str
    status: str
    requestedBy: str | None
    createdAt: str
    recommendedBy: str | None
    recommendedAt: str | None
    recommendNote: str | None
    decidedBy: str | None
    decidedAt: str | None
    decideNote: str | None
    replacedPunchId: str | None
    createdPunchId: str | None


class CorrectionCreate(Strict):
    employeeId: Ref | None = None  # absent: for yourself
    day: Day
    type: Literal["checkIn", "checkOut"]
    time: TimeOfDay  # local time at the place
    placeId: Ref | None = None  # absent: the person's home site
    reason: Reason


class Decision(Strict):
    version: int = Field(ge=1)
    note: Note | None = None


class Rejection(Strict):
    version: int = Field(ge=1)
    note: Note  # the person is told why


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _out(row: RowMapping, who: dict[str, RowMapping]) -> CorrectionOut:
    person = who.get(row["employee_id"])
    return CorrectionOut(
        id=row["id"],
        version=row["version"],
        employeeId=row["employee_id"],
        code=person["code"] if person else "",
        name=person["name"] if person else "",
        day=row["day"],
        type=row["type"],
        at=row["at_utc"],
        offsetMinutes=row["offset_minutes"],
        placeId=row["place_id"],
        siteId=row["site_id"],
        reason=row["reason"],
        status=row["status"],
        requestedBy=row["requested_by"],
        createdAt=row["created_at"],
        recommendedBy=row["recommended_by"],
        recommendedAt=row["recommended_at"],
        recommendNote=row["recommend_note"],
        decidedBy=row["decided_by"],
        decidedAt=row["decided_at"],
        decideNote=row["decide_note"],
        replacedPunchId=row["replaced_punch_id"],
        createdPunchId=row["created_punch_id"],
    )


def _one(conn: Conn, access: Access, row: RowMapping) -> CorrectionOut:
    return _out(row, service.people(conn, _tenant(access), [row]))


def _reachable(conn: Conn, access: Access, correction_id: str) -> RowMapping:
    """The request, if the caller's permission reaches the person it is about."""
    row = service.get(conn, _tenant(access), correction_id)
    access.check(service.resource(conn, row))
    return row


@router.post("/corrections", response_model=CorrectionOut, status_code=201)
def request_correction(
    body: CorrectionCreate,
    response: Response,
    access: Annotated[Access, require("corrections.request")],
    conn: Conn,
) -> CorrectionOut:
    tenant = _tenant(access)
    me = employees.for_user(conn, tenant, access.principal.user_id)
    if body.employeeId is None or (me is not None and body.employeeId == me["id"]):
        if me is None:
            raise Invalid("You have no employee record to correct")
        person = me
    else:
        person = employees.get(conn, tenant, body.employeeId)
        # Asking for someone else is a different permission, over that person.
        if not policy.allows(
            access.actor, "corrections.request_for", employees.resource(conn, person, owner=False)
        ):
            raise NotFound()
    row = service.create(
        conn,
        tenant,
        _by(access),
        person,
        day=body.day,
        kind=body.type,
        time=body.time,
        place_id=body.placeId,
        reason=body.reason,
    )
    response.headers["Location"] = f"/v1/corrections/{row['id']}"
    return _one(conn, access, row)


@router.get("/corrections", response_model=Page[CorrectionOut])
def list_corrections(
    access: Annotated[Access, require("attendance.read")],
    conn: Conn,
    status: Status | None = None,
    employee_id: Annotated[str | None, Query(alias="employeeId", max_length=64)] = None,
    site_id: Annotated[str | None, Query(alias="siteId", max_length=64)] = None,
    first: Annotated[DayParam | None, Query(alias="from")] = None,
    last: Annotated[DayParam | None, Query(alias="to")] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[CorrectionOut]:
    tenant = _tenant(access)
    rows, more = service.list_requests(
        conn,
        tenant,
        service.reached_by(conn, tenant, access.reach, access.principal.user_id),
        status=status,
        employee_id=employee_id,
        site_id=site_id,
        first_day=first,
        last_day=last,
        limit=limit,
        cursor=cursor,
    )
    who = service.people(conn, tenant, rows)
    return Page[CorrectionOut](items=[_out(r, who) for r in rows], nextCursor=more)


@router.post("/corrections/{correction_id}/recommend", response_model=CorrectionOut)
def recommend(
    correction_id: Id,
    body: Decision,
    access: Annotated[Access, require("corrections.recommend")],
    conn: Conn,
) -> CorrectionOut:
    row = _reachable(conn, access, correction_id)
    done = service.recommend(conn, _tenant(access), _by(access), row, body.version, body.note)
    return _one(conn, access, done)


@router.post("/corrections/{correction_id}/approve", response_model=CorrectionOut)
def approve(
    correction_id: Id,
    body: Decision,
    access: Annotated[Access, require("corrections.approve", step_up=True)],
    conn: Conn,
) -> CorrectionOut:
    row = _reachable(conn, access, correction_id)
    done = service.approve(conn, _tenant(access), _by(access), row, body.version, body.note)
    return _one(conn, access, done)


@router.post("/corrections/{correction_id}/reject", response_model=CorrectionOut)
def reject(
    correction_id: Id,
    body: Rejection,
    access: Annotated[Access, require("corrections.approve")],
    conn: Conn,
) -> CorrectionOut:
    row = _reachable(conn, access, correction_id)
    done = service.reject(conn, _tenant(access), _by(access), row, body.version, body.note)
    return _one(conn, access, done)


@router.post("/corrections/{correction_id}/withdraw", response_model=CorrectionOut)
def withdraw(
    correction_id: Id,
    access: Annotated[Access, require("corrections.request")],
    conn: Conn,
) -> CorrectionOut:
    # Not a reach question: whoever filed it, or the person it is for, may take it back.
    row = service.get(conn, _tenant(access), correction_id)
    done = service.withdraw(conn, _tenant(access), _by(access), row)
    return _one(conn, access, done)
