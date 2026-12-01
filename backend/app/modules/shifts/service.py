"""Shift templates, rostering, weekly offs and holidays.

Rules:
- A template starts at a time of day and lasts 30 minutes to 24 hours, so a
  night shift is just a long one. Its `days` say which weekdays it normally
  runs. Names are unique per site (and among company-wide templates).
  Templates are archived, never deleted. Once anyone is rostered on one its
  times, grace and break can't change (history would shift under people):
  make a new one instead; its name and days still can.
- An assignment puts an active person on a template for the day it starts, at a
  site the template fits (a site's own template only at that site). Nothing is
  rostered in the past, a person can't be on two shifts that overlap (an
  overnight shift counts into the next morning), and a repeat is refused.
  Removing a shift that has already started is refused: it is history.
- Bulk rostering adds a template for many people over a range in one
  transaction, only on the template's weekdays, skipping weekly offs, holidays,
  people already on it and overlaps (it says how many of each). It covers at
  most MAX_BULK_ROWS person-days.
- The person answers a shift (accept or decline, with a reason) until it has
  started; answering again changes the answer.
- A weekly-off rule is for the company, a site or a team, from a day to a day
  (or open-ended). A holiday is for the company or a site, one per day.
- Every change is audited with its site. Every function commits.
"""

from collections.abc import Collection
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, RowMapping

from app.core import pagination, svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound
from app.core.ids import new_id
from app.modules.audit import service as audit
from app.modules.org import service as org

from . import repo
from .models import holidays, shift_assignments, shift_templates, weekly_offs

MIN_DURATION = 30
MAX_DURATION = 24 * 60
MAX_GRACE = 120
MAX_BREAK = 240
MAX_BULK_ROWS = 5000
MAX_RANGE_DAYS = 93
STATUSES = ("pending", "accepted", "declined")


def _record(
    conn: Connection,
    tenant_id: str,
    by: By,
    action: str,
    object_type: str,
    object_id: str,
    *,
    site_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        **by.audit(),
        object_type=object_type,
        object_id=object_id,
        site_id=site_id,
        detail=detail,
    )


def days_text(days: list[int]) -> str:
    return ",".join(str(d) for d in sorted(set(days)))


def days_list(text: str) -> list[int]:
    return [int(d) for d in text.split(",") if d]


def _span(day: str, start_time: str, duration: int) -> tuple[int, int]:
    """A shift as minutes on one running clock, so overnight ones compare right."""
    begin = (
        date.fromisoformat(day).toordinal() * 1440 + int(start_time[:2]) * 60 + int(start_time[3:])
    )
    return begin, begin + duration


def today_at(conn: Connection, tenant_id: str, site_id: str) -> str:
    """Today's date where the site is (its own time zone)."""
    zone = ZoneInfo(org.get_site(conn, tenant_id, site_id)["timezone"])
    return datetime.now(zone).date().isoformat()


def _range(first: str, last: str) -> list[str]:
    a, b = date.fromisoformat(first), date.fromisoformat(last)
    if b < a:
        raise Invalid("The end day is before the start day")
    if (b - a).days + 1 > MAX_RANGE_DAYS:
        raise Invalid(f"Ask for at most {MAX_RANGE_DAYS} days at a time")
    return [(a + timedelta(days=i)).isoformat() for i in range((b - a).days + 1)]


# --------------------------------------------------------------- templates


def get_template(conn: Connection, tenant_id: str, template_id: str) -> RowMapping:
    row = repo.get(conn, shift_templates, template_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_templates(
    conn: Connection,
    tenant_id: str,
    *,
    visible_sites: Collection[str] | None,
    site_id: str | None,
    include_archived: bool,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_templates(
        conn,
        tenant_id,
        visible_sites=visible_sites,
        site_id=site_id,
        include_archived=include_archived,
        limit=limit,
        after=svc.after(cursor),
    )
    return svc.page(rows, limit)


def _check_times(duration: int, grace: int, break_minutes: int) -> None:
    if not MIN_DURATION <= duration <= MAX_DURATION:
        raise Invalid(f"A shift lasts {MIN_DURATION} minutes to {MAX_DURATION // 60} hours")
    if not 0 <= grace <= MAX_GRACE:
        raise Invalid(f"Grace is 0 to {MAX_GRACE} minutes")
    if not 0 <= break_minutes <= MAX_BREAK or break_minutes >= duration:
        raise Invalid(f"The break is 0 to {MAX_BREAK} minutes and shorter than the shift")


def _name_free(
    conn: Connection, tenant_id: str, site_id: str | None, name: str, except_id: str | None
) -> None:
    if repo.template_name_taken(conn, tenant_id, site_id, name, except_id=except_id):
        raise Conflict("There is already a shift with that name here")


def create_template(
    conn: Connection,
    tenant_id: str,
    by: By,
    *,
    site_id: str | None,
    name: str,
    start_time: str,
    duration_minutes: int,
    grace_minutes: int,
    break_minutes: int,
    days: list[int],
) -> RowMapping:
    _check_times(duration_minutes, grace_minutes, break_minutes)
    if site_id is not None:
        site = org.get_site(conn, tenant_id, site_id)
        if site["archived_at"] is not None:
            raise Invalid("That site is archived")
    _name_free(conn, tenant_id, site_id, name, None)
    template_id = new_id()
    with svc.unique(conn, "There is already a shift with that name here"):
        repo.insert(
            conn,
            shift_templates,
            {
                "id": template_id,
                "tenant_id": tenant_id,
                "site_id": site_id,
                "name": name,
                "start_time": start_time,
                "duration_minutes": duration_minutes,
                "grace_minutes": grace_minutes,
                "break_minutes": break_minutes,
                "days": days_text(days),
                "created_at": svc.now(),
            },
        )
    _record(
        conn, tenant_id, by, "shifts.template.created", "shift_template", template_id,
        site_id=site_id, detail={"name": name},
    )  # fmt: skip
    conn.commit()
    return get_template(conn, tenant_id, template_id)


_TIMING = ("start_time", "duration_minutes", "grace_minutes", "break_minutes")


def update_template(
    conn: Connection,
    tenant_id: str,
    by: By,
    template_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes] (columns): name, start_time, duration_minutes, grace_minutes,
    break_minutes, days."""
    row = get_template(conn, tenant_id, template_id)
    fields = {k: v for k, v in changes.items() if row[k] != v}  # only real changes
    if "days" in fields:
        fields["days"] = days_text(fields["days"])
        if fields["days"] == row["days"]:
            del fields["days"]
    if fields and row["archived_at"] is not None:
        raise Conflict("That shift is archived")
    timing = [k for k in _TIMING if k in fields]
    if timing and repo.template_in_use(conn, template_id):
        raise Conflict(
            "People are already rostered on this shift, so its times can't change; "
            "make a new shift instead"
        )
    _check_times(
        fields.get("duration_minutes", row["duration_minutes"]),
        fields.get("grace_minutes", row["grace_minutes"]),
        fields.get("break_minutes", row["break_minutes"]),
    )
    if "name" in fields:
        _name_free(conn, tenant_id, row["site_id"], fields["name"], template_id)
    if fields:
        with svc.unique(conn, "There is already a shift with that name here"):
            svc.apply(conn, shift_templates, template_id, fields, version)
        _record(
            conn, tenant_id, by, "shifts.template.updated", "shift_template", template_id,
            site_id=row["site_id"], detail={"fields": ",".join(sorted(fields))},
        )  # fmt: skip
        conn.commit()
    return get_template(conn, tenant_id, template_id)


def archive_template(conn: Connection, tenant_id: str, by: By, template_id: str) -> None:
    row = get_template(conn, tenant_id, template_id)
    if row["archived_at"] is not None:
        return
    svc.apply(conn, shift_templates, template_id, {"archived_at": svc.now()}, None)
    _record(
        conn, tenant_id, by, "shifts.template.archived", "shift_template", template_id,
        site_id=row["site_id"], detail={"name": row["name"]},
    )  # fmt: skip
    conn.commit()


# ------------------------------------------------------------- assignments


def get_assignment(conn: Connection, tenant_id: str, assignment_id: str) -> RowMapping:
    row = repo.get_assignment(conn, assignment_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_assignments(
    conn: Connection,
    tenant_id: str,
    *,
    tenant_wide: bool,
    site_ids: Collection[str],
    employee_ids: Collection[str],
    employee_id: str | None,
    site_id: str | None,
    template_id: str | None,
    status: str | None,
    first_day: str | None,
    last_day: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    after = svc.after(cursor)
    rows = repo.list_assignments(
        conn,
        tenant_id,
        tenant_wide=tenant_wide,
        site_ids=site_ids,
        employee_ids=employee_ids,
        employee_id=employee_id,
        site_id=site_id,
        template_id=template_id,
        status=status,
        first_day=first_day,
        last_day=last_day,
        limit=limit,
        after=after,
    )
    items = rows[:limit]
    nxt = (
        pagination.encode(items[-1]["day"], items[-1]["id"])
        if len(rows) > limit and items
        else None
    )
    return items, nxt


def _open_template_for(
    conn: Connection, tenant_id: str, template_id: str, site_id: str
) -> RowMapping:
    try:
        template = get_template(conn, tenant_id, template_id)
    except NotFound:
        raise Invalid("There is no such shift") from None
    if template["archived_at"] is not None:
        raise Conflict("That shift is archived")
    if template["site_id"] is not None and template["site_id"] != site_id:
        raise Invalid("That shift belongs to another site")
    return template


def _open_site(conn: Connection, tenant_id: str, site_id: str) -> RowMapping:
    try:
        site = org.get_site(conn, tenant_id, site_id)
    except NotFound:
        raise Invalid("There is no such site") from None
    if site["archived_at"] is not None:
        raise Invalid("That site is archived")
    return site


def _overlaps(
    near: list[tuple[int, int, str, str]], begin: int, end: int, template_id: str, day: str
) -> str | None:
    """Why a new shift can't be added next to [near] (start, end, template, day), or None."""
    for other_begin, other_end, other_template, other_day in near:
        if other_template == template_id and other_day == day:
            return "already_assigned"
        if other_begin < end and begin < other_end:
            return "overlaps"
    return None


def _near(
    conn: Connection, employee_ids: Collection[str], first: str, last: str
) -> dict[str, list[tuple[int, int, str, str]]]:
    lo = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
    hi = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
    out: dict[str, list[tuple[int, int, str, str]]] = {}
    for r in repo.assignments_near(conn, employee_ids, lo, hi):
        begin, end = _span(r["day"], r["start_time"], r["duration_minutes"])
        out.setdefault(r["employee_id"], []).append((begin, end, r["template_id"], r["day"]))
    return out


def assign_one(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee: RowMapping,
    *,
    template_id: str,
    site_id: str,
    day: str,
) -> RowMapping:
    if employee["status"] != "active":
        raise Conflict("That employee is inactive")
    _open_site(conn, tenant_id, site_id)
    template = _open_template_for(conn, tenant_id, template_id, site_id)
    if day < today_at(conn, tenant_id, site_id):
        raise Conflict("That day has passed; nothing is rostered in the past")
    begin, end = _span(day, template["start_time"], template["duration_minutes"])
    near = _near(conn, [employee["id"]], day, day).get(employee["id"], [])
    problem = _overlaps(near, begin, end, template_id, day)
    if problem == "already_assigned":
        raise Conflict("They are already on that shift that day")
    if problem == "overlaps":
        raise Conflict("That overlaps another shift they are on")
    assignment_id = new_id()
    with svc.unique(conn, "They are already on that shift that day"):
        repo.insert(
            conn,
            shift_assignments,
            {
                "id": assignment_id,
                "tenant_id": tenant_id,
                "employee_id": employee["id"],
                "day": day,
                "template_id": template_id,
                "site_id": site_id,
                "status": "pending",
                "created_by": by.user_id,
                "created_at": svc.now(),
            },
        )
    _record(
        conn, tenant_id, by, "shifts.assignment.created", "employee", employee["id"],
        site_id=site_id, detail={"day": day, "template_id": template_id},
    )  # fmt: skip
    conn.commit()
    return get_assignment(conn, tenant_id, assignment_id)


def _off_rules(conn: Connection, tenant_id: str) -> list[RowMapping]:
    return repo.all_weekly_offs(conn, tenant_id)


def _is_weekly_off(rules: list[RowMapping], employee: RowMapping, day: str) -> bool:
    weekday = date.fromisoformat(day).isoweekday()
    for r in rules:
        if r["starts_on"] > day or (r["ends_on"] is not None and r["ends_on"] < day):
            continue
        applies = (
            r["team_id"] == employee["team_id"]
            if r["team_id"] is not None
            else r["site_id"] is None or r["site_id"] == employee["home_site_id"]
        )
        if applies and weekday in days_list(r["days"]):
            return True
    return False


def _holiday_names(conn: Connection, tenant_id: str, first: str, last: str) -> list[RowMapping]:
    return repo.holidays_between(conn, tenant_id, first, last)


def _holiday_on(rows: list[RowMapping], employee: RowMapping, day: str) -> str | None:
    for h in rows:
        if h["day"] == day and (h["site_id"] is None or h["site_id"] == employee["home_site_id"]):
            return str(h["name"])
    return None


def assign_bulk(
    conn: Connection,
    tenant_id: str,
    by: By,
    employees_: list[RowMapping],
    *,
    template_id: str,
    site_id: str,
    first_day: str,
    last_day: str,
    include_off_days: bool,
) -> dict[str, Any]:
    """Rosters the people on the template over the range, in one transaction.
    Returns what was done: {"created": n, "skipped": {reason: n}}."""
    _open_site(conn, tenant_id, site_id)
    template = _open_template_for(conn, tenant_id, template_id, site_id)
    today = today_at(conn, tenant_id, site_id)
    if first_day < today:
        raise Conflict("That range starts in the past; nothing is rostered in the past")
    on_days = days_list(template["days"])
    days = [d for d in _range(first_day, last_day) if date.fromisoformat(d).isoweekday() in on_days]
    if not days:
        raise Invalid("None of those days is a day this shift runs")
    if len(employees_) * len(days) > MAX_BULK_ROWS:
        raise Invalid(f"That is more than {MAX_BULK_ROWS} shifts at once; split it up")
    inactive = [e["code"] for e in employees_ if e["status"] != "active"]
    if inactive:
        raise Conflict(f"{len(inactive)} of them are inactive")

    rules = _off_rules(conn, tenant_id)
    holiday_rows = _holiday_names(conn, tenant_id, days[0], days[-1])
    near = _near(conn, [e["id"] for e in employees_], days[0], days[-1])
    skipped: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    now = svc.now()
    for e in employees_:
        taken = near.setdefault(e["id"], [])
        for day in days:
            if not include_off_days:
                if _holiday_on(holiday_rows, e, day) is not None:
                    skipped["holiday"] = skipped.get("holiday", 0) + 1
                    continue
                if _is_weekly_off(rules, e, day):
                    skipped["weekly_off"] = skipped.get("weekly_off", 0) + 1
                    continue
            begin, end = _span(day, template["start_time"], template["duration_minutes"])
            problem = _overlaps(taken, begin, end, template_id, day)
            if problem is not None:
                skipped[problem] = skipped.get(problem, 0) + 1
                continue
            taken.append((begin, end, template_id, day))
            rows.append(
                {
                    "id": new_id(),
                    "tenant_id": tenant_id,
                    "employee_id": e["id"],
                    "day": day,
                    "template_id": template_id,
                    "site_id": site_id,
                    "status": "pending",
                    "created_by": by.user_id,
                    "created_at": now,
                    "version": 1,
                }
            )
    repo.insert_many(conn, rows)
    _record(
        conn, tenant_id, by, "shifts.assignment.bulk_created", "shift_template", template_id,
        site_id=site_id,
        detail={
            "created": len(rows),
            "skipped": sum(skipped.values()),
            "people": len(employees_),
            "from": days[0],
            "to": days[-1],
        },
    )  # fmt: skip
    conn.commit()
    return {"created": len(rows), "skipped": skipped}


def remove_assignment(conn: Connection, tenant_id: str, by: By, assignment_id: str) -> None:
    row = get_assignment(conn, tenant_id, assignment_id)
    if row["day"] < today_at(conn, tenant_id, row["site_id"]):
        raise Conflict("That shift is in the past; it is part of the record")
    repo.delete(conn, shift_assignments, assignment_id)
    _record(
        conn, tenant_id, by, "shifts.assignment.removed", "employee", row["employee_id"],
        site_id=row["site_id"], detail={"day": row["day"], "template_id": row["template_id"]},
    )  # fmt: skip
    conn.commit()


def respond(
    conn: Connection,
    tenant_id: str,
    by: By,
    assignment_id: str,
    *,
    accept: bool,
    reason: str | None,
) -> RowMapping:
    row = get_assignment(conn, tenant_id, assignment_id)
    if row["day"] < today_at(conn, tenant_id, row["site_id"]):
        raise Conflict("That shift has started; it can't be answered any more")
    status = "accepted" if accept else "declined"
    note = None if accept else reason
    if row["status"] == status and row["decline_reason"] == note:
        return row
    svc.apply(
        conn,
        shift_assignments,
        assignment_id,
        {"status": status, "responded_at": svc.now(), "decline_reason": note},
        None,
    )
    _record(
        conn, tenant_id, by, f"shifts.assignment.{status}", "employee", row["employee_id"],
        site_id=row["site_id"], detail={"day": row["day"], "template_id": row["template_id"]},
    )  # fmt: skip
    conn.commit()
    return get_assignment(conn, tenant_id, assignment_id)


# ---------------------------------------------------------------- schedule


def schedule(
    conn: Connection, tenant_id: str, employee: RowMapping, first_day: str, last_day: str
) -> list[dict[str, Any]]:
    """One entry per day: the shifts, whether it is a weekly off, and any holiday."""
    days = _range(first_day, last_day)
    rules = repo.weekly_offs_for(conn, tenant_id, employee["home_site_id"], employee["team_id"])
    holiday_rows = _holiday_names(conn, tenant_id, days[0], days[-1])
    by_day: dict[str, list[RowMapping]] = {}
    for r in repo.assignments_near(conn, [employee["id"]], days[0], days[-1]):
        by_day.setdefault(r["day"], []).append(r)
    return [
        {
            "day": day,
            "weekday": date.fromisoformat(day).isoweekday(),
            "weeklyOff": _is_weekly_off(rules, employee, day),
            "holiday": _holiday_on(holiday_rows, employee, day),
            "assignments": sorted(by_day.get(day, []), key=lambda r: (r["start_time"], r["id"])),
        }
        for day in days
    ]


def rules_for(conn: Connection, tenant_id: str, employee: RowMapping) -> list[RowMapping]:
    """Every weekly-off rule that applies to this person (company, their site, their team)."""
    return repo.weekly_offs_for(conn, tenant_id, employee["home_site_id"], employee["team_id"])


def holidays_for(
    conn: Connection, tenant_id: str, employee: RowMapping, first_day: str, last_day: str
) -> list[RowMapping]:
    """The holidays that apply to this person between two days."""
    rows = repo.holidays_between(conn, tenant_id, first_day, last_day)
    return [h for h in rows if h["site_id"] is None or h["site_id"] == employee["home_site_id"]]


# ------------------------------------------------------------- weekly offs


def get_weekly_off(conn: Connection, tenant_id: str, rule_id: str) -> RowMapping:
    row = repo.get(conn, weekly_offs, rule_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_weekly_offs(
    conn: Connection,
    tenant_id: str,
    *,
    visible_sites: Collection[str] | None,
    team_ids: Collection[str],
    site_id: str | None,
    team_id: str | None,
) -> list[RowMapping]:
    return repo.list_weekly_offs(
        conn,
        tenant_id,
        visible_sites=visible_sites,
        team_ids=team_ids,
        site_id=site_id,
        team_id=team_id,
    )


def _scope(
    conn: Connection, tenant_id: str, site_id: str | None, team_id: str | None
) -> tuple[str | None, str | None]:
    """Checks where a rule applies. A team brings its own site."""
    if site_id is not None and team_id is not None:
        raise Invalid("Name a site or a team, not both")
    if team_id is not None:
        try:
            team = org.get_team(conn, tenant_id, team_id)
        except NotFound:
            raise Invalid("There is no such team") from None
        return team["site_id"], team_id
    if site_id is not None:
        _open_site(conn, tenant_id, site_id)
    return site_id, None


def _span_ok(starts_on: str, ends_on: str | None) -> None:
    if ends_on is not None and ends_on < starts_on:
        raise Invalid("The rule can't end before it starts")


def create_weekly_off(
    conn: Connection,
    tenant_id: str,
    by: By,
    *,
    site_id: str | None,
    team_id: str | None,
    name: str | None,
    days: list[int],
    starts_on: str | None,
    ends_on: str | None,
) -> RowMapping:
    site_id, team_id = _scope(conn, tenant_id, site_id, team_id)
    starts = starts_on or svc.today()
    _span_ok(starts, ends_on)
    rule_id = new_id()
    repo.insert(
        conn,
        weekly_offs,
        {
            "id": rule_id,
            "tenant_id": tenant_id,
            "site_id": site_id,
            "team_id": team_id,
            "name": name,
            "days": days_text(days),
            "starts_on": starts,
            "ends_on": ends_on,
            "created_at": svc.now(),
        },
    )
    _record(
        conn, tenant_id, by, "shifts.weekly_off.created", "weekly_off", rule_id,
        site_id=site_id, detail={"days": days_text(days)},
    )  # fmt: skip
    conn.commit()
    return get_weekly_off(conn, tenant_id, rule_id)


def update_weekly_off(
    conn: Connection,
    tenant_id: str,
    by: By,
    rule_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes] (columns): name, days, starts_on, ends_on. Where it applies is fixed."""
    row = get_weekly_off(conn, tenant_id, rule_id)
    fields = dict(changes)
    if "days" in fields:
        fields["days"] = days_text(fields["days"])
    if fields.get("starts_on", "x") is None:
        raise Invalid("The start day can't be empty")
    _span_ok(fields.get("starts_on", row["starts_on"]), fields.get("ends_on", row["ends_on"]))
    if fields:
        svc.apply(conn, weekly_offs, rule_id, fields, version)
        _record(
            conn, tenant_id, by, "shifts.weekly_off.updated", "weekly_off", rule_id,
            site_id=row["site_id"], detail={"fields": ",".join(sorted(fields))},
        )  # fmt: skip
        conn.commit()
    return get_weekly_off(conn, tenant_id, rule_id)


def delete_weekly_off(conn: Connection, tenant_id: str, by: By, rule_id: str) -> None:
    row = get_weekly_off(conn, tenant_id, rule_id)
    repo.delete(conn, weekly_offs, rule_id)
    _record(
        conn, tenant_id, by, "shifts.weekly_off.removed", "weekly_off", rule_id,
        site_id=row["site_id"], detail={"days": row["days"]},
    )  # fmt: skip
    conn.commit()


def in_use(conn: Connection, kind: str, row_id: str) -> bool:
    """Whether a weekly-off rule still names this team."""
    return kind == "team" and repo.team_has_rules(conn, row_id)


# ---------------------------------------------------------------- holidays


def get_holiday(conn: Connection, tenant_id: str, holiday_id: str) -> RowMapping:
    row = repo.get(conn, holidays, holiday_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_holidays(
    conn: Connection,
    tenant_id: str,
    *,
    visible_sites: Collection[str] | None,
    site_id: str | None,
    first_day: str | None,
    last_day: str | None,
) -> list[RowMapping]:
    return repo.list_holidays(
        conn,
        tenant_id,
        visible_sites=visible_sites,
        site_id=site_id,
        first_day=first_day,
        last_day=last_day,
    )


def create_holiday(
    conn: Connection, tenant_id: str, by: By, *, site_id: str | None, day: str, name: str
) -> RowMapping:
    if site_id is not None:
        _open_site(conn, tenant_id, site_id)
    if repo.holiday_taken(conn, tenant_id, site_id, day, except_id=None):
        raise Conflict("There is already a holiday on that day here")
    holiday_id = new_id()
    with svc.unique(conn, "There is already a holiday on that day here"):
        repo.insert(
            conn,
            holidays,
            {
                "id": holiday_id,
                "tenant_id": tenant_id,
                "site_id": site_id,
                "day": day,
                "name": name,
                "created_at": svc.now(),
            },
        )
    _record(
        conn, tenant_id, by, "shifts.holiday.created", "holiday", holiday_id,
        site_id=site_id, detail={"day": day, "name": name},
    )  # fmt: skip
    conn.commit()
    return get_holiday(conn, tenant_id, holiday_id)


def update_holiday(
    conn: Connection,
    tenant_id: str,
    by: By,
    holiday_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes] (columns): name, day."""
    row = get_holiday(conn, tenant_id, holiday_id)
    if any(v is None for v in changes.values()):
        raise Invalid("The name and day can't be empty")
    if "day" in changes and repo.holiday_taken(
        conn, tenant_id, row["site_id"], changes["day"], except_id=holiday_id
    ):
        raise Conflict("There is already a holiday on that day here")
    if changes:
        with svc.unique(conn, "There is already a holiday on that day here"):
            svc.apply(conn, holidays, holiday_id, changes, version)
        _record(
            conn, tenant_id, by, "shifts.holiday.updated", "holiday", holiday_id,
            site_id=row["site_id"], detail={"fields": ",".join(sorted(changes))},
        )  # fmt: skip
        conn.commit()
    return get_holiday(conn, tenant_id, holiday_id)


def delete_holiday(conn: Connection, tenant_id: str, by: By, holiday_id: str) -> None:
    row = get_holiday(conn, tenant_id, holiday_id)
    repo.delete(conn, holidays, holiday_id)
    _record(
        conn, tenant_id, by, "shifts.holiday.removed", "holiday", holiday_id,
        site_id=row["site_id"], detail={"day": row["day"], "name": row["name"]},
    )  # fmt: skip
    conn.commit()
