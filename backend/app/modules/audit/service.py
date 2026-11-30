"""Recording and checking the audit log.

record() adds one event inside the caller's transaction, so an action and its
audit event commit together or not at all. It never commits itself.

Each event's hash is SHA-256 over the previous event's hash plus the event's
own fields (canonical JSON). verify() walks the whole chain and recomputes it.

What this protects, honestly: it detects an event being edited, an event being
removed from the middle, and events being cut off the end, because the stored
head (newest sequence and hash) would no longer match. Someone who can write
the database freely and rewrites the *whole* chain and the head together
leaves no trace here. The defence is to keep a copy of the head somewhere
they can't reach: `python -m app.cli audit-head` prints it (plan, V1: copied
off the machine on a schedule).
"""

import hashlib
import json
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, RowMapping

from app.core import context
from app.core.ids import new_id

from . import repo

GENESIS = "0" * 64
MAX_DETAIL_BYTES = 2000
MAX_DETAIL_VALUE = 200
# Never write these into the log, even by mistake: a key containing any of
# these words is refused (a developer error, caught in tests).
_FORBIDDEN_KEY_WORDS = ("password", "token", "secret")

_HASHED_FIELDS = (
    "tenant_id",
    "seq",
    "at",
    "actor_user_id",
    "actor_label",
    "action",
    "object_type",
    "object_id",
    "ip",
    "user_agent",
    "request_id",
    "detail",
)


class AuditError(Exception):
    pass


def _detail_json(detail: dict[str, Any] | None) -> str:
    detail = detail or {}
    for key, value in detail.items():
        if any(word in key.lower() for word in _FORBIDDEN_KEY_WORDS):
            raise AuditError(f"audit detail key {key!r} could hold a secret")
        if value is not None and not isinstance(value, bool | int | float | str):
            raise AuditError(f"audit detail {key!r} must be a plain value")
        if isinstance(value, str) and len(value) > MAX_DETAIL_VALUE:
            raise AuditError(f"audit detail {key!r} is too long")
    text = json.dumps(detail, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    if len(text) > MAX_DETAIL_BYTES:
        raise AuditError("audit detail is too large")
    return text


def compute_hash(prev_hash: str, fields: dict[str, Any]) -> str:
    body = {name: fields[name] for name in _HASHED_FIELDS}
    # Added later (migration 0006): hashed only when set, so every event written
    # before it existed keeps the hash it was written with.
    if fields.get("site_id") is not None:
        body["site_id"] = fields["site_id"]
    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode()).hexdigest()


def record(
    conn: Connection,
    tenant_id: str,
    action: str,
    *,
    actor_user_id: str | None = None,
    actor_label: str | None = None,
    object_type: str | None = None,
    object_id: str | None = None,
    site_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> int:
    """Adds an event to the tenant's chain; returns its sequence number. No commit."""
    info = context.current()
    if actor_label is None and actor_user_id is None:
        # Nobody identified: the operator at the server's own terminal, or a
        # caller who isn't signed in.
        actor_label = "operator" if not context.in_request() else "anonymous"
    detail_json = _detail_json(detail)
    seq, prev_hash = repo.next_slot(conn, tenant_id, GENESIS)
    fields: dict[str, Any] = {
        "tenant_id": tenant_id,
        "seq": seq,
        "at": datetime.now(UTC).isoformat(),
        "actor_user_id": actor_user_id,
        "actor_label": actor_label,
        "action": action,
        "object_type": object_type,
        "object_id": object_id,
        "site_id": site_id,
        "ip": info.ip,
        "user_agent": info.user_agent,
        "request_id": info.request_id,
        "detail": detail_json,
    }
    event_hash = compute_hash(prev_hash, fields)
    repo.insert_event(conn, {"id": new_id(), **fields, "prev_hash": prev_hash, "hash": event_hash})
    repo.set_head_hash(conn, tenant_id, event_hash)
    return seq


@dataclass(frozen=True)
class Page:
    items: list[RowMapping]
    next_cursor: int | None


def list_events(
    conn: Connection,
    tenant_id: str,
    *,
    limit: int,
    cursor: int | None = None,
    action_prefix: str | None = None,
    actor_user_id: str | None = None,
    object_id: str | None = None,
    site_ids: Collection[str] | None = None,
) -> Page:
    rows = repo.list_events(
        conn,
        tenant_id,
        before_seq=cursor,
        limit=limit,
        action_prefix=action_prefix,
        actor_user_id=actor_user_id,
        object_id=object_id,
        site_ids=site_ids,
    )
    more = len(rows) > limit
    items = rows[:limit]
    return Page(items, int(items[-1]["seq"]) if more and items else None)


@dataclass(frozen=True)
class Verification:
    valid: bool
    events: int
    head_seq: int
    head_hash: str
    problem_seq: int | None = None
    problem: str | None = None


def verify(conn: Connection, tenant_id: str) -> Verification:
    """Recomputes the whole chain and compares it with the stored head."""
    head = repo.head(conn, tenant_id)
    head_seq = int(head["seq"]) if head else 0
    head_hash = str(head["last_hash"]) if head else GENESIS

    prev_hash = GENESIS
    expected = 1
    for row in repo.chain(conn, tenant_id):
        seq = int(row["seq"])
        if seq != expected:
            return Verification(
                False, expected - 1, head_seq, head_hash, expected, "an event is missing here"
            )
        if row["prev_hash"] != prev_hash:
            return Verification(
                False,
                expected - 1,
                head_seq,
                head_hash,
                seq,
                "the link to the previous event is broken",
            )
        if compute_hash(prev_hash, dict(row)) != row["hash"]:
            return Verification(
                False,
                expected - 1,
                head_seq,
                head_hash,
                seq,
                "this event was changed after it was written",
            )
        prev_hash = str(row["hash"])
        expected += 1

    total = expected - 1
    if head_seq != total or head_hash != prev_hash:
        return Verification(
            False,
            total,
            head_seq,
            head_hash,
            total + 1,
            "events are missing from the end, or the stored head was changed",
        )
    return Verification(True, total, head_seq, head_hash)


def head(conn: Connection, tenant_id: str) -> tuple[int, str]:
    """(newest sequence number, its hash): the value to keep a copy of elsewhere."""
    row = repo.head(conn, tenant_id)
    return (int(row["seq"]), str(row["last_hash"])) if row else (0, GENESIS)
