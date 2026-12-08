"""SQL for rule sets and their published versions."""

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from .models import policies, policy_versions

P = policies
V = policy_versions


def get(conn: Connection, policy_id: str) -> RowMapping | None:
    return conn.execute(sa.select(P).where(P.c.id == policy_id)).mappings().first()


def list_policies(
    conn: Connection,
    tenant_id: str,
    *,
    tenant_wide: bool,
    region_ids: Collection[str],
    site_ids: Collection[str],
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """By name. Without a company-wide view: the company's own rules, plus those
    of the regions and sites listed."""
    query = sa.select(P).where(P.c.tenant_id == tenant_id)
    if not tenant_wide:
        query = query.where(
            sa.or_(
                P.c.scope == "company",
                P.c.region_id.in_(list(region_ids)),
                P.c.site_id.in_(list(site_ids)),
            )
        )
    if after is not None:
        query = query.where(sa.tuple_(P.c.name, P.c.id) > sa.tuple_(after[0], after[1]))
    return list(conn.execute(query.order_by(P.c.name, P.c.id).limit(limit + 1)).mappings())


def insert(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(P).values(**values))


def insert_version(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(V).values(**values))


def versions_of(conn: Connection, policy_ids: Collection[str]) -> list[RowMapping]:
    """Oldest first."""
    if not policy_ids:
        return []
    return list(
        conn.execute(
            sa.select(V).where(V.c.policy_id.in_(list(policy_ids))).order_by(V.c.number)
        ).mappings()
    )


def published(conn: Connection, tenant_id: str) -> list[RowMapping]:
    """Every published version of the company, with the place it is for, oldest first."""
    return list(
        conn.execute(
            sa.select(*V.c, P.c.scope)
            .select_from(V.join(P, P.c.id == V.c.policy_id))
            .where(V.c.tenant_id == tenant_id)
            .order_by(V.c.number)
        ).mappings()
    )


def names_region(conn: Connection, region_id: str) -> bool:
    return conn.execute(sa.select(P.c.id).where(P.c.region_id == region_id)).first() is not None
