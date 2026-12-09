"""HTTP for the computed days, the live board and the exception queue.

    GET  /v1/attendance/days              days between two dates (at most 93), filtered
    GET  /v1/attendance/live              who is on the clock now, on break, done, not in yet
    GET  /v1/attendance/exceptions        finished days with something to look at, not yet verified
    POST /v1/attendance/days/{id}/verify  "I looked at this day" (not your own)
    GET  /v1/overtime                     finished days with overtime waiting for a decision
    POST /v1/overtime/{dayId}/approve     approve some or all of it (fresh two-factor code)
    POST /v1/overtime/{dayId}/reject      turn it down

Reading days follows `attendance.read` (a person sees their own days, a team
lead their team's, a site admin their site's), the board `attendance.live`, and
the queue and verifying `attendance.verify`. A day out of reach looks missing.
The days are worked out by the background worker (`python -m app.worker`), so a
punch shows up in a moment, not instantly.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.schemas import Page, Strict
from app.modules.roles.deps import Access, require

from . import service

router = APIRouter(tags=["attendance"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Ref = Annotated[str, Field(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]
DayParam = Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")]
Status = Literal[
    "present",
    "half_day",
    "in_progress",
    "absent",
    "pending",
    "weekly_off",
    "holiday",
    "not_scheduled",
]


class DayOut(BaseModel):
    id: str
    version: int  # send it back when verifying
    employeeId: str
    code: str
    name: str
    day: str
    siteId: str | None
    status: str
    workedMinutes: int
    payableMinutes: int
    overtimeMinutes: int
    lateMinutes: int
    earlyLeaveMinutes: int
    breakDeductedMinutes: int
    firstIn: str | None
    lastOut: str | None
    punchCount: int
    state: str  # working | break | off, after the last punch
    placeId: str | None  # where the last punch was made
    flags: list[str]
    exceptions: list[str]  # the ones that need a look
    rulesScope: str
    rulesNumber: int | None
    live: bool  # a session is still running: the numbers are as of computedAt
    computedAt: str
    verified: bool
    verifiedAt: str | None
    verifiedBy: str | None
    verifyNote: str | None
    reopenedAt: str | None  # was verified, then changed
    overtimeState: str  # none | pending | approved | rejected
    overtimeApprovedMinutes: int | None


class LivePerson(BaseModel):
    employeeId: str
    code: str
    name: str
    siteId: str | None
    placeId: str | None
    state: Literal["working", "break", "done", "expected", "absent"]
    since: str | None  # first check-in of the day
    workedMinutes: int
    lateMinutes: int
    flags: list[str]
    day: str


class LiveBoard(BaseModel):
    day: str
    counts: dict[str, int]
    people: list[LivePerson]


class OvertimeApprove(Strict):
    version: int = Field(ge=1)
    minutes: int | None = Field(None, ge=1, le=1440)  # absent: all of it
    note: Annotated[str, Field(max_length=500)] | None = None


class OvertimeReject(Strict):
    version: int = Field(ge=1)
    note: Annotated[str, Field(max_length=500)] | None = None


class VerifyBody(Strict):
    version: int = Field(ge=1)
    note: Annotated[str, Field(max_length=500)] | None = None


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _where(access: Access, conn: Conn) -> Any:
    return service.reached_by(conn, _tenant(access), access.reach, access.principal.user_id)


def _split(text: str) -> list[str]:
    return [t for t in text.split(",") if t]


def _out(row: RowMapping, who: dict[str, RowMapping]) -> DayOut:
    person = who.get(row["employee_id"])
    return DayOut(
        id=row["id"],
        version=row["version"],
        employeeId=row["employee_id"],
        code=person["code"] if person else "",
        name=person["name"] if person else "",
        day=row["day"],
        siteId=row["site_id"],
        status=row["status"],
        workedMinutes=row["worked_minutes"],
        payableMinutes=row["payable_minutes"],
        overtimeMinutes=row["overtime_minutes"],
        lateMinutes=row["late_minutes"],
        earlyLeaveMinutes=row["early_leave_minutes"],
        breakDeductedMinutes=row["break_deducted_minutes"],
        firstIn=row["first_in_utc"],
        lastOut=row["last_out_utc"],
        punchCount=row["punch_count"],
        state=row["state"],
        placeId=row["last_place_id"],
        flags=_split(row["flags"]),
        exceptions=_split(row["exceptions"]),
        rulesScope=row["rules_scope"],
        rulesNumber=row["rules_number"],
        live=bool(row["live"]),
        computedAt=row["computed_at"],
        verified=row["verified_at"] is not None,
        verifiedAt=row["verified_at"],
        verifiedBy=row["verified_by"],
        verifyNote=row["verify_note"],
        reopenedAt=row["reopened_at"],
        overtimeState=row["overtime_state"],
        overtimeApprovedMinutes=row["overtime_approved_minutes"],
    )


def _page(conn: Conn, access: Access, rows: list[RowMapping], cursor: str | None) -> Page[DayOut]:
    who = service.names(conn, _tenant(access), rows)
    return Page[DayOut](items=[_out(r, who) for r in rows], nextCursor=cursor)


@router.get("/attendance/days", response_model=Page[DayOut])
def days(
    access: Annotated[Access, require("attendance.read")],
    conn: Conn,
    first: Annotated[DayParam, Query(alias="from")],
    last: Annotated[DayParam, Query(alias="to")],
    employee_id: Annotated[str | None, Query(alias="employeeId", max_length=64)] = None,
    site_id: Annotated[str | None, Query(alias="siteId", max_length=64)] = None,
    status: Status | None = None,
    verified: bool | None = None,
    with_exceptions: Annotated[bool | None, Query(alias="withExceptions")] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[DayOut]:
    """Newest day first. Only days inside the caller's reach are listed."""
    rows, more = service.list_days(
        conn,
        _tenant(access),
        _where(access, conn),
        first_day=first,
        last_day=last,
        employee_id=employee_id,
        site_id=site_id,
        status=status,
        verified=verified,
        with_exceptions=with_exceptions,
        limit=limit,
        cursor=cursor,
    )
    return _page(conn, access, rows, more)


@router.get("/attendance/live", response_model=LiveBoard)
def live(
    access: Annotated[Access, require("attendance.live")],
    conn: Conn,
    site_id: Annotated[str | None, Query(alias="siteId", max_length=64)] = None,
) -> LiveBoard:
    """Today's board: on the clock, on break, finished, and expected but not in."""
    board = service.live(conn, _tenant(access), _where(access, conn), site_id)
    people = []
    for state, row in board["people"]:
        who = board["names"].get(row["employee_id"])
        people.append(
            LivePerson(
                employeeId=row["employee_id"],
                code=who["code"] if who else "",
                name=who["name"] if who else "",
                siteId=row["site_id"],
                placeId=row["last_place_id"],
                state=state,
                since=row["first_in_utc"],
                workedMinutes=row["worked_minutes"],
                lateMinutes=row["late_minutes"],
                flags=_split(row["flags"]),
                day=row["day"],
            )
        )
    return LiveBoard(day=board["day"], counts=board["counts"], people=people)


@router.get("/attendance/exceptions", response_model=Page[DayOut])
def exceptions(
    access: Annotated[Access, require("attendance.verify")],
    conn: Conn,
    site_id: Annotated[str | None, Query(alias="siteId", max_length=64)] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[DayOut]:
    """Finished days with something to look at that nobody has verified, newest first."""
    rows, more = service.exceptions(
        conn, _tenant(access), _where(access, conn), site_id=site_id, limit=limit, cursor=cursor
    )
    return _page(conn, access, rows, more)


@router.post("/attendance/days/{day_id}/verify", response_model=DayOut)
def verify(
    day_id: Id,
    body: VerifyBody,
    access: Annotated[Access, require("attendance.verify")],
    conn: Conn,
) -> DayOut:
    row = service.get_day(conn, _tenant(access), day_id)
    access.check(service.resource(conn, row))
    done = service.verify(
        conn,
        _tenant(access),
        By(access.principal.user_id, access.principal.username),
        row,
        body.version,
        body.note,
    )
    return _page(conn, access, [done], None).items[0]


# ----------------------------------------------------------------- overtime


OvertimeState = Literal["pending", "approved", "rejected"]


def _overtime_where(access: Access, conn: Conn) -> Any:
    return service.reached_by(conn, _tenant(access), access.reach, access.principal.user_id)


@router.get("/overtime", response_model=Page[DayOut])
def overtime(
    access: Annotated[Access, require("overtime.approve")],
    conn: Conn,
    state: OvertimeState = "pending",
    site_id: Annotated[str | None, Query(alias="siteId", max_length=64)] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[DayOut]:
    """Finished days with overtime that needs approving, newest first."""
    rows, more = service.overtime_waiting(
        conn,
        _tenant(access),
        _overtime_where(access, conn),
        state=state,
        site_id=site_id,
        limit=limit,
        cursor=cursor,
    )
    return _page(conn, access, rows, more)


def _decide(
    conn: Conn,
    access: Access,
    day_id: str,
    version: int,
    *,
    approve: bool,
    minutes: int | None,
    note: str | None,
) -> DayOut:
    row = service.get_day(conn, _tenant(access), day_id)
    access.check(service.resource(conn, row))
    done = service.decide_overtime(
        conn,
        _tenant(access),
        By(access.principal.user_id, access.principal.username),
        row,
        version,
        approve=approve,
        minutes=minutes,
        note=note,
    )
    return _page(conn, access, [done], None).items[0]


@router.post("/overtime/{day_id}/approve", response_model=DayOut)
def approve_overtime(
    day_id: Id,
    body: OvertimeApprove,
    access: Annotated[Access, require("overtime.approve", step_up=True)],
    conn: Conn,
) -> DayOut:
    return _decide(
        conn, access, day_id, body.version, approve=True, minutes=body.minutes, note=body.note
    )


@router.post("/overtime/{day_id}/reject", response_model=DayOut)
def reject_overtime(
    day_id: Id,
    body: OvertimeReject,
    access: Annotated[Access, require("overtime.approve")],
    conn: Conn,
) -> DayOut:
    return _decide(conn, access, day_id, body.version, approve=False, minutes=None, note=body.note)
