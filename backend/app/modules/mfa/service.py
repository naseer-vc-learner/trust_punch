"""Two-factor authentication: authenticator-app codes and recovery codes.

TOTP follows RFC 6238 as every authenticator app expects: 6 digits, 30-second
steps, HMAC-SHA1. The server accepts the current step and one either side (a
phone clock a little off), and never accepts the same step twice, so a code
seen over a shoulder or in a log can't be replayed.

Guessing is slowed twice: 5 wrong codes in a row lock the person's two-factor
checks for 15 minutes, and that counter is *not* reset by a correct password
(or an attacker who knows the password would get five guesses per login,
forever). Only a correct code clears it.

Who must enrol: holders of MFA_REQUIRED_ROLES (Admin L1/L2). Until they have,
`setup_required()` is true and permission-protected routes refuse them.

Recovery codes: 10 single-use codes shown once, for a lost phone. Stored only
as keyed hashes. Using one counts as a sign-in; the person is told how many
remain.

Callers own the transaction except where a failure must be remembered
(verify), which commits.
"""

import hmac
import re
import secrets
import time
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pyotp
from sqlalchemy import Connection, RowMapping

from app.core import crypto
from app.core.config import get_settings
from app.modules.audit import service as audit
from app.modules.users import service as users
from app.rbac.permissions import MFA_REQUIRED_ROLES
from app.rbac.policy import Actor, holds_any_role

from . import repo

INTERVAL_S = 30
MAX_FAILED = 5
LOCKOUT = timedelta(minutes=15)
STEP_UP_WINDOW = timedelta(minutes=10)
RECOVERY_CODE_COUNT = 10

# No 0/O or 1/I: codes get read aloud and copied by hand.
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_TOTP_CODE = re.compile(r"^\d{6}$")


class MfaError(Exception):
    pass


class NotEnrolled(MfaError):
    pass


class AlreadyEnrolled(MfaError):
    pass


class NoPendingSetup(MfaError):
    pass


class BadCode(MfaError):
    pass


class LockedOut(MfaError):
    pass


class BadPassword(MfaError):
    pass


class RequiredForRole(MfaError):
    pass


@dataclass(frozen=True)
class Setup:
    secret: str
    uri: str
    issuer: str
    account: str


@dataclass(frozen=True)
class Status:
    enabled: bool
    recovery_codes_left: int


def now_ts() -> float:
    """Wall-clock seconds. A function so tests can move time."""
    return time.time()


def _now_iso() -> str:
    return datetime.fromtimestamp(now_ts(), UTC).isoformat()


# ----------------------------------------------------------------- state


def is_enabled(conn: Connection, user_id: str) -> bool:
    row = repo.get(conn, user_id)
    return row is not None and row["confirmed_at"] is not None


def status(conn: Connection, user_id: str) -> Status:
    return Status(is_enabled(conn, user_id), repo.recovery_left(conn, user_id))


def setup_required(conn: Connection, user_id: str, actor: Actor) -> bool:
    """True for a holder of a role that needs two-factor who hasn't enrolled yet."""
    return holds_any_role(actor, MFA_REQUIRED_ROLES) and not is_enabled(conn, user_id)


def is_fresh(verified_at: str | None) -> bool:
    """Whether a session confirmed with a code recently enough for a sensitive action."""
    if not verified_at:
        return False
    return datetime.now(UTC) - datetime.fromisoformat(verified_at) <= STEP_UP_WINDOW


# ----------------------------------------------------------------- codes


def _secret(row: RowMapping, user_id: str, tenant_id: str) -> str:
    return crypto.decrypt("totp", tenant_id, row["secret_enc"], aad=user_id.encode()).decode()


def _match_step(secret: str, code: str, ts: float) -> int | None:
    """The time step [code] belongs to (this one or a neighbour), or None."""
    totp = pyotp.TOTP(secret, interval=INTERVAL_S)
    counter = int(ts // INTERVAL_S)
    matched: int | None = None
    for step in (counter - 1, counter, counter + 1):  # always all three: same work either way
        if hmac.compare_digest(totp.generate_otp(step), code):
            matched = step
    return matched


def _normalise_recovery(code: str) -> str:
    return "".join(ch for ch in code.upper() if ch.isalnum())


def _recovery_mac(tenant_id: str, code: str) -> str:
    return crypto.mac("recovery", tenant_id, _normalise_recovery(code))


def _new_recovery_codes() -> list[str]:
    def one() -> str:
        raw = "".join(secrets.choice(_ALPHABET) for _ in range(12))
        return f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"

    return [one() for _ in range(RECOVERY_CODE_COUNT)]


def _store_new_recovery_codes(conn: Connection, user_id: str, tenant_id: str) -> list[str]:
    codes = _new_recovery_codes()
    repo.replace_recovery(
        conn, user_id, tenant_id, [_recovery_mac(tenant_id, c) for c in codes], _now_iso()
    )
    return codes


# ------------------------------------------------------------- enrolment


def begin_setup(conn: Connection, user_id: str, tenant_id: str, username: str) -> Setup:
    """A fresh secret for the person's authenticator app. Starting again replaces it."""
    if is_enabled(conn, user_id):
        raise AlreadyEnrolled()
    secret = pyotp.random_base32()
    sealed = crypto.encrypt("totp", tenant_id, secret.encode(), aad=user_id.encode())
    repo.replace_pending(conn, user_id, tenant_id, sealed, _now_iso())
    conn.commit()
    issuer = get_settings().mfa_issuer
    uri = pyotp.TOTP(secret, interval=INTERVAL_S).provisioning_uri(
        name=username, issuer_name=issuer
    )
    return Setup(secret=secret, uri=uri, issuer=issuer, account=username)


def confirm_setup(
    conn: Connection,
    user_id: str,
    tenant_id: str,
    code: str,
    username: str | None = None,
    *,
    by_operator: bool = False,
) -> list[str]:
    """Turns two-factor on once a code from the app proves it works.
    Returns the recovery codes, shown this one time. `by_operator`: the
    operator set it up for the person at the server's terminal, which the
    audit log records as the operator's action, not the person's."""
    row = repo.get(conn, user_id)
    if row is None:
        raise NoPendingSetup()
    if row["confirmed_at"] is not None:
        raise AlreadyEnrolled()
    code = code.strip()
    step = (
        _match_step(_secret(row, user_id, tenant_id), code, now_ts())
        if _TOTP_CODE.match(code)
        else None
    )
    if step is None:
        raise BadCode()
    repo.confirm(conn, user_id, step, _now_iso())
    codes = _store_new_recovery_codes(conn, user_id, tenant_id)
    who = (
        {"actor_user_id": None, "actor_label": "operator"}
        if by_operator
        else {"actor_user_id": user_id, "actor_label": username}
    )
    audit.record(
        conn,
        tenant_id,
        "mfa.enrolled",
        **who,
        object_type="user",
        object_id=user_id,
        detail={"by": "operator"} if by_operator else None,
    )
    conn.commit()
    return codes


# ---------------------------------------------------------- verification


def verify(
    conn: Connection, user_id: str, tenant_id: str, code: str, username: str | None = None
) -> str:
    """Checks a TOTP or recovery code; returns "totp" or "recovery".

    Raises NotEnrolled, LockedOut or BadCode. Commits either way: a wrong
    code must still count, and a right one must still be spent.
    """
    row = repo.get(conn, user_id)
    if row is None or row["confirmed_at"] is None:
        raise NotEnrolled()
    now = _now_iso()
    if row["locked_until"] and row["locked_until"] > now:
        raise LockedOut()

    code = code.strip()
    if _TOTP_CODE.match(code):
        method = "totp"
        step = _match_step(_secret(row, user_id, tenant_id), code, now_ts())
        ok = step is not None and repo.accept_step(conn, user_id, step, now)
    else:
        method = "recovery"
        ok = repo.use_recovery(conn, user_id, _recovery_mac(tenant_id, code), now)
        if ok:
            repo.clear_failures(conn, user_id, now)
            left = repo.recovery_left(conn, user_id)
            audit.record(
                conn,
                tenant_id,
                "mfa.recovery_code_used",
                actor_user_id=user_id,
                actor_label=username,
                object_type="user",
                object_id=user_id,
                detail={"codes_left": left},
            )

    if not ok:
        lock_until = (datetime.fromtimestamp(now_ts(), UTC) + LOCKOUT).isoformat()
        repo.record_failure(conn, user_id, MAX_FAILED, lock_until, now)
        conn.commit()
        raise BadCode()
    conn.commit()
    return method


def disable(conn: Connection, user: RowMapping, actor: Actor, password: str, code: str) -> None:
    """Turns two-factor off. Needs the password and a code, and is refused for
    roles that must have it."""
    if holds_any_role(actor, MFA_REQUIRED_ROLES):
        raise RequiredForRole()
    check = users.check_password(conn, user, password)
    conn.commit()
    if not check.ok:
        raise BadPassword()
    verify(conn, user["id"], user["tenant_id"], code, user["username"])
    repo.delete_all(conn, user["id"])
    audit.record(
        conn,
        user["tenant_id"],
        "mfa.disabled",
        actor_user_id=user["id"],
        actor_label=user["username"],
        object_type="user",
        object_id=user["id"],
    )
    conn.commit()


def regenerate_recovery_codes(
    conn: Connection, user_id: str, tenant_id: str, code: str, username: str | None = None
) -> list[str]:
    """New recovery codes (the old ones stop working). Needs a current app code,
    not a recovery code."""
    if not _TOTP_CODE.match(code.strip()):
        raise BadCode()
    verify(conn, user_id, tenant_id, code, username)
    codes = _store_new_recovery_codes(conn, user_id, tenant_id)
    audit.record(
        conn,
        tenant_id,
        "mfa.recovery_codes_regenerated",
        actor_user_id=user_id,
        actor_label=username,
        object_type="user",
        object_id=user_id,
    )
    conn.commit()
    return codes


def reset(conn: Connection, user_id: str, tenant_id: str, actor_label: str) -> None:
    """Operator recovery for someone who lost their phone and recovery codes:
    removes the enrolment so they enrol again at next sign-in."""
    repo.delete_all(conn, user_id)
    audit.record(
        conn, tenant_id, "mfa.reset", actor_label=actor_label, object_type="user", object_id=user_id
    )
    conn.commit()
