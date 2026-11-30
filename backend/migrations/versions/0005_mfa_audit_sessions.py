"""Two-factor authentication, the audit log, and session details.

- user_mfa, mfa_recovery_codes   (app/modules/mfa/models.py)
- mfa_challenges, and four new columns on sessions   (app/modules/auth/models.py)
- audit_events, audit_heads      (app/modules/audit/models.py)

audit_events is append-only. On SQLite two triggers make the database refuse
UPDATE and DELETE; on PostgreSQL the same rule is enforced by granting the
application's database role INSERT and SELECT only (set up in the deployment,
plan Day 25). Anything that must change or remove audit rows later (privacy
erasure, retention) has to do it deliberately, by dropping the guard in its
own migration, never as a side effect.

Revision: 0005
Previous: 0004
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

DEFAULT_TENANT_ID = "00000000-0000-7000-8000-000000000001"
GENESIS = "0" * 64


def upgrade() -> None:
    # --- sessions: where, and two-factor state
    with op.batch_alter_table("sessions") as batch:
        batch.add_column(sa.Column("ip", sa.Text))
        batch.add_column(sa.Column("user_agent", sa.Text))
        batch.add_column(sa.Column("mfa_verified_at", sa.Text))
        batch.add_column(sa.Column("family_started_at", sa.Text))

    # --- two-factor
    op.create_table(
        "user_mfa",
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
    op.create_table(
        "mfa_recovery_codes",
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
    )
    op.create_index("ix_mfa_recovery_codes_user_id", "mfa_recovery_codes", ["user_id"])
    op.create_table(
        "mfa_challenges",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Text,
            sa.ForeignKey("tenants.id", name="fk_mfa_challenges_tenant_id_tenants"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Text,
            sa.ForeignKey("users.id", name="fk_mfa_challenges_user_id_users"),
            nullable=False,
        ),
        sa.Column("token_hash", sa.Text, nullable=False),
        sa.Column("expires_at", sa.Text, nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("used_at", sa.Text),
        sa.Column("created_at", sa.Text, nullable=False),
        sa.UniqueConstraint("token_hash", name="uq_mfa_challenges_token_hash"),
    )
    op.create_index("ix_mfa_challenges_user_id", "mfa_challenges", ["user_id"])

    # --- audit log
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Text,
            sa.ForeignKey("tenants.id", name="fk_audit_events_tenant_id_tenants"),
            nullable=False,
        ),
        sa.Column("seq", sa.Integer, nullable=False),
        sa.Column("at", sa.Text, nullable=False),
        sa.Column("actor_user_id", sa.Text),
        sa.Column("actor_label", sa.Text),
        sa.Column("action", sa.Text, nullable=False),
        sa.Column("object_type", sa.Text),
        sa.Column("object_id", sa.Text),
        sa.Column("ip", sa.Text),
        sa.Column("user_agent", sa.Text),
        sa.Column("request_id", sa.Text),
        sa.Column("detail", sa.Text, nullable=False, server_default="{}"),
        sa.Column("prev_hash", sa.Text, nullable=False),
        sa.Column("hash", sa.Text, nullable=False),
        sa.UniqueConstraint("tenant_id", "seq", name="uq_audit_events_tenant_id_seq"),
    )
    op.create_index("ix_audit_events_object_id", "audit_events", ["object_id"])
    op.create_index("ix_audit_events_actor_user_id", "audit_events", ["actor_user_id"])
    heads = op.create_table(
        "audit_heads",
        sa.Column(
            "tenant_id",
            sa.Text,
            sa.ForeignKey("tenants.id", name="fk_audit_heads_tenant_id_tenants"),
            primary_key=True,
        ),
        sa.Column("seq", sa.Integer, nullable=False, server_default="0"),
        sa.Column("last_hash", sa.Text, nullable=False),
    )
    op.bulk_insert(heads, [{"tenant_id": DEFAULT_TENANT_ID, "seq": 0, "last_hash": GENESIS}])

    if op.get_bind().dialect.name == "sqlite":
        for action in ("UPDATE", "DELETE"):
            op.execute(
                f"CREATE TRIGGER audit_events_no_{action.lower()} BEFORE {action} ON audit_events "
                "BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END"
            )


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    if op.get_bind().dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS audit_events_no_update")
        op.execute("DROP TRIGGER IF EXISTS audit_events_no_delete")
    op.drop_table("audit_heads")
    op.drop_index("ix_audit_events_actor_user_id", table_name="audit_events")
    op.drop_index("ix_audit_events_object_id", table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index("ix_mfa_challenges_user_id", table_name="mfa_challenges")
    op.drop_table("mfa_challenges")
    op.drop_index("ix_mfa_recovery_codes_user_id", table_name="mfa_recovery_codes")
    op.drop_table("mfa_recovery_codes")
    op.drop_table("user_mfa")
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("family_started_at")
        batch.drop_column("mfa_verified_at")
        batch.drop_column("user_agent")
        batch.drop_column("ip")
