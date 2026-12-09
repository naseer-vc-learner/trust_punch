"""SQL for correction requests."""

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ColumnElement, Connection, RowMapping

from app.core import crud

from .models import corrections as C

get = crud.get
insert = crud.insert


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
        parts.append(C.c.site_id.in_(list(site_ids)))
    if team_ids:
        parts.append(C.c.team_id.in_(list(team_ids)))
    if employee_id is not None:
        parts.append(C.c.employee_id == employee_id)
    return sa.or_(*parts) if parts else sa.false()


def open_for(
    conn: Connection, tenant_id: str, employee_id: str, day: str, kind: str
) -> RowMapping | None:
    """A request for the same person, day and kind that nobody has decided."""
    return (
        conn.execute(
            sa.select(C).where(
                C.c.tenant_id == tenant_id,
                C.c.employee_id == employee_id,
                C.c.day == day,
                C.c.type == kind,
                C.c.status.in_(("pending", "recommended")),
            )
        )
        .mappings()
        .first()
    )


def listing(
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
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """Newest request first; one more than [limit] to know about a next page."""
    query: Any = sa.select(C).where(C.c.tenant_id == tenant_id, where)
    if status is not None:
        query = query.where(C.c.status == status)
    if employee_id is not None:
        query = query.where(C.c.employee_id == employee_id)
    if site_id is not None:
        query = query.where(C.c.site_id == site_id)
    if first_day is not None:
        query = query.where(C.c.day >= first_day)
    if last_day is not None:
        query = query.where(C.c.day <= last_day)
    if after is not None:
        created, row_id = after
        query = query.where(sa.tuple_(C.c.created_at, C.c.id) < sa.tuple_(created, row_id))
    return list(
        conn.execute(
            query.order_by(C.c.created_at.desc(), C.c.id.desc()).limit(limit + 1)
        ).mappings()
    )
