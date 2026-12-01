"""The devices and pair_codes tables (made in 0001, tenant column in 0002,
site columns in 0006, bound user in 0009)."""

import sqlalchemy as sa

from app.core.config import DEFAULT_TENANT_ID
from app.core.db import metadata

devices = sa.Table(
    "devices",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column("name", sa.Text, nullable=False),
    sa.Column("platform", sa.Text, nullable=False),
    sa.Column("token_hash", sa.Text, nullable=False, unique=True),  # SHA-256, never the token
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("last_seen_at", sa.Text),
    sa.Column("blocked", sa.Integer, nullable=False, server_default="0"),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_devices_tenant"),
        nullable=False,
        server_default=DEFAULT_TENANT_ID,
    ),
    # The site this device was paired for (kiosks, from Day 16); empty = not tied to one.
    sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_devices_site_id_sites")),
    # "My own phone": the one person this phone belongs to (migration 0009). Empty
    # for shared phones such as a gate kiosk.
    sa.Column(
        "bound_user_id",
        sa.Text,
        sa.ForeignKey("users.id", name="fk_devices_bound_user_id_users"),
    ),
    sa.Index("devices_tenant", "tenant_id"),
    sa.Index("ix_devices_site_id", "site_id"),
)

pair_codes = sa.Table(
    "pair_codes",
    metadata,
    sa.Column("code_hash", sa.Text, primary_key=True),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("expires_at", sa.Text, nullable=False),
    sa.Column("used_at", sa.Text),
    # Wrong guesses while it was open.
    sa.Column("failed", sa.Integer, nullable=False, server_default="0"),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_pair_codes_tenant"),
        nullable=False,
        server_default=DEFAULT_TENANT_ID,
    ),
    sa.Column("site_id", sa.Text, sa.ForeignKey("sites.id", name="fk_pair_codes_site_id_sites")),
    sa.Column("created_by", sa.Text),  # the user who made the code; empty for the operator
    sa.Index("pair_codes_tenant", "tenant_id"),
)
