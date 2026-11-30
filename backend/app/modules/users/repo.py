"""SQL for users (SQLAlchemy Core, portable to PostgreSQL)."""

from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from app.core import crud

from .models import users

update = crud.update  # optimistic: pass the version the caller read


def insert(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(users).values(**values))


def by_username(conn: Connection, tenant_id: str, username: str) -> RowMapping | None:
    return (
        conn.execute(
            sa.select(users).where(users.c.tenant_id == tenant_id, users.c.username == username)
        )
        .mappings()
        .first()
    )


def by_id(conn: Connection, user_id: str) -> RowMapping | None:
    return conn.execute(sa.select(users).where(users.c.id == user_id)).mappings().first()


def record_failure(
    conn: Connection, user_id: str, max_failures: int, lock_until: str, now: str
) -> None:
    """One more wrong password. The database itself decides whether this one
    reaches [max_failures] and locks until [lock_until], so two wrong
    passwords arriving at once cannot both slip under the limit."""
    conn.execute(
        sa.update(users)
        .where(users.c.id == user_id)
        .values(
            failed_logins=users.c.failed_logins + 1,
            locked_until=sa.case(
                (users.c.failed_logins + 1 >= max_failures, lock_until),
                else_=users.c.locked_until,
            ),
            updated_at=now,
        )
    )


def record_success(conn: Connection, user_id: str, now: str, new_hash: str | None) -> None:
    values: dict[str, Any] = {
        "failed_logins": 0,
        "locked_until": None,
        "last_login_at": now,
        "updated_at": now,
    }
    if new_hash is not None:
        values["password_hash"] = new_hash
    conn.execute(sa.update(users).where(users.c.id == user_id).values(**values))


def set_password(conn: Connection, user_id: str, password_hash: str, now: str) -> None:
    conn.execute(
        sa.update(users)
        .where(users.c.id == user_id)
        .values(
            password_hash=password_hash,
            must_change_password=0,
            password_changed_at=now,
            failed_logins=0,
            locked_until=None,
            updated_at=now,
            version=users.c.version + 1,
        )
    )


def set_status(conn: Connection, user_id: str, status: str, now: str) -> int:
    return conn.execute(
        sa.update(users)
        .where(users.c.id == user_id)
        .values(status=status, updated_at=now, version=users.c.version + 1)
    ).rowcount


def list_users(
    conn: Connection,
    tenant_id: str,
    *,
    only_ids: Collection[str] | None,
    status: str | None,
    search: str | None,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """By username. [only_ids] None: every account of the company."""
    query = sa.select(users).where(users.c.tenant_id == tenant_id)
    if only_ids is not None:
        query = query.where(users.c.id.in_(list(only_ids)))
    if status is not None:
        query = query.where(users.c.status == status)
    if search:
        like = "%" + search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        query = query.where(
            sa.or_(
                sa.func.lower(users.c.username).like(like, escape="\\"),
                sa.func.lower(users.c.display_name).like(like, escape="\\"),
            )
        )
    if after is not None:
        query = query.where(sa.tuple_(users.c.username, users.c.id) > sa.tuple_(after[0], after[1]))
    return list(
        conn.execute(query.order_by(users.c.username, users.c.id).limit(limit + 1)).mappings()
    )


def set_phone(conn: Connection, user_id: str, phone: str | None, now: str) -> None:
    conn.execute(
        sa.update(users)
        .where(users.c.id == user_id)
        .values(phone=phone, updated_at=now, version=users.c.version + 1)
    )
