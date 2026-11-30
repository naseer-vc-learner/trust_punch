"""SQL for sessions (SQLAlchemy Core, portable to PostgreSQL)."""

from typing import Any

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from .models import mfa_challenges as challenges
from .models import sessions


def insert(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(sessions).values(**values))


def by_access_hash(conn: Connection, access_hash: str) -> RowMapping | None:
    return (
        conn.execute(sa.select(sessions).where(sessions.c.access_hash == access_hash))
        .mappings()
        .first()
    )


def by_refresh_hash(conn: Connection, refresh_hash: str) -> RowMapping | None:
    return (
        conn.execute(sa.select(sessions).where(sessions.c.refresh_hash == refresh_hash))
        .mappings()
        .first()
    )


def revoke_if_live(conn: Connection, session_id: str, reason: str, now: str) -> bool:
    """Revokes one session unless something else already did; True if this call did.
    Used for rotation: of two refreshes racing with one token, only one wins."""
    result = conn.execute(
        sa.update(sessions)
        .where(sessions.c.id == session_id, sessions.c.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason)
    )
    return result.rowcount == 1


def revoke_family(conn: Connection, family_id: str, reason: str, now: str) -> None:
    conn.execute(
        sa.update(sessions)
        .where(sessions.c.family_id == family_id, sessions.c.revoked_at.is_(None))
        .values(revoked_at=now, revoked_reason=reason)
    )


def revoke_user(
    conn: Connection, user_id: str, reason: str, now: str, keep_family: str | None = None
) -> None:
    query = sa.update(sessions).where(
        sessions.c.user_id == user_id, sessions.c.revoked_at.is_(None)
    )
    if keep_family is not None:
        query = query.where(sessions.c.family_id != keep_family)
    conn.execute(query.values(revoked_at=now, revoked_reason=reason))


def set_mfa_verified(conn: Connection, session_id: str, now: str) -> None:
    conn.execute(sa.update(sessions).where(sessions.c.id == session_id).values(mfa_verified_at=now))


def live_sessions(conn: Connection, user_id: str, now: str) -> list[RowMapping]:
    """The person's sessions still usable: one row per sign-in (family), newest first."""
    return list(
        conn.execute(
            sa.select(sessions)
            .where(
                sessions.c.user_id == user_id,
                sessions.c.revoked_at.is_(None),
                sessions.c.refresh_expires_at > now,
            )
            .order_by(sessions.c.created_at.desc())
        ).mappings()
    )


# ---- two-factor challenges


def insert_challenge(conn: Connection, values: dict[str, Any]) -> None:
    conn.execute(sa.insert(challenges).values(**values))


def challenge_by_hash(conn: Connection, token_hash: str) -> RowMapping | None:
    return (
        conn.execute(sa.select(challenges).where(challenges.c.token_hash == token_hash))
        .mappings()
        .first()
    )


def take_attempt(conn: Connection, challenge_id: str, max_attempts: int) -> bool:
    """Counts one try; False once the challenge has used them all or is spent."""
    result = conn.execute(
        sa.update(challenges)
        .where(
            challenges.c.id == challenge_id,
            challenges.c.used_at.is_(None),
            challenges.c.attempts < max_attempts,
        )
        .values(attempts=challenges.c.attempts + 1)
    )
    return result.rowcount == 1


def use_challenge(conn: Connection, challenge_id: str, now: str) -> bool:
    """Marks it spent; False if something else already did (single use)."""
    result = conn.execute(
        sa.update(challenges)
        .where(challenges.c.id == challenge_id, challenges.c.used_at.is_(None))
        .values(used_at=now)
    )
    return result.rowcount == 1
