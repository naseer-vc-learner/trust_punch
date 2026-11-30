"""The two-factor tables (migration 0005).

user_mfa: one row per person who has started enrolling. `secret_enc` is the
TOTP secret encrypted with the master key (never plain); `confirmed_at` is
empty until they prove their app works by entering a code. `last_step` is
the newest 30-second time step already accepted, so a code can't be used
twice. `failed_attempts` / `locked_until` slow down guessing.

mfa_recovery_codes: one-time codes for a lost phone. Only a keyed hash
(HMAC with a key derived from the master key) is stored.
"""

import sqlalchemy as sa

from app.core.db import metadata

user_mfa = sa.Table(
    "user_mfa",
    metadata,
    sa.Column(
        "user_id",
        sa.Text,
        sa.ForeignKey("users.id", name="fk_user_mfa_user_id_users"),
        primary_key=True,
    ),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_user_mfa_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column("secret_enc", sa.Text, nullable=False),
    sa.Column("confirmed_at", sa.Text),
    sa.Column("last_step", sa.Integer, nullable=False, server_default="0"),
    sa.Column("failed_attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("locked_until", sa.Text),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("updated_at", sa.Text, nullable=False),
)

mfa_recovery_codes = sa.Table(
    "mfa_recovery_codes",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_mfa_recovery_codes_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column(
        "user_id",
        sa.Text,
        sa.ForeignKey("users.id", name="fk_mfa_recovery_codes_user_id_users"),
        nullable=False,
    ),
    sa.Column("code_mac", sa.Text, nullable=False),
    sa.Column("used_at", sa.Text),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.UniqueConstraint("user_id", "code_mac", name="uq_mfa_recovery_codes_user_id_code_mac"),
    sa.Index("ix_mfa_recovery_codes_user_id", "user_id"),
)
