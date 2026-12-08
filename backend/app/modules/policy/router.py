"""HTTP for attendance rules.

    GET  /v1/policies                  the rule sets, with what was published
    POST /v1/policies                  start one for the company, a region or a site (a draft)
    GET  /v1/policies/{id}
    PATCH /v1/policies/{id}            change the name or the draft
    POST /v1/policies/{id}/publish     put the draft in force from a day (today or later)
    POST /v1/policies:simulate         try rules on past days: what would have changed

Reading follows `policies.read`: everyone who may read sees the company's rules
(they apply to their place too), and their own regions' and sites'. Writing needs
`policies.edit` or `policies.publish` over the place, and company-wide rules need
a company-wide role. Publishing asks for a fresh two-factor code from anyone who
has two-factor on. Anything out of reach looks missing.
"""

from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid, NotFound
from app.core.schemas import Day, Name, Page, Strict
from app.modules.employees import service as employees
from app.modules.org import service as org
from app.modules.roles.deps import Access, require
from app.rbac.policy import Reach, Resource

from . import service
from .rules import Rules

router = APIRouter(tags=["policies"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Ref = Annotated[str, Field(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]


class VersionOut(BaseModel):
    number: int
    effectiveFrom: str
    publishedAt: str
    publishedBy: str | None
    rules: Rules


class PolicyOut(BaseModel):
    id: str
    version: int  # send it back when changing or publishing
    createdAt: str
    updatedAt: str | None
    name: str
    regionId: str | None
    siteId: str | None
    draft: Rules | None  # waiting to be published
    published: list[VersionOut]  # newest first


class PolicyCreate(Strict):
    regionId: Ref | None = None  # neither: the whole company
    siteId: Ref | None = None
    name: Name
    rules: Rules = Rules()


class PolicyUpdate(Strict):
    name: Name | None = None
    rules: Rules | None = None
    version: int | None = Field(None, ge=1)


class Publish(Strict):
    effectiveFrom: Day
    version: int = Field(ge=1)


class Simulate(Strict):
    regionId: Ref | None = None
    siteId: Ref | None = None
    rules: Rules
    first: Day = Field(alias="from")
    last: Day = Field(alias="to")


class DayNumbers(BaseModel):
    status: str
    workedMinutes: int
    payableMinutes: int
    overtimeMinutes: int
    lateMinutes: int
    earlyLeaveMinutes: int
    breakDeductedMinutes: int
    flags: list[str]


class Change(BaseModel):
    employeeId: str
    code: str
    name: str
    day: str
    before: DayNumbers
    after: DayNumbers


class Totals(BaseModel):
    workedMinutes: int
    payableMinutes: int
    overtimeMinutes: int
    lateDays: int
    absentDays: int
    halfDays: int


class Simulation(BaseModel):
    people: int
    daysCompared: int
    daysChanged: int
    daysOverridden: int  # days a more specific place's own rules still decide
    before: Totals
    after: Totals
    changes: list[Change]
    truncated: bool  # more days changed than are listed


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _out(row: RowMapping, published: list[RowMapping]) -> PolicyOut:
    return PolicyOut(
        id=row["id"],
        version=row["version"],
        createdAt=row["created_at"],
        updatedAt=row["updated_at"],
        name=row["name"],
        regionId=row["region_id"],
        siteId=row["site_id"],
        draft=None if row["draft"] is None else service.load_rules(row["draft"]),
        published=[
            VersionOut(
                number=v["number"],
                effectiveFrom=v["effective_from"],
                publishedAt=v["published_at"],
                publishedBy=v["published_by"],
                rules=service.load_rules(v["rules"]),
            )
            for v in published
        ],
    )


def _one(conn: Conn, row: RowMapping) -> PolicyOut:
    return _out(row, service.versions(conn, [row["id"]]).get(row["id"], []))


# ------------------------------------------------------------ who reaches what


def _visible(access: Access, conn: Conn) -> tuple[bool, set[str], set[str]]:
    """(the whole company, else the regions and the sites whose rules may be read).
    A site's reader also reads its region's rules: they apply there."""
    reach: Reach = access.reach
    if reach.tenant:
        return True, set(), set()
    if not (reach.regions or reach.sites or reach.teams):
        raise HTTPException(403, "You don't have permission for this")
    sites = set(org.visible_site_ids(conn, _tenant(access), reach) or ())
    regions = set(reach.regions)
    for site_id in sites:
        region = org.get_site(conn, _tenant(access), site_id)["region_id"]
        if region is not None:
            regions.add(region)
    return False, regions, sites


def _readable(access: Access, conn: Conn, policy_id: str) -> RowMapping:
    row = service.get(conn, _tenant(access), policy_id)
    everything, regions, sites = _visible(access, conn)
    if everything or row["scope"] == "company":
        return row
    if row["region_id"] in regions or row["site_id"] in sites:
        return row
    raise NotFound()


def _may_write(access: Access, conn: Conn, region_id: str | None, site_id: str | None) -> None:
    """The caller's permission covers the place named in a request body: a place
    out of reach looks like no such place."""
    if region_id is not None and site_id is not None:
        raise Invalid("Rules are for a region or a site, not both")
    if site_id is not None:
        try:
            site = org.get_site(conn, _tenant(access), site_id)
        except NotFound:
            raise Invalid("There is no such site") from None
        if not access.allows(org.site_resource(site)):
            raise Invalid("There is no such site")
    elif region_id is not None:
        try:
            org.get_region(conn, _tenant(access), region_id)
        except NotFound:
            raise Invalid("There is no such region") from None
        if not access.allows(Resource(_tenant(access), region_id=region_id)):
            raise Invalid("There is no such region")
    elif not access.reach.tenant:
        raise HTTPException(403, "Only company-wide roles may write the company's rules")


def _writable(access: Access, conn: Conn, policy_id: str) -> RowMapping:
    """An existing rule set the caller may change, else it looks missing (or, for
    the company's rules, which everyone reading can see, is forbidden)."""
    row = service.get(conn, _tenant(access), policy_id)
    if row["scope"] == "company":
        if not access.reach.tenant:
            raise HTTPException(403, "Only company-wide roles may write the company's rules")
    elif row["site_id"] is not None:
        access.check(org.site_resource(org.get_site(conn, _tenant(access), row["site_id"])))
    else:
        access.check(Resource(_tenant(access), region_id=row["region_id"]))
    return row


# ------------------------------------------------------------------- routes


@router.get("/policies")
def list_policies(
    access: Annotated[Access, require("policies.read")],
    conn: Conn,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[PolicyOut]:
    everything, regions, sites = _visible(access, conn)
    rows, next_cursor = service.list_policies(
        conn,
        _tenant(access),
        tenant_wide=everything,
        region_ids=regions,
        site_ids=sites,
        limit=limit,
        cursor=cursor,
    )
    published = service.versions(conn, [r["id"] for r in rows])
    return Page(items=[_out(r, published.get(r["id"], [])) for r in rows], nextCursor=next_cursor)


@router.post("/policies", status_code=201)
def create_policy(
    body: PolicyCreate,
    access: Annotated[Access, require("policies.edit")],
    conn: Conn,
    response: Response,
) -> PolicyOut:
    _may_write(access, conn, body.regionId, body.siteId)
    row = service.create(
        conn,
        _tenant(access),
        _by(access),
        region_id=body.regionId,
        site_id=body.siteId,
        name=body.name,
        rules=body.rules,
    )
    response.headers["Location"] = f"/v1/policies/{row['id']}"
    return _one(conn, row)


@router.get("/policies/{policy_id}")
def get_policy(
    policy_id: Id, access: Annotated[Access, require("policies.read")], conn: Conn
) -> PolicyOut:
    return _one(conn, _readable(access, conn, policy_id))


@router.patch("/policies/{policy_id}")
def update_policy(
    policy_id: Id,
    body: PolicyUpdate,
    access: Annotated[Access, require("policies.edit")],
    conn: Conn,
) -> PolicyOut:
    _writable(access, conn, policy_id)
    row = service.update(
        conn,
        _tenant(access),
        _by(access),
        policy_id,
        name=body.name,
        rules=body.rules,
        version=body.version,
    )
    return _one(conn, row)


@router.post("/policies/{policy_id}/publish")
def publish_policy(
    policy_id: Id,
    body: Publish,
    access: Annotated[Access, require("policies.publish", step_up=True)],
    conn: Conn,
) -> PolicyOut:
    _writable(access, conn, policy_id)
    row = service.publish(
        conn,
        _tenant(access),
        _by(access),
        policy_id,
        effective_from=body.effectiveFrom,
        version=body.version,
    )
    return _one(conn, row)


@router.post("/policies:simulate")
def simulate(
    body: Simulate, access: Annotated[Access, require("policies.edit")], conn: Conn
) -> Simulation:
    _may_write(access, conn, body.regionId, body.siteId)
    tenant_id = _tenant(access)
    days = service.check_range(conn, tenant_id, body.siteId, body.first, body.last)
    # The people whose home is in that place (those who have left since too).
    reach = (
        Reach(regions=frozenset({body.regionId}))
        if body.regionId is not None
        else Reach(tenant=True)
    )
    people: list[RowMapping] = []
    cursor: str | None = None
    while True:
        rows, cursor = employees.list_employees(
            conn,
            tenant_id,
            reach,
            access.principal.user_id,
            site_id=body.siteId,
            team_id=None,
            agency_id=None,
            kind=None,
            status=None,
            search=None,
            limit=pagination.MAX_LIMIT,
            cursor=cursor,
        )
        people += rows
        if len(people) * days > service.MAX_SIMULATE_PERSON_DAYS:
            raise Invalid("That is too much to try at once; fewer days, or one site")
        if cursor is None:
            break
    result: dict[str, Any] = service.simulate(
        conn,
        tenant_id,
        scope=service.scope_of(body.regionId, body.siteId),
        rules=body.rules,
        people=people,
        first_day=body.first,
        last_day=body.last,
    )
    return Simulation.model_validate(result)
