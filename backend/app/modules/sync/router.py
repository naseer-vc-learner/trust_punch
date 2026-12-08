"""HTTP for keeping a phone's copy of the roster up to date.

    GET /v1/sync/roster     the roster snapshot, with an ETag
    GET /v1/sync/config     the attendance rules and holidays that apply to you, with an ETag

Send the ETag you were given back as `If-None-Match`: when nothing changed the
answer is `304 Not Modified` with no body, so a phone can ask often and cheaply.
What is in the snapshot is decided per part by the permission that governs it
(see service.py); this route only needs `sites.read`, which every role holds.
"""

from typing import Annotated, Any

from fastapi import APIRouter, Header, Response
from fastapi.responses import JSONResponse

from app.core import svc
from app.core.db import Conn
from app.modules.roles.deps import Access, require
from app.rbac.policy import Reach

from . import service

router = APIRouter(tags=["sync"])

_HEADERS = {"Cache-Control": "private, no-cache"}


def _matches(header: str | None, tag: str) -> bool:
    """Whether an If-None-Match header names this tag (weak marks and lists allowed)."""
    if not header:
        return False
    wanted = tag.removeprefix("W/")
    return any(part.strip().removeprefix("W/") == wanted for part in header.split(","))


def _answer(snapshot: dict[str, Any], if_none_match: str | None) -> Response:
    tag = service.etag(snapshot)
    headers = {**_HEADERS, "ETag": tag}
    if _matches(if_none_match, tag):
        return Response(status_code=304, headers=headers)
    return JSONResponse({**snapshot, "generatedAt": svc.now()}, headers=headers)


@router.get(
    "/sync/roster",
    response_model=dict[str, Any],
    responses={304: {"description": "Nothing changed since the ETag sent in If-None-Match"}},
)
def roster(
    access: Annotated[Access, require("sites.read")],
    conn: Conn,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    principal = access.principal

    def reach(permission: str) -> Reach:
        return Access(principal, access.actor, permission).reach

    snapshot = service.build(
        conn,
        principal.tenant_id,
        principal.user_id,
        sites_reach=access.reach,
        people_reach=reach("users.read"),
        shifts_reach=reach("shifts.read"),
        jobs_reach=reach("jobs.read"),
    )
    return _answer(snapshot, if_none_match)


@router.get(
    "/sync/config",
    response_model=dict[str, Any],
    responses={304: {"description": "Nothing changed since the ETag sent in If-None-Match"}},
)
def config(
    access: Annotated[Access, require("sites.read")],
    conn: Conn,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    principal = access.principal
    snapshot = service.config(conn, principal.tenant_id, principal.user_id)
    return _answer(snapshot, if_none_match)
