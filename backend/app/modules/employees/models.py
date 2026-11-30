"""Employees and their project assignments (migration 0007).

An employee is a person who punches: staff of the company or a contractor
supplied by an agency. It is separate from a sign-in account (`users`): most
workers have no account, and an account may exist with no employee (a company
admin). When both exist `user_id` links them, one employee to one account.

Employees are deactivated, never deleted (their punches and pay refer to
them); `left_on` records the day. An assignment is the same idea the phone app
has in `Worker.assignments`: this person works on this project in this role
(a trade or title, free text) and optionally on one job of it.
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


employees = sa.Table(
    "employees",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("employees"),
    sa.Column("code", sa.Text, nullable=False),  # the company's own number; fixed once made
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("type", sa.Text, nullable=False),  # employee | contractor
    sa.Column(
        "agency_id", sa.Text, sa.ForeignKey("agencies.id", name="fk_employees_agency_id_agencies")
    ),
    sa.Column(
        "department_id",
        sa.Text,
        sa.ForeignKey("departments.id", name="fk_employees_department_id_departments"),
    ),
    sa.Column("team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_employees_team_id_teams")),
    sa.Column(
        "home_site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_employees_home_site_id_sites")
    ),
    sa.Column("user_id", sa.Text, sa.ForeignKey("users.id", name="fk_employees_user_id_users")),
    sa.Column("phone", sa.Text),
    sa.Column("status", sa.Text, nullable=False, server_default="active"),  # active | inactive
    sa.Column("joined_on", sa.Text),  # YYYY-MM-DD
    sa.Column("left_on", sa.Text),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "code", name="uq_employees_tenant_id_code"),
    sa.UniqueConstraint("user_id", name="uq_employees_user_id"),
    sa.Index("ix_employees_home_site_id", "home_site_id"),
    sa.Index("ix_employees_team_id", "team_id"),
    sa.Index("ix_employees_agency_id", "agency_id"),
    sa.Index("ix_employees_tenant_id_name", "tenant_id", "name"),
)

employee_assignments = sa.Table(
    "employee_assignments",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("employee_assignments"),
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
    sa.Column("role", sa.Text, nullable=False),  # the trade or title on this project
    *_stamps(),
    sa.UniqueConstraint("employee_id", "project_id", name="uq_employee_assignments_emp_proj"),
    sa.Index("ix_employee_assignments_project_id", "project_id"),
)
