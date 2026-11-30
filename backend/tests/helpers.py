"""Shared test helpers: making users, enrolling them in two-factor, signing in."""

import pyotp
from fastapi.testclient import TestClient

from app.core.actor import OPERATOR
from app.core.config import DEFAULT_TENANT_ID
from app.core.db import engine
from app.modules.agencies import service as agencies
from app.modules.devices import service as devices
from app.modules.employees import service as employees
from app.modules.jobs import service as jobs
from app.modules.mfa import service as mfa
from app.modules.org import service as org
from app.modules.roles import service as roles
from app.modules.users import service as users

PASSWORD = "correct horse battery"


def make_user(
    name: str,
    *grants: tuple[str, str, str | None],
    tenant: str = DEFAULT_TENANT_ID,
    password: str = PASSWORD,
) -> str:
    with engine().connect() as conn:
        user_id = users.create_user(conn, tenant, name, name.title(), password)
        conn.commit()
        for role, scope_type, scope_id in grants:
            roles.grant(conn, None, tenant, user_id, role, scope_type, scope_id)
    return user_id


def signed_in(
    client: TestClient, clock, username: str, *grants: tuple[str, str, str | None]
) -> dict[str, str]:
    """Makes a user with these roles and signs them in, setting up two-factor
    first if any role requires it. Returns the Authorization header."""
    from app.rbac.permissions import MFA_REQUIRED_ROLES

    user_id = make_user(username, *grants)
    secret = None
    if any(role in MFA_REQUIRED_ROLES for role, _, _ in grants):
        secret, _ = enroll(user_id, username, clock)
    return sign_in(client, clock, username, secret=secret)


def code_now(secret: str, clock) -> str:
    return pyotp.TOTP(secret).generate_otp(int(clock.now // 30))


def enroll(
    user_id: str, username: str, clock, tenant: str = DEFAULT_TENANT_ID
) -> tuple[str, list[str]]:
    """Turns two-factor on for a user directly; returns (secret, recovery codes).
    Moves the clock on so the enrolment code can't collide with the next login."""
    with engine().connect() as conn:
        setup = mfa.begin_setup(conn, user_id, tenant, username)
        codes = mfa.confirm_setup(conn, user_id, tenant, code_now(setup.secret, clock), username)
    clock.advance(31)
    return setup.secret, codes


def auth_header(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def wrong_code(secret: str, clock) -> str:
    """A 6-digit code that is not valid at any step the server accepts."""
    totp = pyotp.TOTP(secret)
    counter = int(clock.now // 30)
    valid = {totp.generate_otp(counter + offset) for offset in (-2, -1, 0, 1, 2)}
    return next(f"{n:06d}" for n in range(111111, 999999) if f"{n:06d}" not in valid)


def login_body(
    client: TestClient, clock, username: str, password: str = PASSWORD, secret: str | None = None
) -> dict:
    """Signs in (answering the two-factor challenge when there is one) and
    returns the final response body, tokens included."""
    r = client.post("/v1/auth/login", json={"username": username, "password": password})
    assert r.status_code == 200, r.text
    body = r.json()
    if body["mfaRequired"]:
        assert secret is not None, f"{username} needs a two-factor secret"
        clock.advance(31)
        r = client.post(
            "/v1/auth/mfa/verify",
            json={"mfaToken": body["mfaToken"], "code": code_now(secret, clock)},
        )
        assert r.status_code == 200, r.text
        body = r.json()
    return body


def sign_in(
    client: TestClient, clock, username: str, password: str = PASSWORD, secret: str | None = None
) -> dict[str, str]:
    """Like login_body, returning just the Authorization header."""
    return auth_header(login_body(client, clock, username, password, secret)["accessToken"])


# ---- the company's structure, made directly (as the operator) -------------


def make_region(name: str, tenant: str = DEFAULT_TENANT_ID) -> str:
    with engine().connect() as conn:
        return org.create_region(conn, tenant, OPERATOR, name)["id"]


def make_site(
    name: str,
    region_id: str | None = None,
    tenant: str = DEFAULT_TENANT_ID,
    code: str | None = None,
) -> str:
    with engine().connect() as conn:
        row = org.create_site(
            conn,
            tenant,
            OPERATOR,
            name=name,
            code=code,
            region_id=region_id,
            timezone=None,
            address=None,
        )
    return row["id"]


def make_team(name: str, site_id: str, tenant: str = DEFAULT_TENANT_ID) -> str:
    with engine().connect() as conn:
        return org.create_team(conn, tenant, OPERATOR, site_id, name)["id"]


def make_project(
    code: str, name: str, site_ids: list[str] | None = None, tenant: str = DEFAULT_TENANT_ID
) -> str:
    with engine().connect() as conn:
        row = jobs.create_project(
            conn, tenant, OPERATOR, code=code, name=name, site_ids=site_ids or []
        )
    return row["id"]


def pair_code(site_id: str | None = None, tenant: str = DEFAULT_TENANT_ID) -> str:
    """A fresh one-time pairing code, as the operator would make it."""
    with engine().connect() as conn:
        return devices.new_pair_code(conn, tenant, OPERATOR, site_id=site_id)[0]


def make_agency(name: str, cap: int | None = None, tenant: str = DEFAULT_TENANT_ID) -> str:
    with engine().connect() as conn:
        row = agencies.create(conn, tenant, OPERATOR, name=name, contact=None, headcount_cap=cap)
    return row["id"]


def make_employee(
    code: str,
    name: str | None = None,
    *,
    site: str | None = None,
    team: str | None = None,
    agency: str | None = None,
    department: str | None = None,
    tenant: str = DEFAULT_TENANT_ID,
) -> str:
    """An employee (a contractor when [agency] is given), made as the operator."""
    with engine().connect() as conn:
        row = employees.create(
            conn,
            tenant,
            OPERATOR,
            code=code,
            name=name or code.title(),
            type_="contractor" if agency else "employee",
            agency_id=agency,
            department_id=department,
            team_id=team,
            home_site_id=site,
            phone=None,
            joined_on=None,
        )
    return row["id"]


def make_department(name: str, tenant: str = DEFAULT_TENANT_ID) -> str:
    with engine().connect() as conn:
        return org.create_department(conn, tenant, OPERATOR, name)["id"]
