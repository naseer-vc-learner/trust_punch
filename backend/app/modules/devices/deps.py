"""FastAPI dependencies other modules may use: which device is calling."""

from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy import RowMapping

from app.core.access import mark
from app.core.db import Conn

from . import service


def current_device(conn: Conn, authorization: Annotated[str | None, Header()] = None) -> RowMapping:
    """The paired, unblocked device making this request."""
    try:
        return service.authenticate(conn, authorization)
    except service.NotPaired:
        raise HTTPException(401, "Not paired", headers={"WWW-Authenticate": "Bearer"}) from None
    except service.Blocked:
        raise HTTPException(403, "This phone is blocked") from None


# A paired, unblocked device (see app/core/access.py).
mark(current_device, "device")

Device = Annotated[RowMapping, Depends(current_device)]
