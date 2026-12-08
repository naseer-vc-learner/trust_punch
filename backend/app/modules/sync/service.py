"""The roster a phone keeps: everything the signed-in person may see of the
company's structure, as one snapshot.

A phone downloads it once and keeps working from it offline. Each part follows
the permission that governs it, so a phone only ever receives what its person
could read through the API:

- places (sites with their zones, and the teams)   `sites.read`
- people (name, code, type, place; never phone numbers)  `users.read`
- shifts, weekly offs, holidays                       `shifts.read`
- projects with their jobs                            `jobs.read`
- the person's own shifts, a window around today      their own record

The snapshot has an ETag, a fingerprint of its content (not of the moment it was
made), so a phone that asks again with `If-None-Match` gets "304 not modified"
when nothing changed. Everything is read-only: this module writes nothing.
"""

import hashlib
import json
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, RowMapping

from app.core import pagination
from app.modules.employees import service as employees
from app.modules.jobs import service as jobs
from app.modules.org import service as org
from app.modules.policy import service as policy
from app.modules.shifts import service as shifts
from app.modules.users import service as users
from app.rbac.policy import Reach

SCHEMA = 1
# The person's own shifts: a few days back (to see what they just worked) and
# some weeks ahead (to plan). Managers fetch other people's rosters on demand.
DAYS_BACK = 7
DAYS_AHEAD = 42


def _all(fetch: Callable[[int, str | None], tuple[list[Any], str | None]]) -> list[Any]:
    """Every page of a listing."""
    out: list[Any] = []
    cursor: str | None = None
    while True:
        rows, cursor = fetch(pagination.MAX_LIMIT, cursor)
        out += rows
        if cursor is None:
            return out


def _jobs_of(conn: Connection, tenant_id: str, project_id: str) -> list[Any]:
    return _all(
        lambda n, c: jobs.list_jobs(
            conn, tenant_id, project_id, include_archived=False, limit=n, cursor=c
        )
    )


def _places(reach: Reach) -> bool:
    """Whether a permission reaches any place, not only oneself."""
    return reach.tenant or bool(reach.regions or reach.sites or reach.teams)


def _site(r: RowMapping, zones: list[RowMapping]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "name": r["name"],
        "code": r["code"],
        "regionId": r["region_id"],
        "timezone": r["timezone"],
        "address": r["address"],
        "geofences": [
            {
                "id": g["id"],
                "name": g["name"],
                "lat": g["lat"],
                "lng": g["lng"],
                "radiusM": g["radius_m"],
                "maxAccuracyM": g["max_accuracy_m"],
            }
            for g in zones
        ],
    }


def _template(r: RowMapping) -> dict[str, Any]:
    return {
        "id": r["id"],
        "siteId": r["site_id"],
        "name": r["name"],
        "startTime": r["start_time"],
        "durationMinutes": r["duration_minutes"],
        "graceMinutes": r["grace_minutes"],
        "breakMinutes": r["break_minutes"],
        "days": shifts.days_list(r["days"]),
    }


def _assignment(r: RowMapping) -> dict[str, Any]:
    return {
        "id": r["id"],
        "day": r["day"],
        "templateId": r["template_id"],
        "siteId": r["site_id"],
        "status": r["status"],
        "declineReason": r["decline_reason"],
    }


def build(
    conn: Connection,
    tenant_id: str,
    user_id: str,
    *,
    sites_reach: Reach,
    people_reach: Reach,
    shifts_reach: Reach,
    jobs_reach: Reach,
    today: str | None = None,
) -> dict[str, Any]:
    """The snapshot (without the time it was made), as plain JSON-able data."""
    me = users.get(conn, user_id)
    mine = employees.for_user(conn, tenant_id, user_id)
    out: dict[str, Any] = {
        "schema": SCHEMA,
        "me": {
            "userId": user_id,
            "username": me["username"] if me else None,
            "displayName": me["display_name"] if me else None,
            "employeeId": mine["id"] if mine else None,
            "employeeName": mine["name"] if mine else None,
            "homeSiteId": mine["home_site_id"] if mine else None,
            "teamId": mine["team_id"] if mine else None,
            "phone": me["phone"] if me else None,
        },
        "sites": [],
        "teams": [],
        "people": [],
        "shiftTemplates": [],
        "weeklyOffs": [],
        "holidays": [],
        "projects": [],
        "myShifts": [],
        "myAssignments": [],
    }

    if _places(sites_reach) or sites_reach.own:
        rows = _all(
            lambda n, c: org.list_sites(
                conn,
                tenant_id,
                sites_reach,
                region_id=None,
                include_archived=False,
                limit=n,
                cursor=c,
            )
        )
        out["sites"] = [_site(r, org.list_geofences(conn, tenant_id, r["id"])) for r in rows]
        teams = _all(
            lambda n, c: org.list_teams(
                conn, tenant_id, sites_reach, site_id=None, limit=n, cursor=c
            )
        )
        out["teams"] = [{"id": t["id"], "siteId": t["site_id"], "name": t["name"]} for t in teams]

    if (
        people_reach.tenant
        or people_reach.regions
        or people_reach.sites
        or people_reach.teams
        or people_reach.own
    ):
        people = _all(
            lambda n, c: employees.list_employees(
                conn,
                tenant_id,
                people_reach,
                user_id,
                site_id=None,
                team_id=None,
                agency_id=None,
                kind=None,
                status="active",
                search=None,
                limit=n,
                cursor=c,
            )  # fmt: skip
        )
        out["people"] = [
            {
                "id": p["id"],
                "code": p["code"],
                "name": p["name"],
                "type": p["type"],
                "homeSiteId": p["home_site_id"],
                "teamId": p["team_id"],
            }
            for p in people
        ]

    if _places(shifts_reach):
        visible = org.visible_site_ids(conn, tenant_id, shifts_reach)
        templates = _all(
            lambda n, c: shifts.list_templates(
                conn,
                tenant_id,
                visible_sites=visible,
                site_id=None,
                include_archived=False,
                limit=n,
                cursor=c,
            )  # fmt: skip
        )
        out["shiftTemplates"] = [_template(t) for t in templates]
        out["weeklyOffs"] = [
            {
                "id": w["id"],
                "siteId": w["site_id"],
                "teamId": w["team_id"],
                "days": shifts.days_list(w["days"]),
                "startsOn": w["starts_on"],
                "endsOn": w["ends_on"],
            }
            for w in shifts.list_weekly_offs(
                conn,
                tenant_id,
                visible_sites=visible,
                team_ids=shifts_reach.teams,
                site_id=None,
                team_id=None,
            )  # fmt: skip
        ]
        out["holidays"] = [
            {"id": h["id"], "siteId": h["site_id"], "day": h["day"], "name": h["name"]}
            for h in shifts.list_holidays(
                conn, tenant_id, visible_sites=visible, site_id=None, first_day=None, last_day=None
            )
        ]

    if _places(jobs_reach):
        visible = org.visible_site_ids(conn, tenant_id, jobs_reach)
        projects = _all(
            lambda n, c: jobs.list_projects(
                conn, tenant_id, site_ids=visible, include_archived=False, limit=n, cursor=c
            )
        )
        for p in projects:
            job_rows = _jobs_of(conn, tenant_id, p["id"])
            out["projects"].append(
                {
                    "id": p["id"],
                    "code": p["code"],
                    "name": p["name"],
                    "siteIds": jobs.site_ids(conn, p["id"]),
                    "jobs": [
                        {
                            "id": j["id"],
                            "code": j["code"],
                            "name": j["name"],
                            "costCode": j["cost_code"],
                            "qrValue": j["qr_value"],
                        }
                        for j in job_rows
                    ],
                }
            )

    if mine is not None:
        first = (datetime.fromisoformat(today) if today else datetime.now(UTC)).date()
        window = (
            (first - timedelta(days=DAYS_BACK)).isoformat(),
            (first + timedelta(days=DAYS_AHEAD)).isoformat(),
        )
        rows2, _ = shifts.list_assignments(
            conn, tenant_id, tenant_wide=False, site_ids=[], employee_ids=[mine["id"]],
            employee_id=mine["id"], site_id=None, template_id=None, status=None,
            first_day=window[0], last_day=window[1], limit=pagination.MAX_LIMIT, cursor=None,
        )  # fmt: skip
        out["myShifts"] = [_assignment(r) for r in rows2]
        # Their own shifts' templates are needed even where the template list isn't reachable.
        known = {t["id"] for t in out["shiftTemplates"]}
        for template_id in sorted({r["template_id"] for r in rows2} - known):
            out["shiftTemplates"].append(
                _template(shifts.get_template(conn, tenant_id, template_id))
            )
        if not _places(shifts_reach):
            # A person who can't list the calendars still gets the ones that apply to them.
            out["weeklyOffs"] = [
                {
                    "id": w["id"],
                    "siteId": w["site_id"],
                    "teamId": w["team_id"],
                    "days": shifts.days_list(w["days"]),
                    "startsOn": w["starts_on"],
                    "endsOn": w["ends_on"],
                }
                for w in shifts.rules_for(conn, tenant_id, mine)
            ]
            out["holidays"] = [
                {"id": h["id"], "siteId": h["site_id"], "day": h["day"], "name": h["name"]}
                for h in shifts.holidays_for(conn, tenant_id, mine, window[0], window[1])
            ]
        out["myAssignments"] = _my_assignments(conn, tenant_id, mine["id"])
        _add_my_places(conn, tenant_id, out, mine)
    return out


def _my_assignments(conn: Connection, tenant_id: str, employee_id: str) -> list[dict[str, Any]]:
    """The projects, roles and jobs this person is assigned to, so a person who
    can't list projects still knows what they work on."""
    result = []
    for a in employees.list_assignments(conn, tenant_id, employee_id):
        project = jobs.get_project(conn, tenant_id, a["project_id"])
        job = jobs.get_job(conn, tenant_id, a["project_id"], a["job_id"]) if a["job_id"] else None
        result.append(
            {
                "id": a["id"],
                "projectId": project["id"],
                "projectCode": project["code"],
                "projectName": project["name"],
                "role": a["role"],
                "jobId": job["id"] if job else None,
                "jobCode": job["code"] if job else None,
                "jobName": job["name"] if job else None,
                "jobQrValue": job["qr_value"] if job else None,
            }
        )
    return result


def _add_my_places(conn: Connection, tenant_id: str, out: dict[str, Any], mine: RowMapping) -> None:
    """Their home site, the sites of their shifts and their team, with the zones
    that count as "on site": a person can't list sites but must know where they work."""
    known = {s["id"] for s in out["sites"]}
    wanted = {r["siteId"] for r in out["myShifts"]} | {mine["home_site_id"]}
    for site_id in sorted(x for x in wanted - known if x):
        site = org.get_site(conn, tenant_id, site_id)
        out["sites"].append(_site(site, org.list_geofences(conn, tenant_id, site_id)))
    if mine["team_id"] and mine["team_id"] not in {t["id"] for t in out["teams"]}:
        team = org.get_team(conn, tenant_id, mine["team_id"])
        out["teams"].append({"id": team["id"], "siteId": team["site_id"], "name": team["name"]})


def etag(snapshot: dict[str, Any]) -> str:
    """A fingerprint of the content, quoted as HTTP wants it."""
    text = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return '"' + hashlib.sha256(text.encode()).hexdigest()[:32] + '"'


def config(
    conn: Connection, tenant_id: str, user_id: str, today: str | None = None
) -> dict[str, Any]:
    """The rules the signed-in person's days are judged by (today's, and the next
    ones if already published), and their holidays around now."""
    mine = employees.for_user(conn, tenant_id, user_id)
    site_id = mine["home_site_id"] if mine else None
    region_id = org.get_site(conn, tenant_id, site_id)["region_id"] if site_id else None
    today = today or policy.today_for(conn, tenant_id, site_id)
    book = policy.Book(conn, tenant_id)
    holidays: list[RowMapping] = []
    if mine:
        day = date.fromisoformat(today)
        holidays = shifts.holidays_for(
            conn,
            tenant_id,
            mine,
            (day - timedelta(days=DAYS_BACK)).isoformat(),
            (day + timedelta(days=DAYS_AHEAD)).isoformat(),
        )
    upcoming = book.next_change(site_id, region_id, today)
    return {
        "schema": SCHEMA,
        "policy": _applied(book.applied(site_id, region_id, today)),
        "next": _applied(upcoming) if upcoming else None,
        "holidays": [{"day": h["day"], "name": h["name"]} for h in holidays],
    }


def _applied(a: policy.Applied) -> dict[str, Any]:
    return {
        "policyId": a.policy_id,
        "scope": a.scope,
        "number": a.number,
        "effectiveFrom": a.effective_from,
        "rules": a.rules.model_dump(),
    }
