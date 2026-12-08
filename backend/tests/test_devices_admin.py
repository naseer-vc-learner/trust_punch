"""People making pairing codes and managing paired phones through the API."""

import pytest
from fastapi.testclient import TestClient

from app.cli import main as cli
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import make_region, make_site, make_team, pair_code, signed_in

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def _pair(code: str, name: str = "Gate phone") -> dict:
    r = client.post("/v1/devices/pair", json={"code": code, "deviceName": name, "platform": "ios"})
    assert r.status_code == 200, r.text
    return r.json()


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=200, **kw).items


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


class TestPairCodes:
    def test_a_company_admin_makes_a_code_and_the_phone_pairs(self, root):
        made = post(root, "/v1/pair-codes")
        assert made.status_code == 201, made.text
        body = made.json()
        assert len(body["code"]) == 6 and body["code"].isdigit() and body["siteId"] is None
        assert body["expiresAt"]
        paired = _pair(body["code"])
        me = client.get("/v1/devices/me", headers={"Authorization": f"Bearer {paired['token']}"})
        assert me.status_code == 200
        # Used once.
        again = client.post(
            "/v1/devices/pair", json={"code": body["code"], "deviceName": "x", "platform": "ios"}
        )
        assert again.status_code == 403

    def test_the_old_unversioned_pairing_path_is_gone(self, root):
        code = post(root, "/v1/pair-codes").json()["code"]
        r = client.post(
            "/devices/pair", json={"code": code, "deviceName": "Old app", "platform": "android"}
        )
        assert r.status_code == 404
        # ...and the code was not spent by the failed call.
        r = client.post(
            "/v1/devices/pair", json={"code": code, "deviceName": "New app", "platform": "android"}
        )
        assert r.status_code == 200

    def test_a_code_for_a_site_pairs_the_device_for_that_site(self, root):
        site = make_site("Gate A")
        made = post(root, "/v1/pair-codes", siteId=site).json()
        assert made["siteId"] == site
        _pair(made["code"])
        listed = client.get("/v1/devices", headers=root).json()["items"]
        assert [d["siteId"] for d in listed] == [site]

    def test_an_unknown_site_is_refused(self, root):
        assert post(root, "/v1/pair-codes", siteId="nope").status_code == 422

    def test_extra_fields_are_refused(self, root):
        assert post(root, "/v1/pair-codes", siteId=None, admin=True).status_code == 422

    def test_the_code_is_never_written_to_the_audit_log(self, root):
        site = make_site("Gate A")
        code = post(root, "/v1/pair-codes", siteId=site).json()["code"]
        _pair(code)
        events = _events()
        assert {"devices.pair_code_created", "devices.paired"} <= {e["action"] for e in events}
        assert code not in str(events)
        made = next(e for e in events if e["action"] == "devices.pair_code_created")
        assert made["site_id"] == site and made["actor_label"] == "root"

    def test_a_site_admin_makes_codes_for_their_own_site_only(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(h, "/v1/pair-codes", siteId=s1).status_code == 201
        # Another site looks like it doesn't exist; no site means company-wide, also refused.
        assert post(h, "/v1/pair-codes", siteId=s2).status_code == 422
        assert post(h, "/v1/pair-codes").status_code == 403

    def test_a_region_admin_makes_codes_for_sites_in_their_region(self, clock):
        north = make_region("North")
        inside, outside = make_site("In", north), make_site("Out")
        h = signed_in(client, clock, "dana", ("admin_l2", "region", north))
        assert post(h, "/v1/pair-codes", siteId=inside).status_code == 201
        assert post(h, "/v1/pair-codes", siteId=outside).status_code == 422

    def test_people_without_the_permission_are_refused(self, clock):
        site = make_site("One")
        team = make_team("Crew", site)
        for name, grant in (
            ("tom", ("manager_l3", "team", team)),
            ("sup", ("supervisor", "team", team)),
            ("sam", ("staff", "tenant", None)),
        ):
            h = signed_in(client, clock, name, grant)
            assert post(h, "/v1/pair-codes").status_code == 403, name

    def test_signed_out_callers_are_refused(self):
        assert client.post("/v1/pair-codes", json={}).status_code == 401


class TestListAndBlock:
    def _two_devices(self):
        s1, s2 = make_site("One"), make_site("Two")
        a = _pair(pair_code(s1), "Phone A")["deviceId"]
        b = _pair(pair_code(s2), "Phone B")["deviceId"]
        c = _pair(pair_code(), "Phone C")["deviceId"]  # no site: company-wide
        return s1, s2, a, b, c

    def test_a_company_admin_sees_every_device(self, root):
        _, _, a, b, c = self._two_devices()
        listed = client.get("/v1/devices", headers=root).json()["items"]
        assert {d["id"] for d in listed} == {a, b, c}
        first = listed[0]
        assert set(first) == {
            "id",
            "name",
            "platform",
            "siteId",
            "boundUserId",
            "createdAt",
            "lastSeenAt",
            "blocked",
        }
        assert "token" not in str(listed) and "tokenHash" not in str(listed)

    def test_a_site_admin_sees_only_their_sites_devices(self, clock):
        s1, _, a, _, _ = self._two_devices()
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        listed = client.get("/v1/devices", headers=h).json()["items"]
        assert [d["id"] for d in listed] == [a]

    def test_a_region_admin_sees_devices_at_sites_in_their_region(self, clock):
        north = make_region("North")
        inside, outside = make_site("In", north), make_site("Out")
        a = _pair(pair_code(inside))["deviceId"]
        _pair(pair_code(outside))
        h = signed_in(client, clock, "dana", ("admin_l2", "region", north))
        assert [d["id"] for d in client.get("/v1/devices", headers=h).json()["items"]] == [a]

    def test_list_pages_by_age(self, root):
        ids = [_pair(pair_code(), f"Phone {i}")["deviceId"] for i in range(5)]
        seen, cursor = [], None
        while True:
            url = "/v1/devices?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [d["id"] for d in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert sorted(seen) == sorted(ids) and len(set(seen)) == 5

    def test_a_bad_cursor_or_limit_is_refused(self, root):
        assert client.get("/v1/devices?cursor=garbage", headers=root).status_code == 422
        assert client.get("/v1/devices?limit=0", headers=root).status_code == 422
        assert client.get("/v1/devices?limit=9999", headers=root).status_code == 422

    def test_blocking_stops_the_phone_and_unblocking_lets_it_back(self, root):
        paired = _pair(pair_code())
        device, token = paired["deviceId"], {"Authorization": f"Bearer {paired['token']}"}
        assert client.get("/v1/devices/me", headers=token).status_code == 200

        blocked = post(root, f"/v1/devices/{device}/block")
        assert blocked.status_code == 200 and blocked.json()["blocked"] is True
        assert client.get("/v1/devices/me", headers=token).status_code == 403

        back = post(root, f"/v1/devices/{device}/unblock")
        assert back.status_code == 200 and back.json()["blocked"] is False
        assert client.get("/v1/devices/me", headers=token).status_code == 200

    def test_repeating_a_block_changes_and_logs_nothing(self, root):
        device = _pair(pair_code())["deviceId"]
        post(root, f"/v1/devices/{device}/block")
        post(root, f"/v1/devices/{device}/block")
        post(root, f"/v1/devices/{device}/unblock")
        post(root, f"/v1/devices/{device}/unblock")
        actions = [e["action"] for e in _events(object_id=device)]
        assert actions == ["devices.unblocked", "devices.blocked", "devices.paired"]

    def test_the_block_is_audited_at_the_devices_site(self, root):
        site = make_site("Gate A")
        device = _pair(pair_code(site))["deviceId"]
        post(root, f"/v1/devices/{device}/block")
        blocked = [e for e in _events(site_ids=[site]) if e["action"] == "devices.blocked"]
        assert len(blocked) == 1 and blocked[0]["actor_label"] == "root"

    def test_a_site_admin_cannot_touch_other_sites_or_company_wide_devices(self, clock):
        s1, _, a, b, c = self._two_devices()
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(h, f"/v1/devices/{a}/block").status_code == 200
        # Not theirs: another site's device looks missing; a company-wide one is beyond their reach.
        assert post(h, f"/v1/devices/{b}/block").status_code == 404
        assert post(h, f"/v1/devices/{c}/block").status_code in (403, 404)
        assert post(h, f"/v1/devices/{b}/unblock").status_code == 404

    def test_an_unknown_device_is_not_found(self, root):
        assert post(root, "/v1/devices/nope/block").status_code == 404

    def test_other_companies_devices_are_invisible(self, root):
        # A device of another tenant must look missing, not forbidden.
        from app.core.actor import OPERATOR
        from app.modules.devices import service as devices

        with engine().begin() as conn:
            from sqlalchemy import text

            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, created_at, locale, version)"
                    " VALUES ('t2', 'Other', '2026-01-01T00:00:00+00:00', 'en', 1)"
                )
            )
        with engine().connect() as conn:
            code, _ = devices.new_pair_code(conn, "t2", OPERATOR)
        theirs = _pair(code)["deviceId"]
        assert post(root, f"/v1/devices/{theirs}/block").status_code == 404
        assert theirs not in {
            d["id"] for d in client.get("/v1/devices", headers=root).json()["items"]
        }

    def test_the_service_itself_refuses_another_companys_device(self):
        """Not only the route: the operator's commands call the service directly."""
        import pytest
        from sqlalchemy import text

        from app.core.actor import OPERATOR
        from app.core.domain import NotFound
        from app.modules.devices import service as devices

        with engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, created_at, locale, version)"
                    " VALUES ('t2', 'Other', '2026-01-01T00:00:00+00:00', 'en', 1)"
                )
            )
        with engine().connect() as conn:
            code, _ = devices.new_pair_code(conn, "t2", OPERATOR)
        theirs = _pair(code)["deviceId"]
        with engine().connect() as conn:
            with pytest.raises(NotFound):
                devices.get(conn, T1, theirs)
            with pytest.raises(NotFound):
                devices.set_blocked(conn, T1, OPERATOR, theirs, True)
            rows, _ = devices.list_devices(conn, T1, site_ids=None, limit=10, cursor=None)
        assert theirs not in {r["id"] for r in rows}

    def test_people_without_the_permission_are_refused(self, clock):
        site = make_site("One")
        device = _pair(pair_code(site))["deviceId"]
        team = make_team("Crew", site)
        for name, grant in (
            ("tom", ("manager_l3", "team", team)),
            ("sup", ("supervisor", "team", team)),
        ):
            h = signed_in(client, clock, name, grant)
            assert client.get("/v1/devices", headers=h).status_code == 403, name
            assert post(h, f"/v1/devices/{device}/block").status_code == 403, name

    def test_signed_out_callers_are_refused(self):
        assert client.get("/v1/devices").status_code == 401
        assert client.post("/v1/devices/x/block").status_code == 401


class TestOperatorCommands:
    def test_pair_code_for_a_site(self, capsys):
        site = make_site("Gate A")
        assert cli(["pair-code", "--site-id", site]) == 0
        out = capsys.readouterr().out
        code = out.split("Pairing code:")[1].split()[0]
        _pair(code)
        with engine().connect() as conn:
            from app.modules.devices import service as devices

            rows, _ = devices.list_devices(conn, T1, site_ids=None, limit=10, cursor=None)
        assert [r["site_id"] for r in rows] == [site]

    def test_pair_code_for_an_unknown_site_is_refused(self, capsys):
        assert cli(["pair-code", "--site-id", "nope"]) == 1
        assert "no such site" in capsys.readouterr().err.lower()

    def test_devices_lists_with_site_and_block_state(self, capsys):
        site = make_site("Gate A")
        device = _pair(pair_code(site), "Gate phone")["deviceId"]
        assert cli(["block", device]) == 0
        assert cli(["devices"]) == 0
        out = capsys.readouterr().out
        assert device in out and "BLOCKED" in out and site in out

    def test_unknown_device(self, capsys):
        assert cli(["block", "nope"]) == 1
        assert "No such device" in capsys.readouterr().out

    def test_operator_actions_are_audited_as_the_operator(self):
        device = _pair(pair_code())["deviceId"]
        assert cli(["block", device]) == 0
        blocked = next(e for e in _events() if e["action"] == "devices.blocked")
        assert blocked["actor_label"] == "operator"
