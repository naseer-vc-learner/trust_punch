"""Migration 0006 on a database that already has data: nothing is lost, the audit
chain written before it still verifies, and events written after it join the chain."""

import hashlib
import json
import sqlite3

from alembic import command
from sqlalchemy import create_engine

from app.core.db import _alembic_config, migrate
from app.modules.audit import service as audit

TENANT = "00000000-0000-7000-8000-000000000001"
GENESIS = "0" * 64


def _legacy_hash(prev: str, fields: dict) -> str:
    """How an event was hashed before 0006: no site_id anywhere. Written out here,
    not imported, so a change to the real function cannot hide a break."""
    names = (
        "tenant_id", "seq", "at", "actor_user_id", "actor_label", "action", "object_type",
        "object_id", "ip", "user_agent", "request_id", "detail",
    )  # fmt: skip
    body = {n: fields[n] for n in names}
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(f"{prev}\n{canonical}".encode()).hexdigest()


def _event(seq: int, prev: str, action: str, object_id: str | None = None) -> dict:
    fields = {
        "id": f"ev{seq}", "tenant_id": TENANT, "seq": seq, "at": f"2026-11-0{seq}T08:00:00+00:00",
        "actor_user_id": None, "actor_label": "operator", "action": action,
        "object_type": "device", "object_id": object_id, "ip": None, "user_agent": None,
        "request_id": None, "detail": "{}",
    }  # fmt: skip
    fields["prev_hash"] = prev
    fields["hash"] = _legacy_hash(prev, fields)
    return fields


def _database_at_0005(path: str) -> list[dict]:
    command.upgrade(_alembic_config(path), "0005")
    conn = sqlite3.connect(path)
    conn.execute(
        "INSERT INTO sites (site_id, name, lat, lng, first_seen_at, first_device, tenant_id)"
        " VALUES ('gate-a', 'Gate A', 25.2, 55.27, '2026-11-01T00:00:00+00:00', 'd1', ?)",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO devices (id, name, platform, token_hash, created_at, blocked, tenant_id)"
        " VALUES ('d1', 'Gate', 'ios', 'h1', '2026-11-01T00:00:00+00:00', 0, ?)",
        (TENANT,),
    )
    conn.execute(
        "INSERT INTO pair_codes (code_hash, created_at, expires_at, tenant_id)"
        " VALUES ('c1', '2026-11-01T00:00:00+00:00', '2026-11-01T00:10:00+00:00', ?)",
        (TENANT,),
    )
    events, prev = [], GENESIS
    for seq, action in ((1, "devices.paired"), (2, "devices.blocked")):
        e = _event(seq, prev, action, "d1")
        prev = e["hash"]
        events.append(e)
        conn.execute(
            "INSERT INTO audit_events (id, tenant_id, seq, at, actor_user_id, actor_label, action,"
            " object_type, object_id, ip, user_agent, request_id, detail, prev_hash, hash)"
            " VALUES (:id, :tenant_id, :seq, :at, :actor_user_id, :actor_label, :action,"
            " :object_type, :object_id, :ip, :user_agent, :request_id, :detail, :prev_hash, :hash)",
            e,
        )
    conn.execute("UPDATE audit_heads SET seq = 2, last_hash = ?", (prev,))
    conn.commit()
    conn.close()
    return events


def _engine(path: str):
    return create_engine(f"sqlite:///{path}")


def test_existing_data_survives_the_upgrade(tmp_path):
    path = str(tmp_path / "day5.db")
    _database_at_0005(path)

    migrate(path)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    # The old "sites" (places phones reported) kept every row under its new name.
    reported = conn.execute("SELECT * FROM reported_sites").fetchall()
    assert [(r["site_id"], r["name"], r["lat"]) for r in reported] == [("gate-a", "Gate A", 25.2)]
    # "sites" is now the company's real sites, and empty.
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(sites)")}
    assert {"region_id", "timezone", "archived_at", "version"} <= columns
    assert conn.execute("SELECT COUNT(*) FROM sites").fetchone()[0] == 0
    # Old devices and codes belong to no site; the company gets the default settings.
    assert conn.execute("SELECT site_id FROM devices").fetchone()["site_id"] is None
    assert conn.execute("SELECT site_id, created_by FROM pair_codes").fetchone()["site_id"] is None
    tenant = conn.execute("SELECT locale, version FROM tenants").fetchone()
    assert (tenant["locale"], tenant["version"]) == ("en", 1)
    assert conn.execute("SELECT site_id FROM audit_events").fetchall()[0]["site_id"] is None
    conn.close()


def test_the_chain_written_before_still_verifies(tmp_path):
    path = str(tmp_path / "day5.db")
    _database_at_0005(path)
    migrate(path)

    with _engine(path).connect() as conn:
        report = audit.verify(conn, TENANT)
    assert report.valid is True and report.events == 2


def test_events_after_the_upgrade_extend_the_same_chain(tmp_path):
    path = str(tmp_path / "day5.db")
    old = _database_at_0005(path)
    migrate(path)

    with _engine(path).connect() as conn:
        audit.record(conn, TENANT, "org.site.created", object_type="site", object_id="s1",
                     site_id="s1")  # fmt: skip
        audit.record(conn, TENANT, "org.region.created", object_type="region", object_id="r1")
        conn.commit()
        report = audit.verify(conn, TENANT)
        rows = conn.exec_driver_sql(
            "SELECT seq, prev_hash, site_id FROM audit_events ORDER BY seq"
        ).fetchall()
    assert report.valid is True and report.events == 4
    assert rows[2][1] == old[-1]["hash"]  # the first new event links to the last old one
    assert [r[2] for r in rows] == [None, None, "s1", None]


def test_changing_an_old_events_site_breaks_nothing_it_never_covered(tmp_path):
    """The site of an event written before 0006 is unknown (NULL) and not hashed, so
    the column can't be used to forge anything there: the guard still blocks edits."""
    path = str(tmp_path / "day5.db")
    _database_at_0005(path)
    migrate(path)
    conn = sqlite3.connect(path)
    try:
        conn.execute("UPDATE audit_events SET site_id = 'x' WHERE seq = 1")
    except sqlite3.DatabaseError as e:
        assert "append-only" in str(e).lower() or "audit" in str(e).lower()
    else:
        raise AssertionError("the append-only guard did not stop an update")
    finally:
        conn.close()


class TestHashCompatibility:
    FIELDS = {
        "tenant_id": TENANT, "seq": 3, "at": "2026-11-30T08:00:00+00:00", "actor_user_id": "u1",
        "actor_label": "root", "action": "org.site.created", "object_type": "site",
        "object_id": "s1", "ip": "10.0.0.1", "user_agent": "t", "request_id": "r", "detail": "{}",
    }  # fmt: skip

    def test_an_event_without_a_site_hashes_as_it_always_did(self):
        expected = _legacy_hash("p" * 64, self.FIELDS)
        assert audit.compute_hash("p" * 64, {**self.FIELDS}) == expected
        assert audit.compute_hash("p" * 64, {**self.FIELDS, "site_id": None}) == expected

    def test_a_site_is_covered_when_present(self):
        plain = audit.compute_hash("p" * 64, {**self.FIELDS})
        one = audit.compute_hash("p" * 64, {**self.FIELDS, "site_id": "s1"})
        two = audit.compute_hash("p" * 64, {**self.FIELDS, "site_id": "s2"})
        assert len({plain, one, two}) == 3
