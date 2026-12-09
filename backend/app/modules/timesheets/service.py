"""Working out each person's day, and reading the results.

**Working out** (`recompute_employee`) takes a person's punches, roster and the
rules in force on each day, asks the policy engine, and writes one row per day.
It is run by the background worker from jobs the rest of the server queues
(a punch stored, a rule published) and by `maintain`, which also makes sure a
day nobody punched on still gets its record, and keeps running days current.

**Verifying** is a person saying "I looked at this finished day". A day worked
out again to a different result afterwards is *reopened*: the verification no
longer describes it.

Nothing in here refuses a punch or changes one; it only reads them.
"""

from collections.abc import Collection, Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Connection, RowMapping

from app.core import pagination, svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound, VersionConflict
from app.core.errors import ApiError
from app.core.ids import new_id
from app.core.sessions import state_after
from app.modules.attendance import service as attendance
from app.modules.audit import service as audit
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.outbox import service as outbox
from app.modules.policy import service as policy
from app.modules.tenancy import service as tenancy
from app.rbac.policy import Reach, Resource

from . import repo

SYSTEM = By(None, "system")
MAX_RANGE_DAYS = 93
MAX_LIVE_PEOPLE = 2000
STALE_AFTER_S = 300  # a running day is worked out again at least this often
MAX_CATCH_UP_DAYS = 31  # a worker that was down this long or more skips the older days
SCOPE_PAGE = 200

# What a day must show to be worth a supervisor's look once it is over. Late,
# early leave and overtime are facts about a day, not problems with it.
ATTENTION = frozenset({"missing_check_out", "auto_checkout", "clock_suspect"})
FINAL_NOT = ("in_progress", "pending")


# ------------------------------------------------------------ working out


def _overtime(
    item: policy.DayBuild, minutes: int, decision: RowMapping | None
) -> tuple[str, int | None]:
    """(none | pending | approved | rejected, the minutes approved). Overtime
    needs a decision only where the rules say it is paid on approval."""
    if minutes <= 0 or not item.applied.rules.overtime.requires_approval:
        return "none", None
    if decision is None:
        return "pending", None
    return ("approved", decision["minutes"]) if decision["approved"] else ("rejected", 0)


def _fields(
    person: RowMapping,
    item: policy.DayBuild,
    now: str,
    decision: RowMapping | None = None,
) -> dict[str, Any]:
    result = policy.judge(item)
    state, approved = _overtime(item, result.overtime_minutes, decision)
    stamps = item.stamps
    punch_flags = sorted({f for s in stamps for f in s.flags})
    exceptions = sorted((set(result.flags) & ATTENTION) | set(punch_flags))
    if result.status == "absent" and not item.live:
        exceptions.append("absent")
    first_in = next((s.at_utc for s in stamps if s.kind == "checkIn"), None)
    last = stamps[-1] if stamps else None
    return {
        "site_id": person["home_site_id"],
        "team_id": person["team_id"],
        "status": result.status,
        "worked_minutes": result.worked_minutes,
        "payable_minutes": result.payable_minutes,
        "overtime_minutes": result.overtime_minutes,
        "late_minutes": result.late_minutes,
        "early_leave_minutes": result.early_leave_minutes,
        "break_deducted_minutes": result.break_deducted_minutes,
        "first_in_utc": first_in,
        "last_out_utc": last.at_utc if last is not None and last.kind == "checkOut" else None,
        "punch_count": len(stamps),
        "state": state_after(last.kind) if last is not None else "off",
        "last_place_id": last.place if last is not None else None,
        "flags": ",".join(sorted(set(result.flags) | set(punch_flags))),
        "exceptions": ",".join(exceptions),
        "rules_scope": item.applied.scope,
        "rules_number": item.applied.number,
        "live": int(item.live),
        "overtime_state": state,
        "overtime_approved_minutes": approved,
        "computed_at": now,
    }


# What a verification vouches for: if any of these move, the day is reopened.
_VOUCHED = (
    "status",
    "worked_minutes",
    "overtime_minutes",
    "late_minutes",
    "early_leave_minutes",
    "break_deducted_minutes",
    "punch_count",
    "flags",
    "exceptions",
)


def recompute_employee(
    conn: Connection,
    tenant_id: str,
    employee_id: str,
    first_day: str,
    last_day: str,
    *,
    book: policy.Book | None = None,
    now: datetime | None = None,
) -> int:
    """Works out the person's days from [first_day] to [last_day] (not past today)
    again and writes them. Returns how many rows it wrote. No commit."""
    person = employees.get(conn, tenant_id, employee_id)
    moment = now or datetime.now(UTC)
    last_day = min(last_day, policy.today_for(conn, tenant_id, person["home_site_id"]))
    if first_day > last_day:
        return 0
    book = book or policy.Book(conn, tenant_id)
    first_punch, last_punch = policy.window(first_day, last_day)
    rows = attendance.punches_of(conn, tenant_id, [employee_id], first_punch, last_punch)
    decisions = repo.decisions_of(conn, tenant_id, employee_id, first_day, last_day)
    built = policy.build_days(
        conn,
        tenant_id,
        person,
        first_day,
        last_day,
        rows.get(employee_id, []),
        book,
        now=moment,
        approved_overtime={d: r["minutes"] for d, r in decisions.items()},
    )
    have = repo.of_person(conn, tenant_id, employee_id, first_day, last_day)
    written = 0
    for item in built:
        old = have.get(item.day)
        if old is None and not item.stamps and item.facts.shift is None:
            continue  # nothing was expected and nothing happened
        values = _fields(person, item, moment.isoformat(), decisions.get(item.day))
        if old is None:
            repo.insert(
                conn,
                {"id": new_id(), "tenant_id": tenant_id, "employee_id": employee_id,
                 "day": item.day, **values},
            )  # fmt: skip
        else:
            changed = any(old[k] != values[k] for k in _VOUCHED)
            if old["verified_at"] is not None and changed:
                values |= {
                    "verified_at": None,
                    "verified_by": None,
                    "verify_note": None,
                    "reopened_at": moment.isoformat(),
                }
                audit.record(
                    conn,
                    tenant_id,
                    "attendance.day_reopened",
                    **SYSTEM.audit(),
                    object_type="attendance_day",
                    object_id=old["id"],
                    site_id=old["site_id"],
                    detail={"employeeId": employee_id, "day": item.day},
                )
            moved = changed or old["overtime_state"] != values["overtime_state"]
            repo.update(conn, old["id"], values | {"version": old["version"] + int(moved)})
        written += 1
    return written


def _scope_people(conn: Connection, tenant_id: str, scope: str) -> Iterator[list[RowMapping]]:
    """The people a rule set's place covers, a page at a time."""
    kind, _, ref = scope.partition(":")
    reach = Reach(regions=frozenset({ref})) if kind == "region" else Reach(tenant=True)
    cursor: str | None = None
    while True:
        rows, cursor = employees.list_employees(
            conn,
            tenant_id,
            reach,
            "",
            site_id=ref if kind == "site" else None,
            team_id=None,
            agency_id=None,
            kind=None,
            status=None,
            search=None,
            limit=SCOPE_PAGE,
            cursor=cursor,
        )
        if rows:
            yield rows
        if cursor is None:
            return


def process_job(conn: Connection, job: RowMapping, *, now: datetime | None = None) -> int:
    """Does one job from the list; commits as it goes. Returns the days written."""
    tenant_id = job["tenant_id"]
    written = 0
    if job["kind"] == "employee":
        try:
            written = recompute_employee(
                conn, tenant_id, job["employee_id"], job["first_day"], job["last_day"], now=now
            )
        except NotFound:
            conn.rollback()  # the person is gone: nothing to work out
        else:
            conn.commit()
        return written
    book = policy.Book(conn, tenant_id)
    for page in _scope_people(conn, tenant_id, job["scope"]):
        for person in page:
            written += recompute_employee(
                conn, tenant_id, person["id"], job["first_day"], job["last_day"], book=book, now=now
            )
            conn.commit()
    return written


def maintain(conn: Connection, *, now: datetime | None = None) -> int:
    """Housekeeping the worker does every pass: queues the company for each new
    day (so the day has a record even if nobody punched), and queues days still
    moving whose result is older than a few minutes. Returns jobs queued."""
    moment = now or datetime.now(UTC)
    stale_before = (moment - timedelta(seconds=STALE_AFTER_S)).isoformat()
    queued = 0
    for tenant_id in tenancy.all_ids(conn):
        today = policy.today_for(conn, tenant_id, None)
        yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
        swept = repo.swept_through(conn, tenant_id)
        if swept != today:
            first = yesterday
            if swept is not None and swept < yesterday:
                after_swept = (date.fromisoformat(swept) + timedelta(days=1)).isoformat()
                oldest = (date.fromisoformat(today) - timedelta(days=MAX_CATCH_UP_DAYS)).isoformat()
                first = max(after_swept, oldest)
            outbox.enqueue_scope(conn, tenant_id, "company", first, today, moment)
            repo.set_swept(conn, tenant_id, today)
            queued += 1
        # A person's site may be a day ahead of the company: look a day further back.
        since = (date.fromisoformat(yesterday) - timedelta(days=1)).isoformat()
        spans = outbox.employees_touched(
            [
                (r["employee_id"], r["day"])
                for r in repo.unfinished(conn, tenant_id, since, stale_before)
            ]
        )
        for person_id, (first, last) in spans.items():
            outbox.enqueue_employee(conn, tenant_id, person_id, first, last, moment)
            queued += 1
    conn.commit()
    return queued


def enqueue_range(conn: Connection, tenant_id: str, first_day: str, last_day: str) -> None:
    """Asks for everyone's days between two days to be worked out again (the
    operator's command, after something the server could not see changed)."""
    _range(first_day, last_day)
    outbox.enqueue_scope(conn, tenant_id, "company", first_day, last_day)
    conn.commit()


def work(conn: Connection, *, now: datetime | None = None, limit: int = 20) -> dict[str, int]:
    """One pass of the worker: housekeeping, then up to [limit] due jobs.
    A job that fails is put back with a delay; the others carry on."""
    queued = maintain(conn, now=now)
    done = failed = 0
    for job in outbox.claim(conn, limit, now):
        try:
            process_job(conn, job, now=now)
        except Exception as e:  # noqa: BLE001 - any failure of one job must not stop the rest
            conn.rollback()
            outbox.failed(conn, job, e, now)
            failed += 1
        else:
            outbox.done(conn, job["id"])
            done += 1
    return {"queued": queued, "done": done, "failed": failed}


# ---------------------------------------------------------------- reading


def reached_by(conn: Connection, tenant_id: str, reach: Reach, user_id: str) -> ColumnElement[bool]:
    """The days a permission's reach covers, as a filter."""
    r = employees.reach_of(conn, tenant_id, reach, user_id)
    own = employees.for_user(conn, tenant_id, user_id) if r.own_user_id is not None else None
    return repo.reached(r.tenant, r.site_ids, r.team_ids, own["id"] if own else None)


def resource(conn: Connection, row: RowMapping) -> Resource:
    """A day as an object the access rules can reach: where the person was when
    it was filed, and theirs if it is their own account's."""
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


def get_day(conn: Connection, tenant_id: str, day_id: str) -> RowMapping:
    row = repo.get(conn, tenant_id, day_id)
    if row is None:
        raise NotFound()
    return row


def _range(first_day: str, last_day: str) -> None:
    days = (date.fromisoformat(last_day) - date.fromisoformat(first_day)).days + 1
    if days < 1:
        raise Invalid("The end day is before the start day")
    if days > MAX_RANGE_DAYS:
        raise Invalid(f"At most {MAX_RANGE_DAYS} days at once")


def _page(rows: list[RowMapping], limit: int) -> tuple[list[RowMapping], str | None]:
    items = rows[:limit]
    more = len(rows) > limit and bool(items)
    return items, (pagination.encode(items[-1]["day"], items[-1]["id"]) if more else None)


def list_days(
    conn: Connection,
    tenant_id: str,
    where: ColumnElement[bool],
    *,
    first_day: str,
    last_day: str,
    employee_id: str | None,
    site_id: str | None,
    status: str | None,
    verified: bool | None,
    with_exceptions: bool | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    _range(first_day, last_day)
    rows = repo.listing(
        conn,
        tenant_id,
        where,
        first_day=first_day,
        last_day=last_day,
        employee_id=employee_id,
        site_id=site_id,
        status=status,
        verified=verified,
        with_exceptions=with_exceptions,
        final_only=False,
        limit=limit,
        after=svc.after(cursor),
    )
    return _page(rows, limit)


def exceptions(
    conn: Connection,
    tenant_id: str,
    where: ColumnElement[bool],
    *,
    site_id: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    """Finished days with something to look at that nobody has verified yet."""
    rows = repo.listing(
        conn,
        tenant_id,
        where,
        first_day=None,
        last_day=None,
        employee_id=None,
        site_id=site_id,
        status=None,
        verified=False,
        with_exceptions=True,
        final_only=True,
        limit=limit,
        after=svc.after(cursor),
    )
    return _page(rows, limit)


def names(conn: Connection, tenant_id: str, rows: Collection[RowMapping]) -> dict[str, RowMapping]:
    return employees.get_many(conn, tenant_id, sorted({r["employee_id"] for r in rows}))


def _live_state(row: RowMapping) -> str | None:
    if row["live"]:
        return "working" if row["state"] == "working" else "break"
    if row["punch_count"]:
        return "done"
    if row["status"] == "pending":
        return "expected"
    if row["status"] == "absent":
        return "absent"
    return None  # a day off, or nobody was expected


def live(
    conn: Connection, tenant_id: str, where: ColumnElement[bool], site_id: str | None
) -> dict[str, Any]:
    """Who is on the clock now, who is on break, who has finished, and who was
    expected and has not come. From today's records and any session still running
    from yesterday (a night shift)."""
    today = policy.today_for(conn, tenant_id, None)
    yesterday = (date.fromisoformat(today) - timedelta(days=1)).isoformat()
    rows = repo.on_days(conn, tenant_id, where, (today, yesterday), site_id, MAX_LIVE_PEOPLE + 1)
    if len(rows) > MAX_LIVE_PEOPLE:
        raise Invalid("That is too many people at once; narrow it to one site")
    people: list[tuple[str, RowMapping]] = []
    seen: set[str] = set()
    for row in rows:  # newest day first: a person on the clock appears once
        state = _live_state(row)
        if state is None or row["employee_id"] in seen:
            continue
        if row["day"] == yesterday and state != "working" and state != "break":
            continue  # yesterday only matters while its session runs
        seen.add(row["employee_id"])
        people.append((state, row))
    counts = dict.fromkeys(("working", "break", "done", "expected", "absent"), 0)
    for state, _ in people:
        counts[state] += 1
    return {
        "day": today,
        "counts": counts,
        "people": people,
        "names": names(conn, tenant_id, [r for _, r in people]),
    }


# --------------------------------------------------------------- verifying


def verify(
    conn: Connection,
    tenant_id: str,
    by: By,
    row: RowMapping,
    version: int,
    note: str | None,
) -> RowMapping:
    """Marks a finished day as looked at. Nobody verifies their own day."""
    person = employees.get(conn, tenant_id, row["employee_id"])
    if person["user_id"] is not None and person["user_id"] == by.user_id:
        raise ApiError(403, "You can't verify your own day", "self_verification")
    if row["live"] or row["status"] in FINAL_NOT:
        raise Invalid("That day isn't finished yet")
    if row["verified_at"] is not None:
        raise Invalid("That day is already verified")
    at = svc.now()
    if not repo.verify(
        conn,
        row["id"],
        version,
        {"verified_at": at, "verified_by": by.user_id, "verify_note": note, "reopened_at": None},
    ):
        conn.rollback()
        raise VersionConflict()
    audit.record(
        conn,
        tenant_id,
        "attendance.day_verified",
        **by.audit(),
        object_type="attendance_day",
        object_id=row["id"],
        site_id=row["site_id"],
        detail={
            "employeeId": row["employee_id"],
            "day": row["day"],
            "exceptions": row["exceptions"],
        },
    )
    conn.commit()
    return get_day(conn, tenant_id, row["id"])


# ---------------------------------------------------------------- overtime


def overtime_waiting(
    conn: Connection,
    tenant_id: str,
    where: ColumnElement[bool],
    *,
    state: str,
    site_id: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    """Finished days with overtime that is [state] (waiting a decision, by default),
    newest first. Overtime still growing today is decided once the day is over."""
    rows = repo.listing(
        conn,
        tenant_id,
        where,
        first_day=None,
        last_day=None,
        employee_id=None,
        site_id=site_id,
        status=None,
        verified=None,
        with_exceptions=None,
        overtime_state=state,
        final_only=True,
        limit=limit,
        after=svc.after(cursor),
    )
    return _page(rows, limit)


def decide_overtime(
    conn: Connection,
    tenant_id: str,
    by: By,
    row: RowMapping,
    version: int,
    *,
    approve: bool,
    minutes: int | None,
    note: str | None,
) -> RowMapping:
    """Approves some of a day's overtime, or turns it down. Final. Approved
    minutes are at most that day's overtime, and nobody decides their own."""
    person = employees.get(conn, tenant_id, row["employee_id"])
    if by.user_id is not None and person["user_id"] == by.user_id:
        raise ApiError(403, "You can't decide your own overtime", "self_approval")
    if row["overtime_state"] in ("approved", "rejected"):
        raise Conflict("That day's overtime has already been decided")
    if row["overtime_state"] != "pending" or row["live"] or row["status"] in FINAL_NOT:
        raise Invalid("There is no finished overtime waiting on that day")
    if row["version"] != version:
        raise VersionConflict()
    granted = 0
    if approve:
        granted = row["overtime_minutes"] if minutes is None else minutes
        if not 1 <= granted <= row["overtime_minutes"]:
            raise Invalid(f"Approve between 1 and {row['overtime_minutes']} minutes")
    repo.insert_decision(
        conn,
        {
            "id": new_id(),
            "tenant_id": tenant_id,
            "employee_id": row["employee_id"],
            "day": row["day"],
            "approved": int(approve),
            "minutes": granted,
            "overtime_minutes": row["overtime_minutes"],
            "decided_by": by.user_id,
            "decided_at": svc.now(),
            "note": note,
        },
    )
    audit.record(
        conn,
        tenant_id,
        "overtime.approved" if approve else "overtime.rejected",
        **by.audit(),
        object_type="attendance_day",
        object_id=row["id"],
        site_id=row["site_id"],
        detail={
            "employeeId": row["employee_id"],
            "day": row["day"],
            "minutes": granted,
            "of": row["overtime_minutes"],
        },
    )
    # The day is worked out again now, so what is payable is right at once.
    recompute_employee(conn, tenant_id, row["employee_id"], row["day"], row["day"])
    conn.commit()
    return get_day(conn, tenant_id, row["id"])
