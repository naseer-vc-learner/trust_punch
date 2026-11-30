"""The jobs tables (migration 0006).

A project is a piece of work that can run at several sites (a site can host
several projects), linked through project_sites. A job is one thing time is
booked to; each has a QR value to print and scan at clock-in. Projects and
jobs are archived, never deleted: timesheets will refer to them.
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


projects = sa.Table(
    "projects",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("projects"),
    sa.Column("code", sa.Text, nullable=False),  # fixed once made: exports refer to it
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("archived_at", sa.Text),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "code", name="uq_projects_tenant_id_code"),
)

project_sites = sa.Table(
    "project_sites",
    metadata,
    sa.Column(
        "project_id",
        sa.Text,
        sa.ForeignKey("projects.id", name="fk_project_sites_project_id_projects"),
        primary_key=True,
    ),
    sa.Column(
        "site_id",
        sa.Text,
        sa.ForeignKey("sites.id", name="fk_project_sites_site_id_sites"),
        primary_key=True,
    ),
    _tenant_fk("project_sites"),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Index("ix_project_sites_site_id", "site_id"),
)

jobs = sa.Table(
    "jobs",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("jobs"),
    sa.Column(
        "project_id",
        sa.Text,
        sa.ForeignKey("projects.id", name="fk_jobs_project_id_projects"),
        nullable=False,
    ),
    sa.Column("code", sa.Text, nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("cost_code", sa.Text),
    sa.Column("qr_value", sa.Text, nullable=False),  # printed on site, scanned at clock-in
    sa.Column("archived_at", sa.Text),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "code", name="uq_jobs_tenant_id_code"),
    sa.UniqueConstraint("tenant_id", "qr_value", name="uq_jobs_tenant_id_qr_value"),
    sa.Index("ix_jobs_project_id", "project_id"),
)
