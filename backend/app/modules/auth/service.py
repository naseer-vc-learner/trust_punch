"""Sessions: signing in, refreshing, signing out, and checking access tokens.

- Access token: 15 minutes. Sent as ``Authorization: Bearer tp_at_...``.
- Refresh token: 30 days, single use. Refreshing revokes the session row
  ("rotated") and issues a new pair in the same family. If a rotated refresh
  token comes back, someone kept a copy: the whole family is revoked.
- Wrong passwords: the account locks after 5 in a row (users.service); one
  client address may fail 20 times in 15 minutes, across all usernames.
- Unknown usernames, wrong passwords and locked accounts all answer the same
  way and take the same time, so usernames cannot be probed.
- Two-factor: if the person has enrolled, a correct password does not sign
  them in. It returns a 5-minute, single-use challenge token (5 tries); the
  app trades it plus a code for the real tokens. A session remembers when it
  last passed a code, which is what "confirm again for a sensitive action"
  (step-up) checks. See app.modules.mfa.
- Every sign-in, failure, sign-out and password change is written to the
  audit log in the same transaction as the change itself.
"""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import Connection, RowMapping

from app.core import context, security
from app.core.ids import new_id
from app.core.ratelimit import FailureLimiter
from app.modules.audit import service as audit
from app.modules.mfa import service as mfa
from app.modules.roles import service as roles
from app.modules.tenancy import service as tenants
from app.modules.users import service as users

from . import repo

ACCESS_LIFETIME = timedelta(minutes=15)
REFRESH_LIFETIME = timedelta(days=30)
CHALLENGE_LIFETIME = timedelta(minutes=5)
MAX_CHALLENGE_ATTEMPTS = 5

ip_limiter = FailureLimiter(max_failures=20, window_s=15 * 60)


class AuthError(Exception):
    pass


class BadCredentials(AuthError):
    pass


class TooManyAttempts(AuthError):
    pass


class InvalidToken(AuthError):
    pass


class InvalidChallenge(AuthError):
    """The two-factor challenge is unknown, spent, expired or out of tries."""


class SessionNotFound(AuthError):
    pass


@dataclass(frozen=True)
class Tokens:
    access_token: str
    access_expires_at: str
    refresh_token: str
    refresh_expires_at: str


@dataclass(frozen=True)
class Principal:
    """The signed-in person behind a request."""

    user_id: str
    tenant_id: str
    username: str
    display_name: str
    session_id: str
    family_id: str
    mfa_verified_at: str | None = None


@dataclass(frozen=True)
class LoginResult:
    """Either signed in (tokens + principal), or a code is still needed (mfa_token)."""

    tokens: Tokens | None = None
    principal: Principal | None = None
    mfa_token: str | None = None
    # Signed in, but this role must set up two-factor before it can do anything.
    mfa_setup_required: bool = False


@dataclass(frozen=True)
class SessionInfo:
    id: str  # the sign-in (family) id: stable across refreshes
    started_at: str
    last_active_at: str
    ip: str | None
    user_agent: str | None
    mfa_verified_at: str | None
    current: bool


def _now() -> datetime:
    return datetime.now(UTC)


def check_not_blocked(client: str) -> None:
    if ip_limiter.blocked(client):
        raise TooManyAttempts()


def note_failure(client: str) -> None:
    ip_limiter.failed(client)


def _principal(
    user: RowMapping, session_id: str, family_id: str, mfa_verified_at: str | None
) -> Principal:
    return Principal(
        user_id=user["id"],
        tenant_id=user["tenant_id"],
        username=user["username"],
        display_name=user["display_name"],
        session_id=session_id,
        family_id=family_id,
        mfa_verified_at=mfa_verified_at,
    )


def _issue(
    conn: Connection,
    user_id: str,
    tenant_id: str,
    family_id: str,
    *,
    mfa_verified_at: str | None,
    started_at: str,
) -> tuple[Tokens, str]:
    """A new token pair in [family_id]; returns it with the new session's id."""
    now = _now()
    info = context.current()
    session_id = new_id()
    access = security.new_token(security.ACCESS_PREFIX)
    refresh = security.new_token(security.REFRESH_PREFIX)
    tokens = Tokens(
        access_token=access,
        access_expires_at=(now + ACCESS_LIFETIME).isoformat(),
        refresh_token=refresh,
        refresh_expires_at=(now + REFRESH_LIFETIME).isoformat(),
    )
    repo.insert(
        conn,
        {
            "id": session_id,
            "tenant_id": tenant_id,
            "user_id": user_id,
            "family_id": family_id,
            "access_hash": security.token_hash(access),
            "access_expires_at": tokens.access_expires_at,
            "refresh_hash": security.token_hash(refresh),
            "refresh_expires_at": tokens.refresh_expires_at,
            "created_at": now.isoformat(),
            "ip": info.ip,
            "user_agent": info.user_agent,
            "mfa_verified_at": mfa_verified_at,
            "family_started_at": started_at,
        },
    )
    return tokens, session_id


def _sign_in(
    conn: Connection, user: RowMapping, mfa_method: str | None, setup_required: bool
) -> LoginResult:
    """Issues the first token pair of a new sign-in and audits it. Commits."""
    family = new_id()
    now = _now().isoformat()
    verified = now if mfa_method else None
    tokens, session_id = _issue(
        conn, user["id"], user["tenant_id"], family, mfa_verified_at=verified, started_at=now
    )
    audit.record(
        conn,
        user["tenant_id"],
        "auth.login.succeeded",
        actor_user_id=user["id"],
        actor_label=user["username"],
        object_type="user",
        object_id=user["id"],
        detail={"mfa": mfa_method or ("setup_required" if setup_required else "none")},
    )
    conn.commit()
    return LoginResult(
        tokens=tokens,
        principal=_principal(user, session_id, family, verified),
        mfa_setup_required=setup_required,
    )


def login(
    conn: Connection, tenant_id: str, username: str, password: str, client: str
) -> LoginResult:
    check_not_blocked(client)
    user = users.find(conn, tenant_id, username)
    if user is None:
        security.spend_password_time(password)
        ip_limiter.failed(client)
        # Only for a real company: a made-up tenant id must not make us write rows.
        if tenants.exists(conn, tenant_id):
            audit.record(
                conn,
                tenant_id,
                "auth.login.failed",
                actor_label="anonymous",
                detail={"reason": "unknown_user"},
            )
            conn.commit()
        raise BadCredentials()

    check = users.check_password(conn, user, password)
    if not check.ok:
        if user["status"] != "active":
            reason = "disabled"
        else:
            reason = "locked" if check.locked else "bad_password"
        audit.record(
            conn,
            tenant_id,
            "auth.login.failed",
            actor_user_id=user["id"],
            actor_label=user["username"],
            object_type="user",
            object_id=user["id"],
            detail={"reason": reason},
        )
        conn.commit()  # keeps the failure count too
        ip_limiter.failed(client)
        raise BadCredentials()
    conn.commit()

    if mfa.is_enabled(conn, user["id"]):
        challenge = security.new_token(security.MFA_CHALLENGE_PREFIX)
        now = _now()
        repo.insert_challenge(
            conn,
            {
                "id": new_id(),
                "tenant_id": user["tenant_id"],
                "user_id": user["id"],
                "token_hash": security.token_hash(challenge),
                "expires_at": (now + CHALLENGE_LIFETIME).isoformat(),
                "created_at": now.isoformat(),
            },
        )
        audit.record(
            conn,
            user["tenant_id"],
            "auth.login.mfa_required",
            actor_user_id=user["id"],
            actor_label=user["username"],
            object_type="user",
            object_id=user["id"],
        )
        conn.commit()
        return LoginResult(mfa_token=challenge)

    actor = roles.actor_for(conn, user["id"], user["tenant_id"])
    return _sign_in(conn, user, None, mfa.setup_required(conn, user["id"], actor))


def verify_challenge(conn: Connection, mfa_token: str, code: str, client: str) -> LoginResult:
    """Finishes a sign-in that needed a code (an app code or a recovery code)."""
    check_not_blocked(client)
    row = (
        repo.challenge_by_hash(conn, security.token_hash(mfa_token))
        if mfa_token.startswith(security.MFA_CHALLENGE_PREFIX)
        else None
    )
    now = _now().isoformat()
    if row is None or row["used_at"] is not None or row["expires_at"] <= now:
        ip_limiter.failed(client)
        raise InvalidChallenge()
    if not repo.take_attempt(conn, row["id"], MAX_CHALLENGE_ATTEMPTS):
        conn.commit()
        raise InvalidChallenge()
    conn.commit()  # the attempt counts even if what follows fails

    user = users.get(conn, row["user_id"])
    if user is None or user["status"] != "active":
        raise InvalidChallenge()
    try:
        method = mfa.verify(conn, user["id"], user["tenant_id"], code, user["username"])
    except mfa.NotEnrolled:
        raise InvalidChallenge() from None
    except (mfa.BadCode, mfa.LockedOut) as e:
        audit.record(
            conn,
            user["tenant_id"],
            "auth.mfa.failed",
            actor_user_id=user["id"],
            actor_label=user["username"],
            object_type="user",
            object_id=user["id"],
            detail={"purpose": "login", "locked": isinstance(e, mfa.LockedOut)},
        )
        conn.commit()
        ip_limiter.failed(client)
        raise
    if not repo.use_challenge(conn, row["id"], now):
        raise InvalidChallenge()
    return _sign_in(conn, user, method, setup_required=False)


def step_up(conn: Connection, principal: Principal, code: str, client: str) -> None:
    """Confirms this session with a code, for sensitive actions."""
    check_not_blocked(client)
    try:
        method = mfa.verify(conn, principal.user_id, principal.tenant_id, code, principal.username)
    except (mfa.BadCode, mfa.LockedOut) as e:
        audit.record(
            conn,
            principal.tenant_id,
            "auth.mfa.failed",
            actor_user_id=principal.user_id,
            actor_label=principal.username,
            object_type="user",
            object_id=principal.user_id,
            detail={"purpose": "step_up", "locked": isinstance(e, mfa.LockedOut)},
        )
        conn.commit()
        ip_limiter.failed(client)
        raise
    repo.set_mfa_verified(conn, principal.session_id, _now().isoformat())
    audit.record(
        conn,
        principal.tenant_id,
        "auth.mfa.step_up",
        actor_user_id=principal.user_id,
        actor_label=principal.username,
        object_type="user",
        object_id=principal.user_id,
        detail={"method": method},
    )
    conn.commit()


def mark_mfa_verified(conn: Connection, principal: Principal) -> None:
    """After enrolling: this session has just proved its code works."""
    repo.set_mfa_verified(conn, principal.session_id, _now().isoformat())
    conn.commit()


def refresh(conn: Connection, refresh_token: str) -> Tokens:
    if not refresh_token.startswith(security.REFRESH_PREFIX):
        raise InvalidToken()
    row = repo.by_refresh_hash(conn, security.token_hash(refresh_token))
    if row is None:
        raise InvalidToken()
    now = _now().isoformat()
    if row["revoked_at"] is not None:
        if row["revoked_reason"] == "rotated":
            _reuse_detected(conn, row, now)
        raise InvalidToken()
    if row["refresh_expires_at"] <= now:
        raise InvalidToken()
    user = users.get(conn, row["user_id"])
    if user is None or user["status"] != "active":
        repo.revoke_family(conn, row["family_id"], "user_disabled", now)
        conn.commit()
        raise InvalidToken()
    if not repo.revoke_if_live(conn, row["id"], "rotated", now):
        # Another request rotated it a moment ago with the same token.
        _reuse_detected(conn, row, now)
        raise InvalidToken()
    tokens, _ = _issue(
        conn,
        user["id"],
        user["tenant_id"],
        row["family_id"],
        mfa_verified_at=row["mfa_verified_at"],  # the family keeps its two-factor state
        started_at=row["family_started_at"] or row["created_at"],
    )
    conn.commit()
    return tokens


def _reuse_detected(conn: Connection, row: RowMapping, now: str) -> None:
    """A spent refresh token came back: a copy exists. End the family."""
    repo.revoke_family(conn, row["family_id"], "reuse_detected", now)
    audit.record(
        conn,
        row["tenant_id"],
        "auth.refresh.reuse_detected",
        actor_user_id=row["user_id"],
        object_type="user",
        object_id=row["user_id"],
        detail={"family": row["family_id"]},
    )
    conn.commit()


def authenticate(conn: Connection, authorization: str | None) -> Principal:
    """The signed-in user behind an ``Authorization: Bearer tp_at_...`` header."""
    if not authorization or not authorization.startswith("Bearer "):
        raise InvalidToken()
    token = authorization.removeprefix("Bearer ").strip()
    if not token.startswith(security.ACCESS_PREFIX):
        raise InvalidToken()
    row = repo.by_access_hash(conn, security.token_hash(token))
    if row is None or row["revoked_at"] is not None:
        raise InvalidToken()
    if row["access_expires_at"] <= _now().isoformat():
        raise InvalidToken()
    user = users.get(conn, row["user_id"])
    if user is None or user["status"] != "active":
        raise InvalidToken()
    return _principal(user, row["id"], row["family_id"], row["mfa_verified_at"])


def logout(conn: Connection, principal: Principal, everywhere: bool) -> None:
    now = _now().isoformat()
    if everywhere:
        repo.revoke_user(conn, principal.user_id, "logout_all", now)
    else:
        repo.revoke_family(conn, principal.family_id, "logout", now)
    audit.record(
        conn,
        principal.tenant_id,
        "auth.logout_all" if everywhere else "auth.logout",
        actor_user_id=principal.user_id,
        actor_label=principal.username,
        object_type="user",
        object_id=principal.user_id,
    )
    conn.commit()


def change_password(
    conn: Connection, principal: Principal, current: str, new: str, client: str
) -> None:
    """Needs the current password. Signs out every other session."""
    check_not_blocked(client)
    user = users.get(conn, principal.user_id)
    if user is None:
        raise InvalidToken()
    check = users.check_password(conn, user, current)
    if not check.ok:
        audit.record(
            conn,
            principal.tenant_id,
            "auth.password.change_failed",
            actor_user_id=principal.user_id,
            actor_label=principal.username,
            object_type="user",
            object_id=principal.user_id,
        )
        conn.commit()
        ip_limiter.failed(client)
        raise BadCredentials()
    conn.commit()
    user = users.get(conn, principal.user_id)
    if user is None:
        raise InvalidToken()
    users.change_password(conn, user, new)  # raises WeakPassword
    repo.revoke_user(
        conn,
        principal.user_id,
        "password_changed",
        _now().isoformat(),
        keep_family=principal.family_id,
    )
    audit.record(
        conn,
        principal.tenant_id,
        "auth.password.changed",
        actor_user_id=principal.user_id,
        actor_label=principal.username,
        object_type="user",
        object_id=principal.user_id,
    )
    conn.commit()


# ---------------------------------------------------------------- sessions


def list_sessions(conn: Connection, principal: Principal) -> list[SessionInfo]:
    """Where this person is signed in: one entry per sign-in, newest first."""
    now = _now().isoformat()
    return [
        SessionInfo(
            id=r["family_id"],
            started_at=r["family_started_at"] or r["created_at"],
            last_active_at=r["created_at"],
            ip=r["ip"],
            user_agent=r["user_agent"],
            mfa_verified_at=r["mfa_verified_at"],
            current=r["family_id"] == principal.family_id,
        )
        for r in repo.live_sessions(conn, principal.user_id, now)
    ]


def revoke_session(conn: Connection, principal: Principal, family_id: str) -> None:
    """Signs one of the person's own sign-ins out."""
    now = _now().isoformat()
    if not any(s.id == family_id for s in list_sessions(conn, principal)):
        raise SessionNotFound()
    repo.revoke_family(conn, family_id, "session_revoked", now)
    audit.record(
        conn,
        principal.tenant_id,
        "auth.session.revoked",
        actor_user_id=principal.user_id,
        actor_label=principal.username,
        object_type="user",
        object_id=principal.user_id,
        detail={"family": family_id, "current": family_id == principal.family_id},
    )
    conn.commit()


def end_all_sessions(conn: Connection, user_id: str, reason: str) -> None:
    """Signs a person out everywhere (operator tools). The caller audits the why."""
    repo.revoke_user(conn, user_id, reason, _now().isoformat())
    conn.commit()
