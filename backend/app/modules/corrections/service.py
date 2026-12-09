"""Fixing a missed check-in or check-out, in two levels.

The same rules as the app: only a check-in or a check-out can be corrected, a
reason is required, it cannot be in the future, nothing changes until it is
approved, the day must still follow in → (break) → out afterwards (else the
approval is refused and the request stays open), and a decision is final.

**Two levels, with separate people.** A supervisor *recommends*; a manager or
admin *approves* or *rejects*. A recommendation is a step, not a gate: where a
site has no supervisor, an approver may decide a request nobody recommended.
Nobody decides their own request: the person it is for, whoever asked on their
behalf, and whoever recommended it are all kept from approving it.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import ColumnElement, Connection, RowMapping

from app.core import pagination, svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound, VersionConflict
from app.core.errors import ApiError
from app.core.ids import new_id
from app.modules.attendance import service as attendance
from app.modules.audit import service as audit
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.rbac.policy import Reach, Resource

from . import repo
from .models import corrections

MAX_AGE_DAYS = 31  # a missed punch is fixed within about a month
OPEN = ("pending", "recommended")
KINDS = ("checkIn", "checkOut")


def _now() -> datetime:
    return datetime.now(UTC)


def _record(
    conn: Connection, tenant_id: str, by: By, action: str, row: RowMapping, detail: dict[str, Any]
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        **by.audit(),
        object_type="correction",
        object_id=row["id"],
        site_id=row["site_id"],
        detail={"employeeId": row["employee_id"], "day": row["day"], "type": row["type"], **detail},
    )


# ---------------------------------------------------------------- reading


def get(conn: Connection, tenant_id: str, correction_id: str) -> RowMapping:
    row = repo.get(conn, corrections, correction_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def resource(conn: Connection, row: RowMapping) -> Resource:
    """A request as an object the access rules can reach: where its person was
    when it was made, and theirs if it is their own account's."""
    person = employees.get(conn, row["tenant_id"], row["employee_id"])
    region_id = (
        org.get_site(conn, row["tenant_id"], row["site_id"])["region_id"]
        if row["site_id"]
        else None
    )
    return Resource(
        row["tenant_id"],
        region_id=region_id,
        site_id=row["site_id"],
        team_id=row["team_id"],
        owner_user_id=person["user_id"],
    )


def reached_by(conn: Connection, tenant_id: str, reach: Reach, user_id: str) -> ColumnElement[bool]:
    r = employees.reach_of(conn, tenant_id, reach, user_id)
    own = employees.for_user(conn, tenant_id, user_id) if r.own_user_id is not None else None
    return repo.reached(r.tenant, r.site_ids, r.team_ids, own["id"] if own else None)


def list_requests(
    conn: Connection,
    tenant_id: str,
    where: ColumnElement[bool],
    *,
    status: str | None,
    employee_id: str | None,
    site_id: str | None,
    first_day: str | None,
    last_day: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    rows = repo.listing(
        conn,
        tenant_id,
        where,
        status=status,
        employee_id=employee_id,
        site_id=site_id,
        first_day=first_day,
        last_day=last_day,
        limit=limit,
        after=svc.after(cursor),
    )
    items = rows[:limit]
    more = len(rows) > limit and bool(items)
    return items, (pagination.encode(items[-1]["created_at"], items[-1]["id"]) if more else None)


def people(conn: Connection, tenant_id: str, rows: list[RowMapping]) -> dict[str, RowMapping]:
    return employees.get_many(conn, tenant_id, sorted({r["employee_id"] for r in rows}))


# --------------------------------------------------------------- requesting


def create(
    conn: Connection,
    tenant_id: str,
    by: By,
    person: RowMapping,
    *,
    day: str,
    kind: str,
    time: str,
    place_id: str | None,
    reason: str,
) -> RowMapping:
    """Files a request. [time] is the local time at the place on [day]."""
    if kind not in KINDS:
        raise Invalid("Only a check-in or a check-out can be corrected")
    if person["status"] != "active":
        raise Invalid("That person has left")
    chosen = place_id or person["home_site_id"]
    if chosen is None:
        raise Invalid("Say which place it happened at")
    place = org.get_site(conn, tenant_id, chosen)
    if place["archived_at"] is not None:
        raise Invalid("That place is closed")
    zone = ZoneInfo(place["timezone"])
    local = datetime.fromisoformat(f"{day}T{time}").replace(tzinfo=zone)
    at = local.astimezone(UTC)
    if at > _now():
        raise Invalid("A correction cannot be in the future")
    today = datetime.now(zone).date()
    if date.fromisoformat(day) < today - timedelta(days=MAX_AGE_DAYS):
        raise Invalid(f"Only the last {MAX_AGE_DAYS} days can be corrected")
    if repo.open_for(conn, tenant_id, person["id"], day, kind) is not None:
        raise Conflict("There is already a request like that waiting for a decision")
    offset = int((local.utcoffset() or timedelta(0)).total_seconds() // 60)
    row_id = new_id()
    repo.insert(
        conn,
        corrections,
        {
            "id": row_id,
            "tenant_id": tenant_id,
            "employee_id": person["id"],
            "day": day,
            "type": kind,
            "at_utc": at.isoformat(),
            "offset_minutes": offset,
            "place_id": place["id"],
            "site_id": person["home_site_id"],
            "team_id": person["team_id"],
            "reason": reason,
            "status": "pending",
            "requested_by": by.user_id,
            "created_at": svc.now(),
            "version": 1,
        },
    )
    row = get(conn, tenant_id, row_id)
    _record(
        conn,
        tenant_id,
        by,
        "correction.requested",
        row,
        {"onBehalf": person["user_id"] != by.user_id},
    )
    conn.commit()
    return row


# ---------------------------------------------------------------- deciding


def _open(row: RowMapping) -> None:
    if row["status"] not in OPEN:
        raise Conflict("That request has already been decided")


def _not_me(person: RowMapping, row: RowMapping, by: By, *, also_recommender: bool) -> None:
    """Nobody decides a request about themselves, one they filed, or (to
    approve) one they recommended."""
    if by.user_id is None:
        return  # the operator at the server's own terminal
    if person["user_id"] == by.user_id:
        raise ApiError(403, "You can't decide a request about yourself", "self_approval")
    if row["requested_by"] == by.user_id:
        raise ApiError(403, "You can't decide a request you filed", "segregation_of_duties")
    if also_recommender and row["recommended_by"] == by.user_id:
        raise ApiError(
            403, "Someone else has to approve a request you recommended", "segregation_of_duties"
        )


def recommend(
    conn: Connection, tenant_id: str, by: By, row: RowMapping, version: int, note: str | None
) -> RowMapping:
    _open(row)
    if row["status"] != "pending":
        raise Conflict("That request has already been recommended")
    person = employees.get(conn, tenant_id, row["employee_id"])
    _not_me(person, row, by, also_recommender=False)
    svc.apply(
        conn,
        corrections,
        row["id"],
        {
            "status": "recommended",
            "recommended_by": by.user_id,
            "recommended_at": svc.now(),
            "recommend_note": note,
        },
        version,
    )
    _record(conn, tenant_id, by, "correction.recommended", row, {})
    conn.commit()
    return get(conn, tenant_id, row["id"])


def approve(
    conn: Connection, tenant_id: str, by: By, row: RowMapping, version: int, note: str | None
) -> RowMapping:
    """Adds the corrected punch and closes the request, or refuses and leaves
    the request open when the day would no longer make sense."""
    _open(row)
    if row["version"] != version:
        raise VersionConflict()
    person = employees.get(conn, tenant_id, row["employee_id"])
    _not_me(person, row, by, also_recommender=True)
    if person["status"] != "active":
        raise Invalid("That person has left")
    place = org.get_site(conn, tenant_id, row["place_id"])
    punch_id, replaced = attendance.add_corrected_punch(
        conn,
        tenant_id,
        person,
        kind=row["type"],
        at=datetime.fromisoformat(row["at_utc"]),
        offset_minutes=row["offset_minutes"],
        place=place,
    )
    svc.apply(
        conn,
        corrections,
        row["id"],
        {
            "status": "approved",
            "decided_by": by.user_id,
            "decided_at": svc.now(),
            "decide_note": note,
            "created_punch_id": punch_id,
            "replaced_punch_id": replaced,
        },
        version,
    )
    _record(conn, tenant_id, by, "correction.approved", row, {"replaced": replaced is not None})
    conn.commit()
    return get(conn, tenant_id, row["id"])


def reject(
    conn: Connection, tenant_id: str, by: By, row: RowMapping, version: int, note: str
) -> RowMapping:
    _open(row)
    person = employees.get(conn, tenant_id, row["employee_id"])
    _not_me(person, row, by, also_recommender=False)
    svc.apply(
        conn,
        corrections,
        row["id"],
        {
            "status": "rejected",
            "decided_by": by.user_id,
            "decided_at": svc.now(),
            "decide_note": note,
        },
        version,
    )
    _record(conn, tenant_id, by, "correction.rejected", row, {})
    conn.commit()
    return get(conn, tenant_id, row["id"])


def withdraw(conn: Connection, tenant_id: str, by: By, row: RowMapping) -> RowMapping:
    """Taken back by whoever filed it, or the person it is for, while undecided."""
    _open(row)
    person = employees.get(conn, tenant_id, row["employee_id"])
    mine = by.user_id is not None and by.user_id in (row["requested_by"], person["user_id"])
    if not mine:
        raise NotFound()
    svc.apply(
        conn,
        corrections,
        row["id"],
        {"status": "withdrawn", "decided_by": by.user_id, "decided_at": svc.now()},
        None,
    )
    _record(conn, tenant_id, by, "correction.withdrawn", row, {})
    conn.commit()
    return get(conn, tenant_id, row["id"])
