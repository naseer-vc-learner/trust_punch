"""HTTP for punch upload and the open-session question. Both are for a paired
phone (its device token); each acts only inside that phone's company."""

from typing import Annotated

from fastapi import APIRouter, Query

from app.core.db import Conn
from app.modules.devices.deps import Device

from . import service
from .schemas import OpenSession, PunchBatch, UploadResult

router = APIRouter(tags=["attendance"])


@router.get("/devices/me/open-session", response_model=OpenSession)
def open_session(
    worker_id: Annotated[str, Query(alias="workerId", min_length=1, max_length=100)],
    day: Annotated[str, Query(pattern=r"^\d{4}-\d{2}-\d{2}$")],
    device: Device,
    conn: Conn,
) -> OpenSession:
    """Whether the worker is checked in right now, and on which phone. The
    worker is the phone's own id for them, which is what its punches carry."""
    return service.open_session(conn, device, worker_id, day)


@router.post("/punches:batch", response_model=UploadResult)
def upload_punches(batch: PunchBatch, device: Device, conn: Conn) -> UploadResult:
    """Stores each punch once and returns what happened to each."""
    return service.upload(conn, device, batch)
