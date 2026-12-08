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
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import Connection, RowMapping

from app.core import svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound, VersionConflict
from app.core.ids import new_id
from app.modules.attendance import service as attendance
from app.modules.audit import service as audit
from app.modules.org import service as org
from app.modules.shifts import service as shifts
from app.modules.tenancy import service as tenancy

from . import repo
from .engine import Day, DayPunch, DayResult, Shift, evaluate
from .models import policies
from .rules import DEFAULT, Rules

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
    conn.commit()
    return get(conn, tenant_id, policy_id)


def in_use(conn: Connection, kind: str, row_id: str) -> bool:
    """Whether rules are written for this region."""
    return kind == "region" and repo.names_region(conn, row_id)


# ---------------------------------------------------------------- simulating


def _at(day: str, punch: RowMapping) -> int:
    """Seconds after the day's midnight, on the clock of where the punch was made."""
    utc = datetime.fromisoformat(punch["at_utc"]).astimezone(UTC).replace(tzinfo=None)
    local = utc + timedelta(minutes=punch["offset_minutes"])
    return int((local - datetime.fromisoformat(day)).total_seconds())


def _punches(day: str, rows: list[RowMapping]) -> list[DayPunch]:
    return [
        DayPunch(
            r["type"],
            _at(day, r),
            r["site_id"],
            auto=bool(r["auto"]),
            corrected=bool(r["corrected"]),
            clock_suspect=bool(r["clock_suspect"]),
        )
        for r in rows
    ]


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
    regions: dict[str, str | None] = {}
    punches = attendance.punches_of(conn, tenant_id, [p["id"] for p in people], first_day, last_day)
    before_totals, after_totals = _zero(), _zero()
    changes: list[dict[str, Any]] = []
    compared = changed = overridden = 0

    for person in people:
        site_id = person["home_site_id"]
        if site_id is not None and site_id not in regions:
            regions[site_id] = org.get_site(conn, tenant_id, site_id)["region_id"]
        region_id = regions.get(site_id) if site_id is not None else None
        for entry in shifts.schedule(conn, tenant_id, person, first_day, last_day):
            day = entry["day"]
            rows = punches.get((person["id"], day), [])
            shift = _shift(entry["assignments"])
            if not rows and shift is None:
                continue  # nothing was expected and nothing happened
            current = book.applied(site_id, region_id, day)
            if LEVELS[current.scope] > level:
                overridden += 1  # a more specific place has its own rules
                continue
            facts = Day(
                punches=_punches(day, rows),
                shift=shift,
                weekly_off=entry["weeklyOff"],
                holiday=entry["holiday"] is not None,
            )
            before, after = evaluate(facts, current.rules), evaluate(facts, rules)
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
                            "day": day,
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
