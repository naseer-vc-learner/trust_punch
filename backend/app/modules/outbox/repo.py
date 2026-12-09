"""SQL for the job list."""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from .models import outbox_jobs

J = outbox_jobs


def widen_waiting(
    conn: Connection, tenant_id: str, employee_id: str, first_day: str, last_day: str
) -> bool:
    """If this person already has a job nobody has started, stretch it over these
    days instead of adding another. True when there was one."""
    waiting = sa.and_(
        J.c.tenant_id == tenant_id,
        J.c.kind == "employee",
        J.c.employee_id == employee_id,
        J.c.locked_until.is_(None),
        J.c.failed_at.is_(None),
    )
    result = conn.execute(
        sa.update(J)
        .where(waiting)
        .values(
            first_day=sa.case((J.c.first_day < first_day, J.c.first_day), else_=first_day),
            last_day=sa.case((J.c.last_day > last_day, J.c.last_day), else_=last_day),
        )
    )
    return result.rowcount > 0


def insert(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(J).values(**values))


def due(conn: Connection, now: str, limit: int) -> list[RowMapping]:
    """Oldest first: not given up, not held by a worker, due."""
    return list(
        conn.execute(
            sa.select(J)
            .where(
                J.c.failed_at.is_(None),
                J.c.run_after <= now,
                sa.or_(J.c.locked_until.is_(None), J.c.locked_until < now),
            )
            .order_by(J.c.created_at, J.c.id)
            .limit(limit)
        ).mappings()
    )


def lock(conn: Connection, job_id: str, until: str) -> None:
    conn.execute(sa.update(J).where(J.c.id == job_id).values(locked_until=until))


def delete(conn: Connection, job_id: str) -> None:
    conn.execute(sa.delete(J).where(J.c.id == job_id))


def retry(conn: Connection, job_id: str, run_after: str, error: str) -> None:
    conn.execute(
        sa.update(J)
        .where(J.c.id == job_id)
        .values(attempts=J.c.attempts + 1, run_after=run_after, locked_until=None, last_error=error)
    )


def give_up(conn: Connection, job_id: str, at: str, error: str) -> None:
    conn.execute(
        sa.update(J)
        .where(J.c.id == job_id)
        .values(attempts=J.c.attempts + 1, failed_at=at, locked_until=None, last_error=error)
    )


def counts(conn: Connection, now: str) -> dict[str, int]:
    row = conn.execute(
        sa.select(
            sa.func.count().filter(J.c.failed_at.is_(None)).label("waiting"),
            sa.func.count().filter(J.c.failed_at.is_not(None)).label("failed"),
            sa.func.count().filter(J.c.failed_at.is_(None), J.c.run_after <= now).label("due"),
        )
    ).one()
    return {"waiting": row.waiting, "failed": row.failed, "due": row.due}
