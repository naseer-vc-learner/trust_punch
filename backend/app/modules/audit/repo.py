"""SQL for the audit log. There is deliberately no update or delete here."""

from collections.abc import Collection, Iterator
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from .models import audit_events as ev
from .models import audit_heads as heads


def _ensure_head(conn: Connection, tenant_id: str, genesis: str) -> None:
    """Creates the tenant's head row if it has none (a no-op otherwise)."""
    missing = ~sa.exists().where(heads.c.tenant_id == tenant_id)
    conn.execute(
        sa.insert(heads).from_select(
            ["tenant_id", "seq", "last_hash"],
            sa.select(sa.literal(tenant_id), sa.literal(0), sa.literal(genesis)).where(missing),
        )
    )


def next_slot(conn: Connection, tenant_id: str, genesis: str) -> tuple[int, str]:
    """Claims the next sequence number: (seq for the new event, hash it follows).

    The UPDATE takes the write lock on the tenant's head, held until the
    caller's transaction ends, so concurrent writers queue up one by one and
    the chain can't fork.
    """
    bump = sa.update(heads).where(heads.c.tenant_id == tenant_id).values(seq=heads.c.seq + 1)
    if conn.execute(bump).rowcount == 0:
        _ensure_head(conn, tenant_id, genesis)
        conn.execute(bump)
    row = conn.execute(
        sa.select(heads.c.seq, heads.c.last_hash).where(heads.c.tenant_id == tenant_id)
    ).one()
    return int(row.seq), str(row.last_hash)


def insert_event(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(ev).values(**values))


def set_head_hash(conn: Connection, tenant_id: str, last_hash: str) -> None:
    conn.execute(sa.update(heads).where(heads.c.tenant_id == tenant_id).values(last_hash=last_hash))


def head(conn: Connection, tenant_id: str) -> RowMapping | None:
    return conn.execute(sa.select(heads).where(heads.c.tenant_id == tenant_id)).mappings().first()


def list_events(
    conn: Connection,
    tenant_id: str,
    *,
    before_seq: int | None,
    limit: int,
    action_prefix: str | None,
    actor_user_id: str | None,
    object_id: str | None,
    site_ids: Collection[str] | None,
) -> list[RowMapping]:
    """Newest first; asks for one more than [limit] so the caller can tell if there is a next page."""
    query = sa.select(ev).where(ev.c.tenant_id == tenant_id)
    if before_seq is not None:
        query = query.where(ev.c.seq < before_seq)
    if action_prefix:
        query = query.where(ev.c.action.startswith(action_prefix, autoescape=True))
    if actor_user_id:
        query = query.where(ev.c.actor_user_id == actor_user_id)
    if object_id:
        query = query.where(ev.c.object_id == object_id)
    if site_ids is not None:  # only events about these sites
        query = query.where(ev.c.site_id.in_(list(site_ids)))
    query = query.order_by(ev.c.seq.desc()).limit(limit + 1)
    return list(conn.execute(query).mappings())


def chain(conn: Connection, tenant_id: str, batch: int = 1000) -> Iterator[RowMapping]:
    """Every event of the tenant in order, read in batches."""
    after = 0
    while True:
        rows = list(
            conn.execute(
                sa.select(ev)
                .where(ev.c.tenant_id == tenant_id, ev.c.seq > after)
                .order_by(ev.c.seq)
                .limit(batch)
            ).mappings()
        )
        if not rows:
            return
        yield from rows
        after = int(rows[-1]["seq"])
