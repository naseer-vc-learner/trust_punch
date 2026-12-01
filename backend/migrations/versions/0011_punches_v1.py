"""Punches know who and where on the server's roster.

Each punch gains the server's own resolution of the person (`person_id`) and the
place (`place_id`), both empty when the phone named someone or somewhere the
company's roster does not have (the punch is kept and flagged, never lost), and
what the phone said about itself: a rooted device, a mock location, and how
close the runner-up face was (`match_margin`).

Revision: 0011
Previous: 0010
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0011"
down_revision: str | Sequence[str] | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("punches") as batch:
        batch.add_column(
            sa.Column(
                "person_id",
                sa.Text,
                sa.ForeignKey("employees.id", name="fk_punches_person_id_employees"),
            )
        )
        batch.add_column(
            sa.Column(
                "place_id", sa.Text, sa.ForeignKey("sites.id", name="fk_punches_place_id_sites")
            )
        )
        batch.add_column(sa.Column("rooted", sa.Integer, nullable=False, server_default="0"))
        batch.add_column(sa.Column("mock_location", sa.Integer, nullable=False, server_default="0"))
        batch.add_column(sa.Column("match_margin", sa.Float))
    op.create_index("punches_person_day", "punches", ["person_id", "local_day"])
    op.create_index("punches_tenant_worker_day", "punches", ["tenant_id", "worker_id", "local_day"])


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
