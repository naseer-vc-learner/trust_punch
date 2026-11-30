"""Companies (tenants)."""

from sqlalchemy import Connection

from . import repo


def exists(conn: Connection, tenant_id: str) -> bool:
    return repo.exists(conn, tenant_id)
