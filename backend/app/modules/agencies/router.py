"""HTTP for contractor agencies and their documents.

    /v1/agencies                     list, create, get, change, archive (DELETE)
    /v1/agencies/{id}/documents      list, add, change, remove
    /v1/agency-documents             documents expired or due to expire, across agencies

Anyone whose `users.read` reaches a site, region or team may read agencies (a
site admin has to pick one when adding a contractor); making or changing an
agency or its documents is for company-wide roles. The headcount shown is
the number of contractors active now.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Path, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core import pagination
from app.core.actor import By
from app.core.db import Conn
from app.core.schemas import Day, Line, Name, Page, Strict
from app.modules.employees import service as employees
from app.modules.roles.deps import Access, require

from . import service

router = APIRouter(tags=["agencies"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Limit = Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)]
Cursor = Annotated[str | None, Query(max_length=200)]
Kind = Literal["licence", "insurance", "contract", "certificate", "other"]


class Stamped(BaseModel):
    id: str
    version: int
    createdAt: str
    updatedAt: str | None


class AgencyOut(Stamped):
    name: str
    contact: str | None
    headcountCap: int | None
    headcount: int
    expiredDocuments: int
    expiringDocuments: int
    archivedAt: str | None


class DocumentOut(Stamped):
    agencyId: str
    kind: str
    title: str
    reference: str | None
    expiresOn: str | None
    status: str  # valid | expiring | expired | no_expiry


class AgencyCreate(Strict):
    name: Name
    contact: Line | None = None
    headcountCap: int | None = Field(default=None, ge=0, le=service.MAX_HEADCOUNT_CAP)


class AgencyPatch(Strict):
    name: Name | None = None
    contact: Line | None = None
    headcountCap: int | None = Field(default=None, ge=0, le=service.MAX_HEADCOUNT_CAP)
    version: int | None = None


class DocumentCreate(Strict):
    kind: Kind
    title: Name
    reference: Line | None = None
    expiresOn: Day | None = None


class DocumentPatch(Strict):
    kind: Kind | None = None
    title: Name | None = None
    reference: Line | None = None
    expiresOn: Day | None = None
    version: int | None = None


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _read_allowed(access: Access) -> None:
    r = access.reach
    if not (r.tenant or r.regions or r.sites or r.teams):
        raise HTTPException(403, "You don't have permission for this")


def _company_wide(access: Access) -> None:
    if not access.reach.tenant:
        raise HTTPException(403, "Only company-wide roles may change agencies")


def _agency(conn: Conn, rows: list[RowMapping]) -> list[AgencyOut]:
    ids = [r["id"] for r in rows]
    heads = employees.headcounts(conn, ids)
    docs = service.document_counts(conn, ids)
    return [
        AgencyOut(
            id=r["id"],
            version=r["version"],
            createdAt=r["created_at"],
            updatedAt=r["updated_at"],
            name=r["name"],
            contact=r["contact"],
            headcountCap=r["headcount_cap"],
            headcount=heads.get(r["id"], 0),
            expiredDocuments=docs.get(r["id"], (0, 0))[0],
            expiringDocuments=docs.get(r["id"], (0, 0))[1],
            archivedAt=r["archived_at"],
        )
        for r in rows
    ]


def _document(r: RowMapping) -> DocumentOut:
    return DocumentOut(
        id=r["id"],
        version=r["version"],
        createdAt=r["created_at"],
        updatedAt=r["updated_at"],
        agencyId=r["agency_id"],
        kind=r["kind"],
        title=r["title"],
        reference=r["reference"],
        expiresOn=r["expires_on"],
        status=service.status_of(r["expires_on"]),
    )


def _changes(body: BaseModel, rename: dict[str, str]) -> dict[str, object]:
    sent = body.model_dump(exclude={"version"}, exclude_unset=True)
    return {rename.get(k, k): v for k, v in sent.items()}


# ---------------------------------------------------------------- agencies


@router.get("/agencies", response_model=Page[AgencyOut])
def list_agencies(
    access: Annotated[Access, require("users.read")],
    conn: Conn,
    includeArchived: bool = False,
    limit: Limit = pagination.DEFAULT_LIMIT,
    cursor: Cursor = None,
) -> Page[AgencyOut]:
    _read_allowed(access)
    rows, nxt = service.list_agencies(
        conn, _tenant(access), include_archived=includeArchived, limit=limit, cursor=cursor
    )
    return Page(items=_agency(conn, rows), nextCursor=nxt)


@router.post("/agencies", response_model=AgencyOut, status_code=201)
def create_agency(
    body: AgencyCreate, access: Annotated[Access, require("users.create")], conn: Conn
) -> AgencyOut:
    _company_wide(access)
    row = service.create(
        conn,
        _tenant(access),
        _by(access),
        name=body.name,
        contact=body.contact,
        headcount_cap=body.headcountCap,
    )
    return _agency(conn, [row])[0]


@router.get("/agencies/{agency_id}", response_model=AgencyOut)
def get_agency(
    agency_id: Id, access: Annotated[Access, require("users.read")], conn: Conn
) -> AgencyOut:
    _read_allowed(access)
    return _agency(conn, [service.get(conn, _tenant(access), agency_id)])[0]


@router.patch("/agencies/{agency_id}", response_model=AgencyOut)
def update_agency(
    agency_id: Id,
    body: AgencyPatch,
    access: Annotated[Access, require("users.create")],
    conn: Conn,
) -> AgencyOut:
    _company_wide(access)
    changes = _changes(body, {"headcountCap": "headcount_cap"})
    if "name" in changes and changes["name"] is None:
        raise HTTPException(422, "The name can't be empty")
    row = service.update(
        conn,
        _tenant(access),
        _by(access),
        agency_id,
        changes,
        body.version,
        headcount=employees.headcounts(conn, [agency_id]).get(agency_id, 0),
    )
    return _agency(conn, [row])[0]


@router.delete("/agencies/{agency_id}", status_code=204)
def archive_agency(
    agency_id: Id, access: Annotated[Access, require("users.create")], conn: Conn
) -> Response:
    """Archives the agency: it takes no new contractors. Refused while any are active."""
    _company_wide(access)
    service.archive(
        conn,
        _tenant(access),
        _by(access),
        agency_id,
        headcount=employees.headcounts(conn, [agency_id]).get(agency_id, 0),
    )
    return Response(status_code=204)


# --------------------------------------------------------------- documents


@router.get("/agencies/{agency_id}/documents", response_model=list[DocumentOut])
def list_documents(
    agency_id: Id, access: Annotated[Access, require("users.read")], conn: Conn
) -> list[DocumentOut]:
    _read_allowed(access)
    return [_document(r) for r in service.list_documents(conn, _tenant(access), agency_id)]


@router.post("/agencies/{agency_id}/documents", response_model=DocumentOut, status_code=201)
def add_document(
    agency_id: Id,
    body: DocumentCreate,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> DocumentOut:
    _company_wide(access)
    row = service.add_document(
        conn,
        _tenant(access),
        _by(access),
        agency_id,
        kind=body.kind,
        title=body.title,
        reference=body.reference,
        expires_on=body.expiresOn,
    )
    return _document(row)


@router.patch("/agencies/{agency_id}/documents/{document_id}", response_model=DocumentOut)
def update_document(
    agency_id: Id,
    document_id: Id,
    body: DocumentPatch,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> DocumentOut:
    _company_wide(access)
    changes = _changes(body, {"expiresOn": "expires_on"})
    for required in ("kind", "title"):
        if required in changes and changes[required] is None:
            raise HTTPException(422, f"The {required} can't be empty")
    row = service.update_document(
        conn, _tenant(access), _by(access), agency_id, document_id, changes, body.version
    )
    return _document(row)


@router.delete("/agencies/{agency_id}/documents/{document_id}", status_code=204)
def delete_document(
    agency_id: Id,
    document_id: Id,
    access: Annotated[Access, require("users.update")],
    conn: Conn,
) -> Response:
    _company_wide(access)
    service.delete_document(conn, _tenant(access), _by(access), agency_id, document_id)
    return Response(status_code=204)


@router.get("/agency-documents", response_model=list[DocumentOut])
def expiring_documents(
    access: Annotated[Access, require("users.read")],
    conn: Conn,
    withinDays: Annotated[int, Query(ge=0, le=365)] = service.EXPIRY_WARNING_DAYS,
    onlyExpired: bool = False,
    limit: Annotated[int, Query(ge=1, le=pagination.MAX_LIMIT)] = pagination.MAX_LIMIT,
) -> list[DocumentOut]:
    """Documents of live agencies that are expired or run out within `withinDays` days."""
    _read_allowed(access)
    rows = service.expiring_documents(
        conn, _tenant(access), within_days=withinDays, only_expired=onlyExpired, limit=limit
    )
    return [_document(r) for r in rows]
