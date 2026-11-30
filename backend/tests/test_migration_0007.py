"""Migration 0007 on a database that already has accounts and a company structure:
nothing is lost, existing accounts are unchanged, and the new tables work."""

import sqlite3

from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def _database_at_0006(path: str) -> None:
    command.upgrade(_alembic_config(path), "0006")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO users (id, tenant_id, username, display_name, email, password_hash, status,"
        " password_changed_at, created_at, updated_at) VALUES"
        " ('u1', ?, 'asha', 'Asha', 'asha@example.com', 'hash', 'active', 'a', 'a', 'a')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO sites (id, tenant_id, name, timezone, created_at) VALUES"
        " ('s1', ?, 'Gate A', 'Asia/Dubai', 'a')",
        (TENANT,),
    )
    conn.commit()
    conn.close()


def test_existing_accounts_are_untouched_and_not_forced_to_change_their_password(tmp_path):
    path = str(tmp_path / "day6.db")
    _database_at_0006(path)
    migrate(path)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    user = conn.execute("SELECT * FROM users WHERE id = 'u1'").fetchone()
    assert (user["username"], user["email"], user["status"]) == (
        "asha",
        "asha@example.com",
        "active",
    )
    assert user["phone"] is None
    assert user["must_change_password"] == 0  # nobody is locked out by the upgrade
    assert conn.execute("SELECT name FROM sites").fetchone()["name"] == "Gate A"
    conn.close()


def test_the_new_tables_enforce_their_rules(tmp_path):
    path = str(tmp_path / "day6.db")
    _database_at_0006(path)
    migrate(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO agencies (id, tenant_id, name, created_at) VALUES ('a1', ?, 'Gulf', 'now')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO employees (id, tenant_id, code, name, type, home_site_id, user_id, created_at)"
        " VALUES ('e1', ?, 'E1', 'Asha', 'employee', 's1', 'u1', 'now')",
        (TENANT,),
    )
    for sql, args in (
        # the same code twice
        (
            "INSERT INTO employees (id, tenant_id, code, name, type, created_at)"
            " VALUES ('e2', ?, 'E1', 'Dup', 'employee', 'now')",
            (TENANT,),
        ),
        # one account for two people
        (
            "INSERT INTO employees (id, tenant_id, code, name, type, user_id, created_at)"
            " VALUES ('e3', ?, 'E3', 'Twin', 'employee', 'u1', 'now')",
            (TENANT,),
        ),
        # a place that doesn't exist
        (
            "INSERT INTO employees (id, tenant_id, code, name, type, home_site_id, created_at)"
            " VALUES ('e4', ?, 'E4', 'Lost', 'employee', 'nope', 'now')",
            (TENANT,),
        ),
        # the same agency name twice
        (
            "INSERT INTO agencies (id, tenant_id, name, created_at) VALUES ('a2', ?, 'Gulf', 'now')",
            (TENANT,),
        ),
    ):
        try:
            conn.execute(sql, args)
        except sqlite3.IntegrityError:
            continue
        raise AssertionError(f"the database accepted: {sql}")
    conn.close()
