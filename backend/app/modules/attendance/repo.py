"""SQL for punches and the locations the server has seen."""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping


def day_rows(conn: Connection, tenant_id: str, worker_id: str, day: str) -> list[RowMapping]:
    """One worker's day as the company holds it, from every phone, in time order."""
    return list(
        conn.execute(
            sa.text(
                "SELECT id, type, flags, device_id, auto, corrected, at_utc FROM punches"
                " WHERE tenant_id = :t AND worker_id = :w AND local_day = :d"
                " AND superseded_by IS NULL ORDER BY at_utc, id"
            ),
            {"t": tenant_id, "w": worker_id, "d": day},
        ).mappings()
    )


def person_day_rows(conn: Connection, tenant_id: str, person_id: str, day: str) -> list[RowMapping]:
    """One person's day as the company holds it, from every phone and every
    worker id they punch under, in time order."""
    return list(
        conn.execute(
            sa.text(
                "SELECT id, worker_id, type, flags, device_id, auto, corrected, at_utc FROM punches"
                " WHERE tenant_id = :t AND person_id = :p AND local_day = :d"
                " AND superseded_by IS NULL ORDER BY at_utc, id"
            ),
            {"t": tenant_id, "p": person_id, "d": day},
        ).mappings()
    )


def latest_worker_id(conn: Connection, tenant_id: str, person_id: str) -> str | None:
    """The id the person's phone uses for them, from their newest punch."""
    return conn.execute(
        sa.text(
            "SELECT worker_id FROM punches WHERE tenant_id = :t AND person_id = :p"
            " AND device_id IS NOT NULL ORDER BY at_utc DESC LIMIT 1"
        ),
        {"t": tenant_id, "p": person_id},
    ).scalar()


def punches_of(
    conn: Connection, tenant_id: str, person_ids: list[str], first_day: str, last_day: str
) -> list[RowMapping]:
    """The standing punches of these people made between two days, in time order."""
    query = sa.text(
        "SELECT id, person_id, place_id, local_day, type, at_utc, offset_minutes, site_id,"
        " auto, corrected, clock_suspect, flags FROM punches"
        " WHERE tenant_id = :t AND person_id IN :p AND local_day >= :a AND local_day <= :b"
        " AND superseded_by IS NULL ORDER BY at_utc, id"
    ).bindparams(sa.bindparam("p", expanding=True))
    values = {"t": tenant_id, "p": person_ids, "a": first_day, "b": last_day}
    return list(conn.execute(query, values).mappings())


def punch_identity(conn: Connection, punch_id: str) -> RowMapping | None:
    return (
        conn.execute(
            sa.text(
                "SELECT tenant_id, device_id, type, at_utc, worker_id FROM punches WHERE id = :i"
            ),
            {"i": punch_id},
        )
        .mappings()
        .first()
    )


def reported_site(conn: Connection, tenant_id: str, site_id: str) -> RowMapping | None:
    return (
        conn.execute(
            sa.text("SELECT lat, lng FROM reported_sites WHERE site_id = :s AND tenant_id = :t"),
            {"s": site_id, "t": tenant_id},
        )
        .mappings()
        .first()
    )


def insert_reported_site(
    conn: Connection,
    tenant_id: str,
    site_id: str,
    name: str,
    lat: float,
    lng: float,
    seen_at: str,
    device_id: str,
) -> None:
    # Another company can't have used the same phone-made id; if it somehow did,
    # this one is simply not remembered (the check is a hint, never a refusal).
    conn.execute(
        sa.text(
            "INSERT OR IGNORE INTO reported_sites"
            " (site_id, tenant_id, name, lat, lng, first_seen_at, first_device)"
            " VALUES (:s, :t, :n, :la, :lo, :at, :d)"
        ),
        {
            "s": site_id,
            "t": tenant_id,
            "n": name,
            "la": lat,
            "lo": lng,
            "at": seen_at,
            "d": device_id,
        },
    )


COLUMNS = (
    "id", "tenant_id", "device_id", "worker_id", "employee_id", "worker_name", "site_id",
    "site_name", "type", "at_utc", "offset_minutes", "local_day", "lat", "lng", "distance",
    "auto", "corrected", "clock_suspect", "replaces", "received_at", "clock_skew_s", "flags",
    "via", "person_id", "place_id", "rooted", "mock_location", "match_margin",
)  # fmt: skip
_PUNCHES = sa.table("punches", *(sa.column(c) for c in COLUMNS))


def insert_punch(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(_PUNCHES).values(**values))


def supersede(conn: Connection, tenant_id: str, old_id: str, new_id: str) -> None:
    conn.execute(
        sa.text("UPDATE punches SET superseded_by = :n WHERE id = :o AND tenant_id = :t"),
        {"n": new_id, "o": old_id, "t": tenant_id},
    )


def set_flags(conn: Connection, punch_id: str, flags: str) -> None:
    conn.execute(
        sa.text("UPDATE punches SET flags = :f WHERE id = :i"), {"f": flags, "i": punch_id}
    )


def flags_of(conn: Connection, punch_id: str) -> str:
    row = conn.execute(sa.text("SELECT flags FROM punches WHERE id = :i"), {"i": punch_id}).first()
    return row[0] if row else ""


def report_day(conn: Connection, tenant_id: str, day: str) -> list[RowMapping]:
    return list(
        conn.execute(
            sa.text(
                "SELECT worker_name, employee_id, site_name, type, at_utc,"
                " offset_minutes, auto, corrected, superseded_by, flags"
                " FROM punches WHERE tenant_id = :t AND local_day = :d ORDER BY worker_name, at_utc"
            ),
            {"t": tenant_id, "d": day},
        ).mappings()
    )
