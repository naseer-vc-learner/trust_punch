"""Contractor agencies and their documents (migration 0007).

An agency supplies contractors (employees of type `contractor`). `headcount_cap`
limits how many of them may be active at once (NULL: no limit). Agencies are
archived, never deleted: contractors' history refers to them. A document is
metadata only (kind, title, reference, expiry); the file itself waits for file
storage.
"""

from typing import Any

import sqlalchemy as sa

from app.core.db import metadata


def _tenant_fk(table: str) -> sa.Column[str]:
    return sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name=f"fk_{table}_tenant_id_tenants"),
        nullable=False,
    )


def _stamps() -> list[sa.Column[Any]]:
    return [
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("updated_at", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    ]


agencies = sa.Table(
    "agencies",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("agencies"),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("contact", sa.Text),  # a person or line to call; free text
    sa.Column("headcount_cap", sa.Integer),
    sa.Column("archived_at", sa.Text),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "name", name="uq_agencies_tenant_id_name"),
)

agency_documents = sa.Table(
    "agency_documents",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("agency_documents"),
    sa.Column(
        "agency_id",
        sa.Text,
        sa.ForeignKey("agencies.id", name="fk_agency_documents_agency_id_agencies"),
        nullable=False,
    ),
    sa.Column(
        "kind", sa.Text, nullable=False
    ),  # licence | insurance | contract | certificate | other
    sa.Column("title", sa.Text, nullable=False),
    sa.Column("reference", sa.Text),  # the document's own number
    sa.Column("expires_on", sa.Text),  # YYYY-MM-DD; NULL: never expires
    *_stamps(),
    sa.Index("ix_agency_documents_agency_id", "agency_id"),
    sa.Index("ix_agency_documents_expires_on", "expires_on"),
)
