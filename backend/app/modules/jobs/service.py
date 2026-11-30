"""Projects and jobs.

Rules:
- A project's `code` is fixed once made (exports and timesheets refer to it);
  its name can change. Codes are unique per company, as are job codes.
- A project can run at several sites. Linking a site is audited *at that
  site*, so a site admin sees when their site gains or loses a project.
- Projects and jobs are archived, never deleted. An archived project takes no
  new jobs or sites.
- Each job gets a QR value (unique per company) to print and scan at clock-in.
- Every change is audited in the same transaction.

Every function commits.
"""

import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, RowMapping
from sqlalchemy.exc import IntegrityError

from app.core import pagination
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound, VersionConflict
from app.core.ids import new_id
from app.modules.audit import service as audit
from app.modules.org import service as org

from . import repo
from .models import jobs, projects

# No 0/O or 1/I: these get read off a printed sheet.
_QR_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _now() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def _unique(conn: Connection, message: str) -> Iterator[None]:
    try:
        yield
    except IntegrityError:
        conn.rollback()
        raise Conflict(message) from None


def _page(rows: list[RowMapping], limit: int) -> tuple[list[RowMapping], str | None]:
    items = rows[:limit]
    more = len(rows) > limit and bool(items)
    return items, (pagination.encode(items[-1]["name"], items[-1]["id"]) if more else None)


def _after(cursor: str | None) -> tuple[str, ...] | None:
    if cursor is None:
        return None
    try:
        return pagination.decode(cursor, 2)
    except pagination.InvalidCursor as e:
        raise Invalid(str(e)) from None


def _record(
    conn: Connection,
    tenant_id: str,
    by: By,
    action: str,
    object_type: str,
    object_id: str,
    *,
    site_id: str | None = None,
    detail: dict[str, Any] | None = None,
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        **by.audit(),
        object_type=object_type,
        object_id=object_id,
        site_id=site_id,
        detail=detail,
    )


def _apply(
    conn: Connection, table: Any, row_id: str, changes: dict[str, Any], version: int | None
) -> None:
    if changes and not repo.update(conn, table, row_id, changes, _now(), version):
        conn.rollback()
        raise VersionConflict()


# -------------------------------------------------------------- projects


def get_project(conn: Connection, tenant_id: str, project_id: str) -> RowMapping:
    row = repo.get(conn, projects, project_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def site_ids(conn: Connection, project_id: str) -> list[str]:
    return repo.project_site_ids(conn, project_id)


def project_visible(
    conn: Connection, project_id: str, visible_sites: frozenset[str] | None
) -> bool:
    """Whether a project runs at any of [visible_sites] (None: every site, so
    a company-wide reader sees it, even one that runs nowhere yet)."""
    if visible_sites is None:
        return True
    return any(s in visible_sites for s in site_ids(conn, project_id))


def list_projects(
    conn: Connection,
    tenant_id: str,
    *,
    site_ids: frozenset[str] | None,
    include_archived: bool,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    """[site_ids] None: every project (a company-wide reader)."""
    rows = repo.list_projects(
        conn,
        tenant_id,
        site_ids=site_ids,
        include_archived=include_archived,
        limit=limit,
        after=_after(cursor),
    )
    return _page(rows, limit)


def _link(conn: Connection, tenant_id: str, by: By, project: RowMapping, site_id: str) -> None:
    site = org.hierarchy(conn, tenant_id, "site", site_id)
    if site is None:
        raise Invalid("There is no such site")
    if repo.link_site(conn, tenant_id, project["id"], site_id, _now()):
        _record(
            conn,
            tenant_id,
            by,
            "jobs.project.site_added",
            "project",
            project["id"],
            site_id=site_id,
            detail={"code": project["code"]},
        )


def create_project(
    conn: Connection, tenant_id: str, by: By, *, code: str, name: str, site_ids: list[str]
) -> RowMapping:
    for site_id in site_ids:  # all must exist before anything is written
        if org.hierarchy(conn, tenant_id, "site", site_id) is None:
            raise Invalid("There is no such site")
    project_id = new_id()
    with _unique(conn, "A project with that code already exists"):
        repo.insert(
            conn,
            projects,
            {
                "id": project_id,
                "tenant_id": tenant_id,
                "code": code,
                "name": name,
                "created_at": _now(),
            },
        )
    project = get_project(conn, tenant_id, project_id)
    _record(
        conn,
        tenant_id,
        by,
        "jobs.project.created",
        "project",
        project_id,
        detail={"code": code, "name": name},
    )
    for site_id in dict.fromkeys(site_ids):
        _link(conn, tenant_id, by, project, site_id)
    conn.commit()
    return project


def rename_project(
    conn: Connection,
    tenant_id: str,
    by: By,
    project_id: str,
    *,
    name: str | None,
    version: int | None,
) -> RowMapping:
    get_project(conn, tenant_id, project_id)
    if name is not None:
        _apply(conn, projects, project_id, {"name": name}, version)
        _record(
            conn,
            tenant_id,
            by,
            "jobs.project.updated",
            "project",
            project_id,
            detail={"fields": "name"},
        )
        conn.commit()
    return get_project(conn, tenant_id, project_id)


def archive_project(conn: Connection, tenant_id: str, by: By, project_id: str) -> None:
    project = get_project(conn, tenant_id, project_id)
    if project["archived_at"] is None:
        _apply(conn, projects, project_id, {"archived_at": _now()}, None)
        _record(
            conn,
            tenant_id,
            by,
            "jobs.project.archived",
            "project",
            project_id,
            detail={"code": project["code"]},
        )
        conn.commit()


def _open_project(conn: Connection, tenant_id: str, project_id: str) -> RowMapping:
    project = get_project(conn, tenant_id, project_id)
    if project["archived_at"] is not None:
        raise Conflict("The project is archived")
    return project


def add_site(conn: Connection, tenant_id: str, by: By, project_id: str, site_id: str) -> None:
    project = _open_project(conn, tenant_id, project_id)
    _link(conn, tenant_id, by, project, site_id)
    conn.commit()


def remove_site(conn: Connection, tenant_id: str, by: By, project_id: str, site_id: str) -> None:
    project = get_project(conn, tenant_id, project_id)
    if not repo.unlink_site(conn, project_id, site_id):
        raise NotFound()
    _record(
        conn,
        tenant_id,
        by,
        "jobs.project.site_removed",
        "project",
        project_id,
        site_id=site_id,
        detail={"code": project["code"]},
    )
    conn.commit()


# ------------------------------------------------------------------ jobs


def get_job(conn: Connection, tenant_id: str, project_id: str, job_id: str) -> RowMapping:
    row = repo.get(conn, jobs, job_id)
    if row is None or row["tenant_id"] != tenant_id or row["project_id"] != project_id:
        raise NotFound()
    return row


def list_jobs(
    conn: Connection,
    tenant_id: str,
    project_id: str,
    *,
    include_archived: bool,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    get_project(conn, tenant_id, project_id)
    rows = repo.list_jobs(
        conn,
        tenant_id,
        project_id,
        include_archived=include_archived,
        limit=limit,
        after=_after(cursor),
    )
    return _page(rows, limit)


def _new_qr(conn: Connection, tenant_id: str) -> str:
    for _ in range(10):
        value = "TPJ-" + "".join(secrets.choice(_QR_ALPHABET) for _ in range(12))
        if not repo.qr_taken(conn, tenant_id, value):
            return value
    raise RuntimeError("could not make a unique QR value")  # 60 random bits: not going to happen


def create_job(
    conn: Connection,
    tenant_id: str,
    by: By,
    project_id: str,
    *,
    code: str,
    name: str,
    cost_code: str | None,
) -> RowMapping:
    _open_project(conn, tenant_id, project_id)
    job_id = new_id()
    with _unique(conn, "A job with that code already exists"):
        repo.insert(
            conn,
            jobs,
            {
                "id": job_id,
                "tenant_id": tenant_id,
                "project_id": project_id,
                "code": code,
                "name": name,
                "cost_code": cost_code,
                "qr_value": _new_qr(conn, tenant_id),
                "created_at": _now(),
            },
        )
    _record(
        conn, tenant_id, by, "jobs.job.created", "job", job_id, detail={"code": code, "name": name}
    )
    conn.commit()
    return get_job(conn, tenant_id, project_id, job_id)


def update_job(
    conn: Connection,
    tenant_id: str,
    by: By,
    project_id: str,
    job_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes]: name and/or cost_code (the code and QR value are fixed)."""
    get_job(conn, tenant_id, project_id, job_id)
    if changes:
        _apply(conn, jobs, job_id, changes, version)
        _record(
            conn,
            tenant_id,
            by,
            "jobs.job.updated",
            "job",
            job_id,
            detail={"fields": ",".join(sorted(changes))},
        )
        conn.commit()
    return get_job(conn, tenant_id, project_id, job_id)


def archive_job(conn: Connection, tenant_id: str, by: By, project_id: str, job_id: str) -> None:
    job = get_job(conn, tenant_id, project_id, job_id)
    if job["archived_at"] is None:
        _apply(conn, jobs, job_id, {"archived_at": _now()}, None)
        _record(
            conn, tenant_id, by, "jobs.job.archived", "job", job_id, detail={"code": job["code"]}
        )
        conn.commit()
