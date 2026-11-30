"""HTTP for reading the audit log.

    GET /v1/audit-events          newest first, filterable, paged by cursor
    GET /v1/audit-events/verify   recompute the whole chain and report

Who may read: `audit.read`. Company-wide roles see every event; roles that
cover only some sites or regions see just the events about those sites (an
event is about a site when it is a change at that site, such as a role
granted there or a zone edited). Only company-wide auditors can verify the
chain, because that reads every event.
"""

import json
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import RowMapping

from app.core.db import Conn
from app.modules.org import service as org
from app.modules.roles.deps import Access, require

from . import service

router = APIRouter(tags=["audit"])


class AuditEvent(BaseModel):
    seq: int
    at: str
    actorUserId: str | None
    actorLabel: str | None
    action: str
    objectType: str | None
    objectId: str | None
    siteId: str | None
    ip: str | None
    userAgent: str | None
    requestId: str | None
    detail: dict[str, object]
    prevHash: str
    hash: str


class AuditPage(BaseModel):
    items: list[AuditEvent]
    nextCursor: int | None


class ChainReport(BaseModel):
    valid: bool
    events: int
    headSeq: int
    headHash: str
    problemSeq: int | None
    problem: str | None


def _event(r: RowMapping) -> AuditEvent:
    return AuditEvent(
        seq=r["seq"],
        at=r["at"],
        actorUserId=r["actor_user_id"],
        actorLabel=r["actor_label"],
        action=r["action"],
        objectType=r["object_type"],
        objectId=r["object_id"],
        siteId=r["site_id"],
        ip=r["ip"],
        userAgent=r["user_agent"],
        requestId=r["request_id"],
        detail=json.loads(r["detail"]),
        prevHash=r["prev_hash"],
        hash=r["hash"],
    )


@router.get("/audit-events", response_model=AuditPage)
def list_events(
    access: Annotated[Access, require("audit.read")],
    conn: Conn,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[int | None, Query(ge=1)] = None,
    action: Annotated[str | None, Query(max_length=64)] = None,
    actorUserId: Annotated[str | None, Query(max_length=64)] = None,
    objectId: Annotated[str | None, Query(max_length=64)] = None,
) -> AuditPage:
    reach = access.reach
    site_ids: frozenset[str] | None = None  # None: every event
    if not reach.tenant:
        tenant_id = access.principal.tenant_id
        site_ids = frozenset(reach.sites) | frozenset(
            org.site_ids_in_regions(conn, tenant_id, reach.regions)
        )
    page = service.list_events(
        conn,
        access.principal.tenant_id,
        limit=limit,
        cursor=cursor,
        action_prefix=action,
        actor_user_id=actorUserId,
        object_id=objectId,
        site_ids=site_ids,
    )
    return AuditPage(items=[_event(r) for r in page.items], nextCursor=page.next_cursor)


@router.get("/audit-events/verify", response_model=ChainReport)
def verify(access: Annotated[Access, require("audit.read")], conn: Conn) -> ChainReport:
    if not access.reach.tenant:
        raise HTTPException(403, "Only company-wide auditors can verify the whole log")
    v = service.verify(conn, access.principal.tenant_id)
    return ChainReport(
        valid=v.valid,
        events=v.events,
        headSeq=v.head_seq,
        headHash=v.head_hash,
        problemSeq=v.problem_seq,
        problem=v.problem,
    )
