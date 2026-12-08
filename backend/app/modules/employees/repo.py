"""SQL for employees and assignments (SQLAlchemy Core).

Lists filter in the query by what the caller's permission reaches, so a list
never loads people the caller may not see and paging stays correct.
"""

from collections.abc import Collection
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ColumnElement, Connection, RowMapping

from app.core import crud
from app.core.crud import page_by_name as _page_by_name

from .models import employee_assignments as assignments
from .models import employees

get = crud.get
insert = crud.insert
update = crud.update
delete = crud.delete


@dataclass(frozen=True)
class Reach:
    """Who a caller's permission reaches: everyone, or people at these sites
    or in these teams, or only the caller's own record."""

    tenant: bool = False
    site_ids: frozenset[str] = frozenset()
    team_ids: frozenset[str] = frozenset()
    own_user_id: str | None = None


def reached(reach: Reach) -> ColumnElement[bool]:
    if reach.tenant:
        return sa.true()
    parts: list[ColumnElement[bool]] = []
    if reach.site_ids:
        parts.append(employees.c.home_site_id.in_(list(reach.site_ids)))
    if reach.team_ids:
        parts.append(employees.c.team_id.in_(list(reach.team_ids)))
    if reach.own_user_id is not None:
        parts.append(employees.c.user_id == reach.own_user_id)
    return sa.or_(*parts) if parts else sa.false()


def _like(text: str) -> str:
    escaped = text.lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_employees(
    conn: Connection,
    tenant_id: str,
    reach: Reach,
    *,
    site_id: str | None,
    team_id: str | None,
    agency_id: str | None,
    kind: str | None,
    status: str | None,
    search: str | None,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    query = sa.select(employees).where(employees.c.tenant_id == tenant_id, reached(reach))
    if site_id is not None:
        query = query.where(employees.c.home_site_id == site_id)
    if team_id is not None:
        query = query.where(employees.c.team_id == team_id)
    if agency_id is not None:
        query = query.where(employees.c.agency_id == agency_id)
    if kind is not None:
        query = query.where(employees.c.type == kind)
    if status is not None:
        query = query.where(employees.c.status == status)
    if search:
        like = _like(search)
        query = query.where(
            sa.or_(
                sa.func.lower(employees.c.name).like(like, escape="\\"),
                sa.func.lower(employees.c.code).like(like, escape="\\"),
            )
        )
    return _page_by_name(conn, query, employees, limit, after)


def for_user(conn: Connection, user_id: str) -> RowMapping | None:
    return (
        conn.execute(sa.select(employees).where(employees.c.user_id == user_id)).mappings().first()
    )


def user_ids_reached(conn: Connection, tenant_id: str, reach: Reach) -> list[str]:
    """Sign-in accounts of the employees a caller reaches."""
    query = sa.select(employees.c.user_id).where(
        employees.c.tenant_id == tenant_id,
        employees.c.user_id.is_not(None),
        reached(reach),
    )
    return [r[0] for r in conn.execute(query)]


def active_contractors(conn: Connection, agency_ids: Collection[str]) -> dict[str, int]:
    if not agency_ids:
        return {}
    rows = conn.execute(
        sa.select(employees.c.agency_id, sa.func.count())
        .where(
            employees.c.agency_id.in_(list(agency_ids)),
            employees.c.status == "active",
            employees.c.type == "contractor",
        )
        .group_by(employees.c.agency_id)
    )
    return {r[0]: int(r[1]) for r in rows}


def count_where(conn: Connection, **equals: Any) -> int:
    query = sa.select(sa.func.count()).select_from(employees)
    for column, value in equals.items():
        query = query.where(employees.c[column] == value)
    return conn.execute(query).scalar_one()


# ------------------------------------------------------------ assignments


def assignments_of(conn: Connection, employee_id: str) -> list[RowMapping]:
    return list(
        conn.execute(
            sa.select(assignments)
            .where(assignments.c.employee_id == employee_id)
            .order_by(assignments.c.created_at, assignments.c.id)
        ).mappings()
    )


def get_assignment(conn: Connection, assignment_id: str) -> RowMapping | None:
    return crud.get(conn, assignments, assignment_id)


def ids_in_teams(conn: Connection, tenant_id: str, team_ids: Collection[str]) -> list[str]:
    if not team_ids:
        return []
    return [
        r[0]
        for r in conn.execute(
            sa.select(employees.c.id).where(
                employees.c.tenant_id == tenant_id, employees.c.team_id.in_(list(team_ids))
            )
        )
    ]


def ids_among(
    conn: Connection, tenant_id: str, employee_ids: Collection[str]
) -> dict[str, RowMapping]:
    """The given employees that exist in this company, by id."""
    if not employee_ids:
        return {}
    rows = conn.execute(
        sa.select(employees).where(
            employees.c.tenant_id == tenant_id, employees.c.id.in_(list(employee_ids))
        )
    ).mappings()
    return {r["id"]: r for r in rows}


def find_by_code_or_id(conn: Connection, tenant_id: str, ref: str) -> RowMapping | None:
    """The company's person whose id, or code (ignoring case), is [ref]."""
    return (
        conn.execute(
            sa.select(employees).where(
                employees.c.tenant_id == tenant_id,
                sa.or_(employees.c.id == ref, sa.func.lower(employees.c.code) == ref.lower()),
            )
        )
        .mappings()
        .first()
    )
