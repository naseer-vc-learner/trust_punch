"""The background job list and the computed day records.

Revision: 0013
Previous: 0012
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | Sequence[str] | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _tenant(table: str) -> sa.Column[str]:
    return sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name=f"fk_{table}_tenant_id_tenants"),
        nullable=False,
    )


def upgrade() -> None:
    op.create_table(
        "outbox_jobs",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("outbox_jobs"),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("employee_id", sa.Text),
        sa.Column("scope", sa.Text),
        sa.Column("first_day", sa.Text, nullable=False),
        sa.Column("last_day", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("run_after", sa.Text, nullable=False),
        sa.Column("locked_until", sa.Text),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_error", sa.Text),
        sa.Column("failed_at", sa.Text),
    )
    op.create_index("ix_outbox_jobs_run_after", "outbox_jobs", ["run_after"])

    op.create_table(
        "attendance_days",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("attendance_days"),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_attendance_days_employee_id_employees"),
            nullable=False,
        ),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column(
            "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_attendance_days_site_id_sites")
        ),
        sa.Column(
            "team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_attendance_days_team_id_teams")
        ),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("worked_minutes", sa.Integer, nullable=False),
        sa.Column("payable_minutes", sa.Integer, nullable=False),
        sa.Column("overtime_minutes", sa.Integer, nullable=False),
        sa.Column("late_minutes", sa.Integer, nullable=False),
        sa.Column("early_leave_minutes", sa.Integer, nullable=False),
        sa.Column("break_deducted_minutes", sa.Integer, nullable=False),
        sa.Column("first_in_utc", sa.Text),
        sa.Column("last_out_utc", sa.Text),
        sa.Column("punch_count", sa.Integer, nullable=False),
        sa.Column("state", sa.Text, nullable=False),
        sa.Column(
            "last_place_id",
            sa.Text,
            sa.ForeignKey("sites.id", name="fk_attendance_days_last_place_id_sites"),
        ),
        sa.Column("flags", sa.Text, nullable=False, server_default=""),
        sa.Column("exceptions", sa.Text, nullable=False, server_default=""),
        sa.Column("rules_scope", sa.Text, nullable=False),
        sa.Column("rules_number", sa.Integer),
        sa.Column("live", sa.Integer, nullable=False, server_default="0"),
        sa.Column("computed_at", sa.Text, nullable=False),
        sa.Column("verified_at", sa.Text),
        sa.Column("verified_by", sa.Text),
        sa.Column("verify_note", sa.Text),
        sa.Column("reopened_at", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.UniqueConstraint(
            "tenant_id", "employee_id", "day", name="uq_attendance_days_person_day"
        ),
    )
    op.create_index("ix_attendance_days_tenant_day", "attendance_days", ["tenant_id", "day", "id"])
    op.create_index(
        "ix_attendance_days_site_day", "attendance_days", ["tenant_id", "site_id", "day"]
    )

    op.create_table(
        "day_sweeps",
        sa.Column(
            "tenant_id",
            sa.Text,
            sa.ForeignKey("tenants.id", name="fk_day_sweeps_tenant_id_tenants"),
            primary_key=True,
        ),
        sa.Column("swept_through", sa.Text, nullable=False),
    )


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
