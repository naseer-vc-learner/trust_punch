"""Correction requests, overtime decisions, and punches the server makes itself.

- `corrections`: requests to fix a missed check-in or check-out.
- `overtime_decisions`: a manager's decision on a day's overtime; once made it
  can't be changed or removed (the database refuses).
- `attendance_days` learns whether overtime is waiting for a decision.
- `punches.device_id` may be empty: an approved correction is a punch the server
  adds, made on no phone.

Revision: 0014
Previous: 0013
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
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
    with op.batch_alter_table("punches") as batch:
        batch.alter_column("device_id", existing_type=sa.Text, nullable=True)

    op.create_table(
        "corrections",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("corrections"),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_corrections_employee_id_employees"),
            nullable=False,
        ),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column("at_utc", sa.Text, nullable=False),
        sa.Column("offset_minutes", sa.Integer, nullable=False),
        sa.Column(
            "place_id",
            sa.Text,
            sa.ForeignKey("sites.id", name="fk_corrections_place_id_sites"),
            nullable=False,
        ),
        sa.Column(
            "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_corrections_site_id_sites")
        ),
        sa.Column(
            "team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_corrections_team_id_teams")
        ),
        sa.Column("reason", sa.Text, nullable=False),
        sa.Column("status", sa.Text, nullable=False),
        sa.Column("requested_by", sa.Text),
        sa.Column("recommended_by", sa.Text),
        sa.Column("recommended_at", sa.Text),
        sa.Column("recommend_note", sa.Text),
        sa.Column("decided_by", sa.Text),
        sa.Column("decided_at", sa.Text),
        sa.Column("decide_note", sa.Text),
        sa.Column("replaced_punch_id", sa.Text),
        sa.Column("created_punch_id", sa.Text),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("updated_at", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    )
    op.create_index(
        "ix_corrections_tenant_created", "corrections", ["tenant_id", "created_at", "id"]
    )
    op.create_index("ix_corrections_person_day", "corrections", ["tenant_id", "employee_id", "day"])

    op.create_table(
        "overtime_decisions",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("overtime_decisions"),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_overtime_decisions_employee_id_employees"),
            nullable=False,
        ),
        sa.Column("day", sa.Text, nullable=False),
        sa.Column("approved", sa.Integer, nullable=False),
        sa.Column("minutes", sa.Integer, nullable=False),
        sa.Column("overtime_minutes", sa.Integer, nullable=False),
        sa.Column("decided_by", sa.Text),
        sa.Column("decided_at", sa.Text, nullable=False),
        sa.Column("note", sa.Text),
        sa.UniqueConstraint(
            "tenant_id", "employee_id", "day", name="uq_overtime_decisions_person_day"
        ),
    )
    op.add_column(
        "attendance_days",
        sa.Column("overtime_state", sa.Text, nullable=False, server_default="none"),
    )
    op.add_column("attendance_days", sa.Column("overtime_approved_minutes", sa.Integer))

    if op.get_bind().dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER overtime_decisions_no_{action.lower()} BEFORE {action} "
                "ON overtime_decisions "
                "BEGIN SELECT RAISE(ABORT, 'a decision is final'); END"
            )


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
