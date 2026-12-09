"""The company's own settings: name, time zone, language.

Changing them is audited in the same transaction. New sites default to the
company's time zone; changing it does not move existing sites.
"""

from datetime import UTC, datetime

from sqlalchemy import Connection, RowMapping

from app.core.domain import NotFound, VersionConflict
from app.modules.audit import service as audit

from . import repo


def exists(conn: Connection, tenant_id: str) -> bool:
    return repo.exists(conn, tenant_id)


def get(conn: Connection, tenant_id: str) -> RowMapping:
    row = repo.get(conn, tenant_id)
    if row is None:
        raise NotFound()
    return row


def update(
    conn: Connection,
    tenant_id: str,
    *,
    actor_user_id: str | None,
    actor_label: str | None,
    version: int | None = None,
    **changes: str,
) -> RowMapping:
    """Applies the given fields (name, timezone, locale). Commits."""
    get(conn, tenant_id)
    if changes:
        now = datetime.now(UTC).isoformat()
        if not repo.update(conn, tenant_id, changes, now, version):
            raise VersionConflict()
        audit.record(
            conn,
            tenant_id,
            "tenant.updated",
            actor_user_id=actor_user_id,
            actor_label=actor_label,
            object_type="tenant",
            object_id=tenant_id,
            detail={"fields": ",".join(sorted(changes))},
        )
        conn.commit()
    return get(conn, tenant_id)


def all_ids(conn: Connection) -> list[str]:
    """Every company on this server, for the background worker (never for a request)."""
    return repo.all_ids(conn)
