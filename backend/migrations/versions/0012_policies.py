"""Attendance rule sets: one per place (company, region or site) with a draft,
and the published versions, which can only be added.

Revision: 0012
Previous: 0011
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | Sequence[str] | None = "0011"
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
        "policies",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("policies"),
        sa.Column("scope", sa.Text, nullable=False),
        sa.Column(
            "region_id",
            sa.Text,
            sa.ForeignKey("regions.id", name="fk_policies_region_id_regions"),
        ),
        sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_policies_site_id_sites")),
        sa.Column("name", sa.Text, nullable=False),
        sa.Column("draft", sa.Text),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.Column("updated_at", sa.Text),
        sa.Column("version", sa.Integer, nullable=False, server_default="1"),
        sa.UniqueConstraint("tenant_id", "scope", name="uq_policies_tenant_scope"),
    )
    op.create_table(
        "policy_versions",
        sa.Column("id", sa.Text, primary_key=True),
        _tenant("policy_versions"),
        sa.Column(
            "policy_id",
            sa.Text,
            sa.ForeignKey("policies.id", name="fk_policy_versions_policy_id_policies"),
            nullable=False,
        ),
        sa.Column("number", sa.Integer, nullable=False),
        sa.Column("rules", sa.Text, nullable=False),
        sa.Column("effective_from", sa.Text, nullable=False),
        sa.Column("published_at", sa.Text, nullable=False),
        sa.Column("published_by", sa.Text),
        sa.UniqueConstraint("policy_id", "number", name="uq_policy_versions_policy_number"),
    )
    op.create_index("ix_policy_versions_tenant_id", "policy_versions", ["tenant_id"])

    if op.get_bind().dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER policy_versions_no_{action.lower()} BEFORE {action} "
                "ON policy_versions "
                "BEGIN SELECT RAISE(ABORT, 'a published version never changes'); END"
            )


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
