"""Migration 0010: the privacy tables arrive empty and enforce who they belong to."""

import sqlite3

from alembic import command

from app.core.db import _alembic_config, migrate

TENANT = "00000000-0000-7000-8000-000000000001"


def test_the_tables_arrive_empty_and_hold_their_links(tmp_path):
    path = str(tmp_path / "day9.db")
    command.upgrade(_alembic_config(path), "0009")
    conn = sqlite3.connect(path)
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
    for table in ("consents", "face_templates"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0  # noqa: S608
    conn.execute(
        "INSERT INTO consents (id, tenant_id, employee_id, kind, text_version, given_at, source)"
        " VALUES ('c1', ?, 'e1', 'face', 'v1', 'a', 'self')",
        (TENANT,),
    )
    refused = (
        # an agreement for a person who doesn't exist
        "INSERT INTO consents (id, tenant_id, employee_id, kind, text_version, given_at, source)"
        " VALUES ('c2', '{t}', 'nobody', 'face', 'v1', 'a', 'self')",
        # a template for a person who doesn't exist
        "INSERT INTO face_templates (id, tenant_id, employee_id, consent_id, model, key_id,"
        " ciphertext, created_at) VALUES ('f1', '{t}', 'nobody', 'c1', 'm', 'k', 'x', 'a')",
        # a template under an agreement that doesn't exist
        "INSERT INTO face_templates (id, tenant_id, employee_id, consent_id, model, key_id,"
        " ciphertext, created_at) VALUES ('f2', '{t}', 'e1', 'nope', 'm', 'k', 'x', 'a')",
    )
    for sql in refused:
        try:
            conn.execute(sql.replace("{t}", TENANT))
        except sqlite3.IntegrityError:
            continue
        raise AssertionError(f"the database accepted: {sql}")
    conn.close()
