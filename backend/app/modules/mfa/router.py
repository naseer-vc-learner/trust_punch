"""HTTP for setting up and managing two-factor authentication.

    GET  /v1/me/mfa                  is it on, is it required, recovery codes left
    POST /v1/me/mfa/totp/setup       a new secret for an authenticator app
    POST /v1/me/mfa/totp/confirm     a code from the app turns it on; returns recovery codes
    POST /v1/me/mfa/totp/disable     password + code turns it off (not for roles that need it)
    POST /v1/me/mfa/recovery-codes   new recovery codes (the old ones stop working)

All of these work for a session that still has to set up two-factor: that is
how a required role gets out of the limited state.
"""

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from app.core.db import Conn
from app.core.errors import ApiError
from app.core.schemas import Strict
from app.modules.auth import service as auth
from app.modules.auth.deps import CurrentUser
from app.modules.roles import service as roles
from app.modules.users import service as users
from app.rbac.permissions import MFA_REQUIRED_ROLES
from app.rbac.policy import holds_any_role

from . import service

router = APIRouter(tags=["mfa"])


class CodeRequest(Strict):
    code: str = Field(min_length=6, max_length=20)


class DisableRequest(Strict):
    password: str = Field(min_length=1, max_length=users.MAX_PASSWORD)
    code: str = Field(min_length=6, max_length=20)


class MfaStatus(BaseModel):
    enabled: bool
    required: bool
    setupRequired: bool
    recoveryCodesLeft: int


class SetupOut(BaseModel):
    # Shown once so the person can scan or type it into their app. Starting
    # setup again replaces it. Responses are never cached (Cache-Control: no-store).
    secret: str
    otpauthUri: str
    issuer: str
    accountName: str


class RecoveryCodesOut(BaseModel):
    # Shown once. Each works one time.
    recoveryCodes: list[str]


def _guard(client: str) -> None:
    try:
        auth.check_not_blocked(client)
    except auth.TooManyAttempts:
        raise ApiError(
            429,
            "Too many failed attempts from this address; try again later",
            "rate_limited",
            headers={"Retry-After": "900"},
        ) from None


def _bad_code(client: str, e: service.MfaError) -> ApiError:
    if isinstance(e, service.LockedOut):
        return ApiError(
            429,
            "Too many wrong codes; try again in 15 minutes",
            "mfa_locked",
            headers={"Retry-After": "900"},
        )
    auth.note_failure(client)
    return ApiError(422, "That code isn't right", "mfa_code_invalid")


def _client(request: Request) -> str:
    return request.client.host if request.client else "unknown"


@router.get("/me/mfa", response_model=MfaStatus)
def status(user: CurrentUser, conn: Conn) -> MfaStatus:
    actor = roles.actor_for(conn, user.user_id, user.tenant_id)
    st = service.status(conn, user.user_id)
    return MfaStatus(
        enabled=st.enabled,
        required=holds_any_role(actor, MFA_REQUIRED_ROLES),
        setupRequired=service.setup_required(conn, user.user_id, actor),
        recoveryCodesLeft=st.recovery_codes_left,
    )


@router.post("/me/mfa/totp/setup", response_model=SetupOut)
def begin_setup(user: CurrentUser, conn: Conn) -> SetupOut:
    try:
        setup = service.begin_setup(conn, user.user_id, user.tenant_id, user.username)
    except service.AlreadyEnrolled:
        raise ApiError(
            409, "Two-factor authentication is already on", "mfa_already_enrolled"
        ) from None
    return SetupOut(
        secret=setup.secret,
        otpauthUri=setup.uri,
        issuer=setup.issuer,
        accountName=setup.account,
    )


@router.post("/me/mfa/totp/confirm", response_model=RecoveryCodesOut)
def confirm_setup(
    body: CodeRequest, user: CurrentUser, request: Request, conn: Conn
) -> RecoveryCodesOut:
    _guard(_client(request))
    try:
        codes = service.confirm_setup(conn, user.user_id, user.tenant_id, body.code, user.username)
    except service.AlreadyEnrolled:
        raise ApiError(
            409, "Two-factor authentication is already on", "mfa_already_enrolled"
        ) from None
    except service.NoPendingSetup:
        raise ApiError(
            409, "Start setup first (POST /v1/me/mfa/totp/setup)", "mfa_no_pending_setup"
        ) from None
    except service.MfaError as e:
        raise _bad_code(_client(request), e) from None
    auth.mark_mfa_verified(conn, user)  # this session just proved its app works
    return RecoveryCodesOut(recoveryCodes=codes)


@router.post("/me/mfa/totp/disable", status_code=204)
def disable(body: DisableRequest, user: CurrentUser, request: Request, conn: Conn) -> Response:
    _guard(_client(request))
    row = users.get(conn, user.user_id)
    if row is None:
        raise ApiError(401, "Sign in required", "unauthenticated")
    actor = roles.actor_for(conn, user.user_id, user.tenant_id)
    try:
        service.disable(conn, row, actor, body.password, body.code)
    except service.RequiredForRole:
        raise ApiError(
            409,
            "Your role requires two-factor authentication; it can't be turned off",
            "mfa_required_for_role",
        ) from None
    except service.BadPassword:
        auth.note_failure(_client(request))
        raise ApiError(403, "The password is not right", "password_invalid") from None
    except service.NotEnrolled:
        raise ApiError(409, "Two-factor authentication isn't set up", "mfa_not_enrolled") from None
    except service.MfaError as e:
        raise _bad_code(_client(request), e) from None
    return Response(status_code=204)


@router.post("/me/mfa/recovery-codes", response_model=RecoveryCodesOut)
def new_recovery_codes(
    body: CodeRequest, user: CurrentUser, request: Request, conn: Conn
) -> RecoveryCodesOut:
    _guard(_client(request))
    try:
        codes = service.regenerate_recovery_codes(
            conn, user.user_id, user.tenant_id, body.code, user.username
        )
    except service.NotEnrolled:
        raise ApiError(409, "Two-factor authentication isn't set up", "mfa_not_enrolled") from None
    except service.MfaError as e:
        raise _bad_code(_client(request), e) from None
    return RecoveryCodesOut(recoveryCodes=codes)
