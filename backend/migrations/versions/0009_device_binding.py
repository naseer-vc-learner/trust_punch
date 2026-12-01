"""A phone can be one person's own phone.

devices gain bound_user_id (the one person the phone belongs to; empty for shared
phones such as a gate kiosk). Existing devices stay unbound.

Revision: 0009
Previous: 0008
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("devices") as batch:
        batch.add_column(
            sa.Column(
                "bound_user_id",
                sa.Text,
                sa.ForeignKey("users.id", name="fk_devices_bound_user_id_users"),
            )
        )


def downgrade() -> None:
    # Forward-only in production: restore from backup instead of downgrading.
    raise NotImplementedError("restore from a backup instead")
