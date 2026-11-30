"""The audit log: what gets recorded, that it never holds secrets, that its hash
chain exposes tampering, that writers can't fork it, and who may read it."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    PASSWORD,
    auth_header,
    code_now,
    enroll,
    login_body,
    make_site,
    make_user,
    sign_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def _db(path) -> sqlite3.Connection:
    db = sqlite3.connect(path)
    db.row_factory = sqlite3.Row
    return db


def _events(**kwargs):
    with engine().connect() as conn:
        return audit.list_events(conn, kwargs.pop("tenant", T1), limit=200, **kwargs).items


def _verify(tenant: str = T1):
    with engine().connect() as conn:
        return audit.verify(conn, tenant)


@pytest.fixture
def admin(clock):
    """An enrolled Admin L1 and a signed-in header."""
    user_id = make_user("root", ADMIN)
    secret, _ = enroll(user_id, "root", clock)
    return user_id, secret, sign_in(client, clock, "root", secret=secret)


class TestWhatIsRecorded:
    def test_a_sign_in_records_who_where_and_with_what(self):
        user_id = make_user("asha")
        r = client.post(
            "/v1/auth/login",
            json={"username": "asha", "password": PASSWORD},
            headers={"User-Agent": "TrustPunch-iOS/1.0 (iPhone)"},
        )
        event = _events(action_prefix="auth.login.succeeded")[0]
        assert event["actor_user_id"] == user_id and event["actor_label"] == "asha"
        assert event["ip"] == "testclient"
        assert event["user_agent"] == "TrustPunch-iOS/1.0 (iPhone)"
        assert event["request_id"] == r.headers["x-request-id"]
        assert event["object_type"] == "user" and event["object_id"] == user_id

    def test_failures_say_why_without_saying_what_was_typed(self):
        make_user("asha")
        client.post("/v1/auth/login", json={"username": "asha", "password": "wrong password!"})
        client.post("/v1/auth/login", json={"username": "ghost", "password": "wrong password!"})
        reasons = {
            e["actor_label"]: e["detail"] for e in _events(action_prefix="auth.login.failed")
        }
        assert reasons["asha"] == '{"reason":"bad_password"}'
        assert reasons["anonymous"] == '{"reason":"unknown_user"}'  # the name typed is not kept

    def test_a_made_up_company_writes_nothing(self):
        before = len(_events())
        r = client.post(
            "/v1/auth/login",
            json={"username": "x" * 5, "password": "whatever password", "tenantId": "x" * 36},
        )
        assert r.status_code == 401
        assert len(_events()) == before

    def test_account_and_role_changes_are_recorded(self, admin, clock):
        root, secret, h = admin
        site = make_site("Site One")
        carol = make_user("carol")
        r = client.post(
            f"/v1/users/{carol}/roles",
            headers=h,
            json={"role": "manager_l2", "scopeType": "site", "scopeId": site},
        )
        assignment = r.json()["id"]
        client.delete(f"/v1/users/{carol}/roles/{assignment}", headers=h)

        actions = [e["action"] for e in _events(object_id=carol)]
        assert actions == ["roles.revoked", "roles.granted", "users.created"]  # newest first
        granted = [e for e in _events(object_id=carol) if e["action"] == "roles.granted"][0]
        assert granted["actor_user_id"] == root and granted["actor_label"] == "root"
        assert granted["site_id"] == site  # the change is about that site
        assert granted["detail"] == (
            f'{{"role":"manager_l2","scope_id":"{site}","scope_type":"site"}}'
        )

    def test_work_done_at_the_servers_own_terminal_is_attributed_to_the_operator(self):
        make_user("asha")  # no request: like the CLI
        created = _events(action_prefix="users.created")[0]
        assert created["actor_label"] == "operator" and created["ip"] is None

    def test_sign_out_and_password_change_are_recorded(self, clock):
        make_user("asha")
        h = sign_in(client, clock, "asha")
        client.post(
            "/v1/me/password",
            headers=h,
            json={"currentPassword": "nope nope nope!", "newPassword": "another long passphrase"},
        )
        client.post(
            "/v1/me/password",
            headers=h,
            json={"currentPassword": PASSWORD, "newPassword": "another long passphrase"},
        )
        client.post("/v1/auth/logout", headers=h)
        actions = {e["action"] for e in _events()}
        assert {
            "auth.password.change_failed",
            "auth.password.changed",
            "auth.logout",
        } <= actions

    def test_a_replayed_refresh_token_is_recorded(self, clock):
        make_user("asha")
        first = client.post(
            "/v1/auth/login", json={"username": "asha", "password": PASSWORD}
        ).json()
        client.post("/v1/auth/refresh", json={"refreshToken": first["refreshToken"]})
        client.post("/v1/auth/refresh", json={"refreshToken": first["refreshToken"]})
        assert _events(action_prefix="auth.refresh.reuse")


class TestNeverSecrets:
    def test_nothing_secret_ever_reaches_the_log(self, clock, fresh_db):
        new_password = "a second long passphrase"
        user_id = make_user("sam", ("staff", "tenant", None))
        first = client.post("/v1/auth/login", json={"username": "sam", "password": PASSWORD}).json()
        h = auth_header(first["accessToken"])
        setup = client.post("/v1/me/mfa/totp/setup", headers=h).json()
        confirmed = client.post(
            "/v1/me/mfa/totp/confirm", headers=h, json={"code": code_now(setup["secret"], clock)}
        ).json()
        clock.advance(31)
        client.post(
            "/v1/me/password",
            headers=h,
            json={"currentPassword": PASSWORD, "newPassword": new_password},
        )
        body = login_body(client, clock, "sam", new_password, setup["secret"])
        client.post("/v1/auth/logout", headers=auth_header(body["accessToken"]))
        assert user_id

        dump = "\n".join(
            "|".join(str(v) for v in row)
            for row in _db(fresh_db).execute("SELECT * FROM audit_events").fetchall()
        )
        assert len(dump) > 500  # there is plenty in there to leak
        secrets_ = [
            PASSWORD,
            new_password,
            setup["secret"],
            first["accessToken"],
            first["refreshToken"],
            body["accessToken"],
            body["refreshToken"],
            *confirmed["recoveryCodes"],
        ]
        for secret in secrets_:
            assert secret not in dump
        assert "tp_at_" not in dump and "tp_rt_" not in dump and "tp_mt_" not in dump
        assert "argon2" not in dump

    @pytest.mark.parametrize(
        "detail",
        [
            {"password": "x"},
            {"new_password": "x"},
            {"access_token": "x"},
            {"totp_secret": "x"},
            {"nested": {"a": 1}},
            {"list": [1, 2]},
            {"long": "x" * 201},
        ],
    )
    def test_the_log_refuses_risky_details(self, detail):
        with engine().connect() as conn, pytest.raises(audit.AuditError):
            audit.record(conn, T1, "test.event", actor_label="t", detail=detail)


class TestTheChain:
    def _three_events(self):
        for name in ("one", "two", "three"):
            make_user(name)

    def test_a_fresh_chain_verifies(self):
        self._three_events()
        v = _verify()
        assert v.valid and v.events == 3 and v.head_seq == 3
        seqs = [e["seq"] for e in _events()]
        assert seqs == [3, 2, 1]

    def test_events_link_to_each_other(self):
        self._three_events()
        newest, middle, oldest = _events()
        assert oldest["prev_hash"] == audit.GENESIS
        assert middle["prev_hash"] == oldest["hash"] and newest["prev_hash"] == middle["hash"]

    def test_the_database_refuses_edits_and_deletes(self, fresh_db):
        self._three_events()
        db = _db(fresh_db)
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("UPDATE audit_events SET action = 'x' WHERE seq = 1")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            db.execute("DELETE FROM audit_events WHERE seq = 1")
        assert _verify().valid

    def _tamper(self, fresh_db, sql: str, params: tuple = ()) -> None:
        """What someone with full database access could do: drop the guard, then edit."""
        db = _db(fresh_db)
        db.execute("DROP TRIGGER audit_events_no_update")
        db.execute("DROP TRIGGER audit_events_no_delete")
        db.execute(sql, params)
        db.commit()

    def test_an_edited_event_is_found(self, fresh_db):
        self._three_events()
        self._tamper(fresh_db, "UPDATE audit_events SET actor_label = 'someone else' WHERE seq = 2")
        v = _verify()
        assert not v.valid and v.problem_seq == 2 and "changed" in (v.problem or "")

    def test_a_removed_middle_event_is_found(self, fresh_db):
        self._three_events()
        self._tamper(fresh_db, "DELETE FROM audit_events WHERE seq = 2")
        v = _verify()
        assert not v.valid and v.problem_seq == 2 and "missing" in (v.problem or "")

    def test_events_cut_off_the_end_are_found(self, fresh_db):
        self._three_events()
        self._tamper(fresh_db, "DELETE FROM audit_events WHERE seq = 3")
        v = _verify()
        assert not v.valid and v.problem_seq == 3 and "end" in (v.problem or "")

    def test_a_forged_link_is_found(self, fresh_db):
        self._three_events()
        self._tamper(fresh_db, "UPDATE audit_events SET prev_hash = ? WHERE seq = 3", ("a" * 64,))
        v = _verify()
        assert not v.valid and v.problem_seq == 3

    def test_a_changed_head_is_found(self, fresh_db):
        self._three_events()
        db = _db(fresh_db)
        db.execute("UPDATE audit_heads SET last_hash = ?", ("b" * 64,))
        db.commit()
        assert not _verify().valid

    def test_the_head_is_what_to_copy_somewhere_safe(self):
        self._three_events()
        with engine().connect() as conn:
            seq, head_hash = audit.head(conn, T1)
        assert seq == 3 and head_hash == _events()[0]["hash"]

    def test_writers_at_the_same_time_cannot_fork_the_chain(self):
        def writer(n: int) -> None:
            for i in range(10):
                with engine().connect() as conn:
                    audit.record(conn, T1, "test.event", actor_label=f"w{n}", detail={"i": i})
                    conn.commit()

        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(writer, range(4)))
        v = _verify()
        assert v.valid and v.events == 40
        assert sorted(e["seq"] for e in _events()) == list(range(1, 41))

    def test_each_company_has_its_own_chain(self, fresh_db):
        db = _db(fresh_db)
        db.execute(
            "INSERT INTO tenants (id, name, timezone, created_at) VALUES (?, ?, ?, ?)",
            ("tenant-2", "Other Co", "Asia/Dubai", datetime.now(UTC).isoformat()),
        )
        db.commit()
        make_user("one")
        make_user("stranger", tenant="tenant-2")
        make_user("another", tenant="tenant-2")
        assert _verify(T1).events == 1 and _verify("tenant-2").events == 2
        assert _verify(T1).valid and _verify("tenant-2").valid
        assert all(e["tenant_id"] == "tenant-2" for e in _events(tenant="tenant-2"))


class TestReadingTheLog:
    def test_an_admin_pages_through_newest_first(self, admin):
        _, _, h = admin
        total = len(_events())
        first = client.get("/v1/audit-events?limit=3", headers=h).json()
        assert len(first["items"]) == 3 and first["nextCursor"] is not None
        seqs = [e["seq"] for e in first["items"]]
        assert seqs == sorted(seqs, reverse=True)

        seen = list(seqs)
        cursor = first["nextCursor"]
        while cursor:
            page = client.get(f"/v1/audit-events?limit=3&cursor={cursor}", headers=h).json()
            seen += [e["seq"] for e in page["items"]]
            cursor = page["nextCursor"]
        # Reading the log is not itself logged, so the total is stable.
        assert seen == list(range(total, 0, -1))

    def test_filters(self, admin):
        root, _, h = admin
        only_logins = client.get("/v1/audit-events?action=auth.login", headers=h).json()["items"]
        assert only_logins and all(e["action"].startswith("auth.login") for e in only_logins)
        mine = client.get(f"/v1/audit-events?actorUserId={root}", headers=h).json()["items"]
        assert mine and all(e["actorUserId"] == root for e in mine)
        about = client.get(f"/v1/audit-events?objectId={root}", headers=h).json()["items"]
        assert about and all(e["objectId"] == root for e in about)

    def test_the_whole_event_is_returned_with_its_hashes(self, admin):
        _, _, h = admin
        event = client.get("/v1/audit-events?limit=1", headers=h).json()["items"][0]
        assert set(event) == {
            "seq",
            "at",
            "actorUserId",
            "actorLabel",
            "action",
            "objectType",
            "objectId",
            "siteId",
            "ip",
            "userAgent",
            "requestId",
            "detail",
            "prevHash",
            "hash",
        }
        assert isinstance(event["detail"], dict) and len(event["hash"]) == 64

    def test_verify_over_http(self, admin):
        _, _, h = admin
        r = client.get("/v1/audit-events/verify", headers=h).json()
        assert r["valid"] is True and r["events"] >= 3 and r["problem"] is None
        assert r["headSeq"] == r["events"] and len(r["headHash"]) == 64

    def test_verify_over_http_reports_tampering(self, admin, fresh_db):
        _, _, h = admin
        db = _db(fresh_db)
        db.execute("DROP TRIGGER audit_events_no_update")
        db.execute("UPDATE audit_events SET action = 'forged' WHERE seq = 1")
        db.commit()
        r = client.get("/v1/audit-events/verify", headers=h).json()
        assert r["valid"] is False and r["problemSeq"] == 1

    def test_staff_may_not_read_it(self, clock):
        make_user("sam", ("staff", "tenant", None))
        h = sign_in(client, clock, "sam")
        assert client.get("/v1/audit-events", headers=h).status_code == 403
        assert client.get("/v1/audit-events/verify", headers=h).status_code == 403

    def test_a_site_admin_sees_only_their_own_sites_events_and_cannot_verify(self, admin, clock):
        root, secret, h = admin
        s1, s2 = make_site("Site One"), make_site("Site Two")
        make_user("bob", ("admin_l3", "site", s1))
        carol = make_user("carol")
        for site in (s1, s2):  # root changes things at both sites
            client.post(
                f"/v1/users/{carol}/roles",
                headers=h,
                json={"role": "manager_l2", "scopeType": "site", "scopeId": site},
            )
        bob = sign_in(client, clock, "bob")
        listed = client.get("/v1/audit-events?limit=200", headers=bob)
        assert listed.status_code == 200
        events = listed.json()["items"]
        assert events and {e["siteId"] for e in events} == {s1}
        assert {"org.site.created", "roles.granted"} <= {e["action"] for e in events}
        # Nothing about the other site, and nothing that isn't about any site.
        assert not [e for e in events if e["siteId"] in (None, s2)]
        assert client.get("/v1/audit-events/verify", headers=bob).status_code == 403

    def test_a_region_admin_sees_the_events_of_every_site_in_their_region(self, clock):
        from tests.helpers import make_region

        north = make_region("North")
        in_north, elsewhere = make_site("Sharjah", north), make_site("Dubai")
        user_id = make_user("dana", ("admin_l2", "region", north))
        secret, _ = enroll(user_id, "dana", clock)
        events = client.get(
            "/v1/audit-events?limit=200", headers=sign_in(client, clock, "dana", secret=secret)
        ).json()["items"]
        assert {e["siteId"] for e in events} == {in_north}
        assert elsewhere not in {e["siteId"] for e in events}

    def test_nobody_signed_out_may_read_it(self):
        assert client.get("/v1/audit-events").status_code == 401

    def test_another_companys_events_are_invisible(self, admin, fresh_db):
        _, _, h = admin
        db = _db(fresh_db)
        db.execute(
            "INSERT INTO tenants (id, name, timezone, created_at) VALUES (?, ?, ?, ?)",
            ("tenant-2", "Other Co", "Asia/Dubai", datetime.now(UTC).isoformat()),
        )
        db.commit()
        stranger = make_user("stranger", tenant="tenant-2")
        items = client.get("/v1/audit-events?limit=200", headers=h).json()["items"]
        assert all(e["objectId"] != stranger for e in items)
        by_id = client.get(f"/v1/audit-events?objectId={stranger}", headers=h).json()["items"]
        assert by_id == []

    def test_limit_is_bounded(self, admin):
        _, _, h = admin
        assert client.get("/v1/audit-events?limit=0", headers=h).status_code == 422
        assert client.get("/v1/audit-events?limit=201", headers=h).status_code == 422
        assert client.get("/v1/audit-events?cursor=0", headers=h).status_code == 422
