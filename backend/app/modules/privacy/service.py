"""Consent and face templates.

Rules:
- Nothing biometric is stored without a recorded agreement. A person agrees to
  one notice (`face` or `location`) at one version of its text; the server
  checks the version sent is the one in force, so an app showing old wording is
  told (409 `notice_changed`) and shows the new text.
- At most one agreement of a kind is in force per person. Agreeing again to the
  same wording changes nothing; agreeing to a newer wording replaces the old one
  (the old row stays as the record).
- Withdrawing a face agreement **deletes that person's face templates in the
  same transaction**. So does a person leaving. Withdrawing a location
  agreement only records it.
- A template is the numbers from one photo (never the photo): 192 finite
  numbers for `mobilefacenet-192`. They are sealed with AES-256-GCM under a key
  that exists only for that company, bound to the template's own row. An
  upload replaces all the person's existing templates (re-enrolment), up to
  MAX_TEMPLATES, and needs a face agreement in force. The numbers are never
  returned by the API, logged or audited; only counts are.
- Everything is audited in the same transaction, with the person's site.
  Every function that changes data commits.
"""

import struct
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Connection, RowMapping

from app.core import crypto, svc
from app.core.actor import By
from app.core.domain import Conflict, Invalid, NotFound
from app.core.ids import new_id
from app.modules.audit import service as audit

from . import repo
from .notices import NOTICES, Notice

KINDS = tuple(NOTICES)
MODELS = {"mobilefacenet-192": 192}  # model -> how many numbers one template has
MAX_TEMPLATES = 12
MAX_ABS_VALUE = 1000.0
KEY_ID = "master-v1"
PURPOSE = "face-template"


class NoticeChanged(Conflict):
    code = "notice_changed"


class ConsentRequired(Conflict):
    code = "consent_required"


def notice(kind: str) -> Notice:
    try:
        return NOTICES[kind]
    except KeyError:
        raise Invalid("There is no such notice") from None


def _record(
    conn: Connection,
    tenant_id: str,
    by: By,
    action: str,
    employee_id: str,
    site_id: str | None,
    detail: dict[str, Any] | None = None,
) -> None:
    audit.record(
        conn,
        tenant_id,
        action,
        **by.audit(),
        object_type="employee",
        object_id=employee_id,
        site_id=site_id,
        detail=detail,
    )


# ---------------------------------------------------------------- consent


def consents_of(conn: Connection, employee_id: str) -> list[RowMapping]:
    return repo.consents_of(conn, employee_id)


def get_consent(conn: Connection, tenant_id: str, employee_id: str, consent_id: str) -> RowMapping:
    row = repo.get_consent(conn, consent_id)
    if row is None or row["tenant_id"] != tenant_id or row["employee_id"] != employee_id:
        raise NotFound()
    return row


def record_consent(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee: RowMapping,
    *,
    kind: str,
    text_version: str,
    device_id: str | None,
    own: bool,
) -> tuple[RowMapping, bool]:
    """Records that [employee] agreed to the [kind] notice at [text_version].
    Returns (the agreement in force, whether it is new). [own]: the person
    recorded it themselves, rather than someone with them."""
    current = notice(kind)
    if text_version != current.version:
        raise NoticeChanged(
            f"The wording has changed; show version {current.version} and ask again"
        )
    if employee["status"] != "active":
        raise Conflict("That employee is inactive")
    existing = repo.active_consent(conn, employee["id"], kind)
    if existing is not None and existing["text_version"] == text_version:
        return existing, False
    consent_id = new_id()
    repo.insert_consent(
        conn,
        {
            "id": consent_id,
            "tenant_id": tenant_id,
            "employee_id": employee["id"],
            "kind": kind,
            "text_version": text_version,
            "given_at": svc.now(),
            "captured_by": by.user_id,
            "source": "self" if own else "assisted",
            "device_id": device_id,
        },
    )
    if existing is not None:
        repo.update_consent(conn, existing["id"], {"replaced_by": consent_id})
    _record(
        conn,
        tenant_id,
        by,
        "privacy.consent.recorded",
        employee["id"],
        employee["home_site_id"],
        {"kind": kind, "version": text_version, "source": "self" if own else "assisted"},
    )
    conn.commit()
    return get_consent(conn, tenant_id, employee["id"], consent_id), True


def withdraw(
    conn: Connection, tenant_id: str, by: By, employee: RowMapping, consent_id: str
) -> tuple[RowMapping, int]:
    """Withdraws an agreement. For `face`, the person's templates are deleted
    in the same transaction. Returns (the agreement, templates deleted).
    Withdrawing twice changes nothing."""
    row = get_consent(conn, tenant_id, employee["id"], consent_id)
    if row["withdrawn_at"] is not None:
        return row, 0
    repo.update_consent(conn, consent_id, {"withdrawn_at": svc.now(), "withdrawn_by": by.user_id})
    deleted = repo.delete_templates(conn, employee["id"]) if row["kind"] == "face" else 0
    _record(
        conn,
        tenant_id,
        by,
        "privacy.consent.withdrawn",
        employee["id"],
        employee["home_site_id"],
        {"kind": row["kind"], "templates_deleted": deleted},
    )
    conn.commit()
    return get_consent(conn, tenant_id, employee["id"], consent_id), deleted


def end_all(conn: Connection, tenant_id: str, by: By, employee: RowMapping) -> tuple[int, int]:
    """For a person who leaves: withdraws every agreement in force and deletes
    their templates. Returns (agreements withdrawn, templates deleted). No
    commit: the caller's own change goes in the same transaction."""
    withdrawn = 0
    for row in repo.consents_of(conn, employee["id"]):
        if row["withdrawn_at"] is None and row["replaced_by"] is None:
            repo.update_consent(
                conn, row["id"], {"withdrawn_at": svc.now(), "withdrawn_by": by.user_id}
            )
            withdrawn += 1
    deleted = repo.delete_templates(conn, employee["id"])
    if withdrawn or deleted:
        _record(
            conn,
            tenant_id,
            by,
            "privacy.consent.ended_on_leaving",
            employee["id"],
            employee["home_site_id"],
            {"consents_withdrawn": withdrawn, "templates_deleted": deleted},
        )
    return withdrawn, deleted


# ------------------------------------------------------------- templates


def _check_template(model: str, embedding: Sequence[float]) -> None:
    size = MODELS.get(model)
    if size is None:
        raise Invalid("That face model is not supported")
    if len(embedding) != size:
        raise Invalid(f"A {model} template has {size} numbers")
    if any(abs(v) > MAX_ABS_VALUE for v in embedding):
        raise Invalid("A template number is out of range")
    if not any(embedding):
        raise Invalid("A template can't be all zeros")


def _aad(tenant_id: str, employee_id: str, template_id: str) -> bytes:
    return f"{tenant_id}|{employee_id}|{template_id}".encode()


def _pack(embedding: Sequence[float]) -> bytes:
    return struct.pack(f"<{len(embedding)}f", *embedding)


def upload_templates(
    conn: Connection,
    tenant_id: str,
    by: By,
    employee: RowMapping,
    *,
    consent_id: str,
    model: str,
    templates: Sequence[tuple[str | None, str | None, Sequence[float]]],
) -> list[RowMapping]:
    """Replaces the person's templates with [templates] (angle, source, numbers).
    Needs a face agreement in force, named by [consent_id]."""
    if not 1 <= len(templates) <= MAX_TEMPLATES:
        raise Invalid(f"Send 1 to {MAX_TEMPLATES} templates")
    for _, _, embedding in templates:
        _check_template(model, embedding)
    if employee["status"] != "active":
        raise Conflict("That employee is inactive")
    try:
        consent = get_consent(conn, tenant_id, employee["id"], consent_id)
    except NotFound:
        raise ConsentRequired("Record the face agreement first") from None
    in_force = repo.active_consent(conn, employee["id"], "face")
    if consent["kind"] != "face" or in_force is None or in_force["id"] != consent["id"]:
        raise ConsentRequired("That is not a face agreement in force")

    repo.delete_templates(conn, employee["id"])
    now = svc.now()
    rows = []
    for angle, source, embedding in templates:
        template_id = new_id()
        rows.append(
            {
                "id": template_id,
                "tenant_id": tenant_id,
                "employee_id": employee["id"],
                "consent_id": consent["id"],
                "model": model,
                "angle": angle,
                "source": source,
                "key_id": KEY_ID,
                "ciphertext": crypto.encrypt(
                    PURPOSE,
                    tenant_id,
                    _pack(embedding),
                    _aad(tenant_id, employee["id"], template_id),
                ),
                "created_at": now,
            }
        )
    repo.insert_templates(conn, rows)
    _record(
        conn,
        tenant_id,
        by,
        "privacy.face_templates.uploaded",
        employee["id"],
        employee["home_site_id"],
        {"count": len(rows), "model": model},
    )
    conn.commit()
    return repo.templates_of(conn, employee["id"])


def templates_of(conn: Connection, employee_id: str) -> list[RowMapping]:
    return repo.templates_of(conn, employee_id)


def delete_templates(conn: Connection, tenant_id: str, by: By, employee: RowMapping) -> int:
    """Deletes all of the person's templates (an administrator's decision, or
    the person's request). Returns how many."""
    deleted = repo.delete_templates(conn, employee["id"])
    if deleted:
        _record(
            conn,
            tenant_id,
            by,
            "privacy.face_templates.deleted",
            employee["id"],
            employee["home_site_id"],
            {"count": deleted, "reason": "request"},
        )
    conn.commit()
    return deleted


def read_template(tenant_id: str, row: RowMapping) -> list[float]:
    """The numbers of one template, decrypted. For the matching that comes later
    (and for tests): no route returns this."""
    raw = crypto.decrypt(
        PURPOSE,
        tenant_id,
        row["ciphertext"],
        _aad(tenant_id, row["employee_id"], row["id"]),
    )
    return list(struct.unpack(f"<{len(raw) // 4}f", raw))
