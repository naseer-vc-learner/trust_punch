"""SQL for tenants."""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from .models import tenants


def get(conn: Connection, tenant_id: str) -> RowMapping | None:
    return conn.execute(sa.select(tenants).where(tenants.c.id == tenant_id)).mappings().first()


def exists(conn: Connection, tenant_id: str) -> bool:
    return (
        conn.execute(sa.select(tenants.c.id).where(tenants.c.id == tenant_id)).first() is not None
    )


def update(
    conn: Connection, tenant_id: str, values: dict[str, Any], now: str, expected_version: int | None
) -> bool:
    """False if [expected_version] was given and the row has moved on."""
    query = sa.update(tenants).where(tenants.c.id == tenant_id)
    if expected_version is not None:
        query = query.where(tenants.c.version == expected_version)
    result = conn.execute(query.values(**values, updated_at=now, version=tenants.c.version + 1))
    return result.rowcount == 1


def all_ids(conn: Connection) -> list[str]:
    return list(conn.execute(sa.select(tenants.c.id).order_by(tenants.c.id)).scalars())
