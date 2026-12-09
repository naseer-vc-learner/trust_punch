"""TrustPunch API: the app factory.

The phone stays the place where attendance happens (face, liveness, GPS);
the server keeps its own copy, stores each punch once, re-checks what it can
and, step by step, becomes the source of truth for people, sites, rules and
approvals. Only the "connected" app talks to it; the offline demo app never
does. See docs/CONNECTED_PLATFORM_PLAN.md.

Every module's routes are served under /v1 (and only there; the unversioned
paths of the first app were removed on Day 11, once no app used them).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.core import errors, http
from app.core.access import verify_routes
from app.core.config import VERSION, get_settings
from app.core.db import dispose_engines, migrate
from app.core.logging import configure_logging
from app.modules.agencies.router import router as agencies_router
from app.modules.attendance.router import router as attendance_router
from app.modules.audit.router import router as audit_router
from app.modules.auth.router import router as auth_router
from app.modules.corrections.router import router as corrections_router
from app.modules.devices.router import admin_router as devices_admin_router
from app.modules.devices.router import router as devices_router
from app.modules.employees.router import router as employees_router
from app.modules.health.router import router as health_router
from app.modules.jobs.router import router as jobs_router
from app.modules.mfa.router import router as mfa_router
from app.modules.org.router import router as org_router
from app.modules.policy.router import router as policy_router
from app.modules.privacy.router import router as privacy_router
from app.modules.roles.router import router as roles_router
from app.modules.shifts.router import router as shifts_router
from app.modules.sync.router import router as sync_router
from app.modules.tenancy.router import router as tenancy_router
from app.modules.timesheets.router import router as timesheets_router
from app.modules.users.router import router as users_router

V1 = "/v1"


@asynccontextmanager
async def _lifespan(_: FastAPI) -> AsyncIterator[None]:
    migrate()
    yield
    dispose_engines()


def create_app() -> FastAPI:
    configure_logging()
    debug = get_settings().debug
    app = FastAPI(
        title="TrustPunch API",
        version=VERSION,
        # The docs describe every endpoint to anyone who can reach the server,
        # so they exist only when a developer turns them on explicitly.
        docs_url="/docs" if debug else None,
        redoc_url=None,
        openapi_url="/openapi.json" if debug else None,
        lifespan=_lifespan,
    )
    errors.install(app)
    errors.document(app)
    http.install(app)

    app.include_router(health_router)
    app.include_router(auth_router, prefix=V1)
    app.include_router(roles_router, prefix=V1)
    app.include_router(mfa_router, prefix=V1)
    app.include_router(audit_router, prefix=V1)
    app.include_router(tenancy_router, prefix=V1)
    app.include_router(org_router, prefix=V1)
    app.include_router(jobs_router, prefix=V1)
    app.include_router(devices_admin_router, prefix=V1)
    app.include_router(agencies_router, prefix=V1)
    app.include_router(employees_router, prefix=V1)
    app.include_router(users_router, prefix=V1)
    app.include_router(shifts_router, prefix=V1)
    app.include_router(policy_router, prefix=V1)
    app.include_router(sync_router, prefix=V1)
    app.include_router(privacy_router, prefix=V1)
    app.include_router(devices_router, prefix=V1)
    app.include_router(attendance_router, prefix=V1)
    app.include_router(timesheets_router, prefix=V1)
    app.include_router(corrections_router, prefix=V1)
    # Deny by default: refuse to start if any route doesn't say who may call it.
    verify_routes(app)
    return app


app = create_app()
