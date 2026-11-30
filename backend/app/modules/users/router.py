"""HTTP for sign-in accounts, for the people who manage them.

    GET   /v1/users                   list the accounts you reach
    POST  /v1/users                   make an account (for an employee, or company-wide)
    GET   /v1/users/{id}              one account
    PATCH /v1/users/{id}              display name, email
    POST  /v1/users/{id}/disable      stop them signing in (all sessions end at once)
    POST  /v1/users/{id}/enable

(Roles are under /v1/users/{id}/roles; the signed-in person's own record is /v1/me.)

An account sits where its employee sits, so a site admin reaches the accounts of
the people at their site. An account with no employee belongs to the whole
company and only company-wide roles reach it. Making an account for an employee
needs the right over that employee; a made-up password is only a first one: the
person has to choose their own before doing anything else.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination, svc
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Conflict, Invalid, NotFound
from app.core.schemas import Name, Page, Strict
from app.modules.employees import service as employees
from app.modules.roles import service as roles
from app.modules.roles.deps import Access, require

from . import service

router = APIRouter(tags=["users"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]


class UserOut(BaseModel):
    id: str
    version: int
    username: str
    displayName: str
    email: str | None
    phone: str | None
    status: str
    employeeId: str | None
    mustChangePassword: bool
    lastLoginAt: str | None
    createdAt: str
    updatedAt: str


class UserCreate(Strict):
    username: str = Field(min_length=1, max_length=64)
    displayName: Name
    email: (
        Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")] | None
    ) = None
    # The first password. The person changes it at their first sign-in.
    password: str = Field(min_length=1, max_length=service.MAX_PASSWORD)
    # The employee this account is for. Without one the account is company-wide.
    employeeId: str | None = Field(default=None, min_length=1, max_length=64)


class UserPatch(Strict):
    displayName: Name | None = None
    email: (
        Annotated[str, Field(min_length=3, max_length=254, pattern=r"^[^@\s]+@[^@\s]+$")] | None
    ) = None
    version: int | None = None


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _out(conn: Conn, tenant_id: str, r: RowMapping) -> UserOut:
    person = employees.for_user(conn, tenant_id, r["id"])
    return UserOut(
        id=r["id"],
        version=r["version"],
        username=r["username"],
        displayName=r["display_name"],
        email=r["email"],
        phone=r["phone"],
        status=r["status"],
        employeeId=person["id"] if person else None,
        mustChangePassword=bool(r["must_change_password"]),
        lastLoginAt=r["last_login_at"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
    )


def _reachable(access: Access, conn: Conn, user_id: str, *, manage: bool) -> RowMapping:
    """The account, if the caller's permission reaches where it sits (for
    changing: never "it's me"); otherwise it looks like it doesn't exist."""
    place = employees.user_resource(conn, _tenant(access), user_id, owner=not manage)
    user = service.get(conn, user_id)
    if place is None or user is None:
        raise HTTPException(404, "Not found")
    access.check(place)
    return user


def _site_of(conn: Conn, tenant_id: str, user_id: str) -> str | None:
    person = employees.for_user(conn, tenant_id, user_id)
    return person["home_site_id"] if person else None


@router.get("/users", response_model=Page[UserOut])
def list_users(
    access: Annotated[Access, require("users.read")],
    conn: Conn,
    status: Annotated[Literal["active", "disabled"] | None, Query()] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[UserOut]:
    tenant_id = _tenant(access)
    ids = employees.user_ids_in_reach(conn, tenant_id, access.reach, access.principal.user_id)
    rows = service.list_users(
        conn,
        tenant_id,
        only_ids=ids,
        status=status,
        search=q.strip().lower() if q else None,
        limit=limit,
        after=svc.after(cursor),
    )
    items = rows[:limit]
    nxt = None
    if len(rows) > limit and items:
        nxt = pagination.encode(items[-1]["username"], items[-1]["id"])
    return Page(items=[_out(conn, tenant_id, r) for r in items], nextCursor=nxt)


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(
    body: UserCreate, access: Annotated[Access, require("users.create")], conn: Conn
) -> UserOut:
    tenant_id = _tenant(access)
    try:
        if body.employeeId is not None:
            person = employees.get(conn, tenant_id, body.employeeId)
            access.check(employees.resource(conn, person, owner=False))
            user_id = employees.create_account(
                conn,
                tenant_id,
                _by(access),
                person["id"],
                username=body.username,
                display_name=body.displayName,
                email=body.email,
                password=body.password,
            )
        else:
            if not access.reach.tenant:
                raise HTTPException(
                    403, "Only company-wide roles may make an account that isn't for an employee"
                )
            user_id = service.create_user(
                conn,
                tenant_id,
                body.username,
                body.displayName,
                body.password,
                body.email,
                actor_user_id=access.principal.user_id,
                actor_label=access.principal.username,
                must_change_password=True,
            )
            conn.commit()
    except service.WeakPassword as e:
        conn.rollback()
        raise Invalid("Choose a stronger password: " + "; ".join(e.reasons)) from None
    except service.InvalidUsername as e:
        conn.rollback()
        raise Invalid(str(e)) from None
    except service.UsernameTaken:
        conn.rollback()
        raise Conflict("That username is taken") from None
    user = service.get(conn, user_id)
    if user is None:
        raise NotFound()
    return _out(conn, tenant_id, user)


@router.get("/users/{user_id}", response_model=UserOut)
def get_user(user_id: Id, access: Annotated[Access, require("users.read")], conn: Conn) -> UserOut:
    return _out(conn, _tenant(access), _reachable(access, conn, user_id, manage=False))


@router.patch("/users/{user_id}", response_model=UserOut)
def update_user(
    user_id: Id,
    body: UserPatch,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> UserOut:
    _reachable(access, conn, user_id, manage=True)
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    changes = {("display_name" if k == "displayName" else k): v for k, v in sent.items()}
    if changes.get("display_name", "x") is None:
        raise Invalid("The display name can't be empty")
    tenant_id = _tenant(access)
    row = service.update_profile(
        conn,
        tenant_id,
        user_id,
        changes,
        body.version,
        actor_user_id=access.principal.user_id,
        actor_label=access.principal.username,
        site_id=_site_of(conn, tenant_id, user_id),
    )
    conn.commit()
    return _out(conn, tenant_id, row)


def _switch(access: Access, conn: Conn, user_id: str, disabled: bool) -> UserOut:
    _reachable(access, conn, user_id, manage=True)
    tenant_id = _tenant(access)
    if disabled:
        if user_id == access.principal.user_id:
            raise Conflict("You can't disable your own account")
        if roles.is_last_admin(conn, tenant_id, user_id):
            raise Conflict("That is the last Admin L1; make someone else one first")
    service.set_disabled(
        conn,
        user_id,
        disabled,
        actor_user_id=access.principal.user_id,
        actor_label=access.principal.username,
        site_id=_site_of(conn, tenant_id, user_id),
    )
    conn.commit()
    user = service.get(conn, user_id)
    if user is None:
        raise NotFound()
    return _out(conn, tenant_id, user)


@router.post("/users/{user_id}/disable", response_model=UserOut)
def disable_user(
    user_id: Id, access: Annotated[Access, require("users.deactivate")], conn: Conn
) -> UserOut:
    """Stops them signing in; every session they have ends at once."""
    return _switch(access, conn, user_id, True)


@router.post("/users/{user_id}/enable", response_model=UserOut)
def enable_user(
    user_id: Id, access: Annotated[Access, require("users.deactivate")], conn: Conn
) -> UserOut:
    return _switch(access, conn, user_id, False)
