"""SQL for the computed days. Lists filter in the query by what the caller's
permission reaches (the person's site and team as filed on the day)."""

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ColumnElement, Connection, RowMapping

from .models import attendance_days as D
from .models import day_sweeps, overtime_decisions


def reached(
    tenant: bool,
    site_ids: Collection[str],
    team_ids: Collection[str],
    employee_id: str | None,
) -> ColumnElement[bool]:
    if tenant:
        return sa.true()
    parts: list[ColumnElement[bool]] = []
    if site_ids:
        parts.append(D.c.site_id.in_(list(site_ids)))
    if team_ids:
        parts.append(D.c.team_id.in_(list(team_ids)))
    if employee_id is not None:
        parts.append(D.c.employee_id == employee_id)
    return sa.or_(*parts) if parts else sa.false()


def get(conn: Connection, tenant_id: str, day_id: str) -> RowMapping | None:
    return (
        conn.execute(sa.select(D).where(D.c.id == day_id, D.c.tenant_id == tenant_id))
        .mappings()
        .first()
    )


def of_person(
    conn: Connection, tenant_id: str, employee_id: str, first_day: str, last_day: str
) -> dict[str, RowMapping]:
    rows = conn.execute(
        sa.select(D).where(
            D.c.tenant_id == tenant_id,
            D.c.employee_id == employee_id,
            D.c.day.between(first_day, last_day),
        )
    ).mappings()
    return {r["day"]: r for r in rows}


def insert(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(D).values(**values))


def update(conn: Connection, day_id: str, values: dict[str, Any]) -> None:
    conn.execute(sa.update(D).where(D.c.id == day_id).values(**values))


def verify(conn: Connection, day_id: str, version: int, values: dict[str, Any]) -> bool:
    """Marks the day verified if nobody changed it since [version] was read."""
    result = conn.execute(
        sa.update(D)
        .where(D.c.id == day_id, D.c.version == version, D.c.verified_at.is_(None))
        .values(**values, version=D.c.version + 1)
    )
    return result.rowcount == 1


def listing(
    conn: Connection,
    tenant_id: str,
    where: ColumnElement[bool],
    *,
    first_day: str | None,
    last_day: str | None,
    employee_id: str | None,
    site_id: str | None,
    status: str | None,
    verified: bool | None,
    with_exceptions: bool | None,
    overtime_state: str | None = None,
    final_only: bool,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """Newest day first, then by id; one more than [limit] to know about a next page."""
    query = sa.select(D).where(D.c.tenant_id == tenant_id, where)
    if first_day is not None:
        query = query.where(D.c.day >= first_day)
    if last_day is not None:
        query = query.where(D.c.day <= last_day)
    if employee_id is not None:
        query = query.where(D.c.employee_id == employee_id)
    if site_id is not None:
        query = query.where(D.c.site_id == site_id)
    if status is not None:
        query = query.where(D.c.status == status)
    if verified is not None:
        query = query.where(D.c.verified_at.is_not(None) if verified else D.c.verified_at.is_(None))
    if with_exceptions is not None:
        query = query.where(D.c.exceptions != "" if with_exceptions else D.c.exceptions == "")
    if overtime_state is not None:
        query = query.where(D.c.overtime_state == overtime_state)
    if final_only:
        query = query.where(D.c.live == 0, D.c.status.not_in(("in_progress", "pending")))
    if after is not None:
        day, row_id = after
        query = query.where(sa.tuple_(D.c.day, D.c.id) < sa.tuple_(day, row_id))
    return list(
        conn.execute(query.order_by(D.c.day.desc(), D.c.id.desc()).limit(limit + 1)).mappings()
    )


def on_days(
    conn: Connection,
    tenant_id: str,
    where: ColumnElement[bool],
    days: Collection[str],
    site_id: str | None,
    limit: int,
) -> list[RowMapping]:
    """The rows of these days (today and yesterday, for the live board)."""
    query = sa.select(D).where(D.c.tenant_id == tenant_id, where, D.c.day.in_(list(days)))
    if site_id is not None:
        query = query.where(D.c.site_id == site_id)
    return list(conn.execute(query.order_by(D.c.day.desc(), D.c.id).limit(limit)).mappings())


def unfinished(conn: Connection, tenant_id: str, since_day: str, before: str) -> list[RowMapping]:
    """Days still moving (a session running, or waiting for the shift) that were
    last worked out before [before]: time passing alone changes them."""
    return list(
        conn.execute(
            sa.select(D.c.employee_id, D.c.day).where(
                D.c.tenant_id == tenant_id,
                D.c.day >= since_day,
                D.c.status.in_(("in_progress", "pending")),
                D.c.computed_at < before,
            )
        ).mappings()
    )


def swept_through(conn: Connection, tenant_id: str) -> str | None:
    return conn.execute(
        sa.select(day_sweeps.c.swept_through).where(day_sweeps.c.tenant_id == tenant_id)
    ).scalar()


def set_swept(conn: Connection, tenant_id: str, day: str) -> None:
    changed = conn.execute(
        sa.update(day_sweeps).where(day_sweeps.c.tenant_id == tenant_id).values(swept_through=day)
    )
    if changed.rowcount == 0:
        conn.execute(sa.insert(day_sweeps).values(tenant_id=tenant_id, swept_through=day))


def decisions_of(
    conn: Connection, tenant_id: str, employee_id: str, first_day: str, last_day: str
) -> dict[str, RowMapping]:
    rows = conn.execute(
        sa.select(overtime_decisions).where(
            overtime_decisions.c.tenant_id == tenant_id,
            overtime_decisions.c.employee_id == employee_id,
            overtime_decisions.c.day.between(first_day, last_day),
        )
    ).mappings()
    return {r["day"]: r for r in rows}


def insert_decision(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(overtime_decisions).values(**values))
