"""Small helpers the services of the newer modules share (nothing here knows a
business rule). Older modules carry their own copies; they move here when next
touched."""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, RowMapping, Table
from sqlalchemy.exc import IntegrityError

from app.core import crud, pagination
from app.core.domain import Conflict, Invalid, VersionConflict


def now() -> str:
    return datetime.now(UTC).isoformat()


def today() -> str:
    return datetime.now(UTC).date().isoformat()


@contextmanager
def unique(conn: Connection, message: str) -> Iterator[None]:
    """A duplicate name or code is a conflict, not a crash."""
    try:
        yield
    except IntegrityError:
        conn.rollback()
        raise Conflict(message) from None


def page(rows: list[RowMapping], limit: int) -> tuple[list[RowMapping], str | None]:
    """The first [limit] of [rows] (fetched with one extra) and the cursor for more."""
    items = rows[:limit]
    more = len(rows) > limit and bool(items)
    return items, (pagination.encode(items[-1]["name"], items[-1]["id"]) if more else None)


def after(cursor: str | None) -> tuple[str, ...] | None:
    if cursor is None:
        return None
    try:
        return pagination.decode(cursor, 2)
    except pagination.InvalidCursor as e:
        raise Invalid(str(e)) from None


def apply(
    conn: Connection, table: Table, row_id: str, changes: dict[str, Any], version: int | None
) -> None:
    """Writes [changes]; a stale [version] rolls back and is refused."""
    if changes and not crud.update(conn, table, row_id, changes, now(), version):
        conn.rollback()
        raise VersionConflict()
