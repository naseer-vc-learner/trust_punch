"""Small row helpers every module's repo shares (SQLAlchemy Core).

Nothing here knows a business rule: fetch a row by id, insert, update with an
optional version check, delete, and a name-ordered page.
"""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping, Table


def get(conn: Connection, table: Table, row_id: str) -> RowMapping | None:
    return conn.execute(sa.select(table).where(table.c.id == row_id)).mappings().first()


def insert(conn: Connection, table: Table, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(table).values(**values))


def update(
    conn: Connection,
    table: Table,
    row_id: str,
    values: dict[str, Any],
    now: str,
    expected_version: int | None,
) -> bool:
    """Applies [values], bumping `version` and `updated_at`. False if
    [expected_version] was given and the row has moved on."""
    query = sa.update(table).where(table.c.id == row_id)
    if expected_version is not None:
        query = query.where(table.c.version == expected_version)
    result = conn.execute(query.values(**values, updated_at=now, version=table.c.version + 1))
    return result.rowcount == 1


def delete(conn: Connection, table: Table, row_id: str) -> None:
    conn.execute(sa.delete(table).where(table.c.id == row_id))


def page_by_name(
    conn: Connection,
    query: sa.Select[Any],
    table: Table,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """Ordered by (name, id), resuming after the cursor's row; returns one row
    more than [limit] so the caller can tell whether a next page exists."""
    if after is not None:
        query = query.where(sa.tuple_(table.c.name, table.c.id) > sa.tuple_(after[0], after[1]))
    return list(conn.execute(query.order_by(table.c.name, table.c.id).limit(limit + 1)).mappings())
