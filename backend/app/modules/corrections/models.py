"""Correction requests (migration 0014).

A request says "I (or someone for me) really checked in / out at this time, at
this place" and why. It changes nothing until approved; approving adds a
corrected punch (setting aside the one it replaces). The request stays on
record either way, with who asked, who recommended and who decided.

A request is filed under the person's site and team as they were when it was
made, like a computed day; reach is checked on that.
"""

import sqlalchemy as sa

from app.core.db import metadata

corrections = sa.Table(
    "corrections",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_corrections_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column(
        "employee_id",
        sa.Text,
        sa.ForeignKey("employees.id", name="fk_corrections_employee_id_employees"),
        nullable=False,
    ),
    sa.Column("day", sa.Text, nullable=False),  # YYYY-MM-DD where the place is
    sa.Column("type", sa.Text, nullable=False),  # checkIn | checkOut
    sa.Column("at_utc", sa.Text, nullable=False),  # when it really happened
    sa.Column("offset_minutes", sa.Integer, nullable=False),  # the place's offset then
    sa.Column(
        "place_id",
        sa.Text,
        sa.ForeignKey("sites.id", name="fk_corrections_place_id_sites"),
        nullable=False,
    ),
    sa.Column(
        "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_corrections_site_id_sites")
    ),  # the person's home site when asked
    sa.Column("team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_corrections_team_id_teams")),
    sa.Column("reason", sa.Text, nullable=False),
    sa.Column(
        "status", sa.Text, nullable=False
    ),  # pending | recommended | approved | rejected | withdrawn
    sa.Column("requested_by", sa.Text),  # the user; NULL: the operator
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
    sa.Index("ix_corrections_tenant_created", "tenant_id", "created_at", "id"),
    sa.Index("ix_corrections_person_day", "tenant_id", "employee_id", "day"),
)
