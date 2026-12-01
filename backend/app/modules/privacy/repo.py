"""SQL for consents and face templates (SQLAlchemy Core)."""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from app.core import crud

from .models import consents, face_templates


def get_consent(conn: Connection, consent_id: str) -> RowMapping | None:
    return crud.get(conn, consents, consent_id)


def consents_of(conn: Connection, employee_id: str) -> list[RowMapping]:
    """Every agreement of one person, oldest first."""
    return list(
        conn.execute(
            sa.select(consents)
            .where(consents.c.employee_id == employee_id)
            .order_by(consents.c.given_at, consents.c.id)
        ).mappings()
    )


def active_consent(conn: Connection, employee_id: str, kind: str) -> RowMapping | None:
    """The agreement in force: not withdrawn and not replaced by a newer one."""
    return (
        conn.execute(
            sa.select(consents).where(
                consents.c.employee_id == employee_id,
                consents.c.kind == kind,
                consents.c.withdrawn_at.is_(None),
                consents.c.replaced_by.is_(None),
            )
        )
        .mappings()
        .first()
    )


def insert_consent(conn: Connection, values: dict[str, Any]) -> None:
    crud.insert(conn, consents, values)


def update_consent(conn: Connection, consent_id: str, values: dict[str, Any]) -> None:
    conn.execute(sa.update(consents).where(consents.c.id == consent_id).values(**values))


def templates_of(conn: Connection, employee_id: str) -> list[RowMapping]:
    return list(
        conn.execute(
            sa.select(face_templates)
            .where(face_templates.c.employee_id == employee_id)
            .order_by(face_templates.c.created_at, face_templates.c.id)
        ).mappings()
    )


def insert_templates(conn: Connection, rows: list[dict[str, Any]]) -> None:
    if rows:
        conn.execute(sa.insert(face_templates), rows)


def delete_templates(conn: Connection, employee_id: str) -> int:
    return conn.execute(
        sa.delete(face_templates).where(face_templates.c.employee_id == employee_id)
    ).rowcount
