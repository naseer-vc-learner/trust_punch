"""HTTP for pairing devices and managing them.

Two routers:

`router` (pairing and "which device am I") is served at /v1 and also at the
unversioned paths today's app still uses, until the app moves (plan, Day 11).

`admin_router` (v1 only) is for people:
    POST /v1/pair-codes             make a one-time code for a phone, optionally for a site
    GET  /v1/devices                list paired devices
    POST /v1/devices/{id}/block     stop a lost phone uploading
    POST /v1/devices/{id}/unblock   let it again
    POST /v1/devices/{id}/bind      make it one person's own phone ({"userId": ...})
    POST /v1/devices/{id}/unbind
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.access import public
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid
from app.core.schemas import Page, Strict
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.roles.deps import Access, require
from app.rbac.policy import Resource

from . import service
from .deps import Device

router = APIRouter(tags=["devices"])
admin_router = APIRouter(tags=["devices"])

Id = Annotated[str, Path(min_length=1, max_length=64)]


class PairRequest(Strict):
    code: str = Field(pattern=r"^\d{6}$")
    deviceName: str = Field(min_length=1, max_length=80)
    platform: Literal["ios", "android", "other"]


class PairResponse(BaseModel):
    deviceId: str
    token: str


class DeviceResponse(BaseModel):
    deviceId: str
    name: str


class PairCodeRequest(Strict):
    # The phone is paired for this site. Without one, only company-wide roles may make the code.
    siteId: str | None = Field(default=None, min_length=1, max_length=64)


class PairCodeOut(BaseModel):
    # Shown once, to read out or type on the phone. Never stored or logged in clear.
    code: str
    expiresAt: str
    siteId: str | None


class DeviceOut(BaseModel):
    id: str
    name: str
    platform: str
    siteId: str | None
    boundUserId: str | None  # "my own phone": the one person it belongs to
    createdAt: str
    lastSeenAt: str | None
    blocked: bool


# ------------------------------------------------- pairing (phones call these)


@router.post("/devices/pair", response_model=PairResponse, dependencies=[Depends(public)])
def pair(body: PairRequest, request: Request, conn: Conn) -> PairResponse:
    """Trades a one-time code for a device token."""
    client = request.client.host if request.client else "unknown"
    try:
        device_id, token = service.pair_device(
            conn, body.code, body.deviceName, body.platform, client
        )
    except service.TooManyAttempts:
        raise HTTPException(
            429, "Too many wrong codes; wait and ask for a new one", headers={"Retry-After": "600"}
        ) from None
    except service.PairingRefused:
        raise HTTPException(403, "Code not valid") from None
    return PairResponse(deviceId=device_id, token=token)


@router.get("/devices/me", response_model=DeviceResponse)
def me(device: Device) -> DeviceResponse:
    return DeviceResponse(deviceId=device["id"], name=device["name"])


# ------------------------------------------------------ managing (people call these)


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _out(r: RowMapping) -> DeviceOut:
    return DeviceOut(
        id=r["id"],
        name=r["name"],
        platform=r["platform"],
        siteId=r["site_id"],
        boundUserId=r["bound_user_id"],
        createdAt=r["created_at"],
        lastSeenAt=r["last_seen_at"],
        blocked=bool(r["blocked"]),
    )


def _device_for(access: Access, conn: Conn, device_id: str) -> RowMapping:
    """The device, if it exists and the caller's permission reaches its site
    (a device tied to no site is company-wide); otherwise it looks missing."""
    row = service.get(conn, access.principal.tenant_id, device_id)
    resource = (
        org.hierarchy(conn, row["tenant_id"], "site", row["site_id"])
        if row["site_id"]
        else Resource(row["tenant_id"])
    )
    if resource is None:
        resource = Resource(row["tenant_id"])
    access.check(resource)
    return row


@admin_router.post("/pair-codes", response_model=PairCodeOut, status_code=201)
def make_pair_code(
    body: PairCodeRequest, access: Annotated[Access, require("kiosks.manage")], conn: Conn
) -> PairCodeOut:
    tenant_id = access.principal.tenant_id
    if body.siteId is None:
        if not access.reach.tenant:
            raise HTTPException(
                403, "Only company-wide roles may make a code that isn't for one site"
            )
    else:
        site = org.hierarchy(conn, tenant_id, "site", body.siteId)
        if site is None or not access.allows(site):
            raise Invalid("There is no such site")
    code, expires = service.new_pair_code(conn, tenant_id, _by(access), site_id=body.siteId)
    return PairCodeOut(code=code, expiresAt=expires, siteId=body.siteId)


@admin_router.get("/devices", response_model=Page[DeviceOut])
def list_devices(
    access: Annotated[Access, require("devices.block")],
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = pagination.DEFAULT_LIMIT,
    cursor: Annotated[str | None, Query(max_length=200)] = None,
) -> Page[DeviceOut]:
    tenant_id = access.principal.tenant_id
    site_ids = org.visible_site_ids(conn, tenant_id, access.reach)
    rows, nxt = service.list_devices(conn, tenant_id, site_ids=site_ids, limit=limit, cursor=cursor)
    return Page(items=[_out(r) for r in rows], nextCursor=nxt)


@admin_router.post("/devices/{device_id}/block", response_model=DeviceOut)
def block(
    device_id: Id, access: Annotated[Access, require("devices.block")], conn: Conn
) -> DeviceOut:
    _device_for(access, conn, device_id)
    row = service.set_blocked(conn, access.principal.tenant_id, _by(access), device_id, True)
    return _out(row)


@admin_router.post("/devices/{device_id}/unblock", response_model=DeviceOut)
def unblock(
    device_id: Id, access: Annotated[Access, require("devices.block")], conn: Conn
) -> DeviceOut:
    _device_for(access, conn, device_id)
    row = service.set_blocked(conn, access.principal.tenant_id, _by(access), device_id, False)
    return _out(row)


class BindRequest(Strict):
    userId: str = Field(min_length=1, max_length=64)


def _may_manage_device(access: Access, conn: Conn, row: RowMapping) -> None:
    """Binding needs the right over the phone (as for blocking it) as well as
    over the person; a phone or person out of reach looks like it isn't there."""
    seen = Access(access.principal, access.actor, "devices.block")
    _device_for(seen, conn, row["id"])


@admin_router.post("/devices/{device_id}/bind", response_model=DeviceOut)
def bind(
    device_id: Id,
    body: BindRequest,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> DeviceOut:
    tenant_id = access.principal.tenant_id
    row = service.get(conn, tenant_id, device_id)
    _may_manage_device(access, conn, row)
    place = employees.user_resource(conn, tenant_id, body.userId, owner=False)
    if place is None or not access.allows(place):
        raise Invalid("There is no such account")
    return _out(service.bind(conn, tenant_id, _by(access), device_id, body.userId))


@admin_router.post("/devices/{device_id}/unbind", response_model=DeviceOut)
def unbind(
    device_id: Id, access: Annotated[Access, require("users.update")], conn: Conn
) -> DeviceOut:
    tenant_id = access.principal.tenant_id
    row = service.get(conn, tenant_id, device_id)
    _may_manage_device(access, conn, row)
    bound = row["bound_user_id"]
    if bound is not None:
        place = employees.user_resource(conn, tenant_id, bound, owner=False)
        if place is None or not access.allows(place):
            raise HTTPException(404, "Not found")
    return _out(service.unbind(conn, tenant_id, _by(access), device_id))
