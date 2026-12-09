"""Migration 0014: adds correction requests and overtime decisions to a live
database, lets a punch have no phone, and keeps everything that was there."""

import sqlite3

import pytest
from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def _old_database(tmp_path) -> str:
    path = str(tmp_path / "day13.db")
    command.upgrade(_alembic_config(path), "0013")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO employees (id, tenant_id, code, name, type, created_at)"
        " VALUES ('e1', ?, 'E1', 'Asha', 'employee', 'a')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO devices (id, name, platform, token_hash, created_at, tenant_id)"
        " VALUES ('d1', 'Gate', 'ios', 'h', 'a', ?)",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO punches (id, device_id, worker_id, employee_id, worker_name, site_id,"
        " site_name, type, at_utc, offset_minutes, local_day, lat, lng, distance, auto,"
        " corrected, clock_suspect, received_at, clock_skew_s, flags, tenant_id)"
        " VALUES ('p1', 'd1', 'w1', 'E1', 'Asha', 's', 'S', 'checkIn', '2026-11-01T03:00:00+00:00',"
        " 240, '2026-11-01', 1, 2, 3, 0, 0, 0, 'a', 0, '', ?)",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO attendance_days (id, tenant_id, employee_id, day, status, worked_minutes,"
        " payable_minutes, overtime_minutes, late_minutes, early_leave_minutes,"
        " break_deducted_minutes, punch_count, state, rules_scope, computed_at)"
        " VALUES ('d1', ?, 'e1', '2026-11-01', 'present', 600, 480, 120, 0, 0, 0, 2, 'off',"
        " 'default', 'a')",
        (TENANT,),
    )
    conn.commit()
    conn.close()
    return path


def test_what_was_there_is_kept_and_days_start_with_no_overtime_decision(tmp_path):
    path = _old_database(tmp_path)
    migrate(path)
    conn = sqlite3.connect(path)
    assert conn.execute("SELECT id, device_id, type FROM punches").fetchall() == [
        ("p1", "d1", "checkIn")
    ]
    assert conn.execute(
        "SELECT payable_minutes, overtime_state, overtime_approved_minutes FROM attendance_days"
    ).fetchall() == [(480, "none", None)]


def test_a_punch_may_have_no_phone_but_a_phone_must_still_exist(tmp_path):
    path = _old_database(tmp_path)
    migrate(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    insert = (
        "INSERT INTO punches (id, device_id, worker_id, employee_id, worker_name, site_id,"
        " site_name, type, at_utc, offset_minutes, local_day, lat, lng, distance, auto,"
        " corrected, clock_suspect, received_at, clock_skew_s, flags, tenant_id)"
        " VALUES (?, ?, 'w1', 'E1', 'Asha', 's', 'S', 'checkOut', '2026-11-01T12:00:00+00:00',"
        " 240, '2026-11-01', 1, 2, 3, 0, 1, 0, 'a', 0, '', ?)"
    )
    conn.execute(insert, ("p2", None, TENANT))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("p3", "no-such-phone", TENANT))


def test_a_correction_needs_a_person_and_a_place_and_a_decision_is_final(tmp_path):
    path = _old_database(tmp_path)
    migrate(path)
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute(
        "INSERT INTO regions (id, tenant_id, name, created_at) VALUES ('r1', ?, 'North', 'a')",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO sites (id, tenant_id, region_id, name, timezone, created_at)"
        " VALUES ('s1', ?, 'r1', 'Gate A', 'Asia/Dubai', 'a')",
        (TENANT,),
    )
    correction = (
        "INSERT INTO corrections (id, tenant_id, employee_id, day, type, at_utc, offset_minutes,"
        " place_id, reason, status, created_at) VALUES (?, ?, ?, '2026-11-01', 'checkOut',"
        " '2026-11-01T12:00:00+00:00', 240, ?, 'Forgot', 'pending', 'a')"
    )
    conn.execute(correction, ("c1", TENANT, "e1", "s1"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(correction, ("c2", TENANT, "nobody", "s1"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(correction, ("c3", TENANT, "e1", "nowhere"))
    assert conn.execute("SELECT version FROM corrections").fetchall() == [(1,)]

    decision = (
        "INSERT INTO overtime_decisions (id, tenant_id, employee_id, day, approved, minutes,"
        " overtime_minutes, decided_at) VALUES (?, ?, 'e1', '2026-11-01', 1, 60, 120, 'a')"
    )
    conn.execute(decision, ("o1", TENANT))
    with pytest.raises(sqlite3.IntegrityError):  # one decision per person per day
        conn.execute(decision, ("o2", TENANT))
    with pytest.raises(sqlite3.DatabaseError, match="final"):
        conn.execute("UPDATE overtime_decisions SET minutes = 120")
    with pytest.raises(sqlite3.DatabaseError, match="final"):
        conn.execute("DELETE FROM overtime_decisions")
