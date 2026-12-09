"""Drafting and publishing rule sets, finding the rules that apply to a person
on a day, and trying a draft out on past days before publishing it.

**Which rules apply:** the person's home site's, else its region's, else the
company's, else the built-in defaults (what the demo app does). A place's
version counts from the day it starts.

**Publishing never reaches into the past**, and a new version cannot start
before the one already published: a day that has been judged stays judged by
the same rules.
"""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, RowMapping

from app.core import pagination, svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound, VersionConflict
from app.core.ids import new_id
from app.core.sessions import MAX_GAP_S
from app.modules.attendance import service as attendance
from app.modules.audit import service as audit
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.outbox import service as outbox
from app.modules.shifts import service as shifts
from app.modules.tenancy import service as tenancy
from app.rbac.policy import Reach

from . import repo, sessions
from .engine import Day, DayPunch, DayResult, Shift, evaluate
from .models import policies
from .rules import DEFAULT, Rules
from .sessions import Stamp

MAX_SIMULATE_DAYS = 31
MAX_SIMULATE_PERSON_DAYS = 5000
MAX_SIMULATE_CHANGES = 500

# How specific a place is: a site's rules beat a region's, and so on.
LEVELS = {"default": 0, "company": 1, "region": 2, "site": 3}


@dataclass(frozen=True)
class Applied:
    """The rules in force for someone on one day, and where they came from."""

    policy_id: str | None
    scope: str  # site | region | company | default
    number: int | None
    effective_from: str | None
    rules: Rules


NOTHING_PUBLISHED = Applied(None, "default", None, None, DEFAULT)


def load_rules(text: str) -> Rules:
    return Rules.model_validate(json.loads(text))


def _dump(rules: Rules) -> str:
    return json.dumps(rules.model_dump(), sort_keys=True, separators=(",", ":"))


def scope_of(region_id: str | None, site_id: str | None) -> str:
    if region_id is not None and site_id is not None:
        raise Invalid("Rules are for a region or a site, not both")
    if site_id is not None:
        return f"site:{site_id}"
    if region_id is not None:
        return f"region:{region_id}"
    return "company"


def level_of(scope: str) -> int:
    return LEVELS[scope.split(":", 1)[0]]


def today_for(conn: Connection, tenant_id: str, site_id: str | None) -> str:
    """Today where the site is, else where the company is."""
    if site_id is not None:
        return shifts.today_at(conn, tenant_id, site_id)
    zone = ZoneInfo(tenancy.get(conn, tenant_id)["timezone"])
    return datetime.now(zone).date().isoformat()


class Book:
    """Every published version of one company, read once."""

    def __init__(self, conn: Connection, tenant_id: str) -> None:
        self._by_scope: dict[str, list[RowMapping]] = {}
        for row in repo.published(conn, tenant_id):
            self._by_scope.setdefault(row["scope"], []).append(row)

    def _places(self, site_id: str | None, region_id: str | None) -> list[str]:
        """The places whose rules could apply, most specific first."""
        found = []
        if site_id is not None:
            found.append(f"site:{site_id}")
        if region_id is not None:
            found.append(f"region:{region_id}")
        found.append("company")
        return found

    def applied(self, site_id: str | None, region_id: str | None, day: str) -> Applied:
        for scope in self._places(site_id, region_id):
            # Start days never go backwards, so the last that has started wins.
            for row in reversed(self._by_scope.get(scope, [])):
                if row["effective_from"] <= day:
                    return Applied(
                        row["policy_id"],
                        scope.split(":", 1)[0],
                        row["number"],
                        row["effective_from"],
                        load_rules(row["rules"]),
                    )
        return NOTHING_PUBLISHED

    def next_change(self, site_id: str | None, region_id: str | None, today: str) -> Applied | None:
        """The rules that will replace today's, if that has already been published."""
        now = self.applied(site_id, region_id, today)
        starts = sorted(
            {
                row["effective_from"]
                for scope in self._places(site_id, region_id)
                for row in self._by_scope.get(scope, [])
                if row["effective_from"] > today
            }
        )
        for day in starts:
            then = self.applied(site_id, region_id, day)
            if (then.policy_id, then.number) != (now.policy_id, now.number):
                return then
        return None


# ------------------------------------------------------------------ drafting


def get(conn: Connection, tenant_id: str, policy_id: str) -> RowMapping:
    row = repo.get(conn, policy_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_policies(
    conn: Connection,
    tenant_id: str,
    *,
    tenant_wide: bool,
    region_ids: Collection[str],
    site_ids: Collection[str],
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_policies(
        conn,
        tenant_id,
        tenant_wide=tenant_wide,
        region_ids=region_ids,
        site_ids=site_ids,
        limit=limit,
        after=svc.after(cursor),
    )
    return svc.page(rows, limit)


def versions(conn: Connection, policy_ids: list[str]) -> dict[str, list[RowMapping]]:
    """Each policy's published versions, newest first."""
    found: dict[str, list[RowMapping]] = {}
    for row in reversed(repo.versions_of(conn, policy_ids)):
        found.setdefault(row["policy_id"], []).append(row)
    return found


def _record(
    conn: Connection,
    tenant_id: str,
    by: By,
    action: str,
    row: RowMapping,
    detail: dict[str, Any],
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        actor_user_id=by.user_id,
        actor_label=by.label,
        object_type="policy",
        object_id=row["id"],
        site_id=row["site_id"],
        detail=detail,
    )


def create(
    conn: Connection,
    tenant_id: str,
    by: By,
    *,
    region_id: str | None,
    site_id: str | None,
    name: str,
    rules: Rules,
) -> RowMapping:
    scope = scope_of(region_id, site_id)
    policy_id = new_id()
    with svc.unique(conn, "There are already rules for that place; change those"):
        repo.insert(
            conn,
            {
                "id": policy_id,
                "tenant_id": tenant_id,
                "scope": scope,
                "region_id": region_id,
                "site_id": site_id,
                "name": name,
                "draft": _dump(rules),
                "created_at": svc.now(),
            },
        )
    row = get(conn, tenant_id, policy_id)
    _record(conn, tenant_id, by, "policy.created", row, {"scope": scope, "name": name})
    conn.commit()
    return get(conn, tenant_id, policy_id)


def update(
    conn: Connection,
    tenant_id: str,
    by: By,
    policy_id: str,
    *,
    name: str | None,
    rules: Rules | None,
    version: int | None,
) -> RowMapping:
    """Changes the name or the draft. What is published stays as it is."""
    row = get(conn, tenant_id, policy_id)
    changes: dict[str, Any] = {}
    if name is not None and name != row["name"]:
        changes["name"] = name
    if rules is not None and _dump(rules) != row["draft"]:
        changes["draft"] = _dump(rules)
    if version is not None and version != row["version"]:
        raise VersionConflict()
    if changes:
        svc.apply(conn, policies, policy_id, changes, version)
        _record(conn, tenant_id, by, "policy.drafted", row, {"changed": ", ".join(sorted(changes))})
        conn.commit()
    return get(conn, tenant_id, policy_id)


def publish(
    conn: Connection,
    tenant_id: str,
    by: By,
    policy_id: str,
    *,
    effective_from: str,
    version: int,
) -> RowMapping:
    row = get(conn, tenant_id, policy_id)
    # The caller says which draft they read, so nobody publishes a change they
    # have not seen.
    if version != row["version"]:
        raise VersionConflict()
    if row["draft"] is None:
        raise Conflict("There is no draft to publish")
    if effective_from < today_for(conn, tenant_id, row["site_id"]):
        raise Invalid("Rules cannot start in the past; choose today or later")
    earlier = repo.versions_of(conn, [policy_id])
    latest = earlier[-1] if earlier else None
    if latest is not None and effective_from < latest["effective_from"]:
        raise Conflict(
            f"Version {latest['number']} already starts on {latest['effective_from']}; "
            "a new one cannot start before it"
        )
    number = 1 if latest is None else latest["number"] + 1
    with svc.unique(conn, "That draft was just published; reload it"):
        repo.insert_version(
            conn,
            {
                "id": new_id(),
                "tenant_id": tenant_id,
                "policy_id": policy_id,
                "number": number,
                "rules": row["draft"],
                "effective_from": effective_from,
                "published_at": svc.now(),
                "published_by": by.user_id,
            },
        )
    svc.apply(conn, policies, policy_id, {"draft": None}, version)
    _record(
        conn,
        tenant_id,
        by,
        "policy.published",
        row,
        {"number": number, "effectiveFrom": effective_from},
    )
    # Only today can already be affected (nothing starts in the past); a later
    # start reaches its days as they come, because each day is read with the
    # rules of its own date.
    today = today_for(conn, tenant_id, row["site_id"])
    if effective_from <= today:
        outbox.enqueue_scope(conn, tenant_id, row["scope"], effective_from, today)
    conn.commit()
    return get(conn, tenant_id, policy_id)


def in_use(conn: Connection, kind: str, row_id: str) -> bool:
    """Whether rules are written for this region."""
    return kind == "region" and repo.names_region(conn, row_id)


# ------------------------------------------------------------- a person's days


@dataclass(frozen=True)
class DayBuild:
    """One person's day: what the engine is given, and what it was made from."""

    day: str
    facts: Day
    stamps: list[Stamp]  # the punches that belong to this day (its sessions')
    applied: Applied  # the rules in force that day, for this person
    live: bool  # a session is still running: the result is as of now


def window(first_day: str, last_day: str) -> tuple[str, str]:
    """The days whose punches decide how [first_day, last_day] read: a night
    shift that began two evenings before runs into the first day, and the
    punches of the morning after belong to the last."""
    return (
        (date.fromisoformat(first_day) - timedelta(days=2)).isoformat(),
        (date.fromisoformat(last_day) + timedelta(days=1)).isoformat(),
    )


def zone_of(conn: Connection, tenant_id: str, site_id: str | None) -> ZoneInfo:
    if site_id is not None:
        return ZoneInfo(org.get_site(conn, tenant_id, site_id)["timezone"])
    return ZoneInfo(tenancy.get(conn, tenant_id)["timezone"])


def _stamp(row: RowMapping) -> Stamp:
    midnight = datetime.fromisoformat(row["local_day"])
    utc = datetime.fromisoformat(row["at_utc"]).astimezone(UTC).replace(tzinfo=None)
    local = utc + timedelta(minutes=row["offset_minutes"])
    return Stamp(
        day=row["local_day"],
        at=int((local - midnight).total_seconds()),
        kind=row["type"],
        site=row["site_id"],
        auto=bool(row["auto"]),
        corrected=bool(row["corrected"]),
        clock_suspect=bool(row["clock_suspect"]),
        flags=tuple(f for f in (row["flags"] or "").split(",") if f),
        place=row["place_id"],
        at_utc=row["at_utc"],
        punch_id=row["id"],
    )


def _shift(assignments: list[RowMapping]) -> Shift | None:
    """The day's rostered time: from the first shift's start (and grace) to the
    last one's end. A declined shift does not count."""
    spans = []
    for a in assignments:
        if a["status"] == "declined":
            continue
        hour, minute = (int(x) for x in a["start_time"].split(":"))
        start = hour * 3600 + minute * 60
        spans.append((start, start + a["duration_minutes"] * 60, a["grace_minutes"]))
    if not spans:
        return None
    first = min(spans)
    return Shift(first[0], max(s[1] for s in spans), first[2])


def _running(stamps: list[Stamp], now: datetime) -> bool:
    """A session that is open and was heard from recently enough to still be one."""
    if not stamps or stamps[-1].kind == "checkOut":
        return False
    last = datetime.fromisoformat(stamps[-1].at_utc)
    return (now - last).total_seconds() <= MAX_GAP_S


def judge(item: DayBuild) -> DayResult:
    """The day as the rules in force that day read it."""
    return evaluate(item.facts, item.applied.rules)


def build_days(
    conn: Connection,
    tenant_id: str,
    person: RowMapping,
    first_day: str,
    last_day: str,
    rows: list[RowMapping],
    book: "Book",
    *,
    now: datetime | None,
    approved_overtime: Mapping[str, int] | None = None,
) -> list[DayBuild]:
    """Every day from [first_day] to [last_day] (not later than today) as the
    engine needs it. [rows] are the person's standing punches over
    `window(first_day, last_day)`, in time order. [now] None: every day is over.
    [approved_overtime] is the minutes of overtime a person approved, by day (0:
    turned down); a day not in it has no decision."""
    site_id = person["home_site_id"]
    region_id = org.get_site(conn, tenant_id, site_id)["region_id"] if site_id else None
    zone = zone_of(conn, tenant_id, site_id)
    by_day = sessions.attribute([_stamp(r) for r in rows])
    here = now.astimezone(zone).replace(tzinfo=None) if now else None
    today = here.date().isoformat() if here else None
    out: list[DayBuild] = []
    for entry in shifts.schedule(conn, tenant_id, person, first_day, last_day):
        day = entry["day"]
        if today is not None and day > today:
            continue
        stamps = by_day.get(day, [])
        seconds: int | None = None
        live = False
        if here is not None and now is not None:
            since = int((here - datetime.fromisoformat(day)).total_seconds())
            running = _running(stamps, now)
            if day == today and (running or not stamps or stamps[-1].kind == "checkOut"):
                seconds, live = since, running
            elif running and day == (here.date() - timedelta(days=1)).isoformat():
                seconds, live = since, True
        facts = Day(
            punches=[
                DayPunch(
                    st.kind,
                    st.at,
                    st.site,
                    auto=st.auto,
                    corrected=st.corrected,
                    clock_suspect=st.clock_suspect,
                )  # fmt: skip
                for st in stamps
            ],
            shift=_shift(entry["assignments"]),
            weekly_off=entry["weeklyOff"],
            holiday=entry["holiday"] is not None,
            now=seconds,
            approved_overtime_minutes=(approved_overtime or {}).get(day),
        )
        out.append(DayBuild(day, facts, stamps, book.applied(site_id, region_id, day), live))
    return out


# ---------------------------------------------------------------- simulating


def people_in_scope(
    conn: Connection,
    tenant_id: str,
    user_id: str,
    *,
    region_id: str | None,
    site_id: str | None,
    status: str | None,
    limit: int,
) -> list[RowMapping]:
    """The people whose home is in a place: the site, the region's sites, or
    everyone. More than [limit] is refused rather than cut short."""
    reach = Reach(regions=frozenset({region_id})) if region_id is not None else Reach(tenant=True)
    people: list[RowMapping] = []
    cursor: str | None = None
    while True:
        rows, cursor = employees.list_employees(
            conn,
            tenant_id,
            reach,
            user_id,
            site_id=site_id,
            team_id=None,
            agency_id=None,
            kind=None,
            status=status,
            search=None,
            limit=pagination.MAX_LIMIT,
            cursor=cursor,
        )
        people += rows
        if len(people) > limit:
            raise Invalid("That is too many people at once; narrow it to one site")
        if cursor is None:
            return people


def _summary(r: DayResult) -> dict[str, Any]:
    return {
        "status": r.status,
        "workedMinutes": r.worked_minutes,
        "payableMinutes": r.payable_minutes,
        "overtimeMinutes": r.overtime_minutes,
        "lateMinutes": r.late_minutes,
        "earlyLeaveMinutes": r.early_leave_minutes,
        "breakDeductedMinutes": r.break_deducted_minutes,
        "flags": list(r.flags),
    }


def _add(totals: dict[str, int], r: DayResult) -> None:
    totals["workedMinutes"] += r.worked_minutes
    totals["payableMinutes"] += r.payable_minutes
    totals["overtimeMinutes"] += r.overtime_minutes
    totals["lateDays"] += "late" in r.flags
    totals["absentDays"] += r.status == "absent"
    totals["halfDays"] += r.status == "half_day"


def _zero() -> dict[str, int]:
    return dict.fromkeys(
        ("workedMinutes", "payableMinutes", "overtimeMinutes", "lateDays", "absentDays",
         "halfDays"),
        0,
    )  # fmt: skip


def check_range(
    conn: Connection, tenant_id: str, site_id: str | None, first: str, last: str
) -> int:
    """The number of days asked about, if they are past days and not too many."""
    days = (date.fromisoformat(last) - date.fromisoformat(first)).days + 1
    if days < 1:
        raise Invalid("The end day is before the start day")
    if days > MAX_SIMULATE_DAYS:
        raise Invalid(f"At most {MAX_SIMULATE_DAYS} days at once")
    if last >= today_for(conn, tenant_id, site_id):
        raise Invalid("Only days that are over can be tried; end before today")
    return days


def simulate(
    conn: Connection,
    tenant_id: str,
    *,
    scope: str,
    rules: Rules,
    people: list[RowMapping],
    first_day: str,
    last_day: str,
) -> dict[str, Any]:
    """What would have been different had [rules] been in force at [scope] on
    those days. Writes nothing."""
    book = Book(conn, tenant_id)
    level = level_of(scope)
    first_punch, last_punch = window(first_day, last_day)
    punches = attendance.punches_of(
        conn, tenant_id, [p["id"] for p in people], first_punch, last_punch
    )
    before_totals, after_totals = _zero(), _zero()
    changes: list[dict[str, Any]] = []
    compared = changed = overridden = 0

    for person in people:
        built = build_days(
            conn, tenant_id, person, first_day, last_day, punches.get(person["id"], []), book,
            now=None,
        )  # fmt: skip
        for item in built:
            if not item.stamps and item.facts.shift is None:
                continue  # nothing was expected and nothing happened
            if LEVELS[item.applied.scope] > level:
                overridden += 1  # a more specific place has its own rules
                continue
            before = evaluate(item.facts, item.applied.rules)
            after = evaluate(item.facts, rules)
            compared += 1
            _add(before_totals, before)
            _add(after_totals, after)
            if before != after:
                changed += 1
                if len(changes) < MAX_SIMULATE_CHANGES:
                    changes.append(
                        {
                            "employeeId": person["id"],
                            "code": person["code"],
                            "name": person["name"],
                            "day": item.day,
                            "before": _summary(before),
                            "after": _summary(after),
                        }
                    )
    return {
        "people": len(people),
        "daysCompared": compared,
        "daysChanged": changed,
        "daysOverridden": overridden,
        "before": before_totals,
        "after": after_totals,
        "changes": changes,
        "truncated": changed > len(changes),
    }
