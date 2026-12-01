"""SQL for the org tables (SQLAlchemy Core, portable to PostgreSQL).

Lists take a `Visible`: what the caller's permission reaches, as ids. The
filtering happens in the query, so a list never loads rows the caller may not
see (and paging stays correct).
"""

from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from sqlalchemy import ColumnElement, Connection, RowMapping

from app.core import crud
from app.core.crud import page_by_name as _page_by_name

from .models import departments, geofences, regions, sites, teams

# The generic row operations, under this module's name for them.
get = crud.get
insert = crud.insert
update = crud.update
delete = crud.delete


@dataclass(frozen=True)
class Visible:
    tenant: bool = False  # the whole company
    regions: frozenset[str] = frozenset()
    sites: frozenset[str] = frozenset()
    teams: frozenset[str] = frozenset()


# ------------------------------------------------------------- visibility


def _sites_in_regions(region_ids: frozenset[str]) -> sa.Select[Any]:
    return sa.select(sites.c.id).where(sites.c.region_id.in_(list(region_ids)))


def _sites_of_teams(team_ids: frozenset[str]) -> sa.Select[Any]:
    return sa.select(teams.c.site_id).where(teams.c.id.in_(list(team_ids)))


def _site_visible(vis: Visible) -> ColumnElement[bool]:
    if vis.tenant:
        return sa.true()
    return sa.or_(
        sites.c.region_id.in_(list(vis.regions)),
        sites.c.id.in_(list(vis.sites)),
        sites.c.id.in_(_sites_of_teams(vis.teams)),
    )


def _team_visible(vis: Visible) -> ColumnElement[bool]:
    if vis.tenant:
        return sa.true()
    return sa.or_(
        teams.c.id.in_(list(vis.teams)),
        teams.c.site_id.in_(list(vis.sites)),
        teams.c.site_id.in_(_sites_in_regions(vis.regions)),
    )


def visible_site_ids(conn: Connection, tenant_id: str, vis: Visible) -> list[str]:
    query = sa.select(sites.c.id).where(sites.c.tenant_id == tenant_id, _site_visible(vis))
    return [r[0] for r in conn.execute(query)]


def site_ids_in_regions(conn: Connection, tenant_id: str, region_ids: frozenset[str]) -> list[str]:
    query = _sites_in_regions(region_ids).where(sites.c.tenant_id == tenant_id)
    return [r[0] for r in conn.execute(query)]


# ------------------------------------------------------------------ lists


def list_regions(
    conn: Connection, tenant_id: str, vis: Visible, limit: int, after: tuple[str, ...] | None
) -> list[RowMapping]:
    query = sa.select(regions).where(regions.c.tenant_id == tenant_id)
    if not vis.tenant:
        query = query.where(regions.c.id.in_(list(vis.regions)))
    return _page_by_name(conn, query, regions, limit, after)


def list_sites(
    conn: Connection,
    tenant_id: str,
    vis: Visible,
    *,
    region_id: str | None,
    include_archived: bool,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    query = sa.select(sites).where(sites.c.tenant_id == tenant_id, _site_visible(vis))
    if region_id is not None:
        query = query.where(sites.c.region_id == region_id)
    if not include_archived:
        query = query.where(sites.c.archived_at.is_(None))
    return _page_by_name(conn, query, sites, limit, after)


def list_teams(
    conn: Connection,
    tenant_id: str,
    vis: Visible,
    *,
    site_id: str | None,
    limit: int,
    after: tuple[str, ...] | None,
) -> list[RowMapping]:
    query = sa.select(teams).where(teams.c.tenant_id == tenant_id, _team_visible(vis))
    if site_id is not None:
        query = query.where(teams.c.site_id == site_id)
    return _page_by_name(conn, query, teams, limit, after)


def list_geofences(conn: Connection, site_id: str) -> list[RowMapping]:
    return list(
        conn.execute(
            sa.select(geofences)
            .where(geofences.c.site_id == site_id)
            .order_by(geofences.c.name, geofences.c.id)
        ).mappings()
    )


def list_departments(
    conn: Connection, tenant_id: str, limit: int, after: tuple[str, ...] | None
) -> list[RowMapping]:
    query = sa.select(departments).where(departments.c.tenant_id == tenant_id)
    return _page_by_name(conn, query, departments, limit, after)


# ---------------------------------------------------------------- counts


def sites_in_region(conn: Connection, region_id: str) -> int:
    return conn.execute(
        sa.select(sa.func.count()).select_from(sites).where(sites.c.region_id == region_id)
    ).scalar_one()


def any_team_at_site(conn: Connection, team_ids: frozenset[str], site_id: str) -> bool:
    if not team_ids:
        return False
    return (
        conn.execute(
            sa.select(teams.c.id).where(teams.c.site_id == site_id, teams.c.id.in_(list(team_ids)))
        ).first()
        is not None
    )


def teams_at_site(conn: Connection, site_id: str) -> int:
    return conn.execute(
        sa.select(sa.func.count()).select_from(teams).where(teams.c.site_id == site_id)
    ).scalar_one()


def places_with_zones(conn: Connection, tenant_id: str) -> list[RowMapping]:
    """Every open site of the company with its zones (a site with none is absent)."""
    query = (
        sa.select(
            geofences.c.site_id,
            geofences.c.lat,
            geofences.c.lng,
            geofences.c.radius_m,
        )
        .select_from(geofences.join(sites, sites.c.id == geofences.c.site_id))
        .where(sites.c.tenant_id == tenant_id, sites.c.archived_at.is_(None))
        .order_by(geofences.c.site_id, geofences.c.id)
    )
    return list(conn.execute(query).mappings())
