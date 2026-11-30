"""Two-factor authentication over HTTP: setup, signing in with a code, replay
and lockout, recovery codes, step-up for sensitive actions, and switching off."""

import re
import sqlite3
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from app.modules.roles import service as roles
from tests.helpers import (
    PASSWORD,
    auth_header,
    code_now,
    enroll,
    login_body,
    make_site,
    make_user,
    sign_in,
    wrong_code,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)
STAFF = ("staff", "tenant", None)
RECOVERY = re.compile(r"^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$")


def _login(username: str = "root"):
    return client.post("/v1/auth/login", json={"username": username, "password": PASSWORD})


def _verify(token: str, code: str):
    return client.post("/v1/auth/mfa/verify", json={"mfaToken": token, "code": code})


def _db(path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


class TestSetup:
    def test_a_required_role_starts_with_a_limited_session(self):
        user_id = make_user("root", ADMIN)
        body = _login().json()
        assert body["mfaRequired"] is False
        assert body["mfaSetupRequired"] is True
        h = auth_header(body["accessToken"])

        me = client.get("/v1/me", headers=h).json()
        assert me["mfaSetupRequired"] is True and me["mfaEnabled"] is False
        assert me["permissions"] == []

        refused = client.get(f"/v1/users/{user_id}/roles", headers=h)
        assert refused.status_code == 403
        assert refused.json()["code"] == "mfa_setup_required"

        assert client.get("/v1/me/mfa", headers=h).json() == {
            "enabled": False,
            "required": True,
            "setupRequired": True,
            "recoveryCodesLeft": 0,
        }
        # Self-service things still work, so they can get out of the state.
        assert client.get("/v1/roles", headers=h).status_code == 200
        assert client.post("/v1/auth/logout", headers=h).status_code == 204

    def test_setup_then_confirm_unlocks_the_same_session(self, clock):
        user_id = make_user("root", ADMIN)
        h = auth_header(_login().json()["accessToken"])

        setup = client.post("/v1/me/mfa/totp/setup", headers=h).json()
        assert setup["otpauthUri"].startswith("otpauth://totp/")
        assert "issuer=TrustPunch" in setup["otpauthUri"]
        assert setup["accountName"] == "root" and setup["issuer"] == "TrustPunch"

        bad = client.post(
            "/v1/me/mfa/totp/confirm", headers=h, json={"code": wrong_code(setup["secret"], clock)}
        )
        assert bad.status_code == 422 and bad.json()["code"] == "mfa_code_invalid"

        ok = client.post(
            "/v1/me/mfa/totp/confirm", headers=h, json={"code": code_now(setup["secret"], clock)}
        )
        assert ok.status_code == 200, ok.text
        codes = ok.json()["recoveryCodes"]
        assert len(codes) == len(set(codes)) == 10
        assert all(RECOVERY.match(c) for c in codes)

        # No new sign-in needed: this session just proved its app works.
        assert client.get(f"/v1/users/{user_id}/roles", headers=h).status_code == 200
        assert client.get("/v1/me/mfa", headers=h).json() == {
            "enabled": True,
            "required": True,
            "setupRequired": False,
            "recoveryCodesLeft": 10,
        }

    def test_confirming_without_starting_is_refused(self, clock):
        make_user("root", ADMIN)
        h = auth_header(_login().json()["accessToken"])
        r = client.post("/v1/me/mfa/totp/confirm", headers=h, json={"code": "123456"})
        assert r.status_code == 409 and r.json()["code"] == "mfa_no_pending_setup"

    def test_starting_again_replaces_the_secret(self, clock):
        make_user("root", ADMIN)
        h = auth_header(_login().json()["accessToken"])
        first = client.post("/v1/me/mfa/totp/setup", headers=h).json()["secret"]
        second = client.post("/v1/me/mfa/totp/setup", headers=h).json()["secret"]
        assert first != second
        r = client.post("/v1/me/mfa/totp/confirm", headers=h, json={"code": code_now(first, clock)})
        assert r.status_code == 422  # the first secret is gone

    def test_setup_is_refused_once_it_is_on(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        h = sign_in(client, clock, "root", secret=secret)
        r = client.post("/v1/me/mfa/totp/setup", headers=h)
        assert r.status_code == 409 and r.json()["code"] == "mfa_already_enrolled"

    def test_the_secret_is_encrypted_in_the_database(self, clock, fresh_db):
        make_user("root", ADMIN)
        h = auth_header(_login().json()["accessToken"])
        secret = client.post("/v1/me/mfa/totp/setup", headers=h).json()["secret"]
        stored = _db(fresh_db).execute("SELECT secret_enc FROM user_mfa").fetchone()[0]
        assert stored.startswith("v1.") and secret not in stored

    def test_anyone_may_opt_in(self, clock):
        user_id = make_user("sam", STAFF)
        secret, _ = enroll(user_id, "sam", clock)
        body = _login("sam").json()
        assert body["mfaRequired"] is True  # a staff member who enrolled is asked for codes


class TestSigningInWithACode:
    def test_a_correct_password_alone_gives_no_tokens(self, clock):
        user_id = make_user("root", ADMIN)
        enroll(user_id, "root", clock)
        body = _login().json()
        assert body["mfaRequired"] is True
        assert body["accessToken"] is None and body["refreshToken"] is None
        assert body["mfaToken"].startswith("tp_mt_")
        assert client.get("/v1/me", headers=auth_header(body["mfaToken"])).status_code == 401

    def test_the_right_code_completes_the_sign_in(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        body = login_body(client, clock, "root", secret=secret)
        assert body["accessToken"].startswith("tp_at_") and body["user"]["username"] == "root"
        me = client.get("/v1/me", headers=auth_header(body["accessToken"])).json()
        assert me["mfaEnabled"] is True and me["mfaSetupRequired"] is False
        assert "roles.assign" in me["permissions"]

    def test_a_wrong_code_is_refused(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        token = _login().json()["mfaToken"]
        r = _verify(token, wrong_code(secret, clock))
        assert r.status_code == 401 and r.json()["code"] == "mfa_code_invalid"

    def test_a_code_cannot_be_used_twice(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        first = _login().json()["mfaToken"]
        clock.advance(31)
        code = code_now(secret, clock)
        assert _verify(first, code).status_code == 200
        # Someone who saw that code tries it on a fresh sign-in.
        second = _login().json()["mfaToken"]
        replay = _verify(second, code)
        assert replay.status_code == 401 and replay.json()["code"] == "mfa_code_invalid"
        clock.advance(31)
        assert _verify(second, code_now(secret, clock)).status_code == 200

    def test_a_challenge_works_once(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        token = _login().json()["mfaToken"]
        clock.advance(31)
        assert _verify(token, code_now(secret, clock)).status_code == 200
        clock.advance(31)
        again = _verify(token, code_now(secret, clock))
        assert again.status_code == 401 and again.json()["code"] == "mfa_challenge_invalid"

    def test_spending_a_challenge_is_atomic(self, clock, fresh_db):
        """Two requests racing with one challenge: the database lets only one win."""
        from app.modules.auth import repo as auth_repo

        user_id = make_user("root", ADMIN)
        enroll(user_id, "root", clock)
        _login()
        challenge_id = _db(fresh_db).execute("SELECT id FROM mfa_challenges").fetchone()[0]
        now = datetime.now(UTC).isoformat()
        with engine().connect() as conn:
            assert auth_repo.use_challenge(conn, challenge_id, now) is True
            assert auth_repo.use_challenge(conn, challenge_id, now) is False
            conn.commit()

    def test_a_challenge_expires(self, clock, fresh_db):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        token = _login().json()["mfaToken"]
        db = _db(fresh_db)
        db.execute(
            "UPDATE mfa_challenges SET expires_at = ?",
            ((datetime.now(UTC) - timedelta(seconds=1)).isoformat(),),
        )
        db.commit()
        clock.advance(31)
        r = _verify(token, code_now(secret, clock))
        assert r.status_code == 401 and r.json()["code"] == "mfa_challenge_invalid"

    def test_an_unknown_or_malformed_challenge_is_refused(self, clock):
        assert _verify("tp_mt_" + "x" * 40, "123456").status_code == 401
        assert _verify("not-a-challenge-token", "123456").status_code == 401

    def test_five_tries_then_the_challenge_is_dead(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        token = _login().json()["mfaToken"]
        for _ in range(5):
            assert _verify(token, wrong_code(secret, clock)).status_code == 401
        clock.advance(31)
        dead = _verify(token, code_now(secret, clock))
        assert dead.status_code == 401 and dead.json()["code"] == "mfa_challenge_invalid"

    def test_wrong_codes_lock_across_sign_ins_a_correct_password_does_not_reset_it(
        self, clock, fresh_db
    ):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        # Three wrong codes on one sign-in, two on the next: five in a row.
        for tries in (3, 2):
            token = _login().json()["mfaToken"]
            for _ in range(tries):
                assert _verify(token, wrong_code(secret, clock)).status_code == 401
        token = _login().json()["mfaToken"]
        clock.advance(31)
        locked = _verify(token, code_now(secret, clock))  # even the right code
        assert locked.status_code == 429
        assert locked.json()["code"] == "mfa_locked"
        assert locked.headers["retry-after"] == "900"
        # Time passes (the lock ends): the same challenge now works.
        db = _db(fresh_db)
        db.execute("UPDATE user_mfa SET locked_until = NULL")
        db.commit()
        assert _verify(token, code_now(secret, clock)).status_code == 200

    def test_a_recovery_code_signs_in_once(self, clock):
        user_id = make_user("root", ADMIN)
        _, codes = enroll(user_id, "root", clock)
        loose = codes[0].lower().replace("-", "")  # people type them sloppily
        body = _verify(_login().json()["mfaToken"], loose)
        assert body.status_code == 200, body.text
        h = auth_header(body.json()["accessToken"])
        assert client.get("/v1/me/mfa", headers=h).json()["recoveryCodesLeft"] == 9

        reuse = _verify(_login().json()["mfaToken"], codes[0])
        assert reuse.status_code == 401 and reuse.json()["code"] == "mfa_code_invalid"

        with engine().connect() as conn:
            events = audit.list_events(conn, T1, limit=50, action_prefix="mfa.recovery")
        assert [e["action"] for e in events.items] == ["mfa.recovery_code_used"]
        assert '"codes_left":9' in events.items[0]["detail"]

    def test_the_session_remembers_when_it_passed_a_code(self, clock, fresh_db):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        body = login_body(client, clock, "root", secret=secret)
        db = _db(fresh_db)
        verified = db.execute("SELECT mfa_verified_at FROM sessions").fetchone()[0]
        assert verified is not None
        # ...and a refresh carries it forward instead of resetting it.
        r = client.post("/v1/auth/refresh", json={"refreshToken": body["refreshToken"]})
        assert r.status_code == 200
        rows = db.execute("SELECT mfa_verified_at FROM sessions ORDER BY created_at").fetchall()
        assert [x[0] for x in rows] == [verified, verified]


class TestStepUp:
    def _age(self, fresh_db, minutes: int) -> None:
        old = (datetime.now(UTC) - timedelta(minutes=minutes)).isoformat()
        db = _db(fresh_db)
        db.execute("UPDATE sessions SET mfa_verified_at = ?", (old,))
        db.commit()

    def _grant(self, h: dict[str, str], user_id: str):
        return client.post(
            f"/v1/users/{user_id}/roles", headers=h, json={"role": "staff", "scopeType": "tenant"}
        )

    def test_a_sensitive_action_needs_a_recent_code(self, clock, fresh_db):
        root = make_user("root", ADMIN)
        carol = make_user("carol")
        secret, _ = enroll(root, "root", clock)
        h = sign_in(client, clock, "root", secret=secret)
        assert self._grant(h, carol).status_code == 201  # signed in with a code just now

        self._age(fresh_db, 11)
        stale = self._grant(h, make_user("dave"))
        assert stale.status_code == 403 and stale.json()["code"] == "mfa_step_up_required"
        # Reading is not sensitive.
        assert client.get(f"/v1/users/{carol}/roles", headers=h).status_code == 200

        clock.advance(31)
        wrong = client.post(
            "/v1/auth/mfa/step-up", headers=h, json={"code": wrong_code(secret, clock)}
        )
        assert wrong.status_code == 403 and wrong.json()["code"] == "mfa_code_invalid"

        ok = client.post("/v1/auth/mfa/step-up", headers=h, json={"code": code_now(secret, clock)})
        assert ok.status_code == 204
        assert self._grant(h, make_user("erin")).status_code == 201

    def test_ten_minutes_is_the_limit(self, clock, fresh_db):
        root = make_user("root", ADMIN)
        secret, _ = enroll(root, "root", clock)
        h = sign_in(client, clock, "root", secret=secret)
        self._age(fresh_db, 9)
        assert self._grant(h, make_user("carol")).status_code == 201
        self._age(fresh_db, 11)
        assert self._grant(h, make_user("dave")).status_code == 403

    def test_step_up_needs_two_factor_to_be_on(self, clock):
        make_user("sam", STAFF)
        h = sign_in(client, clock, "sam")
        r = client.post("/v1/auth/mfa/step-up", headers=h, json={"code": "123456"})
        assert r.status_code == 409 and r.json()["code"] == "mfa_not_enrolled"

    def test_people_without_two_factor_are_not_asked(self, clock):
        # An Admin L3 may skip two-factor, so there is nothing to step up to.
        site = make_site("Site One")
        make_user("bob", ("admin_l3", "site", site))
        carol = make_user("carol")
        h = sign_in(client, clock, "bob")
        r = client.post(
            f"/v1/users/{carol}/roles",
            headers=h,
            json={"role": "manager_l2", "scopeType": "site", "scopeId": site},
        )
        assert r.status_code == 201, r.text


class TestDisablingAndRecovery:
    def test_a_required_role_cannot_switch_it_off(self, clock):
        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        h = sign_in(client, clock, "root", secret=secret)
        clock.advance(31)
        r = client.post(
            "/v1/me/mfa/totp/disable",
            headers=h,
            json={"password": PASSWORD, "code": code_now(secret, clock)},
        )
        assert r.status_code == 409 and r.json()["code"] == "mfa_required_for_role"

    def test_anyone_else_can_switch_it_off_with_password_and_code(self, clock):
        user_id = make_user("sam", STAFF)
        secret, _ = enroll(user_id, "sam", clock)
        h = sign_in(client, clock, "sam", secret=secret)
        clock.advance(31)

        wrong_pw = client.post(
            "/v1/me/mfa/totp/disable",
            headers=h,
            json={"password": "not the password", "code": code_now(secret, clock)},
        )
        assert wrong_pw.status_code == 403 and wrong_pw.json()["code"] == "password_invalid"

        ok = client.post(
            "/v1/me/mfa/totp/disable",
            headers=h,
            json={"password": PASSWORD, "code": code_now(secret, clock)},
        )
        assert ok.status_code == 204
        assert client.get("/v1/me/mfa", headers=h).json()["enabled"] is False
        assert _login("sam").json()["mfaRequired"] is False  # back to password only

    def test_new_recovery_codes_replace_the_old_ones(self, clock):
        user_id = make_user("sam", STAFF)
        secret, old = enroll(user_id, "sam", clock)
        h = sign_in(client, clock, "sam", secret=secret)

        # A recovery code can't be used to get recovery codes.
        r = client.post("/v1/me/mfa/recovery-codes", headers=h, json={"code": old[0]})
        assert r.status_code == 422

        clock.advance(31)
        r = client.post(
            "/v1/me/mfa/recovery-codes", headers=h, json={"code": code_now(secret, clock)}
        )
        assert r.status_code == 200
        new = r.json()["recoveryCodes"]
        assert len(new) == 10 and not set(new) & set(old)

        assert _verify(_login("sam").json()["mfaToken"], old[1]).status_code == 401
        assert _verify(_login("sam").json()["mfaToken"], new[0]).status_code == 200

    def test_the_operator_can_reset_a_lost_phone(self, clock):
        from app import cli

        user_id = make_user("root", ADMIN)
        secret, _ = enroll(user_id, "root", clock)
        h = sign_in(client, clock, "root", secret=secret)
        assert cli.main(["mfa-reset", "root"]) == 0
        assert client.get("/v1/me", headers=h).status_code == 401  # signed out everywhere
        again = _login().json()
        assert again["mfaRequired"] is False and again["mfaSetupRequired"] is True
        with engine().connect() as conn:
            events = audit.list_events(conn, T1, limit=10, action_prefix="mfa.reset")
        assert events.items[0]["actor_label"] == "operator"


class TestOperatorSetup:
    """`python -m app.cli mfa-setup`: enrolling someone at the server's terminal."""

    def _fake_input(self, monkeypatch, capsys, clock, *, right: bool, seen: dict):
        def fake_input(_prompt: str) -> str:
            out = capsys.readouterr().out
            match = re.search(r"typing this key:\s+([A-Z2-7 ]+)", out)
            assert match, out
            seen["secret"] = match.group(1).replace(" ", "")
            return code_now(seen["secret"], clock) if right else wrong_code(seen["secret"], clock)

        monkeypatch.setattr("builtins.input", fake_input)

    def test_it_turns_two_factor_on_and_prints_recovery_codes_once(
        self, clock, monkeypatch, capsys
    ):
        from app import cli

        user_id = make_user("root", ADMIN)
        seen: dict = {}
        self._fake_input(monkeypatch, capsys, clock, right=True, seen=seen)
        assert cli.main(["mfa-setup", "root"]) == 0
        codes = re.findall(r"[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}", capsys.readouterr().out)
        assert len(codes) == len(set(codes)) == 10

        h = sign_in(client, clock, "root", secret=seen["secret"])
        assert client.get("/v1/me/mfa", headers=h).json()["enabled"] is True

        with engine().connect() as conn:
            event = audit.list_events(conn, T1, limit=5, action_prefix="mfa.enrolled").items[0]
        assert event["actor_label"] == "operator" and event["actor_user_id"] is None
        assert event["object_id"] == user_id and event["detail"] == '{"by":"operator"}'

    def test_a_wrong_code_turns_nothing_on(self, clock, monkeypatch, capsys):
        from app import cli

        make_user("root", ADMIN)
        seen: dict = {}
        self._fake_input(monkeypatch, capsys, clock, right=False, seen=seen)
        assert cli.main(["mfa-setup", "root"]) == 1
        assert _login().json()["mfaSetupRequired"] is True  # still not enrolled

    def test_it_refuses_when_already_on(self, clock, capsys):
        from app import cli

        user_id = make_user("root", ADMIN)
        enroll(user_id, "root", clock)
        assert cli.main(["mfa-setup", "root"]) == 1
        assert "already on" in capsys.readouterr().err

    def test_unknown_user(self, capsys):
        from app import cli

        assert cli.main(["mfa-setup", "ghost"]) == 1


class TestRequiredLater:
    def test_gaining_a_required_role_limits_the_session_at_once(self, clock):
        user_id = make_user("sam", STAFF)
        h = sign_in(client, clock, "sam")
        assert client.get(f"/v1/users/{user_id}/roles", headers=h).status_code == 200

        with engine().connect() as conn:
            roles.grant(conn, None, T1, user_id, "admin_l2", "tenant", None)

        refused = client.get(f"/v1/users/{user_id}/roles", headers=h)
        assert refused.status_code == 403 and refused.json()["code"] == "mfa_setup_required"
        me = client.get("/v1/me", headers=h).json()
        assert me["mfaSetupRequired"] is True and me["permissions"] == []
