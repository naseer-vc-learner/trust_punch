"""Computed day records (migration 0013).

`attendance_days` is a result, not a source: it can always be rebuilt from the
punches, the roster and the rules, and the worker rebuilds it whenever one of
them changes. The only thing it holds that cannot be rebuilt is who verified a
day, and a day that changes afterwards is reopened.

A row is filed under the person's site and team **as they were when the day
was last worked out**: moving someone does not rewrite the days already filed.
"""

import sqlalchemy as sa

from app.core.db import metadata

attendance_days = sa.Table(
    "attendance_days",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_attendance_days_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column(
        "employee_id",
        sa.Text,
        sa.ForeignKey("employees.id", name="fk_attendance_days_employee_id_employees"),
        nullable=False,
    ),
    sa.Column("day", sa.Text, nullable=False),  # YYYY-MM-DD, the day the session started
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
    sa.Column("state", sa.Text, nullable=False),  # working | break | off, after the last punch
    sa.Column(
        "last_place_id",
        sa.Text,
        sa.ForeignKey("sites.id", name="fk_attendance_days_last_place_id_sites"),
    ),
    sa.Column("flags", sa.Text, nullable=False, server_default=""),  # the day's, comma separated
    sa.Column("exceptions", sa.Text, nullable=False, server_default=""),  # those needing a look
    sa.Column("rules_scope", sa.Text, nullable=False),  # which rule set judged it
    sa.Column("rules_number", sa.Integer),  # its published version; NULL: the built-in rules
    sa.Column("live", sa.Integer, nullable=False, server_default="0"),  # a session still runs
    sa.Column("computed_at", sa.Text, nullable=False),
    sa.Column("verified_at", sa.Text),
    sa.Column("verified_by", sa.Text),  # the user
    sa.Column("verify_note", sa.Text),
    sa.Column("reopened_at", sa.Text),  # a verified day that then changed
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.UniqueConstraint("tenant_id", "employee_id", "day", name="uq_attendance_days_person_day"),
    sa.Index("ix_attendance_days_tenant_day", "tenant_id", "day", "id"),
    sa.Index("ix_attendance_days_site_day", "tenant_id", "site_id", "day"),
)

# Per company, the last day the worker has queued the whole company for, so a
# day nobody punched on still gets its (pending, then absent) record, and a
# worker that was down catches up.
day_sweeps = sa.Table(
    "day_sweeps",
    metadata,
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_day_sweeps_tenant_id_tenants"),
        primary_key=True,
    ),
    sa.Column("swept_through", sa.Text, nullable=False),
)
