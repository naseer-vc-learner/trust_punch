"""HTTP for signing in and out, refreshing, and the signed-in user.

POST   /v1/auth/login        username + password -> tokens, or a two-factor challenge
POST   /v1/auth/mfa/verify   challenge + code -> tokens
POST   /v1/auth/mfa/step-up  confirm this session with a code (for sensitive actions)
POST   /v1/auth/refresh      refresh token -> new tokens (the old one is spent)
POST   /v1/auth/logout       end this session (?everywhere=true: all of them)
GET    /v1/me                who am I, my roles, the permission codes I hold
PATCH  /v1/me                change my phone number (only that)
POST   /v1/me/password       change password (needs the current one)
GET    /v1/me/sessions       where I'm signed in
DELETE /v1/me/sessions/{id}  sign one of those out
"""

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, Response
from pydantic import BaseModel, Field

from app.core.access import public
from app.core.config import DEFAULT_TENANT_ID
from app.core.db import Conn
from app.core.errors import ApiError
from app.core.schemas import Phone, Strict
from app.modules.audit import service as audit
from app.modules.employees import service as employees
from app.modules.mfa import service as mfa
from app.modules.roles import service as roles
from app.modules.users import service as users
from app.rbac import policy

from . import service
from .deps import CurrentUser

router = APIRouter(tags=["auth"])

_UNAUTHORIZED = {"WWW-Authenticate": "Bearer"}
_BAD_LOGIN = "Wrong username or password, or the account is locked for a while"
_SLOW_DOWN = "Too many failed attempts from this address; try again later"
_BAD_CODE = "That code isn't right"
_CODE_LOCKED = "Too many wrong codes; try again in 15 minutes"


class LoginRequest(Strict):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=users.MAX_PASSWORD)
    tenantId: str = Field(default=DEFAULT_TENANT_ID, min_length=36, max_length=36)


class MfaVerifyRequest(Strict):
    mfaToken: str = Field(min_length=10, max_length=200)
    # An authenticator-app code (6 digits) or a recovery code (XXXX-XXXX-XXXX).
    code: str = Field(min_length=6, max_length=20)


class StepUpRequest(Strict):
    code: str = Field(min_length=6, max_length=20)


class RefreshRequest(Strict):
    refreshToken: str = Field(min_length=10, max_length=200)


class PasswordChange(Strict):
    currentPassword: str = Field(min_length=1, max_length=users.MAX_PASSWORD)
    newPassword: str = Field(min_length=1, max_length=users.MAX_PASSWORD)


class TokenPair(BaseModel):
    tokenType: str = "Bearer"
    accessToken: str
    accessExpiresAt: str
    refreshToken: str
    refreshExpiresAt: str


class Identity(BaseModel):
    id: str
    tenantId: str
    username: str
    displayName: str


class RoleHeld(BaseModel):
    role: str
    scopeType: str
    scopeId: str


class Me(Identity):
    roles: list[RoleHeld]
    # Every permission that reaches anything, for showing and hiding parts of
    # the app. The server still checks each request; this only shapes the UI.
    # Empty while two-factor setup is still required.
    permissions: list[str]
    mfaEnabled: bool
    # True: this role must set up two-factor before it can do anything else.
    mfaSetupRequired: bool
    # True: someone else chose this password; change it (POST /v1/me/password) before anything else.
    passwordChangeRequired: bool
    phone: str | None
    # The employee record this account belongs to, if any.
    employeeId: str | None


class MeUpdate(Strict):
    # E.164 style: an optional + and 7-15 digits. null removes it.
    phone: Phone | None


class LoginResponse(BaseModel):
    """Signed in (tokens + user), or `mfaRequired` with an `mfaToken` to trade
    for tokens together with a code at /v1/auth/mfa/verify."""

    mfaRequired: bool = False
    mfaToken: str | None = None
    mfaSetupRequired: bool = False
    tokenType: str | None = None
    accessToken: str | None = None
    accessExpiresAt: str | None = None
    refreshToken: str | None = None
    refreshExpiresAt: str | None = None
    user: Identity | None = None


class SessionOut(BaseModel):
    id: str
    startedAt: str
    lastActiveAt: str
    ip: str | None
    userAgent: str | None
    mfaVerifiedAt: str | None
    current: bool


def _pair(t: service.Tokens) -> dict[str, str]:
    return {
        "accessToken": t.access_token,
        "accessExpiresAt": t.access_expires_at,
        "refreshToken": t.refresh_token,
        "refreshExpiresAt": t.refresh_expires_at,
    }


def _identity(p: service.Principal) -> Identity:
    return Identity(
        id=p.user_id, tenantId=p.tenant_id, username=p.username, displayName=p.display_name
    )


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def _login_response(result: service.LoginResult) -> LoginResponse:
    if result.mfa_token is not None:
        return LoginResponse(mfaRequired=True, mfaToken=result.mfa_token)
    if result.tokens is None or result.principal is None:
        raise RuntimeError("a sign-in produced neither tokens nor a challenge")
    return LoginResponse(
        mfaSetupRequired=result.mfa_setup_required,
        tokenType="Bearer",
        user=_identity(result.principal),
        **_pair(result.tokens),
    )


def _code_error(e: mfa.MfaError, status_bad: int) -> ApiError:
    if isinstance(e, mfa.LockedOut):
        return ApiError(429, _CODE_LOCKED, "mfa_locked", headers={"Retry-After": "900"})
    if isinstance(e, mfa.NotEnrolled):
        return ApiError(409, "Two-factor authentication isn't set up", "mfa_not_enrolled")
    return ApiError(status_bad, _BAD_CODE, "mfa_code_invalid")


@router.post("/auth/login", response_model=LoginResponse, dependencies=[Depends(public)])
def login(body: LoginRequest, request: Request, conn: Conn) -> LoginResponse:
    try:
        result = service.login(conn, body.tenantId, body.username, body.password, _client(request))
    except service.TooManyAttempts:
        raise HTTPException(429, _SLOW_DOWN, headers={"Retry-After": "900"}) from None
    except service.BadCredentials:
        raise HTTPException(401, _BAD_LOGIN, headers=_UNAUTHORIZED) from None
    return _login_response(result)


@router.post("/auth/mfa/verify", response_model=LoginResponse, dependencies=[Depends(public)])
def mfa_verify(body: MfaVerifyRequest, request: Request, conn: Conn) -> LoginResponse:
    try:
        result = service.verify_challenge(conn, body.mfaToken, body.code, _client(request))
    except service.TooManyAttempts:
        raise HTTPException(429, _SLOW_DOWN, headers={"Retry-After": "900"}) from None
    except service.InvalidChallenge:
        raise ApiError(
            401, "That sign-in expired or was used up; start again", "mfa_challenge_invalid"
        ) from None
    except mfa.MfaError as e:
        raise _code_error(e, 401) from None
    return _login_response(result)


@router.post("/auth/mfa/step-up", status_code=204)
def mfa_step_up(body: StepUpRequest, user: CurrentUser, request: Request, conn: Conn) -> Response:
    try:
        service.step_up(conn, user, body.code, _client(request))
    except service.TooManyAttempts:
        raise HTTPException(429, _SLOW_DOWN, headers={"Retry-After": "900"}) from None
    except mfa.MfaError as e:
        raise _code_error(e, 403) from None
    return Response(status_code=204)


@router.post("/auth/refresh", response_model=TokenPair, dependencies=[Depends(public)])
def refresh(body: RefreshRequest, conn: Conn) -> TokenPair:
    try:
        tokens = service.refresh(conn, body.refreshToken)
    except service.InvalidToken:
        raise HTTPException(401, "Session expired; sign in again", headers=_UNAUTHORIZED) from None
    return TokenPair(**_pair(tokens))


@router.post("/auth/logout", status_code=204)
def logout(
    user: CurrentUser,
    conn: Conn,
    everywhere: Annotated[bool, Query()] = False,
) -> Response:
    service.logout(conn, user, everywhere)
    return Response(status_code=204)


@router.get("/me", response_model=Me)
def me(user: CurrentUser, conn: Conn) -> Me:
    actor = roles.actor_for(conn, user.user_id, user.tenant_id)
    setup_required = mfa.setup_required(conn, user.user_id, actor)
    account = users.get(conn, user.user_id)
    person = employees.for_user(conn, user.tenant_id, user.user_id)
    return Me(
        **_identity(user).model_dump(),
        roles=[
            RoleHeld(role=g.role, scopeType=g.scope_type, scopeId=g.scope_id) for g in actor.grants
        ],
        permissions=[] if setup_required else policy.permissions_of(actor),
        mfaEnabled=mfa.is_enabled(conn, user.user_id),
        mfaSetupRequired=setup_required,
        passwordChangeRequired=bool(account and users.password_change_required(account)),
        phone=account["phone"] if account else None,
        employeeId=person["id"] if person else None,
    )


@router.patch("/me", response_model=Me)
def update_me(body: MeUpdate, user: CurrentUser, conn: Conn) -> Me:
    """What a person may change about themselves: their phone number, and
    nothing else (name, roles and place are for the people who manage them)."""
    users.set_phone(conn, user.user_id, body.phone)
    audit.record(
        conn,
        user.tenant_id,
        "users.phone_changed",
        actor_user_id=user.user_id,
        actor_label=user.username,
        object_type="user",
        object_id=user.user_id,
        detail={"cleared": body.phone is None},  # never the number itself
    )
    conn.commit()
    return me(user, conn)


@router.post("/me/password", status_code=204)
def change_password(
    body: PasswordChange, user: CurrentUser, request: Request, conn: Conn
) -> Response:
    try:
        service.change_password(
            conn, user, body.currentPassword, body.newPassword, _client(request)
        )
    except service.TooManyAttempts:
        raise HTTPException(429, _SLOW_DOWN, headers={"Retry-After": "900"}) from None
    except service.BadCredentials:
        raise HTTPException(403, "The current password is not right") from None
    except users.WeakPassword as e:
        raise HTTPException(422, "Choose a stronger password: " + "; ".join(e.reasons)) from None
    return Response(status_code=204)


@router.get("/me/sessions", response_model=list[SessionOut])
def my_sessions(user: CurrentUser, conn: Conn) -> list[SessionOut]:
    return [
        SessionOut(
            id=s.id,
            startedAt=s.started_at,
            lastActiveAt=s.last_active_at,
            ip=s.ip,
            userAgent=s.user_agent,
            mfaVerifiedAt=s.mfa_verified_at,
            current=s.current,
        )
        for s in service.list_sessions(conn, user)
    ]


@router.delete("/me/sessions/{session_id}", status_code=204)
def revoke_my_session(
    session_id: Annotated[str, Path(min_length=1, max_length=64)], user: CurrentUser, conn: Conn
) -> Response:
    try:
        service.revoke_session(conn, user, session_id)
    except service.SessionNotFound:
        raise HTTPException(404, "Not found") from None
    return Response(status_code=204)
