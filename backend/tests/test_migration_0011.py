"""Migration 0011: punches made before it keep every value and gain empty roster columns."""

import sqlite3

from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def test_old_punches_survive_and_the_new_columns_start_empty(tmp_path):
    path = str(tmp_path / "day10.db")
    command.upgrade(_alembic_config(path), "0010")
    conn = sqlite3.connect(path)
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
        " 240, '2026-11-01', 1, 2, 3, 0, 0, 0, 'a', 0, 'clock_skew', ?)",
        (TENANT,),
    )
    conn.commit()
    conn.close()

    migrate(path)

    conn = sqlite3.connect(path)
    conn.execute("PRAGMA foreign_keys = ON")
    row = conn.execute(
        "SELECT flags, person_id, place_id, rooted, mock_location, match_margin FROM punches"
    ).fetchone()
    assert row == ("clock_skew", None, None, 0, 0, None)
    indexes = {r[1] for r in conn.execute("PRAGMA index_list('punches')")}
    assert {"punches_person_day", "punches_tenant_worker_day", "punches_worker_day"} <= indexes
    # The links are enforced: a punch cannot name a person or place that is not there.
    for column in ("person_id", "place_id"):
        try:
            conn.execute(f"UPDATE punches SET {column} = 'nobody'")  # noqa: S608
        except sqlite3.IntegrityError:
            continue
        raise AssertionError(f"{column} accepted a made-up id")
