"""Migration 0013: adds the job list and the day records to a live database
without touching what is there; one record per person per day."""

import sqlite3

import pytest
from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def test_the_new_tables_arrive_and_a_person_has_one_record_a_day(tmp_path):
    path = str(tmp_path / "day12.db")
    command.upgrade(_alembic_config(path), "0012")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO regions (id, tenant_id, name, created_at) VALUES ('r1', ?, 'North', 'a')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO employees (id, tenant_id, code, name, type, created_at)"
        " VALUES ('e1', ?, 'E1', 'Asha', 'employee', 'a')",
        (TENANT,),
    )
    conn.commit()
    conn.close()

    migrate(path)

    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    assert conn.execute("SELECT name FROM regions").fetchall() == [("North",)]
    assert conn.execute("SELECT COUNT(*) FROM outbox_jobs").fetchone() == (0,)
    day = (
        "INSERT INTO attendance_days (id, tenant_id, employee_id, day, status, worked_minutes,"
        " payable_minutes, overtime_minutes, late_minutes, early_leave_minutes,"
        " break_deducted_minutes, punch_count, state, rules_scope, computed_at)"
        " VALUES (?, ?, ?, ?, 'present', 480, 480, 0, 0, 0, 0, 2, 'off', 'default', 'a')"
    )
    conn.execute(day, ("d1", TENANT, "e1", "2027-01-05"))
    with pytest.raises(sqlite3.IntegrityError):  # one record per person per day
        conn.execute(day, ("d2", TENANT, "e1", "2027-01-05"))
    with pytest.raises(sqlite3.IntegrityError):  # for a person who exists
        conn.execute(day, ("d3", TENANT, "nobody", "2027-01-06"))
    conn.execute(
        "INSERT INTO day_sweeps (tenant_id, swept_through) VALUES (?, '2027-01-05')", (TENANT,)
    )
    with pytest.raises(sqlite3.IntegrityError):  # one sweep marker per company
        conn.execute(
            "INSERT INTO day_sweeps (tenant_id, swept_through) VALUES (?, '2027-01-06')", (TENANT,)
        )
