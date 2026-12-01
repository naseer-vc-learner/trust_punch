"""Phone pairing, device tokens, and managing paired devices.

A phone pairs once with a 6-digit code made by someone with the right
permission (`POST /v1/pair-codes`) or by the server's operator
(`python -m app.cli pair-code`, also printed by `run-dev.sh`). It gets a long
random token back; the server keeps only the token's SHA-256, so a copy of
the database does not let anyone act as a phone. A code can name a site, and
the device it makes is then paired for that site.

Guessing is limited three ways: a code lasts 10 minutes and works once;
every wrong guess counts against all open codes, which close after 5; and
one address may make only 5 wrong guesses per 10 minutes.

Making a code, pairing and blocking are audited in the same transaction.
Every function that changes data commits.
"""

import hashlib
import secrets
import uuid
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound
from app.core.ratelimit import FailureLimiter
from app.modules.audit import service as audit
from app.modules.org import service as org

from . import repo

CODE_LIFETIME = timedelta(minutes=10)
MAX_FAILED_PER_CODE = 5
MAX_FAILED_PER_CLIENT = 5
CLIENT_WINDOW_S = 600

limiter = FailureLimiter(max_failures=MAX_FAILED_PER_CLIENT, window_s=CLIENT_WINDOW_S)


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class PairingRefused(Exception):
    pass


class TooManyAttempts(Exception):
    pass


class NotPaired(Exception):
    pass


class Blocked(Exception):
    pass


# ---------------------------------------------------------------- pairing


def new_pair_code(
    conn: Connection, tenant_id: str, by: By, *, site_id: str | None = None
) -> tuple[str, str]:
    """A fresh 6-digit code open for [CODE_LIFETIME], optionally for a site.
    Returns (code, expires_at). The code is never written to the audit log."""
    if site_id is not None and org.hierarchy(conn, tenant_id, "site", site_id) is None:
        raise Invalid("There is no such site")
    now = _now()
    code = ""
    for _ in range(20):
        code = f"{secrets.randbelow(1_000_000):06d}"
        if not repo.open_code_exists(conn, _hash(code), now.isoformat()):
            break
    expires = (now + CODE_LIFETIME).isoformat()
    repo.insert_pair_code(
        conn,
        {
            "code_hash": _hash(code),
            "created_at": now.isoformat(),
            "expires_at": expires,
            "tenant_id": tenant_id,
            "site_id": site_id,
            "created_by": by.user_id,
        },
    )
    audit.record(
        conn,
        tenant_id,
        "devices.pair_code_created",
        **by.audit(),
        object_type="device",
        site_id=site_id,
    )
    conn.commit()
    return code, expires


def pair_device(
    conn: Connection, code: str, name: str, platform: str, client: str
) -> tuple[str, str]:
    """Trades a valid open code for a new device id and token."""
    if limiter.blocked(client):
        raise TooManyAttempts()
    now = _now().isoformat()
    code_hash = _hash(code)
    row = repo.find_open_code(conn, code_hash, now, MAX_FAILED_PER_CODE)
    if row is None or not repo.claim_code(conn, code_hash, now, MAX_FAILED_PER_CODE):
        # Counts against every open code, so guessing closes them all.
        conn.rollback()
        repo.count_failure_on_open_codes(conn, now)
        conn.commit()
        limiter.failed(client)
        raise PairingRefused()

    device_id = str(uuid.uuid4())
    token = secrets.token_urlsafe(32)
    repo.insert_device(
        conn,
        {
            "id": device_id,
            "name": name,
            "platform": platform,
            "token_hash": _hash(token),
            "created_at": now,
            "tenant_id": row["tenant_id"],
            "site_id": row["site_id"],
        },
    )
    audit.record(
        conn,
        row["tenant_id"],
        "devices.paired",
        actor_label="anonymous",
        object_type="device",
        object_id=device_id,
        site_id=row["site_id"],
        detail={"platform": platform},
    )
    conn.commit()
    return device_id, token


def authenticate(conn: Connection, authorization: str | None) -> RowMapping:
    """The paired, unblocked device behind an ``Authorization: Bearer`` header."""
    if not authorization or not authorization.startswith("Bearer "):
        raise NotPaired()
    device = repo.by_token_hash(conn, _hash(authorization.removeprefix("Bearer ").strip()))
    if device is None:
        raise NotPaired()
    if device["blocked"]:
        raise Blocked()
    repo.touch(conn, device["id"], _now().isoformat())
    conn.commit()  # released at once: the punch upload that follows writes on another connection
    return device


# ------------------------------------------------------------- managing


def _after(cursor: str | None) -> tuple[str, ...] | None:
    if cursor is None:
        return None
    try:
        return pagination.decode(cursor, 2)
    except pagination.InvalidCursor as e:
        raise Invalid(str(e)) from None


def get(conn: Connection, tenant_id: str, device_id: str) -> RowMapping:
    row = repo.get(conn, device_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_devices(
    conn: Connection,
    tenant_id: str,
    *,
    site_ids: Collection[str] | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    """[site_ids] None: every device of the company."""
    rows = repo.list_devices(conn, tenant_id, site_ids=site_ids, limit=limit, after=_after(cursor))
    items = rows[:limit]
    more = len(rows) > limit and bool(items)
    nxt = pagination.encode(items[-1]["created_at"], items[-1]["id"]) if more else None
    return items, nxt


def set_blocked(
    conn: Connection, tenant_id: str, by: By, device_id: str, blocked: bool
) -> RowMapping:
    """Stops (or lets again) a device upload. Idempotent: blocking a blocked
    device changes nothing and writes no event."""
    device = get(conn, tenant_id, device_id)
    if bool(device["blocked"]) != blocked:
        repo.set_blocked(conn, device_id, blocked)
        audit.record(
            conn,
            tenant_id,
            "devices.blocked" if blocked else "devices.unblocked",
            **by.audit(),
            object_type="device",
            object_id=device_id,
            site_id=device["site_id"],
            detail={"platform": device["platform"]},
        )
        conn.commit()
    return get(conn, tenant_id, device_id)


def bind(conn: Connection, tenant_id: str, by: By, device_id: str, user_id: str) -> RowMapping:
    """Makes this phone one person's own phone. A phone belongs to one person
    at a time: binding to someone else needs an unbind first. Binding the same
    person again changes nothing and logs nothing."""
    device = get(conn, tenant_id, device_id)
    current = device["bound_user_id"]
    if current == user_id:
        return device
    if current is not None:
        raise Conflict("That phone already belongs to someone else; unbind it first")
    repo.set_bound_user(conn, device_id, user_id)
    audit.record(
        conn, tenant_id, "devices.bound", **by.audit(), object_type="device",
        object_id=device_id, site_id=device["site_id"], detail={"user_id": user_id},
    )  # fmt: skip
    conn.commit()
    return get(conn, tenant_id, device_id)


def unbind(conn: Connection, tenant_id: str, by: By, device_id: str) -> RowMapping:
    device = get(conn, tenant_id, device_id)
    if device["bound_user_id"] is not None:
        repo.set_bound_user(conn, device_id, None)
        audit.record(
            conn, tenant_id, "devices.unbound", **by.audit(), object_type="device",
            object_id=device_id, site_id=device["site_id"],
            detail={"user_id": device["bound_user_id"]},
        )  # fmt: skip
        conn.commit()
    return get(conn, tenant_id, device_id)
