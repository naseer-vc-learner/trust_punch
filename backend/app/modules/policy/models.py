"""Attendance rule sets and their published versions (migration 0012).

A **policy** belongs to one place: the whole company, a region or a site. There
is at most one per place (`scope` makes that a unique constraint, which two
NULL columns could not). It carries the draft being worked on.

A **version** is what was published: numbered, starting on a day, and never
changed or removed afterwards (the database refuses), so a day already judged
can always be judged the same way again.
"""

import sqlalchemy as sa

from app.core.db import metadata

policies = sa.Table(
    "policies",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_policies_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column("scope", sa.Text, nullable=False),  # company | region:<id> | site:<id>
    sa.Column(
        "region_id", sa.Text, sa.ForeignKey("regions.id", name="fk_policies_region_id_regions")
    ),
    sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_policies_site_id_sites")),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("draft", sa.Text),  # rules as JSON; NULL: nothing waiting to be published
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("updated_at", sa.Text),
    sa.Column("version", sa.Integer, nullable=False, server_default="1"),
    sa.UniqueConstraint("tenant_id", "scope", name="uq_policies_tenant_scope"),
)

policy_versions = sa.Table(
    "policy_versions",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_policy_versions_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column(
        "policy_id",
        sa.Text,
        sa.ForeignKey("policies.id", name="fk_policy_versions_policy_id_policies"),
        nullable=False,
    ),
    sa.Column("number", sa.Integer, nullable=False),
    sa.Column("rules", sa.Text, nullable=False),
    sa.Column("effective_from", sa.Text, nullable=False),  # YYYY-MM-DD
    sa.Column("published_at", sa.Text, nullable=False),
    sa.Column("published_by", sa.Text),  # the user; NULL: the operator
    sa.UniqueConstraint("policy_id", "number", name="uq_policy_versions_policy_number"),
    sa.Index("ix_policy_versions_tenant_id", "tenant_id"),
)
