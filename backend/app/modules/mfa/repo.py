"""SQL for two-factor enrolment (SQLAlchemy Core, portable to PostgreSQL)."""

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from app.core.ids import new_id

from .models import mfa_recovery_codes as codes
from .models import user_mfa as mfa


def get(conn: Connection, user_id: str) -> RowMapping | None:
    return conn.execute(sa.select(mfa).where(mfa.c.user_id == user_id)).mappings().first()


def replace_pending(
    conn: Connection, user_id: str, tenant_id: str, secret_enc: str, now: str
) -> None:
    """Starts (or restarts) enrolment: any earlier unconfirmed secret is dropped."""
    conn.execute(sa.delete(mfa).where(mfa.c.user_id == user_id, mfa.c.confirmed_at.is_(None)))
    conn.execute(
        sa.insert(mfa).values(
            user_id=user_id,
            tenant_id=tenant_id,
            secret_enc=secret_enc,
            created_at=now,
            updated_at=now,
        )
    )


def confirm(conn: Connection, user_id: str, step: int, now: str) -> None:
    conn.execute(
        sa.update(mfa)
        .where(mfa.c.user_id == user_id)
        .values(confirmed_at=now, last_step=step, failed_attempts=0, updated_at=now)
    )


def accept_step(conn: Connection, user_id: str, step: int, now: str) -> bool:
    """Records [step] as used and clears the failure count. False if that step
    (or a later one) was already used: of two requests racing with one code,
    only one wins."""
    result = conn.execute(
        sa.update(mfa)
        .where(mfa.c.user_id == user_id, mfa.c.last_step < step)
        .values(last_step=step, failed_attempts=0, locked_until=None, updated_at=now)
    )
    return result.rowcount == 1


def record_failure(
    conn: Connection, user_id: str, max_failures: int, lock_until: str, now: str
) -> None:
    """One more wrong code; the database itself decides whether this one locks."""
    conn.execute(
        sa.update(mfa)
        .where(mfa.c.user_id == user_id)
        .values(
            failed_attempts=mfa.c.failed_attempts + 1,
            locked_until=sa.case(
                (mfa.c.failed_attempts + 1 >= max_failures, lock_until),
                else_=mfa.c.locked_until,
            ),
            updated_at=now,
        )
    )


def clear_failures(conn: Connection, user_id: str, now: str) -> None:
    conn.execute(
        sa.update(mfa)
        .where(mfa.c.user_id == user_id)
        .values(failed_attempts=0, locked_until=None, updated_at=now)
    )


def delete_all(conn: Connection, user_id: str) -> None:
    conn.execute(sa.delete(codes).where(codes.c.user_id == user_id))
    conn.execute(sa.delete(mfa).where(mfa.c.user_id == user_id))


def replace_recovery(
    conn: Connection, user_id: str, tenant_id: str, macs: list[str], now: str
) -> None:
    conn.execute(sa.delete(codes).where(codes.c.user_id == user_id))
    conn.execute(
        sa.insert(codes),
        [
            {
                "id": new_id(),
                "tenant_id": tenant_id,
                "user_id": user_id,
                "code_mac": m,
                "created_at": now,
            }
            for m in macs
        ],
    )


def use_recovery(conn: Connection, user_id: str, code_mac: str, now: str) -> bool:
    result = conn.execute(
        sa.update(codes)
        .where(codes.c.user_id == user_id, codes.c.code_mac == code_mac, codes.c.used_at.is_(None))
        .values(used_at=now)
    )
    return result.rowcount == 1


def recovery_left(conn: Connection, user_id: str) -> int:
    return conn.execute(
        sa.select(sa.func.count())
        .select_from(codes)
        .where(codes.c.user_id == user_id, codes.c.used_at.is_(None))
    ).scalar_one()
