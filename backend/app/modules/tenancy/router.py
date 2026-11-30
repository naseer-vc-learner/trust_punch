"""HTTP for the company's own settings.

GET   /v1/tenant   name, time zone, language      (tenant.read)
PATCH /v1/tenant   change them                    (tenant.update: Admin L1)
"""

from typing import Annotated

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import RowMapping

from app.core.db import Conn
from app.core.schemas import Locale, Name, Strict, TimeZone
from app.modules.roles.deps import Access, require
from app.rbac.policy import Resource

from . import service

router = APIRouter(tags=["tenant"])


class TenantOut(BaseModel):
    id: str
    name: str
    timezone: str
    locale: str
    version: int


class TenantPatch(Strict):
    name: Name | None = None
    timezone: TimeZone | None = None
    locale: Locale | None = None
    # If given, the change is refused unless it is still this version.
    version: int | None = None


def _out(row: RowMapping) -> TenantOut:
    return TenantOut(
        id=row["id"],
        name=row["name"],
        timezone=row["timezone"],
        locale=row["locale"],
        version=row["version"],
    )


@router.get("/tenant", response_model=TenantOut)
def get_tenant(access: Annotated[Access, require("tenant.read")], conn: Conn) -> TenantOut:
    tenant_id = access.principal.tenant_id
    access.check(Resource(tenant_id))
    return _out(service.get(conn, tenant_id))


@router.patch("/tenant", response_model=TenantOut)
def update_tenant(
    body: TenantPatch, access: Annotated[Access, require("tenant.update")], conn: Conn
) -> TenantOut:
    tenant_id = access.principal.tenant_id
    access.check(Resource(tenant_id))
    changes = body.model_dump(exclude={"version"}, exclude_none=True)
    row = service.update(
        conn,
        tenant_id,
        actor_user_id=access.principal.user_id,
        actor_label=access.principal.username,
        version=body.version,
        **changes,
    )
    return _out(row)
