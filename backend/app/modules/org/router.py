"""HTTP for the company's structure.

    /v1/regions            list, create (company-wide roles), get, rename, delete
    /v1/sites              list, create, get, change, archive
    /v1/sites/{id}/geofences   list, add, change, remove   (where punches count as "on site")
    /v1/teams              list, create (at a site), get, rename, delete
    /v1/departments        list, create (company-wide roles), get, rename, delete

Who may do what is the matrix in app/rbac/permissions.py. The shape of it:
reading is for anyone whose permission reaches the object; creating a region
or a department, or moving a site out of its region, needs a company-wide
grant; everything else needs the permission *at that object* (its site, or
its region). An object outside the caller's reach looks like a missing one.
"""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Conflict, Invalid, NotFound
from app.core.schemas import Code, Latitude, Line, Longitude, Name, Page, Strict, TimeZone
from app.modules.employees import service as employees
from app.modules.policy import service as policy
from app.modules.roles import service as roles
from app.modules.roles.deps import NOT_FOUND, Access, require
from app.modules.shifts import service as shifts
from app.rbac.policy import Resource

from . import service
from .service import (
    DEFAULT_MAX_ACCURACY_M,
    MAX_ACCURACY_M,
    MAX_RADIUS_M,
    MIN_ACCURACY_M,
    MIN_RADIUS_M,
)

router = APIRouter(tags=["org"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]


# ------------------------------------------------------------------ models


class Stamped(BaseModel):
    id: str
    version: int
    createdAt: str
    updatedAt: str | None


class RegionOut(Stamped):
    name: str


class SiteOut(Stamped):
    name: str
    code: str | None
    regionId: str | None
    timezone: str
    address: str | None
    archivedAt: str | None


class GeofenceOut(Stamped):
    siteId: str
    name: str
    lat: float
    lng: float
    radiusM: float
    maxAccuracyM: float


class TeamOut(Stamped):
    siteId: str
    name: str


class DepartmentOut(Stamped):
    name: str


class NamePatch(Strict):
    name: Name | None = None
    version: int | None = None  # refuse the change unless it is still this version


class RegionCreate(Strict):
    name: Name


class SiteCreate(Strict):
    name: Name
    code: Code | None = None
    regionId: str | None = Field(default=None, min_length=1, max_length=64)
    timezone: TimeZone | None = None  # default: the company's
    address: Line | None = None


class SitePatch(Strict):
    name: Name | None = None
    code: Code | None = None
    regionId: str | None = Field(default=None, min_length=1, max_length=64)
    timezone: TimeZone | None = None
    address: Line | None = None
    version: int | None = None


class GeofenceCreate(Strict):
    name: Name
    lat: Latitude
    lng: Longitude
    radiusM: float = Field(ge=MIN_RADIUS_M, le=MAX_RADIUS_M)
    maxAccuracyM: float = Field(
        default=DEFAULT_MAX_ACCURACY_M, ge=MIN_ACCURACY_M, le=MAX_ACCURACY_M
    )


class GeofencePatch(Strict):
    name: Name | None = None
    lat: Latitude | None = None
    lng: Longitude | None = None
    radiusM: float | None = Field(default=None, ge=MIN_RADIUS_M, le=MAX_RADIUS_M)
    maxAccuracyM: float | None = Field(default=None, ge=MIN_ACCURACY_M, le=MAX_ACCURACY_M)
    version: int | None = None


class TeamCreate(Strict):
    siteId: str = Field(min_length=1, max_length=64)
    name: Name


class DepartmentCreate(Strict):
    name: Name


def _stamp(r: RowMapping) -> dict[str, Any]:
    return {
        "id": r["id"],
        "version": r["version"],
        "createdAt": r["created_at"],
        "updatedAt": r["updated_at"],
    }


def _region(r: RowMapping) -> RegionOut:
    return RegionOut(**_stamp(r), name=r["name"])


def _site(r: RowMapping) -> SiteOut:
    return SiteOut(
        **_stamp(r),
        name=r["name"],
        code=r["code"],
        regionId=r["region_id"],
        timezone=r["timezone"],
        address=r["address"],
        archivedAt=r["archived_at"],
    )


def _geofence(r: RowMapping) -> GeofenceOut:
    return GeofenceOut(
        **_stamp(r),
        siteId=r["site_id"],
        name=r["name"],
        lat=r["lat"],
        lng=r["lng"],
        radiusM=r["radius_m"],
        maxAccuracyM=r["max_accuracy_m"],
    )


def _team(r: RowMapping) -> TeamOut:
    return TeamOut(**_stamp(r), siteId=r["site_id"], name=r["name"])


def _department(r: RowMapping) -> DepartmentOut:
    return DepartmentOut(**_stamp(r), name=r["name"])


# --------------------------------------------------------------- helpers


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _need_company_wide(access: Access, what: str) -> None:
    if not access.reach.tenant:
        raise HTTPException(403, f"Only company-wide roles may {what}")


def _company_level(access: Access) -> bool:
    """Reach beyond 'own records': departments aren't anyone's own."""
    r = access.reach
    return r.tenant or bool(r.regions or r.sites or r.teams)


def _region_reachable(access: Access, region_id: str) -> None:
    """A region named in a request body: unknown and out-of-reach look the same."""
    if not access.allows(Resource(_tenant(access), region_id=region_id)):
        raise Invalid("There is no such region")


def _guard_unused(conn: Conn, scope_type: str, scope_id: str) -> None:
    if roles.in_use(conn, scope_type, scope_id):
        raise Conflict(f"Roles are still granted at this {scope_type}; remove them first")
    if scope_type in ("team", "department") and employees.in_use(conn, scope_type, scope_id):
        raise Conflict(f"People still belong to this {scope_type}; move them first")
    if shifts.in_use(conn, scope_type, scope_id):
        raise Conflict(f"Weekly-off rules still name this {scope_type}; remove them first")
    if policy.in_use(conn, scope_type, scope_id):
        raise Conflict(f"Attendance rules are written for this {scope_type}")


def _site_for(access: Access, conn: Conn, site_id: str, *, read: bool = False) -> RowMapping:
    """The site, if the caller's permission reaches it; otherwise it looks missing.
    Reading also reaches the sites a team works at; changing does not."""
    row = service.get_site(conn, _tenant(access), site_id)
    if read and service.site_readable(conn, access.reach, row):
        return row
    access.check(service.site_resource(row))
    return row


# --------------------------------------------------------------- regions


@router.get("/regions", response_model=Page[RegionOut])
def list_regions(
    access: Annotated[Access, require("sites.read")],
    conn: Conn,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[RegionOut]:
    rows, nxt = service.list_regions(conn, _tenant(access), access.reach, limit, cursor)
    return Page(items=[_region(r) for r in rows], nextCursor=nxt)


@router.post("/regions", response_model=RegionOut, status_code=201)
def create_region(
    body: RegionCreate, access: Annotated[Access, require("sites.create")], conn: Conn
) -> RegionOut:
    _need_company_wide(access, "create regions")
    return _region(service.create_region(conn, _tenant(access), _by(access), body.name))


@router.get("/regions/{region_id}", response_model=RegionOut)
def get_region(
    region_id: Id, access: Annotated[Access, require("sites.read")], conn: Conn
) -> RegionOut:
    row = service.get_region(conn, _tenant(access), region_id)
    access.check(service.region_resource(row))
    return _region(row)


@router.patch("/regions/{region_id}", response_model=RegionOut)
def update_region(
    region_id: Id,
    body: NamePatch,
    access: Annotated[Access, require("sites.update")],
    conn: Conn,
) -> RegionOut:
    access.check(service.region_resource(service.get_region(conn, _tenant(access), region_id)))
    row = service.update_region(
        conn, _tenant(access), _by(access), region_id, name=body.name, version=body.version
    )
    return _region(row)


@router.delete("/regions/{region_id}", status_code=204)
def delete_region(
    region_id: Id, access: Annotated[Access, require("sites.delete")], conn: Conn
) -> Response:
    access.check(service.region_resource(service.get_region(conn, _tenant(access), region_id)))
    _guard_unused(conn, "region", region_id)
    service.delete_region(conn, _tenant(access), _by(access), region_id)
    return Response(status_code=204)


# ----------------------------------------------------------------- sites


@router.get("/sites", response_model=Page[SiteOut])
def list_sites(
    access: Annotated[Access, require("sites.read")],
    conn: Conn,
    regionId: Annotated[str | None, Query(max_length=64)] = None,
    includeArchived: bool = False,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[SiteOut]:
    rows, nxt = service.list_sites(
        conn,
        _tenant(access),
        access.reach,
        region_id=regionId,
        include_archived=includeArchived,
        limit=limit,
        cursor=cursor,
    )
    return Page(items=[_site(r) for r in rows], nextCursor=nxt)


@router.post("/sites", response_model=SiteOut, status_code=201)
def create_site(
    body: SiteCreate, access: Annotated[Access, require("sites.create")], conn: Conn
) -> SiteOut:
    if body.regionId is None:
        _need_company_wide(access, "create a site outside any region")
    else:
        _region_reachable(access, body.regionId)
    row = service.create_site(
        conn,
        _tenant(access),
        _by(access),
        name=body.name,
        code=body.code,
        region_id=body.regionId,
        timezone=body.timezone,
        address=body.address,
    )
    return _site(row)


@router.get("/sites/{site_id}", response_model=SiteOut)
def get_site(site_id: Id, access: Annotated[Access, require("sites.read")], conn: Conn) -> SiteOut:
    return _site(_site_for(access, conn, site_id, read=True))


@router.patch("/sites/{site_id}", response_model=SiteOut)
def update_site(
    site_id: Id,
    body: SitePatch,
    access: Annotated[Access, require("sites.update")],
    conn: Conn,
) -> SiteOut:
    row = service.get_site(conn, _tenant(access), site_id)
    access.check(service.site_resource(row))
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    changes = {("region_id" if k == "regionId" else k): v for k, v in sent.items()}
    if "region_id" in changes:
        if changes["region_id"] is None:
            _need_company_wide(access, "take a site out of its region")
        else:
            _region_reachable(access, changes["region_id"])
    # An explicit null clears optional text; name and timezone can't be null.
    for required in ("name", "timezone"):
        if required in changes and changes[required] is None:
            raise Invalid(f"The {required} can't be empty")
    updated = service.update_site(
        conn, _tenant(access), _by(access), site_id, changes, body.version
    )
    return _site(updated)


@router.delete("/sites/{site_id}", status_code=204)
def archive_site(
    site_id: Id, access: Annotated[Access, require("sites.delete")], conn: Conn
) -> Response:
    """Archives the site: it leaves lists and takes no new teams or zones, but
    its history stays."""
    row = service.get_site(conn, _tenant(access), site_id)
    access.check(service.site_resource(row))
    service.archive_site(conn, _tenant(access), _by(access), site_id)
    return Response(status_code=204)


# ------------------------------------------------------------- geofences


@router.get("/sites/{site_id}/geofences", response_model=Page[GeofenceOut])
def list_geofences(
    site_id: Id, access: Annotated[Access, require("sites.read")], conn: Conn
) -> Page[GeofenceOut]:
    _site_for(access, conn, site_id, read=True)
    rows = service.list_geofences(conn, _tenant(access), site_id)
    return Page(items=[_geofence(r) for r in rows])


@router.post("/sites/{site_id}/geofences", response_model=GeofenceOut, status_code=201)
def add_geofence(
    site_id: Id,
    body: GeofenceCreate,
    access: Annotated[Access, require("geofences.manage")],
    conn: Conn,
) -> GeofenceOut:
    _site_for(access, conn, site_id)
    row = service.add_geofence(
        conn,
        _tenant(access),
        _by(access),
        site_id,
        name=body.name,
        lat=body.lat,
        lng=body.lng,
        radius_m=body.radiusM,
        max_accuracy_m=body.maxAccuracyM,
    )
    return _geofence(row)


@router.get("/sites/{site_id}/geofences/{geofence_id}", response_model=GeofenceOut)
def get_geofence(
    site_id: Id,
    geofence_id: Id,
    access: Annotated[Access, require("sites.read")],
    conn: Conn,
) -> GeofenceOut:
    _site_for(access, conn, site_id, read=True)
    return _geofence(service.get_geofence(conn, _tenant(access), site_id, geofence_id))


@router.patch("/sites/{site_id}/geofences/{geofence_id}", response_model=GeofenceOut)
def update_geofence(
    site_id: Id,
    geofence_id: Id,
    body: GeofencePatch,
    access: Annotated[Access, require("geofences.manage")],
    conn: Conn,
) -> GeofenceOut:
    _site_for(access, conn, site_id)
    names = {"radiusM": "radius_m", "maxAccuracyM": "max_accuracy_m"}
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    changes = {names.get(k, k): v for k, v in sent.items()}
    if any(v is None for v in changes.values()):
        raise Invalid("A zone's fields can't be empty")
    row = service.update_geofence(
        conn, _tenant(access), _by(access), site_id, geofence_id, changes, body.version
    )
    return _geofence(row)


@router.delete("/sites/{site_id}/geofences/{geofence_id}", status_code=204)
def delete_geofence(
    site_id: Id,
    geofence_id: Id,
    access: Annotated[Access, require("geofences.manage")],
    conn: Conn,
) -> Response:
    _site_for(access, conn, site_id)
    service.delete_geofence(conn, _tenant(access), _by(access), site_id, geofence_id)
    return Response(status_code=204)


# ----------------------------------------------------------------- teams


def _team_for(access: Access, conn: Conn, team_id: str) -> RowMapping:
    row = service.get_team(conn, _tenant(access), team_id)
    access.check(service.team_resource(conn, row))
    return row


@router.get("/teams", response_model=Page[TeamOut])
def list_teams(
    access: Annotated[Access, require("users.read")],
    conn: Conn,
    siteId: Annotated[str | None, Query(max_length=64)] = None,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[TeamOut]:
    rows, nxt = service.list_teams(
        conn, _tenant(access), access.reach, site_id=siteId, limit=limit, cursor=cursor
    )
    return Page(items=[_team(r) for r in rows], nextCursor=nxt)


@router.post("/teams", response_model=TeamOut, status_code=201)
def create_team(
    body: TeamCreate, access: Annotated[Access, require("users.create")], conn: Conn
) -> TeamOut:
    try:
        site = service.get_site(conn, _tenant(access), body.siteId)
    except NotFound:  # unknown and out-of-reach look the same
        raise Invalid("There is no such site") from None
    if not access.allows(service.site_resource(site)):
        raise Invalid("There is no such site")
    return _team(service.create_team(conn, _tenant(access), _by(access), body.siteId, body.name))


@router.get("/teams/{team_id}", response_model=TeamOut)
def get_team(team_id: Id, access: Annotated[Access, require("users.read")], conn: Conn) -> TeamOut:
    return _team(_team_for(access, conn, team_id))


@router.patch("/teams/{team_id}", response_model=TeamOut)
def rename_team(
    team_id: Id,
    body: NamePatch,
    access: Annotated[Access, require("users.create")],
    conn: Conn,
) -> TeamOut:
    _team_for(access, conn, team_id)
    row = service.rename_team(
        conn, _tenant(access), _by(access), team_id, name=body.name, version=body.version
    )
    return _team(row)


@router.delete("/teams/{team_id}", status_code=204)
def delete_team(
    team_id: Id, access: Annotated[Access, require("users.create")], conn: Conn
) -> Response:
    _team_for(access, conn, team_id)
    _guard_unused(conn, "team", team_id)
    service.delete_team(conn, _tenant(access), _by(access), team_id)
    return Response(status_code=204)


# ----------------------------------------------------------- departments


@router.get("/departments", response_model=Page[DepartmentOut])
def list_departments(
    access: Annotated[Access, require("users.read")],
    conn: Conn,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[DepartmentOut]:
    if not _company_level(access):
        return Page(items=[])
    rows, nxt = service.list_departments(conn, _tenant(access), limit, cursor)
    return Page(items=[_department(r) for r in rows], nextCursor=nxt)


@router.post("/departments", response_model=DepartmentOut, status_code=201)
def create_department(
    body: DepartmentCreate, access: Annotated[Access, require("users.create")], conn: Conn
) -> DepartmentOut:
    _need_company_wide(access, "manage departments")
    return _department(service.create_department(conn, _tenant(access), _by(access), body.name))


@router.get("/departments/{department_id}", response_model=DepartmentOut)
def get_department(
    department_id: Id, access: Annotated[Access, require("users.read")], conn: Conn
) -> DepartmentOut:
    if not _company_level(access):
        raise HTTPException(404, NOT_FOUND)
    return _department(service.get_department(conn, _tenant(access), department_id))


@router.patch("/departments/{department_id}", response_model=DepartmentOut)
def rename_department(
    department_id: Id,
    body: NamePatch,
    access: Annotated[Access, require("users.create")],
    conn: Conn,
) -> DepartmentOut:
    _need_company_wide(access, "manage departments")
    row = service.rename_department(
        conn, _tenant(access), _by(access), department_id, name=body.name, version=body.version
    )
    return _department(row)


@router.delete("/departments/{department_id}", status_code=204)
def delete_department(
    department_id: Id, access: Annotated[Access, require("users.create")], conn: Conn
) -> Response:
    _need_company_wide(access, "manage departments")
    service.get_department(conn, _tenant(access), department_id)  # 404 if there is none
    _guard_unused(conn, "department", department_id)
    service.delete_department(conn, _tenant(access), _by(access), department_id)
    return Response(status_code=204)
