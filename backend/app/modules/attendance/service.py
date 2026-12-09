"""Storing punches once, resolving who and where on the company's roster, and
re-checking what the phone claims.

The phone stays the place where attendance happens (face, liveness, GPS);
the server keeps its own copy and flags what does not add up (checks.py).
Flags are for a supervisor, never refusals: an honest punch is not lost because
the phone's clock drifted or its person is not on the roster yet. Only two things
are refused, and never stored: a punch id already used by someone else, and a
punch for the wrong person on a phone that belongs to one person.

Everything is the calling device's own company: its roster, its sites, its
punches. Another company's phone cannot see or collide with any of it.
"""

from datetime import UTC, date, datetime, timedelta

from sqlalchemy import Connection, RowMapping

from app.core import sessions
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.outbox import service as outbox

from . import checks, repo
from .schemas import OpenSession, PunchBatch, PunchIn, Rejected, UploadResult

WRONG_PERSON = "wrong_person"  # the phone belongs to someone else
NO_EMPLOYEE_RECORD = "no_employee_record"  # the phone's owner has no employee record
CONFLICT = "conflict"  # the id is already used by a different punch


def _now() -> datetime:
    return datetime.now(UTC)


def open_session(conn: Connection, device: RowMapping, worker_id: str, day: str) -> OpenSession:
    """Whether [worker_id] is checked in right now, and whether on this phone.

    A phone asks before punching, so one person cannot be on the clock on
    the gate phone and their own phone at once. [day] is the phone's local
    date. Only what has reached the server counts, and only this company's.
    """
    rows = repo.day_rows(conn, device["tenant_id"], worker_id, day)
    _, carried_phone = _carried(conn, device["tenant_id"], worker_id, day, rows)
    _, phone = checks.session_phones(rows, carried_phone)
    if phone is None:
        return OpenSession(open=False, onThisPhone=False)
    return OpenSession(open=True, onThisPhone=phone == device["id"])


def punches_of(
    conn: Connection, tenant_id: str, person_ids: list[str], first_day: str, last_day: str
) -> dict[str, list[RowMapping]]:
    """Each of these people's standing punches made between two days, in time order."""
    found: dict[str, list[RowMapping]] = {}
    if person_ids:
        for row in repo.punches_of(conn, tenant_id, person_ids, first_day, last_day):
            found.setdefault(row["person_id"], []).append(row)
    return found


def _carried(
    conn: Connection, tenant: str, worker_id: str, day: str, rows: list[RowMapping]
) -> tuple[str, str | None]:
    """How a day opens: (the state a session left open the evening before is in,
    the phone holding it). A night shift's check-out is the first punch of the
    next morning, so a day is not read alone."""
    before = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
    evening = repo.day_rows(conn, tenant, worker_id, before)
    if not evening:
        return "off", None
    tail = evening[-1]
    # Measured to the day's first punch, or to now when it has none yet.
    until = datetime.fromisoformat(rows[0]["at_utc"]) if rows else _now()
    gap = (until - datetime.fromisoformat(tail["at_utc"])).total_seconds()
    state = sessions.carried(tail["type"], gap)
    if state == "off":
        return "off", None
    return state, checks.session_phones(evening)[1]


class _Roster:
    """What one batch needs from the company's roster, looked up once."""

    def __init__(self, conn: Connection, device: RowMapping) -> None:
        self.conn = conn
        self.tenant = device["tenant_id"]
        self._people: dict[str, RowMapping | None] = {}
        self._zones: list[RowMapping] | None = None
        self._known_sites: dict[str, bool] = {}
        bound_user = device["bound_user_id"]
        self.owner: RowMapping | None = (
            employees.for_user(conn, self.tenant, bound_user) if bound_user else None
        )
        self.bound = bound_user is not None

    def person(self, ref: str) -> RowMapping | None:
        if ref not in self._people:
            self._people[ref] = employees.find_for_punch(self.conn, self.tenant, ref)
        return self._people[ref]

    def place(self, site_id: str, lat: float, lng: float) -> str | None:
        """The company's site this punch is at: the one the phone named if the
        company has it, otherwise whichever site's zone the position is in."""
        if site_id not in self._known_sites:
            self._known_sites[site_id] = org.site_exists(self.conn, self.tenant, site_id)
        if self._known_sites[site_id]:
            return site_id
        if self._zones is None:
            self._zones = org.zones_of_open_sites(self.conn, self.tenant)
        return checks.place_for(lat, lng, self._zones)


def _who(roster: _Roster, p: PunchIn) -> tuple[RowMapping | None, str | None, list[str]]:
    """(person, refusal, flags) for one punch."""
    named = roster.person(p.employeeId)
    person: RowMapping | None
    if roster.bound:
        if roster.owner is None:
            return None, NO_EMPLOYEE_RECORD, []
        if named is not None and named["id"] != roster.owner["id"]:
            return None, WRONG_PERSON, []
        person = roster.owner  # identity comes from whose phone it is
    else:
        person = named
    flags: list[str] = []
    if person is None:
        flags.append(checks.UNKNOWN_EMPLOYEE)
    elif person["status"] != "active":
        flags.append(checks.INACTIVE_EMPLOYEE)
    return person, None, flags


def _is_same(existing: RowMapping, tenant: str, device_id: str, p: PunchIn) -> bool:
    return (
        existing["tenant_id"] == tenant
        and existing["device_id"] == device_id
        and existing["type"] == p.type
        and existing["at_utc"] == p.at.astimezone(UTC).isoformat()
        and existing["worker_id"] == p.workerId
    )


def upload(conn: Connection, device: RowMapping, batch: PunchBatch) -> UploadResult:
    """Stores each punch once and says what happened to each.

    accepted: stored now; duplicates: already stored (a resend after a lost
    answer), counted as done; rejected: never stored, with the reason.
    flags: the server's own findings for accepted punches.
    """
    tenant, device_id = device["tenant_id"], device["id"]
    received = _now()
    skew = (batch.sentAt - received).total_seconds()
    accepted: list[str] = []
    duplicates: list[str] = []
    rejected: list[Rejected] = []
    days: set[tuple[str, str]] = set()
    people: set[tuple[str, str]] = set()  # (employee, day) of what was stored

    # One writer at a time, so two phones sending the same day cannot interleave.
    conn.exec_driver_sql("BEGIN IMMEDIATE")
    try:
        roster = _Roster(conn, device)
        for p in batch.punches:
            pid = str(p.id)
            at_utc = p.at.astimezone(UTC)
            existing = repo.punch_identity(conn, pid)
            if existing is not None:
                if _is_same(existing, tenant, device_id, p):
                    duplicates.append(pid)
                else:  # also another company's id: nothing is said about whose
                    rejected.append(Rejected(id=pid, reason=CONFLICT))
                continue

            person, refusal, flags = _who(roster, p)
            if refusal:
                rejected.append(Rejected(id=pid, reason=refusal))
                continue

            if abs(skew) > checks.CLOCK_TOLERANCE_S:
                flags.append(checks.CLOCK_SKEW)
            if at_utc > received + timedelta(seconds=checks.CLOCK_TOLERANCE_S):
                flags.append(checks.FUTURE_TIME)
            flags += checks.phone_flags(p.rooted, p.mockLocation, p.matchMargin)
            if p.siteLat is not None and p.siteLng is not None:
                if not (p.auto or p.corrected):
                    flags += checks.location_flags(p.lat, p.lng, p.distance, p.siteLat, p.siteLng)
                known = repo.reported_site(conn, tenant, p.siteId)
                if known is None:
                    repo.insert_reported_site(
                        conn, tenant, p.siteId, p.siteName, p.siteLat, p.siteLng,
                        received.isoformat(), device_id,
                    )  # fmt: skip
                elif (
                    checks.haversine_m(known["lat"], known["lng"], p.siteLat, p.siteLng)
                    > checks.GEOFENCE_M
                ):
                    flags.append(checks.SITE_MOVED)
            place = roster.place(p.siteId, p.lat, p.lng)
            if place is None:
                flags.append(checks.UNKNOWN_SITE)

            local_day = (at_utc + timedelta(minutes=p.offsetMinutes)).date().isoformat()
            repo.insert_punch(
                conn,
                {
                    "id": pid,
                    "tenant_id": tenant,
                    "device_id": device_id,
                    "worker_id": p.workerId,
                    "employee_id": p.employeeId,
                    "worker_name": p.workerName,
                    "site_id": p.siteId,
                    "site_name": p.siteName,
                    "type": p.type,
                    "at_utc": at_utc.isoformat(),
                    "offset_minutes": p.offsetMinutes,
                    "local_day": local_day,
                    "lat": p.lat,
                    "lng": p.lng,
                    "distance": p.distance,
                    "auto": int(p.auto),
                    "corrected": int(p.corrected),
                    "clock_suspect": int(p.clockSuspect),
                    "replaces": str(p.replaces) if p.replaces else None,
                    "received_at": received.isoformat(),
                    "clock_skew_s": skew,
                    "flags": ",".join(dict.fromkeys(flags)),
                    "via": p.via,
                    "person_id": person["id"] if person is not None else None,
                    "place_id": place,
                    "rooted": int(p.rooted),
                    "mock_location": int(p.mockLocation),
                    "match_margin": p.matchMargin,
                },
            )
            if p.replaces:
                repo.supersede(conn, tenant, str(p.replaces), pid)
            accepted.append(pid)
            days.add((p.workerId, local_day))
            # A day's results are worked out again afterwards, by the worker.
            if person is not None:
                people.add((person["id"], local_day))

        # The day as the company now holds it, from every phone: a punch that
        # breaks the sequence is flagged (e.g. checked in on two phones).
        # Also the morning after: what is open tonight decides how it starts.
        recheck = days | {
            (w, (date.fromisoformat(d) + timedelta(days=1)).isoformat()) for w, d in days
        }
        for worker_id, day in sorted(recheck):
            rows = repo.day_rows(conn, tenant, worker_id, day)
            if not rows:
                continue
            marks: dict[int, list[str]] = {}
            carry, carried_phone = _carried(conn, tenant, worker_id, day, rows)
            bad = checks.first_out_of_order([r["type"] for r in rows], carry)
            if bad is not None:
                marks.setdefault(bad, []).append(checks.OUT_OF_ORDER)
            other, _ = checks.session_phones(rows, carried_phone)
            for i in other:
                marks.setdefault(i, []).append(checks.OTHER_PHONE)
            # Read the day afresh each time: a gap that a later piece filled in
            # (a week sent in parts) must not leave its flag behind.
            for i, row in enumerate(rows):
                merged = row["flags"]
                for flag in (checks.OUT_OF_ORDER, checks.OTHER_PHONE):
                    merged = checks.remove_flag(merged, flag)
                for flag in marks.get(i, []):
                    merged = checks.add_flag(merged, flag)
                if merged != row["flags"]:
                    repo.set_flags(conn, row["id"], merged)
        for employee_id, (first, last) in outbox.employees_touched(people).items():
            before = (date.fromisoformat(first) - timedelta(days=1)).isoformat()
            after = (date.fromisoformat(last) + timedelta(days=1)).isoformat()
            outbox.enqueue_employee(conn, tenant, employee_id, before, after)
        conn.commit()
    except Exception:
        conn.rollback()
        raise

    flagged: dict[str, list[str]] = {}
    for pid in accepted:
        stored = repo.flags_of(conn, pid)
        if stored:
            flagged[pid] = stored.split(",")

    return UploadResult(
        accepted=accepted,
        duplicates=duplicates,
        rejected=rejected,
        flags=flagged,
        serverTime=received.isoformat(),
    )


def report_day(conn: Connection, tenant_id: str, day: str) -> list[RowMapping]:
    return repo.report_day(conn, tenant_id, day)
