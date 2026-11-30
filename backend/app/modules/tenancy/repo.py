"""SQL for tenants."""

import sqlalchemy as sa
from sqlalchemy import Connection

from .models import tenants


def exists(conn: Connection, tenant_id: str) -> bool:
    return (
        conn.execute(sa.select(tenants.c.id).where(tenants.c.id == tenant_id)).first() is not None
    )
