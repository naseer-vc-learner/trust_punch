"""The work waiting to be done (migration 0013).

A job is written in the same transaction as the change that caused it (a punch
stored, a policy published), so a crash never loses it and the change never
commits without it. The worker claims jobs, runs them and deletes them when
they are done; one that fails is tried again later, a few times.
"""

import sqlalchemy as sa

from app.core.db import metadata

outbox_jobs = sa.Table(
    "outbox_jobs",
    metadata,
    sa.Column("id", sa.Text, primary_key=True),
    sa.Column(
        "tenant_id",
        sa.Text,
        sa.ForeignKey("tenants.id", name="fk_outbox_jobs_tenant_id_tenants"),
        nullable=False,
    ),
    sa.Column("kind", sa.Text, nullable=False),  # employee | scope
    # employee: one person. scope: company, region:<id> or site:<id>.
    sa.Column("employee_id", sa.Text),
    sa.Column("scope", sa.Text),
    sa.Column("first_day", sa.Text, nullable=False),
    sa.Column("last_day", sa.Text, nullable=False),
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Column("run_after", sa.Text, nullable=False),  # not before this moment
    sa.Column("locked_until", sa.Text),  # a worker has it until then
    sa.Column("attempts", sa.Integer, nullable=False, server_default="0"),
    sa.Column("last_error", sa.Text),  # the kind of error, never its message
    sa.Column("failed_at", sa.Text),  # given up: attempts ran out
    sa.Index("ix_outbox_jobs_run_after", "run_after"),
)
