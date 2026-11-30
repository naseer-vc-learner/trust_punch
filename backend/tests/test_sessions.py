"""'Where am I signed in': listing a person's sign-ins and ending them."""

import sqlite3
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.main import app
from tests.helpers import PASSWORD, auth_header, make_user

client = TestClient(app)


def _login(username: str = "asha", agent: str = "TrustPunch-iOS/1.0") -> dict:
    r = client.post(
        "/v1/auth/login",
        json={"username": username, "password": PASSWORD},
        headers={"User-Agent": agent},
    )
    assert r.status_code == 200, r.text
    return r.json()


def _sessions(token: str):
    return client.get("/v1/me/sessions", headers=auth_header(token))


def test_each_sign_in_is_listed_with_where_it_came_from():
    make_user("asha")
    phone = _login(agent="TrustPunch-iOS/1.0 (iPhone)")
    laptop = _login(agent="Mozilla/5.0 (Macintosh)")

    listed = _sessions(phone["accessToken"]).json()
    assert len(listed) == 2
    by_agent = {s["userAgent"]: s for s in listed}
    assert by_agent["TrustPunch-iOS/1.0 (iPhone)"]["current"] is True
    assert by_agent["Mozilla/5.0 (Macintosh)"]["current"] is False
    assert all(s["ip"] == "testclient" for s in listed)
    assert all(s["startedAt"] <= s["lastActiveAt"] for s in listed)
    # Only the sign-in itself is shown, never any token or hash.
    assert set(listed[0]) == {
        "id",
        "startedAt",
        "lastActiveAt",
        "ip",
        "userAgent",
        "mfaVerifiedAt",
        "current",
    }
    assert laptop["accessToken"] not in str(listed)


def test_refreshing_keeps_the_same_entry():
    make_user("asha")
    first = _login()
    before = _sessions(first["accessToken"]).json()
    refreshed = client.post("/v1/auth/refresh", json={"refreshToken": first["refreshToken"]}).json()
    after = _sessions(refreshed["accessToken"]).json()
    assert [s["id"] for s in after] == [s["id"] for s in before]
    assert after[0]["startedAt"] == before[0]["startedAt"]
    assert after[0]["lastActiveAt"] >= before[0]["lastActiveAt"]
    assert after[0]["current"] is True


def test_ending_another_sign_in_signs_that_device_out():
    make_user("asha")
    phone, laptop = _login(), _login()
    other = next(s for s in _sessions(phone["accessToken"]).json() if not s["current"])
    r = client.delete(f"/v1/me/sessions/{other['id']}", headers=auth_header(phone["accessToken"]))
    assert r.status_code == 204
    assert client.get("/v1/me", headers=auth_header(laptop["accessToken"])).status_code == 401
    assert (
        client.post("/v1/auth/refresh", json={"refreshToken": laptop["refreshToken"]}).status_code
        == 401
    )
    assert client.get("/v1/me", headers=auth_header(phone["accessToken"])).status_code == 200
    assert len(_sessions(phone["accessToken"]).json()) == 1


def test_ending_this_sign_in_is_a_sign_out():
    make_user("asha")
    phone = _login()
    me = _sessions(phone["accessToken"]).json()[0]
    assert (
        client.delete(
            f"/v1/me/sessions/{me['id']}", headers=auth_header(phone["accessToken"])
        ).status_code
        == 204
    )
    assert client.get("/v1/me", headers=auth_header(phone["accessToken"])).status_code == 401


def test_someone_elses_sign_in_looks_like_it_does_not_exist():
    make_user("asha")
    make_user("ben")
    ashas = _login("asha")
    bens = _login("ben")
    theirs = _sessions(bens["accessToken"]).json()[0]["id"]
    real = client.delete(f"/v1/me/sessions/{theirs}", headers=auth_header(ashas["accessToken"]))
    fake = client.delete("/v1/me/sessions/nope", headers=auth_header(ashas["accessToken"]))
    assert real.status_code == fake.status_code == 404
    assert real.json()["detail"] == fake.json()["detail"]
    assert client.get("/v1/me", headers=auth_header(bens["accessToken"])).status_code == 200


def test_ended_and_expired_sign_ins_are_not_listed(fresh_db):
    make_user("asha")
    keep, ended, stale = _login(), _login(), _login()
    client.post("/v1/auth/logout", headers=auth_header(ended["accessToken"]))
    db = sqlite3.connect(fresh_db)
    db.execute(
        "UPDATE sessions SET refresh_expires_at = ? WHERE access_hash = ?",
        (
            (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
            __import__("hashlib").sha256(stale["accessToken"].encode()).hexdigest(),
        ),
    )
    db.commit()
    assert len(_sessions(keep["accessToken"]).json()) == 1


def test_listing_needs_a_sign_in():
    assert client.get("/v1/me/sessions").status_code == 401
    assert client.delete("/v1/me/sessions/x").status_code == 401
