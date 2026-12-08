"""The company's structure: regions, sites with geofences, teams, departments.

Rules:
- Names are unique where it matters (a region or department per company, a
  site per company, a team or geofence per site); a clash is a 409.
- Sites are archived, not deleted: history refers to them. An archived site
  takes no new geofences or teams.
- A region with sites in it, can't be deleted.
- Every change is audited in the same transaction; changes at a site carry
  the site id, so site admins can read their site's events.
- `version` (optional on update): if the row has moved on the change is
  refused with 409 `version_conflict` instead of overwriting someone's edit.

Callers pass `by` (who) and get rows back. Every function commits.
"""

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
from app.modules.tenancy import service as tenancy
from app.rbac.policy import Reach, Resource

from . import repo
from .models import departments, geofences, regions, sites, teams

MIN_RADIUS_M = 20.0
MAX_RADIUS_M = 1000.0
DEFAULT_MAX_ACCURACY_M = 30.0  # the same limit the app uses
MIN_ACCURACY_M = 5.0
MAX_ACCURACY_M = 100.0


def _now() -> str:
    return datetime.now(UTC).isoformat()


@contextmanager
def _unique(conn: Connection, message: str) -> Iterator[None]:
    """A duplicate name or code is a conflict, not a crash."""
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
    conn: Connection,
    table: Any,
    row_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> None:
    if changes and not repo.update(conn, table, row_id, changes, _now(), version):
        conn.rollback()
        raise VersionConflict()


# ------------------------------------------------------------- scope help


def visible(reach: Reach) -> repo.Visible:
    return repo.Visible(reach.tenant, reach.regions, reach.sites, reach.teams)


def visible_site_ids(conn: Connection, tenant_id: str, reach: Reach) -> frozenset[str] | None:
    """The sites a permission reaches; None means every site (company-wide)."""
    if reach.tenant:
        return None
    return frozenset(repo.visible_site_ids(conn, tenant_id, visible(reach)))


def site_ids_in_regions(conn: Connection, tenant_id: str, region_ids: frozenset[str]) -> list[str]:
    return repo.site_ids_in_regions(conn, tenant_id, region_ids) if region_ids else []


def site_readable(conn: Connection, reach: Reach, site: RowMapping) -> bool:
    """Whether a permission's reach covers this site *for reading*: the whole
    company, its region, the site itself, or a team that works at it (a team
    manager or supervisor has to read their own site's name, time zone and
    zones). Changing a site is narrower: see site_resource()."""
    if reach.tenant or site["id"] in reach.sites:
        return True
    if site["region_id"] is not None and site["region_id"] in reach.regions:
        return True
    return repo.any_team_at_site(conn, reach.teams, site["id"])


def region_resource(row: RowMapping) -> Resource:
    return Resource(row["tenant_id"], region_id=row["id"])


def site_resource(row: RowMapping) -> Resource:
    return Resource(row["tenant_id"], region_id=row["region_id"], site_id=row["id"])


def team_resource(conn: Connection, row: RowMapping) -> Resource:
    site = repo.get(conn, sites, row["site_id"])
    return Resource(
        row["tenant_id"],
        region_id=site["region_id"] if site else None,
        site_id=row["site_id"],
        team_id=row["id"],
    )


def hierarchy(conn: Connection, tenant_id: str, scope_type: str, scope_id: str) -> Resource | None:
    """A region, site or team as an object the access rules can reach, with its
    place in the tree filled in (a team knows its site and region). None if it
    doesn't exist in this company."""
    if scope_type == "tenant":
        return Resource(tenant_id)
    if scope_type == "region":
        row = repo.get(conn, regions, scope_id)
        return region_resource(row) if row and row["tenant_id"] == tenant_id else None
    if scope_type == "site":
        row = repo.get(conn, sites, scope_id)
        return site_resource(row) if row and row["tenant_id"] == tenant_id else None
    if scope_type == "team":
        row = repo.get(conn, teams, scope_id)
        return team_resource(conn, row) if row and row["tenant_id"] == tenant_id else None
    return None


# --------------------------------------------------------------- regions


def get_region(conn: Connection, tenant_id: str, region_id: str) -> RowMapping:
    row = repo.get(conn, regions, region_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_regions(
    conn: Connection, tenant_id: str, reach: Reach, limit: int, cursor: str | None
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_regions(conn, tenant_id, visible(reach), limit, _after(cursor))
    return _page(rows, limit)


def create_region(conn: Connection, tenant_id: str, by: By, name: str) -> RowMapping:
    region_id = new_id()
    with _unique(conn, "A region with that name already exists"):
        repo.insert(
            conn,
            regions,
            {"id": region_id, "tenant_id": tenant_id, "name": name, "created_at": _now()},
        )
    _record(conn, tenant_id, by, "org.region.created", "region", region_id, detail={"name": name})
    conn.commit()
    return get_region(conn, tenant_id, region_id)


def update_region(
    conn: Connection,
    tenant_id: str,
    by: By,
    region_id: str,
    *,
    name: str | None,
    version: int | None,
) -> RowMapping:
    get_region(conn, tenant_id, region_id)
    if name is not None:
        with _unique(conn, "A region with that name already exists"):
            _apply(conn, regions, region_id, {"name": name}, version)
        _record(
            conn,
            tenant_id,
            by,
            "org.region.updated",
            "region",
            region_id,
            detail={"fields": "name"},
        )
        conn.commit()
    return get_region(conn, tenant_id, region_id)


def delete_region(conn: Connection, tenant_id: str, by: By, region_id: str) -> None:
    region = get_region(conn, tenant_id, region_id)
    if repo.sites_in_region(conn, region_id):
        raise Conflict("The region still has sites; move or archive them first")
    repo.delete(conn, regions, region_id)
    _record(
        conn,
        tenant_id,
        by,
        "org.region.deleted",
        "region",
        region_id,
        detail={"name": region["name"]},
    )
    conn.commit()


# ----------------------------------------------------------------- sites


def zones_of_open_sites(conn: Connection, tenant_id: str) -> list[RowMapping]:
    """(site_id, lat, lng, radius_m) of every zone of every open site: what a
    punch's position is matched against."""
    return repo.places_with_zones(conn, tenant_id)


def site_exists(conn: Connection, tenant_id: str, site_id: str) -> bool:
    row = repo.get(conn, sites, site_id)
    return row is not None and row["tenant_id"] == tenant_id


def get_site(conn: Connection, tenant_id: str, site_id: str) -> RowMapping:
    row = repo.get(conn, sites, site_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_sites(
    conn: Connection,
    tenant_id: str,
    reach: Reach,
    *,
    region_id: str | None,
    include_archived: bool,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_sites(
        conn,
        tenant_id,
        visible(reach),
        region_id=region_id,
        include_archived=include_archived,
        limit=limit,
        after=_after(cursor),
    )
    return _page(rows, limit)


def create_site(
    conn: Connection,
    tenant_id: str,
    by: By,
    *,
    name: str,
    code: str | None,
    region_id: str | None,
    timezone: str | None,
    address: str | None,
) -> RowMapping:
    if region_id is not None:
        try:
            get_region(conn, tenant_id, region_id)
        except NotFound:
            raise Invalid("There is no such region") from None
    site_id = new_id()
    with _unique(conn, "A site with that name or code already exists"):
        repo.insert(
            conn,
            sites,
            {
                "id": site_id,
                "tenant_id": tenant_id,
                "region_id": region_id,
                "name": name,
                "code": code,
                "timezone": timezone or tenancy.get(conn, tenant_id)["timezone"],
                "address": address,
                "created_at": _now(),
            },
        )
    _record(
        conn,
        tenant_id,
        by,
        "org.site.created",
        "site",
        site_id,
        site_id=site_id,
        detail={"name": name},
    )
    conn.commit()
    return get_site(conn, tenant_id, site_id)


def update_site(
    conn: Connection,
    tenant_id: str,
    by: By,
    site_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    """[changes]: only the fields the caller sent (name, code, region_id, timezone, address)."""
    get_site(conn, tenant_id, site_id)
    if changes.get("region_id") is not None:
        try:
            get_region(conn, tenant_id, changes["region_id"])
        except NotFound:
            raise Invalid("There is no such region") from None
    if changes:
        with _unique(conn, "A site with that name or code already exists"):
            _apply(conn, sites, site_id, changes, version)
        _record(
            conn,
            tenant_id,
            by,
            "org.site.updated",
            "site",
            site_id,
            site_id=site_id,
            detail={"fields": ",".join(sorted(changes))},
        )
        conn.commit()
    return get_site(conn, tenant_id, site_id)


def archive_site(conn: Connection, tenant_id: str, by: By, site_id: str) -> RowMapping:
    site = get_site(conn, tenant_id, site_id)
    if site["archived_at"] is None:
        _apply(conn, sites, site_id, {"archived_at": _now()}, None)
        _record(
            conn,
            tenant_id,
            by,
            "org.site.archived",
            "site",
            site_id,
            site_id=site_id,
            detail={"name": site["name"]},
        )
        conn.commit()
    return get_site(conn, tenant_id, site_id)


def _open_site(conn: Connection, tenant_id: str, site_id: str) -> RowMapping:
    site = get_site(conn, tenant_id, site_id)
    if site["archived_at"] is not None:
        raise Conflict("The site is archived")
    return site


# ------------------------------------------------------------ geofences


def _check_geofence(radius_m: float | None, accuracy_m: float | None) -> None:
    if radius_m is not None and not MIN_RADIUS_M <= radius_m <= MAX_RADIUS_M:
        raise Invalid(f"The radius must be {MIN_RADIUS_M:g}-{MAX_RADIUS_M:g} metres")
    if accuracy_m is not None and not MIN_ACCURACY_M <= accuracy_m <= MAX_ACCURACY_M:
        raise Invalid(f"The accuracy limit must be {MIN_ACCURACY_M:g}-{MAX_ACCURACY_M:g} metres")


def list_geofences(conn: Connection, tenant_id: str, site_id: str) -> list[RowMapping]:
    get_site(conn, tenant_id, site_id)
    return repo.list_geofences(conn, site_id)


def get_geofence(conn: Connection, tenant_id: str, site_id: str, geofence_id: str) -> RowMapping:
    row = repo.get(conn, geofences, geofence_id)
    if row is None or row["tenant_id"] != tenant_id or row["site_id"] != site_id:
        raise NotFound()
    return row


def add_geofence(
    conn: Connection,
    tenant_id: str,
    by: By,
    site_id: str,
    *,
    name: str,
    lat: float,
    lng: float,
    radius_m: float,
    max_accuracy_m: float | None,
) -> RowMapping:
    _open_site(conn, tenant_id, site_id)
    accuracy = DEFAULT_MAX_ACCURACY_M if max_accuracy_m is None else max_accuracy_m
    _check_geofence(radius_m, accuracy)
    geofence_id = new_id()
    with _unique(conn, "The site already has a zone with that name"):
        repo.insert(
            conn,
            geofences,
            {
                "id": geofence_id,
                "tenant_id": tenant_id,
                "site_id": site_id,
                "name": name,
                "lat": lat,
                "lng": lng,
                "radius_m": radius_m,
                "max_accuracy_m": accuracy,
                "created_at": _now(),
            },
        )
    _record(
        conn,
        tenant_id,
        by,
        "org.geofence.created",
        "geofence",
        geofence_id,
        site_id=site_id,
        detail={"name": name, "radius_m": radius_m},
    )
    conn.commit()
    return get_geofence(conn, tenant_id, site_id, geofence_id)


def update_geofence(
    conn: Connection,
    tenant_id: str,
    by: By,
    site_id: str,
    geofence_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    get_geofence(conn, tenant_id, site_id, geofence_id)
    _check_geofence(changes.get("radius_m"), changes.get("max_accuracy_m"))
    if changes:
        with _unique(conn, "The site already has a zone with that name"):
            _apply(conn, geofences, geofence_id, changes, version)
        _record(
            conn,
            tenant_id,
            by,
            "org.geofence.updated",
            "geofence",
            geofence_id,
            site_id=site_id,
            detail={"fields": ",".join(sorted(changes))},
        )
        conn.commit()
    return get_geofence(conn, tenant_id, site_id, geofence_id)


def delete_geofence(
    conn: Connection, tenant_id: str, by: By, site_id: str, geofence_id: str
) -> None:
    row = get_geofence(conn, tenant_id, site_id, geofence_id)
    repo.delete(conn, geofences, geofence_id)
    _record(
        conn,
        tenant_id,
        by,
        "org.geofence.deleted",
        "geofence",
        geofence_id,
        site_id=site_id,
        detail={"name": row["name"]},
    )
    conn.commit()


# ----------------------------------------------------------------- teams


def get_team(conn: Connection, tenant_id: str, team_id: str) -> RowMapping:
    row = repo.get(conn, teams, team_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_teams(
    conn: Connection,
    tenant_id: str,
    reach: Reach,
    *,
    site_id: str | None,
    limit: int,
    cursor: str | None,
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_teams(
        conn, tenant_id, visible(reach), site_id=site_id, limit=limit, after=_after(cursor)
    )
    return _page(rows, limit)


def create_team(conn: Connection, tenant_id: str, by: By, site_id: str, name: str) -> RowMapping:
    _open_site(conn, tenant_id, site_id)
    team_id = new_id()
    with _unique(conn, "The site already has a team with that name"):
        repo.insert(
            conn,
            teams,
            {
                "id": team_id,
                "tenant_id": tenant_id,
                "site_id": site_id,
                "name": name,
                "created_at": _now(),
            },
        )
    _record(
        conn,
        tenant_id,
        by,
        "org.team.created",
        "team",
        team_id,
        site_id=site_id,
        detail={"name": name},
    )
    conn.commit()
    return get_team(conn, tenant_id, team_id)


def rename_team(
    conn: Connection, tenant_id: str, by: By, team_id: str, *, name: str | None, version: int | None
) -> RowMapping:
    team = get_team(conn, tenant_id, team_id)
    if name is not None:
        with _unique(conn, "The site already has a team with that name"):
            _apply(conn, teams, team_id, {"name": name}, version)
        _record(
            conn,
            tenant_id,
            by,
            "org.team.updated",
            "team",
            team_id,
            site_id=team["site_id"],
            detail={"fields": "name"},
        )
        conn.commit()
    return get_team(conn, tenant_id, team_id)


def delete_team(conn: Connection, tenant_id: str, by: By, team_id: str) -> None:
    team = get_team(conn, tenant_id, team_id)
    repo.delete(conn, teams, team_id)
    _record(
        conn,
        tenant_id,
        by,
        "org.team.deleted",
        "team",
        team_id,
        site_id=team["site_id"],
        detail={"name": team["name"]},
    )
    conn.commit()


# ----------------------------------------------------------- departments


def get_department(conn: Connection, tenant_id: str, department_id: str) -> RowMapping:
    row = repo.get(conn, departments, department_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_departments(
    conn: Connection, tenant_id: str, limit: int, cursor: str | None
) -> tuple[list[RowMapping], str | None]:
    return _page(repo.list_departments(conn, tenant_id, limit, _after(cursor)), limit)


def create_department(conn: Connection, tenant_id: str, by: By, name: str) -> RowMapping:
    department_id = new_id()
    with _unique(conn, "A department with that name already exists"):
        repo.insert(
            conn,
            departments,
            {"id": department_id, "tenant_id": tenant_id, "name": name, "created_at": _now()},
        )
    _record(
        conn,
        tenant_id,
        by,
        "org.department.created",
        "department",
        department_id,
        detail={"name": name},
    )
    conn.commit()
    return get_department(conn, tenant_id, department_id)


def rename_department(
    conn: Connection,
    tenant_id: str,
    by: By,
    department_id: str,
    *,
    name: str | None,
    version: int | None,
) -> RowMapping:
    get_department(conn, tenant_id, department_id)
    if name is not None:
        with _unique(conn, "A department with that name already exists"):
            _apply(conn, departments, department_id, {"name": name}, version)
        _record(
            conn,
            tenant_id,
            by,
            "org.department.updated",
            "department",
            department_id,
            detail={"fields": "name"},
        )
        conn.commit()
    return get_department(conn, tenant_id, department_id)


def delete_department(conn: Connection, tenant_id: str, by: By, department_id: str) -> None:
    row = get_department(conn, tenant_id, department_id)
    repo.delete(conn, departments, department_id)
    _record(
        conn,
        tenant_id,
        by,
        "org.department.deleted",
        "department",
        department_id,
        detail={"name": row["name"]},
    )
    conn.commit()
