"""`require(permission)`: the dependency every protected route uses.

    @router.get("/things/{id}")
    def read(id: str, access: Annotated[Access, require("things.read")], conn: Conn):
        thing = load(conn, id)                       # 404 if it doesn't exist
        access.check(Resource(thing.tenant_id, site_id=thing.site_id, ...))
        ...

- An account whose password was chosen by someone else: 403 with code
  `password_change_required` until the person changes it (POST /v1/me/password).
- A role that must use two-factor but hasn't set it up yet: 403 with code
  `mfa_setup_required`, whatever the permission (the session can only enrol).
- No grant that reaches anything with this permission: 403.
- A grant exists, but not for this object (another site, another tenant,
  someone else's record): 404, the same as a missing object, so ids can't
  be probed (OWASP API1).
- `require(permission, step_up=True)` for sensitive actions: a person with
  two-factor on must also have confirmed this session with a code in the
  last 10 minutes, else 403 with code `mfa_step_up_required`; the app sends
  the code to POST /v1/auth/mfa/step-up and retries.
"""

from typing import Any

from fastapi import Depends, HTTPException

from app.core.access import mark
from app.core.db import Conn
from app.core.errors import ApiError
from app.modules.auth.deps import CurrentUser
from app.modules.auth.service import Principal
from app.modules.mfa import service as mfa
from app.modules.users import service as users
from app.rbac import policy
from app.rbac.permissions import PERMISSIONS
from app.rbac.policy import Actor, Reach, Resource

from . import service

NOT_FOUND = "Not found"


class Access:
    """What one request may do with one permission."""

    def __init__(self, principal: Principal, actor: Actor, permission: str) -> None:
        self.principal = principal
        self.actor = actor
        self.permission = permission

    def allows(self, obj: Resource) -> bool:
        return policy.allows(self.actor, self.permission, obj)

    def check(self, obj: Resource) -> None:
        if not self.allows(obj):
            raise HTTPException(404, NOT_FOUND)

    @property
    def reach(self) -> Reach:
        return policy.reach(self.actor, self.permission)


def require(permission: str, *, step_up: bool = False) -> Any:
    """A dependency enforcing [permission]; fails at import on a typo."""
    if permission not in PERMISSIONS:
        raise ValueError(f"unknown permission {permission!r}")

    def dependency(user: CurrentUser, conn: Conn) -> Access:
        actor = service.actor_for(conn, user.user_id, user.tenant_id)
        account = users.get(conn, user.user_id)
        if account is not None and users.password_change_required(account):
            raise ApiError(
                403,
                "Choose your own password first (POST /v1/me/password), then retry",
                "password_change_required",
            )
        if mfa.setup_required(conn, user.user_id, actor):
            raise ApiError(
                403,
                "Set up two-factor authentication before using this (see /v1/me/mfa)",
                "mfa_setup_required",
            )
        if not policy.has_permission(actor, permission):
            raise HTTPException(403, "You don't have permission for this")
        if (
            step_up
            and mfa.is_enabled(conn, user.user_id)
            and not mfa.is_fresh(user.mfa_verified_at)
        ):
            raise ApiError(
                403,
                "Confirm with a two-factor code first (POST /v1/auth/mfa/step-up), then retry",
                "mfa_step_up_required",
            )
        return Access(user, actor, permission)

    dependency.__name__ = "require_" + permission.replace(".", "_")
    mark(dependency, f"perm:{permission}")
    return Depends(dependency)
