"""The org tables (migration 0006).

Hierarchy: tenant > region > site > team. A region is optional for a site.
Sites are archived, never deleted (history refers to them); regions, teams and
departments can be deleted while nothing uses them. Every table also carries
`version`, bumped on each change, so a stale edit is refused instead of
silently overwriting someone else's.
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


regions = sa.Table(
    "regions",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("regions"),
    sa.Column("name", sa.Text, nullable=False),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "name", name="uq_regions_tenant_id_name"),
)

sites = sa.Table(
    "sites",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("sites"),
    sa.Column(
        "region_id",
        sa.Text,
        sa.ForeignKey("regions.id", name="fk_sites_region_id_regions"),
    ),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("code", sa.Text),  # short identifier people print and type; optional
    sa.Column("timezone", sa.Text, nullable=False),
    sa.Column("address", sa.Text),
    sa.Column("archived_at", sa.Text),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "name", name="uq_sites_tenant_id_name"),
    sa.UniqueConstraint("tenant_id", "code", name="uq_sites_tenant_id_code"),
    sa.Index("ix_sites_region_id", "region_id"),
)

geofences = sa.Table(
    "geofences",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("geofences"),
    sa.Column(
        "site_id",
        sa.Text,
        sa.ForeignKey("sites.id", name="fk_geofences_site_id_sites"),
        nullable=False,
    ),
    sa.Column("name", sa.Text, nullable=False),  # a zone of the site, e.g. "Main gate"
    sa.Column("lat", sa.Float, nullable=False),
    sa.Column("lng", sa.Float, nullable=False),
    sa.Column("radius_m", sa.Float, nullable=False),
    # A GPS fix less precise than this is refused for a punch here.
    sa.Column("max_accuracy_m", sa.Float, nullable=False),
    *_stamps(),
    sa.UniqueConstraint("site_id", "name", name="uq_geofences_site_id_name"),
    sa.Index("ix_geofences_site_id", "site_id"),
)

teams = sa.Table(
    "teams",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("teams"),
    sa.Column(
        "site_id",
        sa.Text,
        sa.ForeignKey("sites.id", name="fk_teams_site_id_sites"),
        nullable=False,
    ),
    sa.Column("name", sa.Text, nullable=False),
    *_stamps(),
    sa.UniqueConstraint("site_id", "name", name="uq_teams_site_id_name"),
    sa.Index("ix_teams_site_id", "site_id"),
)

departments = sa.Table(
    "departments",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("departments"),
    sa.Column("name", sa.Text, nullable=False),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "name", name="uq_departments_tenant_id_name"),
)
