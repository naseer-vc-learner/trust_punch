"""Writing and working through the job list.

`enqueue_*` run inside the caller's transaction and do not commit. The worker
calls `claim`, runs each job, and then `done` or `failed`.
"""

from collections.abc import Collection
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Connection, RowMapping

from app.core.ids import new_id

from . import repo

# Tries before a job is given up on: 30 s, 1, 2, 4, 8 ... minutes, an hour at most.
MAX_ATTEMPTS = 8
BACKOFF_FIRST_S = 30
BACKOFF_MAX_S = 3600
LOCK_S = 600  # a worker that dies mid-job: another may take it after ten minutes


def _now() -> datetime:
    return datetime.now(UTC)


def enqueue_employee(
    conn: Connection,
    tenant_id: str,
    employee_id: str,
    first_day: str,
    last_day: str,
    now: datetime | None = None,
) -> None:
    """Work out this person's days between two days (both included) again."""
    if repo.widen_waiting(conn, tenant_id, employee_id, first_day, last_day):
        return
    _insert(conn, tenant_id, "employee", first_day, last_day, now, employee_id=employee_id)


def enqueue_scope(
    conn: Connection,
    tenant_id: str,
    scope: str,
    first_day: str,
    last_day: str,
    now: datetime | None = None,
) -> None:
    """Work out everyone's days in a place again: `company`, `region:<id>` or `site:<id>`."""
    _insert(conn, tenant_id, "scope", first_day, last_day, now, scope=scope)


def _insert(
    conn: Connection,
    tenant_id: str,
    kind: str,
    first_day: str,
    last_day: str,
    moment: datetime | None,
    **more: Any,
) -> None:
    now = (moment or _now()).isoformat()
    repo.insert(
        conn,
        {
            "id": new_id(),
            "tenant_id": tenant_id,
            "kind": kind,
            "first_day": first_day,
            "last_day": last_day,
            "created_at": now,
            "run_after": now,
            **more,
        },
    )


def claim(conn: Connection, limit: int = 20, now: datetime | None = None) -> list[RowMapping]:
    """Jobs that are due, now held by the caller for ten minutes. Commits."""
    moment = now or _now()
    jobs = repo.due(conn, moment.isoformat(), limit)
    until = (moment + timedelta(seconds=LOCK_S)).isoformat()
    for job in jobs:
        repo.lock(conn, job["id"], until)
    conn.commit()
    return jobs


def done(conn: Connection, job_id: str) -> None:
    repo.delete(conn, job_id)
    conn.commit()


def failed(
    conn: Connection, job: RowMapping, error: Exception, now: datetime | None = None
) -> bool:
    """Puts a failed job back for later; False once it has been given up on.
    Only the kind of error is kept: its message could name a person."""
    moment = now or _now()
    kind = type(error).__name__
    tries = job["attempts"] + 1
    if tries >= MAX_ATTEMPTS:
        repo.give_up(conn, job["id"], moment.isoformat(), kind)
        conn.commit()
        return False
    wait = min(BACKOFF_FIRST_S * 2 ** job["attempts"], BACKOFF_MAX_S)
    repo.retry(conn, job["id"], (moment + timedelta(seconds=wait)).isoformat(), kind)
    conn.commit()
    return True


def counts(conn: Connection) -> dict[str, int]:
    return repo.counts(conn, _now().isoformat())


def employees_touched(days: Collection[tuple[str, str]]) -> dict[str, tuple[str, str]]:
    """(person, day) pairs → each person with the first and last day, for one job each."""
    spans: dict[str, tuple[str, str]] = {}
    for person, day in days:
        first, last = spans.get(person, (day, day))
        spans[person] = (min(first, day), max(last, day))
    return spans
