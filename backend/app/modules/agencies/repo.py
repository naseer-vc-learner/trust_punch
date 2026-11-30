"""SQL for agencies and their documents (SQLAlchemy Core)."""

from collections.abc import Collection

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from app.core import crud
from app.core.crud import page_by_name as _page_by_name

from .models import agencies, agency_documents

get = crud.get
insert = crud.insert
update = crud.update
delete = crud.delete


def list_agencies(
    conn: Connection,
    tenant_id: str,
    *,
    include_archived: bool,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    query = sa.select(agencies).where(agencies.c.tenant_id == tenant_id)
    if not include_archived:
        query = query.where(agencies.c.archived_at.is_(None))
    return _page_by_name(conn, query, agencies, limit, after)


def lock(conn: Connection, agency_id: str) -> None:
    """Takes the write lock on the agency's row before its headcount is counted,
    so two people adding contractors at once can't both take the last place
    (SQLite: the database write lock; PostgreSQL: a row lock)."""
    conn.execute(
        sa.update(agencies)
        .where(agencies.c.id == agency_id)
        .values(updated_at=agencies.c.updated_at)
    )


def documents_of(conn: Connection, agency_id: str) -> list[RowMapping]:
    return list(
        conn.execute(
            sa.select(agency_documents)
            .where(agency_documents.c.agency_id == agency_id)
            .order_by(
                agency_documents.c.expires_on.is_(None),
                agency_documents.c.expires_on,
                agency_documents.c.title,
                agency_documents.c.id,
            )
        ).mappings()
    )


def documents_expiring(
    conn: Connection,
    tenant_id: str,
    *,
    on_or_before: str,
    expired_only_before: str | None,
    limit: int,
) -> list[RowMapping]:
    """Documents of live agencies whose expiry is on or before [on_or_before],
    soonest first. [expired_only_before]: only those already past that day."""
    query = (
        sa.select(agency_documents)
        .join(agencies, agencies.c.id == agency_documents.c.agency_id)
        .where(
            agency_documents.c.tenant_id == tenant_id,
            agencies.c.archived_at.is_(None),
            agency_documents.c.expires_on.is_not(None),
            agency_documents.c.expires_on <= on_or_before,
        )
    )
    if expired_only_before is not None:
        query = query.where(agency_documents.c.expires_on < expired_only_before)
    query = query.order_by(agency_documents.c.expires_on, agency_documents.c.id).limit(limit)
    return list(conn.execute(query).mappings())


def document_counts(
    conn: Connection, agency_ids: Collection[str], today: str, warn_until: str
) -> dict[str, tuple[int, int]]:
    """(expired, expiring soon) documents per agency."""
    if not agency_ids:
        return {}
    d = agency_documents
    expired = sa.func.sum(sa.case((d.c.expires_on < today, 1), else_=0))
    soon = sa.func.sum(
        sa.case(((d.c.expires_on >= today) & (d.c.expires_on <= warn_until), 1), else_=0)
    )
    rows = conn.execute(
        sa.select(d.c.agency_id, expired, soon)
        .where(d.c.agency_id.in_(list(agency_ids)), d.c.expires_on.is_not(None))
        .group_by(d.c.agency_id)
    )
    return {r[0]: (int(r[1] or 0), int(r[2] or 0)) for r in rows}


def get_document(conn: Connection, document_id: str) -> RowMapping | None:
    return crud.get(conn, agency_documents, document_id)
