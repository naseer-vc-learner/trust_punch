"""Employees, contractor agencies, and what an account can say about itself.

- New: agencies, agency_documents      (app/modules/agencies/models.py)
        employees, employee_assignments (app/modules/employees/models.py)
- users gain phone (the person's own number) and must_change_password (1 while
  the password is one somebody else chose). Existing accounts: 0, no phone.

Revision: 0007
Previous: 0006
"""

from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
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
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("phone", sa.Text))
        batch.add_column(
            sa.Column("must_change_password", sa.Integer, nullable=False, server_default="0")
        )

    op.create_table(
        "agencies",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("agencies"),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("contact", sa.Text),
        sa.Column("headcount_cap", sa.Integer),
        sa.Column("archived_at", sa.Text),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "name", name="uq_agencies_tenant_id_name"),
    )
    op.create_table(
        "agency_documents",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("agency_documents"),
        sa.Column(
            "agency_id",
            sa.Text,
            sa.ForeignKey("agencies.id", name="fk_agency_documents_agency_id_agencies"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("title", sa.Text, nullable=False),
        sa.Column("reference", sa.Text),
        sa.Column("expires_on", sa.Text),
        *_stamps(),
    )
    op.create_index("ix_agency_documents_agency_id", "agency_documents", ["agency_id"])
    op.create_index("ix_agency_documents_expires_on", "agency_documents", ["expires_on"])

    op.create_table(
        "employees",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("employees"),
        sa.Column("code", sa.Text, nullable=False),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("type", sa.Text, nullable=False),
        sa.Column(
            "agency_id",
            sa.Text,
            sa.ForeignKey("agencies.id", name="fk_employees_agency_id_agencies"),
        ),
        sa.Column(
            "department_id",
            sa.Text,
            sa.ForeignKey("departments.id", name="fk_employees_department_id_departments"),
        ),
        sa.Column("team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_employees_team_id_teams")),
        sa.Column(
            "home_site_id",
            sa.Text,
            sa.ForeignKey("sites.id", name="fk_employees_home_site_id_sites"),
        ),
        sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", name="fk_employees_user_id_users")),
        sa.Column("phone", sa.Text),
        sa.Column("status", sa.Text, nullable=False, server_default="active"),
        sa.Column("joined_on", sa.Text),
        sa.Column("left_on", sa.Text),
        *_stamps(),
        sa.UniqueConstraint("tenant_id", "code", name="uq_employees_tenant_id_code"),
        sa.UniqueConstraint("user_id", name="uq_employees_user_id"),
    )
    op.create_index("ix_employees_home_site_id", "employees", ["home_site_id"])
    op.create_index("ix_employees_team_id", "employees", ["team_id"])
    op.create_index("ix_employees_agency_id", "employees", ["agency_id"])
    op.create_index("ix_employees_tenant_id_name", "employees", ["tenant_id", "name"])

    op.create_table(
        "employee_assignments",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("employee_assignments"),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_employee_assignments_employee_id_employees"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Text,
            sa.ForeignKey("projects.id", name="fk_employee_assignments_project_id_projects"),
            nullable=False,
        ),
        sa.Column(
            "job_id",
            sa.Text,
            sa.ForeignKey("jobs.id", name="fk_employee_assignments_job_id_jobs"),
        ),
        sa.Column("role", sa.Text, nullable=False),
        *_stamps(),
        sa.UniqueConstraint("employee_id", "project_id", name="uq_employee_assignments_emp_proj"),
    )
    op.create_index("ix_employee_assignments_project_id", "employee_assignments", ["project_id"])


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
