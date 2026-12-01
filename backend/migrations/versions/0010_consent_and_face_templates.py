"""Consent records and encrypted face templates.

New: consents, face_templates (app/modules/privacy/models.py). Nothing existing
changes.

Revision: 0010
Previous: 0009
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "consents",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Text,
            sa.ForeignKey("tenants.id", name="fk_consents_tenant_id_tenants"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_consents_employee_id_employees"),
            nullable=False,
        ),
        sa.Column("kind", sa.Text, nullable=False),
        sa.Column("text_version", sa.Text, nullable=False),
        sa.Column("given_at", sa.Text, nullable=False),
        sa.Column("captured_by", sa.Text),
        sa.Column("source", sa.Text, nullable=False),
        sa.Column(
            "device_id",
            sa.Text,
            sa.ForeignKey("devices.id", name="fk_consents_device_id_devices"),
        ),
        sa.Column("withdrawn_at", sa.Text),
        sa.Column("withdrawn_by", sa.Text),
        sa.Column("replaced_by", sa.Text),
    )
    op.create_index("ix_consents_employee_id_kind", "consents", ["employee_id", "kind"])

    op.create_table(
        "face_templates",
        sa.Column("id", sa.Text, primary_key=True),
        sa.Column(
            "tenant_id",
            sa.Text,
            sa.ForeignKey("tenants.id", name="fk_face_templates_tenant_id_tenants"),
            nullable=False,
        ),
        sa.Column(
            "employee_id",
            sa.Text,
            sa.ForeignKey("employees.id", name="fk_face_templates_employee_id_employees"),
            nullable=False,
        ),
        sa.Column(
            "consent_id",
            sa.Text,
            sa.ForeignKey("consents.id", name="fk_face_templates_consent_id_consents"),
            nullable=False,
        ),
        sa.Column("model", sa.Text, nullable=False),
        sa.Column("angle", sa.Text),
        sa.Column("source", sa.Text),
        sa.Column("key_id", sa.Text, nullable=False),
        sa.Column("ciphertext", sa.Text, nullable=False),
        sa.Column("created_at", sa.Text, nullable=False),
    )
    op.create_index("ix_face_templates_employee_id", "face_templates", ["employee_id"])


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
