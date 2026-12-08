"""SQL for shifts, assignments, weekly offs and holidays (SQLAlchemy Core)."""

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from app.core import crud
from app.core.crud import page_by_name as _page_by_name

from .models import holidays, shift_assignments, shift_templates, weekly_offs

get = crud.get
insert = crud.insert
update = crud.update
delete = crud.delete

T = shift_templates
A = shift_assignments


# ---------------------------------------------------------------- templates


def list_templates(
    conn: Connection,
    tenant_id: str,
    *,
    visible_sites: Collection[str] | None,
    site_id: str | None,
    include_archived: bool,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """[visible_sites] None: the caller reaches every site. Company-wide
    templates (no site) are visible to everyone who reaches anything."""
    query = sa.select(T).where(T.c.tenant_id == tenant_id)
    if visible_sites is not None:
        query = query.where(sa.or_(T.c.site_id.is_(None), T.c.site_id.in_(list(visible_sites))))
    if site_id is not None:
        query = query.where(T.c.site_id == site_id)
    if not include_archived:
        query = query.where(T.c.archived_at.is_(None))
    return _page_by_name(conn, query, T, limit, after)


def template_name_taken(
    conn: Connection, tenant_id: str, site_id: str | None, name: str, *, except_id: str | None
) -> bool:
    """For company-wide templates, where the database can't compare NULLs."""
    query = sa.select(T.c.id).where(T.c.tenant_id == tenant_id, T.c.name == name)
    query = query.where(T.c.site_id.is_(None) if site_id is None else T.c.site_id == site_id)
    if except_id is not None:
        query = query.where(T.c.id != except_id)
    return conn.execute(query).first() is not None


def template_in_use(conn: Connection, template_id: str) -> bool:
    return conn.execute(sa.select(A.c.id).where(A.c.template_id == template_id)).first() is not None


# -------------------------------------------------------------- assignments

_ASSIGNMENT_COLUMNS: list[Any] = [
    *A.c,
    T.c.name.label("template_name"),
    T.c.start_time,
    T.c.duration_minutes,
    T.c.grace_minutes,
]


def get_assignment(conn: Connection, assignment_id: str) -> RowMapping | None:
    return (
        conn.execute(
            sa.select(*_ASSIGNMENT_COLUMNS)
            .select_from(A.join(T, T.c.id == A.c.template_id))
            .where(A.c.id == assignment_id)
        )
        .mappings()
        .first()
    )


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
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """Soonest first, then by id. Visible when the shift is at one of [site_ids]
    or belongs to one of [employee_ids] (a team's people, or oneself)."""
    query = (
        sa.select(*_ASSIGNMENT_COLUMNS)
        .select_from(A.join(T, T.c.id == A.c.template_id))
        .where(A.c.tenant_id == tenant_id)
    )
    if not tenant_wide:
        parts = []
        if site_ids:
            parts.append(A.c.site_id.in_(list(site_ids)))
        if employee_ids:
            parts.append(A.c.employee_id.in_(list(employee_ids)))
        query = query.where(sa.or_(*parts) if parts else sa.false())
    if employee_id is not None:
        query = query.where(A.c.employee_id == employee_id)
    if site_id is not None:
        query = query.where(A.c.site_id == site_id)
    if template_id is not None:
        query = query.where(A.c.template_id == template_id)
    if status is not None:
        query = query.where(A.c.status == status)
    if first_day is not None:
        query = query.where(A.c.day >= first_day)
    if last_day is not None:
        query = query.where(A.c.day <= last_day)
    if after is not None:
        query = query.where(sa.tuple_(A.c.day, A.c.id) > sa.tuple_(after[0], after[1]))
    return list(conn.execute(query.order_by(A.c.day, A.c.id).limit(limit + 1)).mappings())


def assignments_near(
    conn: Connection, employee_ids: Collection[str], first_day: str, last_day: str
) -> list[RowMapping]:
    """Existing shifts of these people between two days, with their times."""
    if not employee_ids:
        return []
    return list(
        conn.execute(
            sa.select(*_ASSIGNMENT_COLUMNS)
            .select_from(A.join(T, T.c.id == A.c.template_id))
            .where(
                A.c.employee_id.in_(list(employee_ids)),
                A.c.day >= first_day,
                A.c.day <= last_day,
            )
        ).mappings()
    )


def insert_many(conn: Connection, rows: list[dict[str, Any]]) -> None:
    if rows:
        conn.execute(sa.insert(A), rows)


# ------------------------------------------------- weekly offs and holidays


def list_weekly_offs(
    conn: Connection,
    tenant_id: str,
    *,
    visible_sites: Collection[str] | None,
    team_ids: Collection[str],
    site_id: str | None,
    team_id: str | None,
) -> list[RowMapping]:
    """Company-wide rules, plus those at a visible site or for a visible team."""
    W = weekly_offs
    query = sa.select(W).where(W.c.tenant_id == tenant_id)
    if visible_sites is not None:
        parts = [W.c.site_id.is_(None), W.c.site_id.in_(list(visible_sites))]
        if team_ids:
            parts.append(W.c.team_id.in_(list(team_ids)))
        query = query.where(sa.or_(*parts))
    if site_id is not None:
        query = query.where(W.c.site_id == site_id)
    if team_id is not None:
        query = query.where(W.c.team_id == team_id)
    return list(conn.execute(query.order_by(W.c.starts_on, W.c.id)).mappings())


def weekly_offs_for(
    conn: Connection, tenant_id: str, site_id: str | None, team_id: str | None
) -> list[RowMapping]:
    """Every rule that applies to someone at this site and in this team."""
    W = weekly_offs
    parts = [sa.and_(W.c.site_id.is_(None), W.c.team_id.is_(None))]
    if site_id is not None:
        parts.append(sa.and_(W.c.site_id == site_id, W.c.team_id.is_(None)))
    if team_id is not None:
        parts.append(W.c.team_id == team_id)
    return list(
        conn.execute(sa.select(W).where(W.c.tenant_id == tenant_id, sa.or_(*parts))).mappings()
    )


def all_weekly_offs(conn: Connection, tenant_id: str) -> list[RowMapping]:
    return list(
        conn.execute(sa.select(weekly_offs).where(weekly_offs.c.tenant_id == tenant_id)).mappings()
    )


def list_holidays(
    conn: Connection,
    tenant_id: str,
    *,
    visible_sites: Collection[str] | None,
    site_id: str | None,
    first_day: str | None,
    last_day: str | None,
) -> list[RowMapping]:
    H = holidays
    query = sa.select(H).where(H.c.tenant_id == tenant_id)
    if visible_sites is not None:
        query = query.where(sa.or_(H.c.site_id.is_(None), H.c.site_id.in_(list(visible_sites))))
    if site_id is not None:
        query = query.where(H.c.site_id == site_id)
    if first_day is not None:
        query = query.where(H.c.day >= first_day)
    if last_day is not None:
        query = query.where(H.c.day <= last_day)
    return list(conn.execute(query.order_by(H.c.day, H.c.id)).mappings())


def holidays_between(
    conn: Connection, tenant_id: str, first_day: str, last_day: str
) -> list[RowMapping]:
    H = holidays
    return list(
        conn.execute(
            sa.select(H).where(
                H.c.tenant_id == tenant_id, H.c.day >= first_day, H.c.day <= last_day
            )
        ).mappings()
    )


def holiday_taken(
    conn: Connection, tenant_id: str, site_id: str | None, day: str, *, except_id: str | None
) -> bool:
    H = holidays
    query = sa.select(H.c.id).where(H.c.tenant_id == tenant_id, H.c.day == day)
    query = query.where(H.c.site_id.is_(None) if site_id is None else H.c.site_id == site_id)
    if except_id is not None:
        query = query.where(H.c.id != except_id)
    return conn.execute(query).first() is not None


def team_has_rules(conn: Connection, team_id: str) -> bool:
    return (
        conn.execute(sa.select(weekly_offs.c.id).where(weekly_offs.c.team_id == team_id)).first()
        is not None
    )
