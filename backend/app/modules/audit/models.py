"""The audit tables (migration 0005).

audit_events is append-only: the database refuses UPDATE and DELETE on it
(a trigger on SQLite; revoked privileges on PostgreSQL). Each event carries
the hash of the one before it, so changing or removing any event breaks every
hash after it. audit_heads holds each tenant's newest sequence number and
hash, and doubles as the lock that keeps the chain from forking when two
requests write at once.
"""

import sqlalchemy as sa

from app.core.db import metadata

audit_events = sa.Table(
    "audit_events",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_audit_events_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column("seq", sa.Integer, nullable=False),  # 1, 2, 3 ... per tenant, no gaps
    sa.Column("at", sa.Text, nullable=False),
    sa.Column("actor_user_id", sa.Text),
    sa.Column("actor_label", sa.Text),  # username, "operator" (CLI) or "anonymous"
    sa.Column("action", sa.Text, nullable=False),  # e.g. auth.login.failed
    sa.Column("object_type", sa.Text),
    sa.Column("object_id", sa.Text),
    # The site the event is about, when it is about one (migration 0006). Lets a
    # site admin read their own site's events. Part of the hash only when set.
    sa.Column("site_id", sa.Text),
    sa.Column("ip", sa.Text),
    sa.Column("user_agent", sa.Text),
    sa.Column("request_id", sa.Text),
    sa.Column("detail", sa.Text, nullable=False, server_default="{}"),  # JSON, never secrets
    sa.Column("prev_hash", sa.Text, nullable=False),
    sa.Column("hash", sa.Text, nullable=False),
    sa.UniqueConstraint("tenant_id", "seq", name="uq_audit_events_tenant_id_seq"),
    sa.Index("ix_audit_events_object_id", "object_id"),
    sa.Index("ix_audit_events_site_id", "site_id"),
    sa.Index("ix_audit_events_actor_user_id", "actor_user_id"),
)

audit_heads = sa.Table(
    "audit_heads",
    metadata,
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_audit_heads_tenant_id_tenants"),
        primary_key=True,
    ),
    sa.Column("seq", sa.Integer, nullable=False, server_default="0"),
    sa.Column("last_hash", sa.Text, nullable=False),
)
