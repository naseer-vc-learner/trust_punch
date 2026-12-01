"""SQL for devices and pairing codes (SQLAlchemy Core, portable to PostgreSQL)."""

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from .models import devices, pair_codes


def insert_pair_code(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(pair_codes).values(**values))


def open_code_exists(conn: Connection, code_hash: str, now: str) -> bool:
    return (
        conn.execute(
            sa.select(pair_codes.c.code_hash).where(
                pair_codes.c.code_hash == code_hash,
                pair_codes.c.used_at.is_(None),
                pair_codes.c.expires_at > now,
            )
        ).first()
        is not None
    )


def find_open_code(
    conn: Connection, code_hash: str, now: str, max_failed: int
) -> RowMapping | None:
    return (
        conn.execute(
            sa.select(pair_codes).where(
                pair_codes.c.code_hash == code_hash,
                pair_codes.c.used_at.is_(None),
                pair_codes.c.expires_at > now,
                pair_codes.c.failed < max_failed,
            )
        )
        .mappings()
        .first()
    )


def count_failure_on_open_codes(conn: Connection, now: str) -> None:
    conn.execute(
        sa.update(pair_codes)
        .where(pair_codes.c.used_at.is_(None), pair_codes.c.expires_at > now)
        .values(failed=pair_codes.c.failed + 1)
    )


def claim_code(conn: Connection, code_hash: str, now: str, max_failed: int) -> bool:
    """Marks the code used, only if it is still open: of two phones racing with
    one code, exactly one gets it."""
    result = conn.execute(
        sa.update(pair_codes)
        .where(
            pair_codes.c.code_hash == code_hash,
            pair_codes.c.used_at.is_(None),
            pair_codes.c.expires_at > now,
            pair_codes.c.failed < max_failed,
        )
        .values(used_at=now)
    )
    return result.rowcount == 1


def insert_device(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(devices).values(**values))


def by_token_hash(conn: Connection, token_hash: str) -> RowMapping | None:
    return (
        conn.execute(sa.select(devices).where(devices.c.token_hash == token_hash))
        .mappings()
        .first()
    )


def get(conn: Connection, device_id: str) -> RowMapping | None:
    return conn.execute(sa.select(devices).where(devices.c.id == device_id)).mappings().first()


def touch(conn: Connection, device_id: str, now: str) -> None:
    conn.execute(sa.update(devices).where(devices.c.id == device_id).values(last_seen_at=now))


def list_devices(
    conn: Connection,
    tenant_id: str,
    *,
    site_ids: Collection[str] | None,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """Oldest first, by (created_at, id). [site_ids] None: every device of the
    company; otherwise only devices paired for one of these sites."""
    query = sa.select(devices).where(devices.c.tenant_id == tenant_id)
    if site_ids is not None:
        query = query.where(devices.c.site_id.in_(list(site_ids)))
    if after is not None:
        query = query.where(
            sa.tuple_(devices.c.created_at, devices.c.id) > sa.tuple_(after[0], after[1])
        )
    query = query.order_by(devices.c.created_at, devices.c.id).limit(limit + 1)
    return list(conn.execute(query).mappings())


def set_blocked(conn: Connection, device_id: str, blocked: bool) -> None:
    conn.execute(
        sa.update(devices).where(devices.c.id == device_id).values(blocked=1 if blocked else 0)
    )


def set_bound_user(conn: Connection, device_id: str, user_id: str | None) -> None:
    conn.execute(sa.update(devices).where(devices.c.id == device_id).values(bound_user_id=user_id))
