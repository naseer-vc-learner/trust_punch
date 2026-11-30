"""The company's structure over HTTP: regions, sites, zones (geofences), teams
and departments, who may touch what, and the audit trail each change leaves."""

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    make_region,
    make_site,
    make_team,
    make_user,
    signed_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=200, **kw).items


def _names(page: dict) -> list[str]:
    return [i["name"] for i in page["items"]]


class TestRegions:
    def test_create_list_get_rename_delete(self, root):
        made = post(root, "/v1/regions", name="  North   Region ")
        assert made.status_code == 201, made.text
        region = made.json()
        assert region["name"] == "North Region" and region["version"] == 1

        assert _names(client.get("/v1/regions", headers=root).json()) == ["North Region"]
        assert client.get(f"/v1/regions/{region['id']}", headers=root).json()["id"] == region["id"]

        renamed = patch(root, f"/v1/regions/{region['id']}", name="Northern")
        assert renamed.json()["name"] == "Northern" and renamed.json()["version"] == 2

        assert client.delete(f"/v1/regions/{region['id']}", headers=root).status_code == 204
        assert client.get(f"/v1/regions/{region['id']}", headers=root).status_code == 404
        actions = [e["action"] for e in _events(action_prefix="org.region")]
        assert actions == ["org.region.deleted", "org.region.updated", "org.region.created"]

    def test_names_are_unique(self, root):
        assert post(root, "/v1/regions", name="North").status_code == 201
        dup = post(root, "/v1/regions", name="North")
        assert dup.status_code == 409 and dup.json()["code"] == "conflict"
        other = post(root, "/v1/regions", name="South").json()["id"]
        assert patch(root, f"/v1/regions/{other}", name="North").status_code == 409

    @pytest.mark.parametrize("name", ["", "   ", "a\x00b", "x" * 101])
    def test_bad_names_are_refused(self, root, name):
        assert post(root, "/v1/regions", name=name).status_code == 422

    def test_a_stale_rename_is_refused(self, root):
        region = post(root, "/v1/regions", name="North").json()
        assert patch(root, f"/v1/regions/{region['id']}", name="A").status_code == 200
        stale = patch(root, f"/v1/regions/{region['id']}", name="B", version=1)
        assert stale.status_code == 409 and stale.json()["code"] == "version_conflict"

    def test_a_region_with_sites_cannot_be_deleted(self, root):
        region = make_region("North")
        make_site("Gate A", region)
        r = client.delete(f"/v1/regions/{region}", headers=root)
        assert r.status_code == 409 and "still has sites" in r.json()["detail"]

    def test_a_region_with_a_role_in_it_cannot_be_deleted(self, root):
        region = make_region("North")
        make_user("max", ("manager_l1", "region", region))
        r = client.delete(f"/v1/regions/{region}", headers=root)
        assert r.status_code == 409 and "Roles are still granted" in r.json()["detail"]

    def test_pages_follow_the_cursor_without_gaps_or_repeats(self, root):
        for name in ("Echo", "Alpha", "Delta", "Bravo", "Charlie"):
            make_region(name)
        seen, cursor = [], None
        while True:
            url = "/v1/regions?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            assert len(page["items"]) <= 2
            seen += _names(page)
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert seen == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]

    @pytest.mark.parametrize("cursor", ["nonsense", "e30", "WyJhIl0", "!!!"])
    def test_a_bad_cursor_is_refused(self, root, cursor):
        r = client.get(f"/v1/regions?cursor={cursor}", headers=root)
        assert r.status_code == 422

    def test_only_company_wide_roles_create_regions(self, root, clock):
        region = make_region("North")
        h = signed_in(client, clock, "dana", ("admin_l2", "region", region))
        assert client.get("/v1/regions", headers=h).status_code == 200
        r = post(h, "/v1/regions", name="Another")
        assert r.status_code == 403
        assert "Only company-wide roles" in r.json()["detail"]

    def test_a_site_admin_sees_no_regions(self, clock):
        site = make_site("Gate A", make_region("North"))
        h = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        assert client.get("/v1/regions", headers=h).json()["items"] == []


class TestSites:
    def test_create_and_read(self, root):
        region = make_region("North")
        made = post(
            root, "/v1/sites", name="Gate A", code=" st-100 ", regionId=region, address="Dubai"
        )
        assert made.status_code == 201, made.text
        site = made.json()
        assert site["code"] == "ST-100" and site["regionId"] == region
        assert site["timezone"] == "Asia/Dubai"  # the company's
        assert site["archivedAt"] is None
        assert client.get(f"/v1/sites/{site['id']}", headers=root).json() == site

    def test_a_site_may_have_its_own_time_zone_but_it_must_be_real(self, root):
        ok = post(root, "/v1/sites", name="Muscat", timezone="Asia/Muscat")
        assert ok.status_code == 201 and ok.json()["timezone"] == "Asia/Muscat"
        assert post(root, "/v1/sites", name="Nowhere", timezone="Mars/Base").status_code == 422

    def test_names_and_codes_are_unique(self, root):
        assert post(root, "/v1/sites", name="Gate A", code="A1").status_code == 201
        assert post(root, "/v1/sites", name="Gate A").status_code == 409
        assert post(root, "/v1/sites", name="Gate B", code="a1").status_code == 409
        assert post(root, "/v1/sites", name="Gate B").status_code == 201  # no code: fine twice
        assert post(root, "/v1/sites", name="Gate C").status_code == 201

    def test_an_unknown_region_is_refused(self, root):
        assert post(root, "/v1/sites", name="Gate A", regionId="nope").status_code == 422

    def test_change_fields_and_clear_optional_ones(self, root):
        site = post(root, "/v1/sites", name="Gate A", code="A1", address="Old").json()
        changed = patch(root, f"/v1/sites/{site['id']}", name="Gate Alpha", code=None, address=None)
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert (body["name"], body["code"], body["address"]) == ("Gate Alpha", None, None)
        assert body["version"] == 2
        for bad in ({"name": None}, {"timezone": None}):
            assert patch(root, f"/v1/sites/{site['id']}", **bad).status_code == 422

    def test_archiving_hides_but_keeps(self, root):
        site = make_site("Gate A")
        assert client.delete(f"/v1/sites/{site}", headers=root).status_code == 204
        assert client.delete(f"/v1/sites/{site}", headers=root).status_code == 204  # harmless again
        assert client.get("/v1/sites", headers=root).json()["items"] == []
        shown = client.get("/v1/sites?includeArchived=true", headers=root).json()["items"]
        assert [s["id"] for s in shown] == [site] and shown[0]["archivedAt"]
        assert client.get(f"/v1/sites/{site}", headers=root).status_code == 200
        archived_events = [e for e in _events(object_id=site) if e["action"] == "org.site.archived"]
        assert len(archived_events) == 1  # the second archive wrote nothing

    def test_filter_by_region(self, root):
        north, south = make_region("North"), make_region("South")
        make_site("A", north)
        make_site("B", south)
        got = client.get(f"/v1/sites?regionId={north}", headers=root).json()
        assert _names(got) == ["A"]

    def test_changes_are_audited_at_the_site(self, root):
        site = post(root, "/v1/sites", name="Gate A").json()["id"]
        patch(root, f"/v1/sites/{site}", name="Gate B")
        events = _events(object_id=site)
        assert [e["action"] for e in events] == ["org.site.updated", "org.site.created"]
        assert all(e["site_id"] == site for e in events)
        assert events[0]["detail"] == '{"fields":"name"}'

    def test_a_stale_change_is_refused(self, root):
        site = make_site("Gate A")
        assert patch(root, f"/v1/sites/{site}", name="B").status_code == 200
        r = patch(root, f"/v1/sites/{site}", name="C", version=1)
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"

    def test_a_site_admin_sees_and_changes_only_their_own_site(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert [s["id"] for s in client.get("/v1/sites", headers=h).json()["items"]] == [s1]
        assert client.get(f"/v1/sites/{s1}", headers=h).status_code == 200
        assert client.get(f"/v1/sites/{s2}", headers=h).status_code == 404
        assert patch(h, f"/v1/sites/{s1}", name="Renamed").status_code == 200
        assert patch(h, f"/v1/sites/{s2}", name="Nope").status_code == 404
        # Creating and archiving sites is for the roles above.
        assert post(h, "/v1/sites", name="Three").status_code == 403
        assert client.delete(f"/v1/sites/{s1}", headers=h).status_code == 403

    def test_a_site_admin_cannot_move_a_site_to_a_region_or_out_of_one(self, clock):
        region = make_region("North")
        s1 = make_site("One", region)
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        into = patch(h, f"/v1/sites/{s1}", regionId=make_region("South"))
        assert into.status_code == 422  # a region they don't reach looks like no region
        out = patch(h, f"/v1/sites/{s1}", regionId=None)
        assert out.status_code == 403

    def test_a_region_admin_works_inside_their_region(self, clock):
        north, south = make_region("North"), make_region("South")
        mine, theirs = make_site("Mine", north), make_site("Theirs", south)
        h = signed_in(client, clock, "dana", ("admin_l2", "region", north))
        assert [s["id"] for s in client.get("/v1/sites", headers=h).json()["items"]] == [mine]
        assert client.get(f"/v1/sites/{theirs}", headers=h).status_code == 404

        assert post(h, "/v1/sites", name="New", regionId=north).status_code == 201
        assert post(h, "/v1/sites", name="Sneaky", regionId=south).status_code == 422
        assert (
            post(h, "/v1/sites", name="Floating").status_code == 403
        )  # no region: company-wide only
        assert (
            patch(h, f"/v1/sites/{mine}", regionId=south).status_code == 422
        )  # can't give it away
        assert client.delete(f"/v1/sites/{mine}", headers=h).status_code == 204

    def test_a_manager_reads_their_regions_sites_but_cannot_change_them(self, clock):
        north = make_region("North")
        site = make_site("Mine", north)
        h = signed_in(client, clock, "max", ("manager_l1", "region", north))
        assert client.get(f"/v1/sites/{site}", headers=h).status_code == 200
        assert patch(h, f"/v1/sites/{site}", name="X").status_code == 403

    def test_staff_get_an_empty_list_not_other_peoples_sites(self, clock):
        make_site("Gate A")
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert client.get("/v1/sites", headers=h).json()["items"] == []


class TestZones:
    def _site(self):
        return make_site("Gate A")

    def test_add_with_the_apps_defaults(self, root):
        site = self._site()
        r = post(
            root,
            f"/v1/sites/{site}/geofences",
            name="Main gate",
            lat=25.2048,
            lng=55.2708,
            radiusM=50,
        )
        assert r.status_code == 201, r.text
        zone = r.json()
        assert zone["maxAccuracyM"] == 30 and zone["radiusM"] == 50 and zone["siteId"] == site
        listed = client.get(f"/v1/sites/{site}/geofences", headers=root).json()["items"]
        assert [z["id"] for z in listed] == [zone["id"]]
        assert (
            client.get(f"/v1/sites/{site}/geofences/{zone['id']}", headers=root).status_code == 200
        )

    @pytest.mark.parametrize(
        "bad",
        [
            {"radiusM": 19.9},
            {"radiusM": 1000.1},
            {"radiusM": 50, "maxAccuracyM": 4},
            {"radiusM": 50, "maxAccuracyM": 101},
            {"radiusM": 50, "lat": 90.5},
            {"radiusM": 50, "lng": -181},
            {"radiusM": 50, "lat": "north"},
        ],
    )
    def test_the_limits_are_enforced(self, root, bad):
        body = {"name": "Z", "lat": 25.2, "lng": 55.2, "radiusM": 50} | bad
        r = client.post(f"/v1/sites/{self._site()}/geofences", headers=root, json=body)
        assert r.status_code == 422

    def test_not_a_number_is_refused(self, root):
        raw = '{"name": "Z", "lat": NaN, "lng": 55.2, "radiusM": 50}'
        r = client.post(
            f"/v1/sites/{self._site()}/geofences",
            headers={**root, "content-type": "application/json"},
            content=raw,
        )
        assert r.status_code == 422

    def test_the_edges_of_the_ranges_are_allowed(self, root):
        site = self._site()
        for i, (radius, acc, lat, lng) in enumerate([(20, 5, -90, -180), (1000, 100, 90, 180)]):
            r = post(
                root,
                f"/v1/sites/{site}/geofences",
                name=f"Z{i}",
                lat=lat,
                lng=lng,
                radiusM=radius,
                maxAccuracyM=acc,
            )
            assert r.status_code == 201, r.text

    def test_zone_names_are_unique_per_site(self, root):
        site = self._site()
        args = {"lat": 25.2, "lng": 55.2, "radiusM": 50}
        assert post(root, f"/v1/sites/{site}/geofences", name="Gate", **args).status_code == 201
        assert post(root, f"/v1/sites/{site}/geofences", name="Gate", **args).status_code == 409
        other = make_site("Gate B")
        assert post(root, f"/v1/sites/{other}/geofences", name="Gate", **args).status_code == 201

    def test_change_and_remove(self, root):
        site = self._site()
        zone = post(
            root, f"/v1/sites/{site}/geofences", name="Gate", lat=25.2, lng=55.2, radiusM=50
        ).json()
        path = f"/v1/sites/{site}/geofences/{zone['id']}"
        changed = patch(root, path, radiusM=120, name="Main gate")
        assert changed.status_code == 200
        assert (changed.json()["radiusM"], changed.json()["name"]) == (120, "Main gate")
        assert patch(root, path, radiusM=5000).status_code == 422
        assert patch(root, path, lat=None).status_code == 422
        assert client.delete(path, headers=root).status_code == 204
        assert client.get(path, headers=root).status_code == 404
        actions = [e["action"] for e in _events(object_id=zone["id"])]
        assert actions == ["org.geofence.deleted", "org.geofence.updated", "org.geofence.created"]
        assert all(e["site_id"] == site for e in _events(object_id=zone["id"]))

    def test_a_zone_belongs_to_its_site_only(self, root):
        s1, s2 = self._site(), make_site("Gate B")
        zone = post(
            root, f"/v1/sites/{s1}/geofences", name="Gate", lat=25.2, lng=55.2, radiusM=50
        ).json()
        assert client.get(f"/v1/sites/{s2}/geofences/{zone['id']}", headers=root).status_code == 404
        assert (
            client.delete(f"/v1/sites/{s2}/geofences/{zone['id']}", headers=root).status_code == 404
        )

    def test_an_archived_site_takes_no_new_zones(self, root):
        site = self._site()
        client.delete(f"/v1/sites/{site}", headers=root)
        r = post(root, f"/v1/sites/{site}/geofences", name="Gate", lat=25.2, lng=55.2, radiusM=50)
        assert r.status_code == 409 and "archived" in r.json()["detail"]

    def test_a_site_admin_manages_only_their_own_zones(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        body = {"name": "Gate", "lat": 25.2, "lng": 55.2, "radiusM": 50}
        assert client.post(f"/v1/sites/{s1}/geofences", headers=h, json=body).status_code == 201
        assert client.post(f"/v1/sites/{s2}/geofences", headers=h, json=body).status_code == 404
        assert client.get(f"/v1/sites/{s2}/geofences", headers=h).status_code == 404

    def test_a_manager_can_read_zones_but_not_change_them(self, clock):
        region = make_region("North")
        site = make_site("Mine", region)
        h = signed_in(client, clock, "max", ("manager_l1", "region", region))
        assert client.get(f"/v1/sites/{site}/geofences", headers=h).status_code == 200
        body = {"name": "Gate", "lat": 25.2, "lng": 55.2, "radiusM": 50}
        assert client.post(f"/v1/sites/{site}/geofences", headers=h, json=body).status_code == 403


class TestTeams:
    def test_create_list_rename_delete(self, root):
        site = make_site("Gate A")
        made = post(root, "/v1/teams", siteId=site, name="Night crew")
        assert made.status_code == 201, made.text
        team = made.json()
        assert team["siteId"] == site
        assert _names(client.get(f"/v1/teams?siteId={site}", headers=root).json()) == ["Night crew"]
        assert patch(root, f"/v1/teams/{team['id']}", name="Day crew").json()["name"] == "Day crew"
        assert client.delete(f"/v1/teams/{team['id']}", headers=root).status_code == 204
        assert client.get(f"/v1/teams/{team['id']}", headers=root).status_code == 404
        assert [e["site_id"] for e in _events(object_id=team["id"])] == [site, site, site]

    def test_a_team_needs_a_real_open_site_and_a_unique_name(self, root):
        site = make_site("Gate A")
        assert post(root, "/v1/teams", siteId="nope", name="Crew").status_code == 422
        assert post(root, "/v1/teams", siteId=site, name="Crew").status_code == 201
        assert post(root, "/v1/teams", siteId=site, name="Crew").status_code == 409
        assert post(root, "/v1/teams", siteId=make_site("Gate B"), name="Crew").status_code == 201
        client.delete(f"/v1/sites/{site}", headers=root)
        assert post(root, "/v1/teams", siteId=site, name="Late").status_code == 409

    def test_a_team_with_a_role_cannot_be_deleted_until_it_is_removed(self, root):
        site = make_site("Gate A")
        team = make_team("Crew", site)
        sup = make_user("sue", ("supervisor", "team", team))
        blocked = client.delete(f"/v1/teams/{team}", headers=root)
        assert blocked.status_code == 409
        assignment = client.get(f"/v1/users/{sup}/roles", headers=root).json()[0]["id"]
        assert client.delete(f"/v1/users/{sup}/roles/{assignment}", headers=root).status_code == 204
        assert client.delete(f"/v1/teams/{team}", headers=root).status_code == 204

    def test_a_site_admin_manages_teams_at_their_own_site_only(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        t2 = make_team("Theirs", s2)
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(h, "/v1/teams", siteId=s1, name="Mine").status_code == 201
        assert post(h, "/v1/teams", siteId=s2, name="Sneaky").status_code == 422
        assert client.get(f"/v1/teams/{t2}", headers=h).status_code == 404
        assert patch(h, f"/v1/teams/{t2}", name="X").status_code == 404
        assert client.delete(f"/v1/teams/{t2}", headers=h).status_code == 404
        listed = client.get("/v1/teams", headers=h).json()["items"]
        assert [t["siteId"] for t in listed] == [s1]

    def test_a_team_manager_sees_only_their_own_team(self, clock):
        site = make_site("One")
        mine, other = make_team("Mine", site), make_team("Other", site)
        h = signed_in(client, clock, "tom", ("manager_l3", "team", mine))
        assert [t["id"] for t in client.get("/v1/teams", headers=h).json()["items"]] == [mine]
        assert client.get(f"/v1/teams/{mine}", headers=h).status_code == 200
        assert client.get(f"/v1/teams/{other}", headers=h).status_code == 404
        # ...and may read, not change.
        assert patch(h, f"/v1/teams/{mine}", name="X").status_code == 403
        # They can read their site and its zones, since their team works there...
        assert client.get(f"/v1/sites/{site}", headers=h).status_code == 200
        assert client.get(f"/v1/sites/{site}/geofences", headers=h).status_code == 200
        # ...but not change it, and not a site none of their teams works at.
        assert patch(h, f"/v1/sites/{site}", name="X").status_code == 403
        assert client.get(f"/v1/sites/{make_site('Elsewhere')}", headers=h).status_code == 404

    def test_a_region_admin_reaches_teams_through_their_sites(self, clock):
        north = make_region("North")
        site = make_site("In", north)
        team = make_team("Crew", site)
        far = make_team("Far", make_site("Elsewhere"))
        h = signed_in(client, clock, "dana", ("admin_l2", "region", north))
        assert [t["id"] for t in client.get("/v1/teams", headers=h).json()["items"]] == [team]
        assert client.get(f"/v1/teams/{far}", headers=h).status_code == 404


class TestDepartments:
    def test_a_company_wide_role_manages_them(self, root):
        made = post(root, "/v1/departments", name="Operations")
        assert made.status_code == 201
        dept = made.json()
        assert post(root, "/v1/departments", name="Operations").status_code == 409
        assert patch(root, f"/v1/departments/{dept['id']}", name="Ops").json()["name"] == "Ops"
        assert _names(client.get("/v1/departments", headers=root).json()) == ["Ops"]
        assert client.delete(f"/v1/departments/{dept['id']}", headers=root).status_code == 204
        assert client.get(f"/v1/departments/{dept['id']}", headers=root).status_code == 404

    def test_a_site_admin_reads_but_does_not_change_them(self, root, clock):
        post(root, "/v1/departments", name="Operations")
        site = make_site("One")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        assert _names(client.get("/v1/departments", headers=h).json()) == ["Operations"]
        assert post(h, "/v1/departments", name="Mine").status_code == 403

    def test_staff_see_none(self, root, clock):
        dept = post(root, "/v1/departments", name="Operations").json()["id"]
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert client.get("/v1/departments", headers=h).json()["items"] == []
        assert client.get(f"/v1/departments/{dept}", headers=h).status_code == 404


class TestRolesFollowTheTree:
    def test_a_role_needs_a_real_scope(self, root):
        carol = make_user("carol")
        for scope_type, role in (
            ("site", "manager_l2"),
            ("team", "supervisor"),
            ("region", "manager_l1"),
        ):
            r = post(
                root, f"/v1/users/{carol}/roles", role=role, scopeType=scope_type, scopeId="nope"
            )
            assert r.status_code == 422, scope_type
            assert "no such" in r.json()["detail"]

    def test_a_region_manager_can_manage_roles_at_the_sites_in_their_region(self, root, clock):
        north, south = make_region("North"), make_region("South")
        in_north, in_south = make_site("In", north), make_site("Out", south)
        carol = make_user("carol")
        h = signed_in(client, clock, "max", ("manager_l1", "region", north))
        ok = post(
            h, f"/v1/users/{carol}/roles", role="manager_l2", scopeType="site", scopeId=in_north
        )
        assert ok.status_code == 201, ok.text
        no = post(
            h, f"/v1/users/{carol}/roles", role="manager_l2", scopeType="site", scopeId=in_south
        )
        assert no.status_code == 403

    def test_a_site_admin_can_manage_roles_for_a_team_at_their_site(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        mine, theirs = make_team("Mine", s1), make_team("Theirs", s2)
        carol = make_user("carol")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert (
            post(
                h, f"/v1/users/{carol}/roles", role="supervisor", scopeType="team", scopeId=mine
            ).status_code
            == 201
        )
        assert (
            post(
                h, f"/v1/users/{carol}/roles", role="supervisor", scopeType="team", scopeId=theirs
            ).status_code
            == 403
        )

    def test_role_events_carry_the_site_for_site_and_team_scopes(self, root):
        site = make_site("One")
        team = make_team("Crew", site)
        carol = make_user("carol")
        post(root, f"/v1/users/{carol}/roles", role="manager_l2", scopeType="site", scopeId=site)
        post(root, f"/v1/users/{carol}/roles", role="supervisor", scopeType="team", scopeId=team)
        granted = [e for e in _events(object_id=carol) if e["action"] == "roles.granted"]
        assert [e["site_id"] for e in granted] == [site, site]


def test_every_change_leaves_a_chain_that_still_verifies(root):
    region = make_region("North")
    site = make_site("Gate A", region)
    make_team("Crew", site)
    post(root, "/v1/departments", name="Ops")
    post(root, f"/v1/sites/{site}/geofences", name="Gate", lat=25.2, lng=55.2, radiusM=50)
    client.delete(f"/v1/sites/{site}", headers=root)
    report = client.get("/v1/audit-events/verify", headers=root).json()
    assert report["valid"] is True and report["events"] >= 8


def test_staff_and_the_signed_out_are_kept_out(clock):
    assert client.get("/v1/sites").status_code == 401
    assert client.post("/v1/regions", json={"name": "X"}).status_code == 401
    h = signed_in(client, clock, "sam", ("staff", "tenant", None))
    assert client.post("/v1/regions", headers=h, json={"name": "X"}).status_code == 403
    assert client.post("/v1/teams", headers=h, json={"siteId": "x", "name": "X"}).status_code == 403
