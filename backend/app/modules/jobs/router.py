"""HTTP for projects and jobs.

    /v1/projects                       list, create, get, rename, archive
    /v1/projects/{id}/sites            link a site / unlink it
    /v1/projects/{id}/jobs             list, create, get, change, archive

A project is reachable by someone when their permission covers any site it
runs at (or the whole company). A project that runs at no site is
company-wide: only company-wide roles reach it.
"""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid, NotFound
from app.core.schemas import Code, Name, Page, Strict
from app.modules.org import service as org
from app.modules.roles.deps import NOT_FOUND, Access, require

from . import service

router = APIRouter(tags=["jobs"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]
SiteId = Annotated[str, Field(min_length=1, max_length=64)]


class Stamped(BaseModel):
    id: str
    version: int
    createdAt: str
    updatedAt: str | None


class ProjectOut(Stamped):
    code: str
    name: str
    siteIds: list[str]
    archivedAt: str | None


class JobOut(Stamped):
    projectId: str
    code: str
    name: str
    costCode: str | None
    # Printed on site and scanned at clock-in; fixed for the life of the job.
    qrValue: str
    archivedAt: str | None


class ProjectCreate(Strict):
    code: Code
    name: Name
    siteIds: list[SiteId] = Field(default_factory=list, max_length=50)


class ProjectPatch(Strict):
    name: Name | None = None
    version: int | None = None


class LinkSite(Strict):
    siteId: SiteId


class JobCreate(Strict):
    code: Code
    name: Name
    costCode: Code | None = None


class JobPatch(Strict):
    name: Name | None = None
    costCode: Code | None = None
    version: int | None = None


def _stamp(r: RowMapping) -> dict[str, Any]:
    return {
        "id": r["id"],
        "version": r["version"],
        "createdAt": r["created_at"],
        "updatedAt": r["updated_at"],
    }


def _project(conn: Conn, r: RowMapping) -> ProjectOut:
    return ProjectOut(
        **_stamp(r),
        code=r["code"],
        name=r["name"],
        siteIds=service.site_ids(conn, r["id"]),
        archivedAt=r["archived_at"],
    )


def _job(r: RowMapping) -> JobOut:
    return JobOut(
        **_stamp(r),
        projectId=r["project_id"],
        code=r["code"],
        name=r["name"],
        costCode=r["cost_code"],
        qrValue=r["qr_value"],
        archivedAt=r["archived_at"],
    )


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _site_reachable(access: Access, conn: Conn, site_id: str) -> bool:
    res = org.hierarchy(conn, _tenant(access), "site", site_id)
    return res is not None and access.allows(res)


def _site_readable(access: Access, conn: Conn, site_id: str) -> bool:
    """Like _site_reachable, but reading also reaches the sites a team works at."""
    try:
        site = org.get_site(conn, _tenant(access), site_id)
    except NotFound:
        return False
    return org.site_readable(conn, access.reach, site)


def _project_for(access: Access, conn: Conn, project_id: str, *, read: bool = False) -> RowMapping:
    """The project, if it exists and the caller's permission reaches one of its
    sites (or is company-wide); otherwise it looks like it doesn't exist."""
    project = service.get_project(conn, _tenant(access), project_id)
    reaches = _site_readable if read else _site_reachable
    if not access.reach.tenant and not any(
        reaches(access, conn, s) for s in service.site_ids(conn, project_id)
    ):
        raise HTTPException(404, NOT_FOUND)
    return project


# -------------------------------------------------------------- projects


@router.get("/projects", response_model=Page[ProjectOut])
def list_projects(
    access: Annotated[Access, require("jobs.read")],
    conn: Conn,
    includeArchived: bool = False,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[ProjectOut]:
    visible = org.visible_site_ids(conn, _tenant(access), access.reach)
    rows, nxt = service.list_projects(
        conn,
        _tenant(access),
        site_ids=visible,
        include_archived=includeArchived,
        limit=limit,
        cursor=cursor,
    )
    return Page(items=[_project(conn, r) for r in rows], nextCursor=nxt)


@router.post("/projects", response_model=ProjectOut, status_code=201)
def create_project(
    body: ProjectCreate, access: Annotated[Access, require("jobs.manage")], conn: Conn
) -> ProjectOut:
    if not body.siteIds and not access.reach.tenant:
        raise HTTPException(
            403, "Only company-wide roles may create a project that runs at no site"
        )
    for site_id in body.siteIds:
        if not _site_reachable(access, conn, site_id):
            raise Invalid("There is no such site")
    row = service.create_project(
        conn, _tenant(access), _by(access), code=body.code, name=body.name, site_ids=body.siteIds
    )
    return _project(conn, row)


@router.get("/projects/{project_id}", response_model=ProjectOut)
def get_project(
    project_id: Id, access: Annotated[Access, require("jobs.read")], conn: Conn
) -> ProjectOut:
    return _project(conn, _project_for(access, conn, project_id, read=True))


@router.patch("/projects/{project_id}", response_model=ProjectOut)
def rename_project(
    project_id: Id,
    body: ProjectPatch,
    access: Annotated[Access, require("jobs.manage")],
    conn: Conn,
) -> ProjectOut:
    _project_for(access, conn, project_id)
    row = service.rename_project(
        conn, _tenant(access), _by(access), project_id, name=body.name, version=body.version
    )
    return _project(conn, row)


@router.delete("/projects/{project_id}", status_code=204)
def archive_project(
    project_id: Id, access: Annotated[Access, require("jobs.manage")], conn: Conn
) -> Response:
    """Archives the project: it leaves lists and takes no new jobs, but its history stays."""
    _project_for(access, conn, project_id)
    service.archive_project(conn, _tenant(access), _by(access), project_id)
    return Response(status_code=204)


@router.post("/projects/{project_id}/sites", response_model=ProjectOut, status_code=201)
def link_site(
    project_id: Id,
    body: LinkSite,
    access: Annotated[Access, require("jobs.manage")],
    conn: Conn,
) -> ProjectOut:
    _project_for(access, conn, project_id)
    if not _site_reachable(access, conn, body.siteId):
        raise Invalid("There is no such site")
    service.add_site(conn, _tenant(access), _by(access), project_id, body.siteId)
    return _project(conn, service.get_project(conn, _tenant(access), project_id))


@router.delete("/projects/{project_id}/sites/{site_id}", status_code=204)
def unlink_site(
    project_id: Id,
    site_id: Id,
    access: Annotated[Access, require("jobs.manage")],
    conn: Conn,
) -> Response:
    _project_for(access, conn, project_id)
    # Taking a site away from a project needs reach over that site too.
    if not access.reach.tenant and not _site_reachable(access, conn, site_id):
        raise HTTPException(404, NOT_FOUND)
    service.remove_site(conn, _tenant(access), _by(access), project_id, site_id)
    return Response(status_code=204)


# ------------------------------------------------------------------ jobs


@router.get("/projects/{project_id}/jobs", response_model=Page[JobOut])
def list_jobs(
    project_id: Id,
    access: Annotated[Access, require("jobs.read")],
    conn: Conn,
    includeArchived: bool = False,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[JobOut]:
    _project_for(access, conn, project_id, read=True)
    rows, nxt = service.list_jobs(
        conn,
        _tenant(access),
        project_id,
        include_archived=includeArchived,
        limit=limit,
        cursor=cursor,
    )
    return Page(items=[_job(r) for r in rows], nextCursor=nxt)


@router.post("/projects/{project_id}/jobs", response_model=JobOut, status_code=201)
def create_job(
    project_id: Id,
    body: JobCreate,
    access: Annotated[Access, require("jobs.manage")],
    conn: Conn,
) -> JobOut:
    _project_for(access, conn, project_id)
    row = service.create_job(
        conn,
        _tenant(access),
        _by(access),
        project_id,
        code=body.code,
        name=body.name,
        cost_code=body.costCode,
    )
    return _job(row)


@router.get("/projects/{project_id}/jobs/{job_id}", response_model=JobOut)
def get_job(
    project_id: Id, job_id: Id, access: Annotated[Access, require("jobs.read")], conn: Conn
) -> JobOut:
    _project_for(access, conn, project_id, read=True)
    return _job(service.get_job(conn, _tenant(access), project_id, job_id))


@router.patch("/projects/{project_id}/jobs/{job_id}", response_model=JobOut)
def update_job(
    project_id: Id,
    job_id: Id,
    body: JobPatch,
    access: Annotated[Access, require("jobs.manage")],
    conn: Conn,
) -> JobOut:
    _project_for(access, conn, project_id)
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    changes = {("cost_code" if k == "costCode" else k): v for k, v in sent.items()}
    if "name" in changes and changes["name"] is None:
        raise Invalid("The name can't be empty")
    row = service.update_job(
        conn, _tenant(access), _by(access), project_id, job_id, changes, body.version
    )
    return _job(row)


@router.delete("/projects/{project_id}/jobs/{job_id}", status_code=204)
def archive_job(
    project_id: Id, job_id: Id, access: Annotated[Access, require("jobs.manage")], conn: Conn
) -> Response:
    _project_for(access, conn, project_id)
    service.archive_job(conn, _tenant(access), _by(access), project_id, job_id)
    return Response(status_code=204)
