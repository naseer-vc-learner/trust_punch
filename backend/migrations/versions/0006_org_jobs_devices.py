"""The company's structure, projects and jobs, and sites on devices and audit events.

- The old `sites` table (locations phones reported for the punch checks) is
  renamed `reported_sites`, freeing the name for the real thing. Day 11
  retires it.
- tenants gain locale, updated_at, version.
- New: regions, sites, geofences, teams, departments   (app/modules/org/models.py)
        projects, project_sites, jobs                  (app/modules/jobs/models.py)
- devices and pair_codes gain site_id (and pair_codes created_by).
- audit_events gain site_id. Events written before this keep their hashes:
  site_id is part of an event's hash only when it is set.

Revision: 0006
Previous: 0005
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant(table: str) -> sa.Column[str]:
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


def upgrade() -> None:
    # --- free the name "sites"
    op.drop_index("sites_tenant", table_name="sites")
    op.rename_table("sites", "reported_sites")
    op.create_index("reported_sites_tenant", "reported_sites", ["tenant_id"])

    # --- tenant settings
    with op.batch_alter_table("tenants") as batch:
        batch.add_column(sa.Column("locale", sa.Text, nullable=False, server_default="en"))
        batch.add_column(sa.Column("updated_at", sa.Text))
        batch.add_column(sa.Column("version", sa.Integer, nullable=False, server_default="1"))

    # --- org
    op.create_table(
        "regions",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("regions"),
        sa.Column("name", sa.Text, nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "name", name="uq_regions_tenant_id_name"),
    )
    op.create_table(
        "sites",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("sites"),
        sa.Column(
            "region_id", sa.Text, sa.ForeignKey("regions.id", name="fk_sites_region_id_regions")
        ),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("code", sa.Text),
        sa.Column("timezone", sa.Text, nullable=False),
        sa.Column("address", sa.Text),
        sa.Column("archived_at", sa.Text),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "name", name="uq_sites_tenant_id_name"),
        sa.UniqueConstraint("tenant_id", "code", name="uq_sites_tenant_id_code"),
    )
    op.create_index("ix_sites_region_id", "sites", ["region_id"])
    op.create_table(
        "geofences",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("geofences"),
        sa.Column(
            "site_id",
            sa.Text,
            sa.ForeignKey("sites.id", name="fk_geofences_site_id_sites"),
            nullable=False,
        ),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("lat", sa.Float, nullable=False),
        sa.Column("lng", sa.Float, nullable=False),
        sa.Column("radius_m", sa.Float, nullable=False),
        sa.Column("max_accuracy_m", sa.Float, nullable=False),
        *_stamps(),
        sa.UniqueConstraint("site_id", "name", name="uq_geofences_site_id_name"),
    )
    op.create_index("ix_geofences_site_id", "geofences", ["site_id"])
    op.create_table(
        "teams",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("teams"),
        sa.Column(
            "site_id",
            sa.Text,
            sa.ForeignKey("sites.id", name="fk_teams_site_id_sites"),
            nullable=False,
        ),
        sa.Column("name", sa.Text, nullable=False),
        *_stamps(),
        sa.UniqueConstraint("site_id", "name", name="uq_teams_site_id_name"),
    )
    op.create_index("ix_teams_site_id", "teams", ["site_id"])
    op.create_table(
        "departments",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("departments"),
        sa.Column("name", sa.Text, nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "name", name="uq_departments_tenant_id_name"),
    )

    # --- projects and jobs
    op.create_table(
        "projects",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("projects"),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("archived_at", sa.Text),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_projects_tenant_id_code"),
    )
    op.create_table(
        "project_sites",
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
        _tenant("project_sites"),
        sa.Column("created_at", sa.Text, nullable=False),
    )
    op.create_index("ix_project_sites_site_id", "project_sites", ["site_id"])
    op.create_table(
        "jobs",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("jobs"),
        sa.Column(
            "project_id",
            sa.Text,
            sa.ForeignKey("projects.id", name="fk_jobs_project_id_projects"),
            nullable=False,
        ),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("cost_code", sa.Text),
        sa.Column("qr_value", sa.Text, nullable=False),
        sa.Column("archived_at", sa.Text),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_jobs_tenant_id_code"),
        sa.UniqueConstraint("tenant_id", "qr_value", name="uq_jobs_tenant_id_qr_value"),
    )
    op.create_index("ix_jobs_project_id", "jobs", ["project_id"])

    # --- devices, pairing codes, audit events: which site
    with op.batch_alter_table("devices") as batch:
        batch.add_column(
            sa.Column(
                "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_devices_site_id_sites")
            )
        )
    op.create_index("ix_devices_site_id", "devices", ["site_id"])
    with op.batch_alter_table("pair_codes") as batch:
        batch.add_column(
            sa.Column(
                "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_pair_codes_site_id_sites")
            )
        )
        batch.add_column(sa.Column("created_by", sa.Text))
    with op.batch_alter_table("audit_events") as batch:
        batch.add_column(sa.Column("site_id", sa.Text))
    op.create_index("ix_audit_events_site_id", "audit_events", ["site_id"])


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
