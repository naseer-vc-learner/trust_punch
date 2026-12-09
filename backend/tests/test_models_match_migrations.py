"""The SQLAlchemy table definitions (models.py) and the migrations describe
the same tables. If someone changes one without the other, this fails and
names the difference."""

from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext

import app.modules.agencies.models
import app.modules.audit.models
import app.modules.auth.models
import app.modules.corrections.models
import app.modules.devices.models
import app.modules.employees.models
import app.modules.jobs.models
import app.modules.mfa.models
import app.modules.org.models
import app.modules.outbox.models
import app.modules.policy.models
import app.modules.privacy.models
import app.modules.roles.models
import app.modules.shifts.models
import app.modules.tenancy.models
import app.modules.timesheets.models
import app.modules.users.models  # noqa: F401 - registers the tables
from app.core.db import engine, metadata

# SQLite cannot report an *unnamed* UNIQUE back, and migration 0001 declared
# devices.token_hash that way, so the checker would call it missing. Every
# constraint a migration names is still compared.
_UNREFLECTABLE = {"uq_devices_token_hash"}


def _only_modelled(obj, name, type_, reflected, compare_to):
    """Compare tables that have a models.py; older tables are not modelled yet."""
    if type_ == "unique_constraint" and name in _UNREFLECTABLE:
        return False
    table = name if type_ == "table" else getattr(getattr(obj, "table", None), "name", None)
    return table in metadata.tables


def test_models_and_migrations_agree(fresh_db):
    with engine(str(fresh_db)).connect() as conn:
        context = MigrationContext.configure(
            conn, opts={"include_object": _only_modelled, "compare_type": True}
        )
        diff = compare_metadata(context, metadata)
    assert diff == []
