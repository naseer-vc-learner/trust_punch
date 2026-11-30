"""Contractor agencies: their cap on contractors, and documents that expire.

Rules:
- Names are unique in the company. Agencies are archived, never deleted; an
  archived agency takes no new contractors and no new documents.
- `headcount_cap` (NULL: no limit) is how many of the agency's contractors may
  be active at once. The cap can't be set below the number already active.
  Adding or reactivating a contractor over the cap is refused with 409
  `headcount_cap_reached`; the employees module asks `require_room()`.
- A document expires at the end of its `expires_on` day. It reads as `valid`,
  `expiring` (within EXPIRY_WARNING_DAYS), `expired`, or `no_expiry`. The
  server only reports this; it doesn't stop a contractor working because a
  document lapsed (that is a decision for a person, and a later policy).
- Every change is audited in the same transaction. Every function commits.
"""

from collections.abc import Collection
from datetime import date, timedelta
from typing import Any

from sqlalchemy import Connection, RowMapping

from app.core import svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound
from app.core.ids import new_id
from app.modules.audit import service as audit

from . import repo
from .models import agencies, agency_documents

EXPIRY_WARNING_DAYS = 30
MAX_HEADCOUNT_CAP = 100_000
KINDS = ("licence", "insurance", "contract", "certificate", "other")


class CapReached(Conflict):
    code = "headcount_cap_reached"


def _record(
    conn: Connection,
    tenant_id: str,
    by: By,
    action: str,
    object_type: str,
    object_id: str,
    detail: dict[str, Any] | None = None,
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        **by.audit(),
        object_type=object_type,
        object_id=object_id,
        detail=detail,
    )


# ---------------------------------------------------------------- agencies


def get(conn: Connection, tenant_id: str, agency_id: str) -> RowMapping:
    row = repo.get(conn, agencies, agency_id)
    if row is None or row["tenant_id"] != tenant_id:
        raise NotFound()
    return row


def list_agencies(
    conn: Connection, tenant_id: str, *, include_archived: bool, limit: int, cursor: str | None
) -> tuple[list[RowMapping], str | None]:
    rows = repo.list_agencies(
        conn,
        tenant_id,
        include_archived=include_archived,
        limit=limit,
        after=svc.after(cursor),
    )
    return svc.page(rows, limit)


def _check_cap(cap: int | None) -> None:
    if cap is not None and not 0 <= cap <= MAX_HEADCOUNT_CAP:
        raise Invalid(f"The headcount cap must be between 0 and {MAX_HEADCOUNT_CAP}")


def create(
    conn: Connection,
    tenant_id: str,
    by: By,
    *,
    name: str,
    contact: str | None,
    headcount_cap: int | None,
) -> RowMapping:
    _check_cap(headcount_cap)
    agency_id = new_id()
    with svc.unique(conn, "There is already an agency with that name"):
        repo.insert(
            conn,
            agencies,
            {
                "id": agency_id,
                "tenant_id": tenant_id,
                "name": name,
                "contact": contact,
                "headcount_cap": headcount_cap,
                "created_at": svc.now(),
            },
        )
    _record(conn, tenant_id, by, "agencies.agency.created", "agency", agency_id, {"name": name})
    conn.commit()
    return get(conn, tenant_id, agency_id)


def update(
    conn: Connection,
    tenant_id: str,
    by: By,
    agency_id: str,
    changes: dict[str, Any],
    version: int | None,
    *,
    headcount: int,
) -> RowMapping:
    """[changes]: name, contact, headcount_cap. [headcount]: contractors active now."""
    get(conn, tenant_id, agency_id)
    if "headcount_cap" in changes:
        _check_cap(changes["headcount_cap"])
        cap = changes["headcount_cap"]
        if cap is not None and cap < headcount:
            raise Invalid(
                f"{headcount} contractors are active; deactivate some before lowering the cap to {cap}"
            )
    if changes:
        with svc.unique(conn, "There is already an agency with that name"):
            svc.apply(conn, agencies, agency_id, changes, version)
        _record(
            conn,
            tenant_id,
            by,
            "agencies.agency.updated",
            "agency",
            agency_id,
            {"fields": ",".join(sorted(changes))},
        )
        conn.commit()
    return get(conn, tenant_id, agency_id)


def archive(conn: Connection, tenant_id: str, by: By, agency_id: str, *, headcount: int) -> None:
    agency = get(conn, tenant_id, agency_id)
    if agency["archived_at"] is not None:
        return
    if headcount:
        raise Conflict(f"{headcount} contractors are still active; deactivate them first")
    svc.apply(conn, agencies, agency_id, {"archived_at": svc.now()}, None)
    _record(
        conn,
        tenant_id,
        by,
        "agencies.agency.archived",
        "agency",
        agency_id,
        {"name": agency["name"]},
    )
    conn.commit()


def open_for_work(conn: Connection, tenant_id: str, agency_id: str) -> RowMapping:
    """The agency, if it takes contractors (exists and isn't archived), with
    its row locked so the headcount that follows can't be outrun."""
    agency = get(conn, tenant_id, agency_id)
    if agency["archived_at"] is not None:
        raise Conflict("That agency is archived")
    repo.lock(conn, agency_id)
    return agency


def require_room(agency: RowMapping, active_now: int) -> None:
    """Refuses one more active contractor when the cap is already reached."""
    cap = agency["headcount_cap"]
    if cap is not None and active_now >= cap:
        raise CapReached(f"{agency['name']} is at its limit of {cap} contractors")


# --------------------------------------------------------------- documents


def status_of(expires_on: str | None, today: str | None = None) -> str:
    if expires_on is None:
        return "no_expiry"
    today = today or svc.today()
    if expires_on < today:
        return "expired"
    if expires_on <= warn_until(today):
        return "expiring"
    return "valid"


def warn_until(today: str, days: int = EXPIRY_WARNING_DAYS) -> str:
    return (date.fromisoformat(today) + timedelta(days=days)).isoformat()


def document_counts(conn: Connection, agency_ids: Collection[str]) -> dict[str, tuple[int, int]]:
    """(expired, expiring soon) per agency, as of today."""
    today = svc.today()
    return repo.document_counts(conn, agency_ids, today, warn_until(today))


def list_documents(conn: Connection, tenant_id: str, agency_id: str) -> list[RowMapping]:
    get(conn, tenant_id, agency_id)
    return repo.documents_of(conn, agency_id)


def get_document(conn: Connection, tenant_id: str, agency_id: str, document_id: str) -> RowMapping:
    row = repo.get_document(conn, document_id)
    if row is None or row["tenant_id"] != tenant_id or row["agency_id"] != agency_id:
        raise NotFound()
    return row


def expiring_documents(
    conn: Connection, tenant_id: str, *, within_days: int, only_expired: bool, limit: int
) -> list[RowMapping]:
    """Documents expired or due to expire within [within_days] days (only the
    already-expired ones with [only_expired]), soonest first."""
    today = svc.today()
    return repo.documents_expiring(
        conn,
        tenant_id,
        on_or_before=warn_until(today, within_days),
        expired_only_before=today if only_expired else None,
        limit=limit,
    )


def add_document(
    conn: Connection,
    tenant_id: str,
    by: By,
    agency_id: str,
    *,
    kind: str,
    title: str,
    reference: str | None,
    expires_on: str | None,
) -> RowMapping:
    agency = get(conn, tenant_id, agency_id)
    if agency["archived_at"] is not None:
        raise Conflict("That agency is archived")
    document_id = new_id()
    repo.insert(
        conn,
        agency_documents,
        {
            "id": document_id,
            "tenant_id": tenant_id,
            "agency_id": agency_id,
            "kind": kind,
            "title": title,
            "reference": reference,
            "expires_on": expires_on,
            "created_at": svc.now(),
        },
    )
    _record(
        conn,
        tenant_id,
        by,
        "agencies.document.added",
        "agency",
        agency_id,
        {"kind": kind, "document_id": document_id},
    )
    conn.commit()
    return get_document(conn, tenant_id, agency_id, document_id)


def update_document(
    conn: Connection,
    tenant_id: str,
    by: By,
    agency_id: str,
    document_id: str,
    changes: dict[str, Any],
    version: int | None,
) -> RowMapping:
    get_document(conn, tenant_id, agency_id, document_id)
    if changes:
        svc.apply(conn, agency_documents, document_id, changes, version)
        _record(
            conn,
            tenant_id,
            by,
            "agencies.document.updated",
            "agency",
            agency_id,
            {"fields": ",".join(sorted(changes)), "document_id": document_id},
        )
        conn.commit()
    return get_document(conn, tenant_id, agency_id, document_id)


def delete_document(
    conn: Connection, tenant_id: str, by: By, agency_id: str, document_id: str
) -> None:
    doc = get_document(conn, tenant_id, agency_id, document_id)
    repo.delete(conn, agency_documents, document_id)
    _record(
        conn,
        tenant_id,
        by,
        "agencies.document.removed",
        "agency",
        agency_id,
        {"kind": doc["kind"], "document_id": document_id},
    )
    conn.commit()
