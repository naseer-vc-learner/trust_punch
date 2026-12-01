"""Consent records and encrypted face templates (migration 0010).

A **consent** is a person agreeing to one notice (`face` or `location`) at one
version of its text. It is never edited or deleted: it can be withdrawn (the
person changed their mind, or left) or replaced (they agreed to a newer text),
and the row stays as the record of what was agreed and when.

A **face template** is the numbers a face recognizer makes from a photo (192 of
them for the phone's model), never the photo. Each one is encrypted with a key
that exists only for that company (derived from the master key, which is not in
the database), and bound to its own row so it can't be moved to someone else.
Nothing here returns the numbers to a caller: matching on a phone is Day 11.
"""

import sqlalchemy as sa

from app.core.db import metadata

consents = sa.Table(
    "consents",
    metadata,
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
    sa.Column("kind", sa.Text, nullable=False),  # face | location
    sa.Column("text_version", sa.Text, nullable=False),  # which wording they agreed to
    sa.Column("given_at", sa.Text, nullable=False),
    # Who recorded it: the person themselves ("self") or someone with them ("assisted").
    sa.Column("captured_by", sa.Text),
    sa.Column("source", sa.Text, nullable=False),
    sa.Column(
        "device_id",
        sa.Text,
        sa.ForeignKey("devices.id", name="fk_consents_device_id_devices"),
    ),
    sa.Column("withdrawn_at", sa.Text),
    sa.Column("withdrawn_by", sa.Text),
    # Set when a newer agreement of the same kind took over.
    sa.Column("replaced_by", sa.Text),
    sa.Index("ix_consents_employee_id_kind", "employee_id", "kind"),
)

face_templates = sa.Table(
    "face_templates",
    metadata,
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
    sa.Column("model", sa.Text, nullable=False),  # e.g. mobilefacenet-192
    sa.Column("angle", sa.Text),  # front | left | right, when known
    sa.Column("source", sa.Text),  # photo | frame, when known
    sa.Column("key_id", sa.Text, nullable=False),  # which key sealed it (for rotation)
    sa.Column("ciphertext", sa.Text, nullable=False),  # v1.<nonce+sealed>, never plain
    sa.Column("created_at", sa.Text, nullable=False),
    sa.Index("ix_face_templates_employee_id", "employee_id"),
)
