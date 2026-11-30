"""SQL for projects and jobs (SQLAlchemy Core, portable to PostgreSQL)."""

from collections.abc import Collection

import sqlalchemy as sa
from sqlalchemy import Connection, RowMapping

from app.core import crud
from app.core.crud import page_by_name as _page_by_name

from .models import jobs, project_sites, projects

get = crud.get
insert = crud.insert
update = crud.update


def list_projects(
    conn: Connection,
    tenant_id: str,
    *,
    site_ids: Collection[str] | None,
    include_archived: bool,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    """[site_ids] None: every project; otherwise only those linked to one of these sites."""
    query = sa.select(projects).where(projects.c.tenant_id == tenant_id)
    if site_ids is not None:
        linked = sa.select(project_sites.c.project_id).where(
            project_sites.c.site_id.in_(list(site_ids))
        )
        query = query.where(projects.c.id.in_(linked))
    if not include_archived:
        query = query.where(projects.c.archived_at.is_(None))
    return _page_by_name(conn, query, projects, limit, after)


def project_site_ids(conn: Connection, project_id: str) -> list[str]:
    rows = conn.execute(
        sa.select(project_sites.c.site_id)
        .where(project_sites.c.project_id == project_id)
        .order_by(project_sites.c.site_id)
    )
    return [r[0] for r in rows]


def link_site(conn: Connection, tenant_id: str, project_id: str, site_id: str, now: str) -> bool:
    """False if the site was already linked."""
    exists = conn.execute(
        sa.select(project_sites.c.site_id).where(
            project_sites.c.project_id == project_id, project_sites.c.site_id == site_id
        )
    ).first()
    if exists is not None:
        return False
    conn.execute(
        sa.insert(project_sites).values(
            project_id=project_id, site_id=site_id, tenant_id=tenant_id, created_at=now
        )
    )
    return True


def unlink_site(conn: Connection, project_id: str, site_id: str) -> bool:
    result = conn.execute(
        sa.delete(project_sites).where(
            project_sites.c.project_id == project_id, project_sites.c.site_id == site_id
        )
    )
    return result.rowcount == 1


def list_jobs(
    conn: Connection,
    tenant_id: str,
    project_id: str,
    *,
    include_archived: bool,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    query = sa.select(jobs).where(jobs.c.tenant_id == tenant_id, jobs.c.project_id == project_id)
    if not include_archived:
        query = query.where(jobs.c.archived_at.is_(None))
    return _page_by_name(conn, query, jobs, limit, after)


def qr_taken(conn: Connection, tenant_id: str, qr_value: str) -> bool:
    return (
        conn.execute(
            sa.select(jobs.c.id).where(jobs.c.tenant_id == tenant_id, jobs.c.qr_value == qr_value)
        ).first()
        is not None
    )
