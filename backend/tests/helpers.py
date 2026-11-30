"""Shared test helpers: making users, enrolling them in two-factor, signing in."""

import pyotp
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID
from app.core.db import engine
from app.modules.mfa import service as mfa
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
