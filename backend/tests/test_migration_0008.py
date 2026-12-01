"""Migration 0008 on a database that already has people: nothing changes for them,
and the new tables enforce their rules."""

import sqlite3

from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def _database_at_0007(path: str) -> None:
    command.upgrade(_alembic_config(path), "0007")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO sites (id, tenant_id, name, timezone, created_at) VALUES"
        " ('s1', ?, 'Gate A', 'Asia/Dubai', 'a')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO employees (id, tenant_id, code, name, type, home_site_id, created_at)"
        " VALUES ('e1', ?, 'E1', 'Asha', 'employee', 's1', 'a')",
        (TENANT,),
    )
    conn.commit()
    conn.close()


def test_existing_people_are_untouched(tmp_path):
    path = str(tmp_path / "day7.db")
    _database_at_0007(path)
    migrate(path)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT name, home_site_id FROM employees").fetchone() == ("Asha", "s1")
    for table in ("shift_templates", "shift_assignments", "weekly_offs", "holidays"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608
    conn.close()


def test_the_new_tables_enforce_their_rules(tmp_path):
    path = str(tmp_path / "day7.db")
    _database_at_0007(path)
    migrate(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO shift_templates (id, tenant_id, site_id, name, start_time, duration_minutes,"
        " days, created_at) VALUES ('t1', ?, 's1', 'Day', '09:00', 480, '1,2,3', 'a')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO shift_assignments (id, tenant_id, employee_id, day, template_id, site_id,"
        " created_at) VALUES ('a1', ?, 'e1', '2027-01-04', 't1', 's1', 'a')",
        (TENANT,),
    )
    refused = (
        # the same person, day and shift twice
        (
            "INSERT INTO shift_assignments (id, tenant_id, employee_id, day, template_id, site_id,"
            " created_at) VALUES ('a2', ?, 'e1', '2027-01-04', 't1', 's1', 'a')"
        ),
        # a person who doesn't exist
        (
            "INSERT INTO shift_assignments (id, tenant_id, employee_id, day, template_id, site_id,"
            " created_at) VALUES ('a3', ?, 'nobody', '2027-01-05', 't1', 's1', 'a')"
        ),
        # the same template name twice at one site
        (
            "INSERT INTO shift_templates (id, tenant_id, site_id, name, start_time,"
            " duration_minutes, days, created_at) VALUES ('t2', ?, 's1', 'Day', '10:00', 60, '1', 'a')"
        ),
        # a weekly off for a team that doesn't exist
        (
            "INSERT INTO weekly_offs (id, tenant_id, team_id, days, starts_on, created_at)"
            " VALUES ('w1', ?, 'nope', '6', '2027-01-01', 'a')"
        ),
    )
    for sql in refused:
        try:
            conn.execute(sql, (TENANT,))
        except sqlite3.IntegrityError:
            continue
        raise AssertionError(f"the database accepted: {sql}")
    conn.close()
