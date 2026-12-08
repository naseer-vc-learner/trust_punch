"""Migration 0012: adds the rule tables to a live database without touching what
is there, and published versions can only be added."""

import sqlite3

import pytest
from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def test_the_rule_tables_arrive_and_versions_only_grow(tmp_path):
    path = str(tmp_path / "day11.db")
    command.upgrade(_alembic_config(path), "0011")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO regions (id, tenant_id, name, created_at) VALUES ('r1', ?, 'North', 'a')",
        (TENANT,),
    )
    conn.commit()
    conn.close()

    migrate(path)

    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    assert conn.execute("SELECT name FROM regions").fetchall() == [("North",)]
    assert conn.execute("SELECT COUNT(*) FROM policies").fetchone() == (0,)
    policy = (
        "INSERT INTO policies (id, tenant_id, scope, region_id, name, created_at)"
        " VALUES (?, ?, ?, ?, 'Rules', 'a')"
    )
    conn.execute(policy, ("p1", TENANT, "company", None))
    with pytest.raises(sqlite3.IntegrityError):  # one rule set per place
        conn.execute(policy, ("p2", TENANT, "company", None))
    with pytest.raises(sqlite3.IntegrityError):  # for a region that exists
        conn.execute(policy, ("p3", TENANT, "region:no", "no"))
    version = (
        "INSERT INTO policy_versions (id, tenant_id, policy_id, number, rules, effective_from,"
        " published_at) VALUES (?, ?, 'p1', ?, '{}', '2027-01-01', 'a')"
    )
    conn.execute(version, ("v1", TENANT, 1))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(version, ("v2", TENANT, 1))
    for statement in ("UPDATE policy_versions SET number = 9", "DELETE FROM policy_versions"):
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement)
