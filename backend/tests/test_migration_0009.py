"""Migration 0009: existing phones stay unbound, and a bound phone must name a real account."""

import sqlite3

from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def test_existing_devices_are_unbound_and_the_link_is_enforced(tmp_path):
    path = str(tmp_path / "day8.db")
    command.upgrade(_alembic_config(path), "0008")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO devices (id, name, platform, token_hash, created_at, tenant_id)"
        " VALUES ('d1', 'Gate', 'ios', 'h', 'a', ?)",
        (TENANT,),
    )
    conn.commit()
    conn.close()

    migrate(path)

    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    assert conn.execute("SELECT bound_user_id FROM devices").fetchone() == (None,)
    try:
        conn.execute("UPDATE devices SET bound_user_id = 'nobody' WHERE id = 'd1'")
    except sqlite3.IntegrityError:
        pass
    else:
        raise AssertionError("the database accepted a phone bound to an account that doesn't exist")
    conn.close()
