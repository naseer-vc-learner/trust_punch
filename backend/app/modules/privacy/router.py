"""HTTP for consent and face templates.

    GET    /v1/privacy/notices                         the wording, and its version
    GET    /v1/employees/{id}/consents                 a person's agreements
    POST   /v1/employees/{id}/consents                 record that they agreed (a version of a notice)
    POST   /v1/employees/{id}/consents/{cid}/withdraw  withdraw (face: deletes their templates)
    GET    /v1/employees/{id}/face-templates           whether and how they are enrolled (never the numbers)
    POST   /v1/employees/{id}/face-templates           upload templates (replaces; needs a face agreement)
    DELETE /v1/employees/{id}/face-templates           delete them all

A person manages their own (`face.enroll` "own"); people with `face.enroll` over
a site or team do it for the people there; deleting someone's templates without
their withdrawing needs `face.delete`. Out of reach looks like "not found". No
route ever returns the numbers of a template.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Path, Response
from pydantic import BaseModel, Field
from sqlalchemy import RowMapping

from app.core.actor import By
from app.core.db import Conn
from app.core.domain import Invalid, NotFound
from app.core.schemas import Strict
from app.modules.auth.deps import CurrentUser
from app.modules.devices import service as devices
from app.modules.employees import service as employees
from app.modules.roles.deps import Access, require

from . import service
from .service import KINDS, MAX_TEMPLATES, MODELS

router = APIRouter(tags=["privacy"])

Id = Annotated[str, Path(min_length=1, max_length=64)]
Ref = Annotated[str, Field(min_length=1, max_length=64)]
Number = Annotated[float, Field(ge=-service.MAX_ABS_VALUE, le=service.MAX_ABS_VALUE)]
Kind = Literal["face", "location"]


class NoticeOut(BaseModel):
    kind: str
    version: str
    title: str
    text: str


class ConsentOut(BaseModel):
    id: str
    kind: str
    textVersion: str
    givenAt: str
    source: str
    deviceId: str | None
    withdrawnAt: str | None
    replacedBy: str | None
    active: bool  # in force now: not withdrawn, not replaced
    current: bool  # for the wording in force now


class ConsentIn(Strict):
    kind: Kind
    textVersion: str = Field(min_length=1, max_length=32)
    deviceId: Ref | None = None


class WithdrawOut(BaseModel):
    consent: ConsentOut
    templatesDeleted: int


class TemplateMeta(BaseModel):
    id: str
    model: str
    angle: str | None
    source: str | None
    keyId: str
    consentId: str
    createdAt: str


class TemplatesOut(BaseModel):
    enrolled: bool
    count: int
    templates: list[TemplateMeta]


class TemplateIn(Strict):
    angle: Literal["front", "left", "right"] | None = None
    source: Literal["photo", "frame"] | None = None
    embedding: list[Number] = Field(min_length=1, max_length=max(MODELS.values()))


class UploadIn(Strict):
    consentId: Ref
    model: Literal["mobilefacenet-192"]
    templates: list[TemplateIn] = Field(min_length=1, max_length=MAX_TEMPLATES)


def _tenant(access: Access) -> str:
    return access.principal.tenant_id


def _by(access: Access) -> By:
    return By(access.principal.user_id, access.principal.username)


def _consent(r: RowMapping) -> ConsentOut:
    active = r["withdrawn_at"] is None and r["replaced_by"] is None
    return ConsentOut(
        id=r["id"],
        kind=r["kind"],
        textVersion=r["text_version"],
        givenAt=r["given_at"],
        source=r["source"],
        deviceId=r["device_id"],
        withdrawnAt=r["withdrawn_at"],
        replacedBy=r["replaced_by"],
        active=active,
        current=r["text_version"] == service.notice(r["kind"]).version,
    )


def _templates(rows: list[RowMapping]) -> TemplatesOut:
    return TemplatesOut(
        enrolled=bool(rows),
        count=len(rows),
        templates=[
            TemplateMeta(
                id=r["id"],
                model=r["model"],
                angle=r["angle"],
                source=r["source"],
                keyId=r["key_id"],
                consentId=r["consent_id"],
                createdAt=r["created_at"],
            )
            for r in rows
        ],
    )


def _person(access: Access, conn: Conn, employee_id: str, *, own_counts: bool = True) -> RowMapping:
    """The employee, if the caller's permission reaches them (oneself, for a
    permission that allows "own"); otherwise they look like they don't exist."""
    row = employees.get(conn, _tenant(access), employee_id)
    access.check(employees.resource(conn, row, owner=own_counts))
    return row


@router.get("/privacy/notices", response_model=list[NoticeOut])
def notices(_: CurrentUser) -> list[NoticeOut]:
    """The wording people agree to. Any signed-in person may read it."""
    return [
        NoticeOut(kind=n.kind, version=n.version, title=n.title, text=n.text)
        for n in (service.notice(k) for k in KINDS)
    ]


# ----------------------------------------------------------------- consent


@router.get("/employees/{employee_id}/consents", response_model=list[ConsentOut])
def list_consents(
    employee_id: Id, access: Annotated[Access, require("face.enroll")], conn: Conn
) -> list[ConsentOut]:
    _person(access, conn, employee_id)
    return [_consent(r) for r in service.consents_of(conn, employee_id)]


@router.post("/employees/{employee_id}/consents", response_model=ConsentOut, status_code=201)
def give_consent(
    employee_id: Id,
    body: ConsentIn,
    response: Response,
    access: Annotated[Access, require("face.enroll")],
    conn: Conn,
) -> ConsentOut:
    """Records the agreement. Agreeing again to the same wording returns the
    one in force (200) instead of making another."""
    person = _person(access, conn, employee_id)
    device_id = body.deviceId
    if device_id is not None:
        try:
            devices.get(conn, _tenant(access), device_id)
        except NotFound:
            raise Invalid("There is no such phone") from None
    row, created = service.record_consent(
        conn,
        _tenant(access),
        _by(access),
        person,
        kind=body.kind,
        text_version=body.textVersion,
        device_id=device_id,
        own=person["user_id"] == access.principal.user_id,
    )
    if not created:
        response.status_code = 200
    return _consent(row)


@router.post("/employees/{employee_id}/consents/{consent_id}/withdraw", response_model=WithdrawOut)
def withdraw_consent(
    employee_id: Id,
    consent_id: Id,
    access: Annotated[Access, require("face.enroll")],
    conn: Conn,
) -> WithdrawOut:
    """Withdraws the agreement. For a face agreement the person's templates are
    deleted at the same moment."""
    person = _person(access, conn, employee_id)
    row, deleted = service.withdraw(conn, _tenant(access), _by(access), person, consent_id)
    return WithdrawOut(consent=_consent(row), templatesDeleted=deleted)


# --------------------------------------------------------------- templates


@router.get("/employees/{employee_id}/face-templates", response_model=TemplatesOut)
def face_templates(
    employee_id: Id, access: Annotated[Access, require("face.enroll")], conn: Conn
) -> TemplatesOut:
    _person(access, conn, employee_id)
    return _templates(service.templates_of(conn, employee_id))


@router.post(
    "/employees/{employee_id}/face-templates", response_model=TemplatesOut, status_code=201
)
def upload_face_templates(
    employee_id: Id,
    body: UploadIn,
    access: Annotated[Access, require("face.enroll")],
    conn: Conn,
) -> TemplatesOut:
    """Stores the person's templates, sealed, replacing any they had. Needs a
    face agreement in force; the photos themselves are never sent."""
    person = _person(access, conn, employee_id)
    rows = service.upload_templates(
        conn,
        _tenant(access),
        _by(access),
        person,
        consent_id=body.consentId,
        model=body.model,
        templates=[(t.angle, t.source, t.embedding) for t in body.templates],
    )
    return _templates(rows)


@router.delete("/employees/{employee_id}/face-templates", status_code=204)
def delete_face_templates(
    employee_id: Id, access: Annotated[Access, require("face.delete")], conn: Conn
) -> Response:
    person = _person(access, conn, employee_id, own_counts=False)
    service.delete_templates(conn, _tenant(access), _by(access), person)
    return Response(status_code=204)
