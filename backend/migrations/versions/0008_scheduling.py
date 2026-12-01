"""Scheduling: shift templates, assignments, weekly offs, holidays.

New: shift_templates, shift_assignments, weekly_offs, holidays
(app/modules/shifts/models.py). Nothing existing changes.

Revision: 0008
Previous: 0007
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | Sequence[str] | None = "0007"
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
    op.create_table(
        "shift_templates",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("shift_templates"),
        sa.Column(
            "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_shift_templates_site_id_sites")
        ),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("start_time", sa.Text, nullable=False),
        sa.Column("duration_minutes", sa.Integer, nullable=False),
        sa.Column("grace_minutes", sa.Integer, nullable=False, server_default="10"),
        sa.Column("break_minutes", sa.Integer, nullable=False, server_default="0"),
        sa.Column("days", sa.Text, nullable=False),
        sa.Column("archived_at", sa.Text),
        *_stamps(),
        sa.UniqueConstraint(
            "tenant_id", "site_id", "name", name="uq_shift_templates_tenant_site_name"
        ),
    )
    op.create_index("ix_shift_templates_site_id", "shift_templates", ["site_id"])

    op.create_table(
        "shift_assignments",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("shift_assignments"),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_shift_assignments_employee_id_employees"),
            nullable=False,
        ),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column(
            "template_id",
            sa.Text,
            sa.ForeignKey(
                "shift_templates.id", name="fk_shift_assignments_template_id_shift_templates"
            ),
            nullable=False,
        ),
        sa.Column(
            "site_id",
            sa.Text,
            sa.ForeignKey("sites.id", name="fk_shift_assignments_site_id_sites"),
            nullable=False,
        ),
        sa.Column("status", sa.Text, nullable=False, server_default="pending"),
        sa.Column("responded_at", sa.Text),
        sa.Column("decline_reason", sa.Text),
        sa.Column("created_by", sa.Text),
        *_stamps(),
        sa.UniqueConstraint(
            "employee_id", "day", "template_id", name="uq_shift_assignments_employee_day_template"
        ),
    )
    op.create_index(
        "ix_shift_assignments_employee_id_day", "shift_assignments", ["employee_id", "day"]
    )
    op.create_index("ix_shift_assignments_site_id_day", "shift_assignments", ["site_id", "day"])
    op.create_index("ix_shift_assignments_template_id", "shift_assignments", ["template_id"])

    op.create_table(
        "weekly_offs",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("weekly_offs"),
        sa.Column(
            "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_weekly_offs_site_id_sites")
        ),
        sa.Column(
            "team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_weekly_offs_team_id_teams")
        ),
        sa.Column("name", sa.Text),
        sa.Column("days", sa.Text, nullable=False),
        sa.Column("starts_on", sa.Text, nullable=False),
        sa.Column("ends_on", sa.Text),
        *_stamps(),
    )
    op.create_index("ix_weekly_offs_site_id", "weekly_offs", ["site_id"])
    op.create_index("ix_weekly_offs_team_id", "weekly_offs", ["team_id"])

    op.create_table(
        "holidays",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("holidays"),
        sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_holidays_site_id_sites")),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "site_id", "day", name="uq_holidays_tenant_site_day"),
    )
    op.create_index("ix_holidays_day", "holidays", ["day"])


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
