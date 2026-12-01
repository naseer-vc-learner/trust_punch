"""Shift templates, who works them on which day, weekly offs and holidays (migration 0008).

A **template** is a reusable shift: it starts at a time of day and lasts a number
of minutes, so an overnight shift is simply a long one (22:00 + 480 min). It
belongs to one site, or to the whole company (`site_id` NULL). `days` lists the
weekdays it normally runs (ISO numbers, 1 = Monday). Templates are archived,
never deleted: assignments refer to them.

An **assignment** puts one employee on one template on one day (the day it
starts) at one site. The person accepts or declines it.

**Weekly offs** (a rule for the whole company, a site or a team) and
**holidays** (company-wide or per site) say which days are not working days.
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


shift_templates = sa.Table(
    "shift_templates",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("shift_templates"),
    sa.Column(
        "site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_shift_templates_site_id_sites")
    ),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("start_time", sa.Text, nullable=False),  # HH:MM
    sa.Column("duration_minutes", sa.Integer, nullable=False),
    sa.Column("grace_minutes", sa.Integer, nullable=False, server_default="10"),
    sa.Column("break_minutes", sa.Integer, nullable=False, server_default="0"),
    sa.Column("days", sa.Text, nullable=False),  # "1,2,3,4,5"
    sa.Column("archived_at", sa.Text),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "site_id", "name", name="uq_shift_templates_tenant_site_name"),
    sa.Index("ix_shift_templates_site_id", "site_id"),
)

shift_assignments = sa.Table(
    "shift_assignments",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("shift_assignments"),
    sa.Column(
        "employee_id",
        sa.Text,
        sa.ForeignKey("employees.id", name="fk_shift_assignments_employee_id_employees"),
        nullable=False,
    ),
    sa.Column("day", sa.Text, nullable=False),  # YYYY-MM-DD, the day the shift starts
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
    sa.Column("created_by", sa.Text),  # the user who rostered them; NULL: the operator
    *_stamps(),
    sa.UniqueConstraint(
        "employee_id", "day", "template_id", name="uq_shift_assignments_employee_day_template"
    ),
    sa.Index("ix_shift_assignments_employee_id_day", "employee_id", "day"),
    sa.Index("ix_shift_assignments_site_id_day", "site_id", "day"),
    sa.Index("ix_shift_assignments_template_id", "template_id"),
)

weekly_offs = sa.Table(
    "weekly_offs",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("weekly_offs"),
    # Neither: the whole company. A site: that site. A team: that team, and its
    # site is stored too, so who may see the rule is one question about sites.
    sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_weekly_offs_site_id_sites")),
    sa.Column("team_id", sa.Text, sa.ForeignKey("teams.id", name="fk_weekly_offs_team_id_teams")),
    sa.Column("name", sa.Text),
    sa.Column("days", sa.Text, nullable=False),  # "5,6"
    sa.Column("starts_on", sa.Text, nullable=False),  # the rule applies from this day ...
    sa.Column("ends_on", sa.Text),  # ... to this one (NULL: until changed)
    *_stamps(),
    sa.Index("ix_weekly_offs_site_id", "site_id"),
    sa.Index("ix_weekly_offs_team_id", "team_id"),
)

holidays = sa.Table(
    "holidays",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    _tenant_fk("holidays"),
    sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_holidays_site_id_sites")),
    sa.Column("day", sa.Text, nullable=False),
    sa.Column("name", sa.Text, nullable=False),
    *_stamps(),
    sa.UniqueConstraint("tenant_id", "site_id", "day", name="uq_holidays_tenant_site_day"),
    sa.Index("ix_holidays_day", "day"),
)
