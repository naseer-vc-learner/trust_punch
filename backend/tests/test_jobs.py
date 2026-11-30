"""Projects (which can run at several sites) and the jobs inside them."""

import re

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    make_project,
    make_region,
    make_site,
    make_team,
    make_user,
    signed_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)
QR = re.compile(r"^TPJ-[A-Z2-9]{12}$")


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


class TestProjects:
    def test_create_with_sites_and_read(self, root):
        s1, s2 = make_site("One"), make_site("Two")
        made = post(root, "/v1/projects", code=" pj-1456 ", name="Landscape", siteIds=[s2, s1, s1])
        assert made.status_code == 201, made.text
        project = made.json()
        assert project["code"] == "PJ-1456" and project["name"] == "Landscape"
        assert sorted(project["siteIds"]) == sorted([s1, s2])  # the repeat is ignored
        assert client.get(f"/v1/projects/{project['id']}", headers=root).json() == project

    def test_codes_are_unique_and_fixed(self, root):
        site = make_site("One")
        project = post(root, "/v1/projects", code="P1", name="A", siteIds=[site]).json()
        assert post(root, "/v1/projects", code="p1", name="B", siteIds=[site]).status_code == 409
        # Only the name can change: the code is what exports refer to.
        assert patch(root, f"/v1/projects/{project['id']}", code="P2").status_code == 422
        assert (
            patch(root, f"/v1/projects/{project['id']}", name="Renamed").json()["name"] == "Renamed"
        )

    def test_an_unknown_site_is_refused_and_nothing_is_made(self, root):
        r = post(root, "/v1/projects", code="P1", name="A", siteIds=[make_site("One"), "nope"])
        assert r.status_code == 422
        assert client.get("/v1/projects", headers=root).json()["items"] == []

    def test_a_project_with_no_site_is_company_wide(self, root, clock):
        assert post(root, "/v1/projects", code="P0", name="Company").status_code == 201
        site = make_site("One")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        refused = post(h, "/v1/projects", code="P9", name="Mine")
        assert refused.status_code == 403
        assert "no site" in refused.json()["detail"]

    def test_a_site_admin_only_sees_and_changes_projects_at_their_site(self, root, clock):
        s1, s2 = make_site("One"), make_site("Two")
        mine = make_project("P1", "Mine", [s1])
        shared = make_project("P2", "Shared", [s1, s2])
        theirs = make_project("P3", "Theirs", [s2])
        company = make_project("P4", "Company")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))

        seen = {p["id"] for p in client.get("/v1/projects", headers=h).json()["items"]}
        assert seen == {mine, shared}
        assert client.get(f"/v1/projects/{theirs}", headers=h).status_code == 404
        assert client.get(f"/v1/projects/{company}", headers=h).status_code == 404
        assert patch(h, f"/v1/projects/{theirs}", name="X").status_code == 404
        assert patch(h, f"/v1/projects/{shared}", name="Renamed").status_code == 200
        # They may start a project at their own site, not at someone else's.
        assert post(h, "/v1/projects", code="N1", name="New", siteIds=[s1]).status_code == 201
        assert post(h, "/v1/projects", code="N2", name="New", siteIds=[s2]).status_code == 422
        assert post(h, "/v1/projects", code="N3", name="New", siteIds=[s1, s2]).status_code == 422

    def test_a_region_admin_sees_projects_across_their_region(self, clock):
        north = make_region("North")
        a, b = make_site("A", north), make_site("B", north)
        far = make_site("Far")
        in_region = make_project("P1", "Spans", [a, b])
        make_project("P2", "Far", [far])
        h = signed_in(client, clock, "dana", ("admin_l2", "region", north))
        seen = [p["id"] for p in client.get("/v1/projects", headers=h).json()["items"]]
        assert seen == [in_region]

    def test_a_team_manager_can_read_their_sites_projects_but_not_change_them(self, clock):
        site = make_site("One")
        team = make_team("Crew", site)
        project = make_project("P1", "Mine", [site])
        make_project("P2", "Other", [make_site("Two")])
        h = signed_in(client, clock, "tom", ("manager_l3", "team", team))
        assert [p["id"] for p in client.get("/v1/projects", headers=h).json()["items"]] == [project]
        assert client.get(f"/v1/projects/{project}", headers=h).status_code == 200
        assert client.get(f"/v1/projects/{project}/jobs", headers=h).status_code == 200
        assert patch(h, f"/v1/projects/{project}", name="X").status_code == 403

    def test_staff_see_none(self, root, clock):
        make_project("P1", "Mine", [make_site("One")])
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert client.get("/v1/projects", headers=h).json()["items"] == []

    def test_archiving_hides_it_and_stops_new_work(self, root):
        site = make_site("One")
        project = make_project("P1", "Mine", [site])
        assert client.delete(f"/v1/projects/{project}", headers=root).status_code == 204
        assert client.delete(f"/v1/projects/{project}", headers=root).status_code == 204
        assert client.get("/v1/projects", headers=root).json()["items"] == []
        shown = client.get("/v1/projects?includeArchived=true", headers=root).json()["items"]
        assert [p["id"] for p in shown] == [project] and shown[0]["archivedAt"]
        assert post(root, f"/v1/projects/{project}/jobs", code="J1", name="Job").status_code == 409
        assert post(root, f"/v1/projects/{project}/sites", siteId=site).status_code == 409
        archived = [e for e in _events(object_id=project) if e["action"] == "jobs.project.archived"]
        assert len(archived) == 1

    def test_a_stale_rename_is_refused(self, root):
        project = make_project("P1", "Mine", [make_site("One")])
        assert patch(root, f"/v1/projects/{project}", name="A").status_code == 200
        r = patch(root, f"/v1/projects/{project}", name="B", version=1)
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"


class TestLinkingSites:
    def test_link_and_unlink_are_audited_at_the_site(self, root):
        s1, s2 = make_site("One"), make_site("Two")
        project = make_project("P1", "Mine", [s1])
        linked = post(root, f"/v1/projects/{project}/sites", siteId=s2)
        assert linked.status_code == 201 and sorted(linked.json()["siteIds"]) == sorted([s1, s2])
        # Linking twice changes nothing and logs nothing new.
        post(root, f"/v1/projects/{project}/sites", siteId=s2)
        assert client.delete(f"/v1/projects/{project}/sites/{s1}", headers=root).status_code == 204
        assert client.delete(f"/v1/projects/{project}/sites/{s1}", headers=root).status_code == 404

        at_s2 = [e["action"] for e in _events(site_ids=[s2], object_id=project)]
        at_s1 = [e["action"] for e in _events(site_ids=[s1], object_id=project)]
        assert at_s2 == ["jobs.project.site_added"]
        assert at_s1 == ["jobs.project.site_removed", "jobs.project.site_added"]

    def test_a_site_admin_links_only_sites_they_reach(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        project = make_project("P1", "Mine", [s1])
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(h, f"/v1/projects/{project}/sites", siteId=s2).status_code == 422
        assert post(h, f"/v1/projects/{project}/sites", siteId="nope").status_code == 422

    def test_taking_a_site_away_needs_reach_over_that_site(self, root, clock):
        s1, s2 = make_site("One"), make_site("Two")
        project = make_project("P1", "Shared", [s1, s2])
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert client.delete(f"/v1/projects/{project}/sites/{s2}", headers=h).status_code == 404
        assert client.delete(f"/v1/projects/{project}/sites/{s1}", headers=h).status_code == 204
        # They can no longer see the project: it no longer runs at their site.
        assert client.get(f"/v1/projects/{project}", headers=h).status_code == 404


class TestJobs:
    def _project(self):
        return make_project("P1", "Mine", [make_site("One")])

    def test_create_read_change_archive(self, root):
        project = self._project()
        made = post(
            root, f"/v1/projects/{project}/jobs", code=" lm-163 ", name="Villa", costCode="c-1"
        )
        assert made.status_code == 201, made.text
        job = made.json()
        assert job["code"] == "LM-163" and job["costCode"] == "C-1" and job["projectId"] == project
        assert QR.match(job["qrValue"])
        path = f"/v1/projects/{project}/jobs/{job['id']}"
        assert client.get(path, headers=root).json() == job

        changed = patch(root, path, name="Villa Two", costCode=None)
        assert changed.status_code == 200, changed.text
        body = changed.json()
        assert (body["name"], body["costCode"], body["version"]) == ("Villa Two", None, 2)
        assert body["code"] == job["code"] and body["qrValue"] == job["qrValue"]  # fixed
        assert patch(root, path, code="OTHER").status_code == 422
        assert patch(root, path, qrValue="TPJ-AAAAAAAAAAAA").status_code == 422

        assert client.delete(path, headers=root).status_code == 204
        listed = client.get(f"/v1/projects/{project}/jobs", headers=root).json()["items"]
        assert listed == []
        shown = client.get(f"/v1/projects/{project}/jobs?includeArchived=true", headers=root)
        assert [j["id"] for j in shown.json()["items"]] == [job["id"]]
        assert [e["action"] for e in _events(object_id=job["id"])] == [
            "jobs.job.archived",
            "jobs.job.updated",
            "jobs.job.created",
        ]

    def test_codes_are_unique_across_the_company_and_qr_values_are_distinct(self, root):
        p1 = self._project()
        p2 = make_project("P2", "Other", [make_site("Two")])
        a = post(root, f"/v1/projects/{p1}/jobs", code="J1", name="A")
        assert a.status_code == 201
        assert post(root, f"/v1/projects/{p1}/jobs", code="j1", name="B").status_code == 409
        assert post(root, f"/v1/projects/{p2}/jobs", code="J1", name="B").status_code == 409
        b = post(root, f"/v1/projects/{p2}/jobs", code="J2", name="B")
        assert a.json()["qrValue"] != b.json()["qrValue"]

    def test_a_job_belongs_to_its_project(self, root):
        p1, p2 = self._project(), make_project("P2", "Other", [make_site("Two")])
        job = post(root, f"/v1/projects/{p1}/jobs", code="J1", name="A").json()["id"]
        assert client.get(f"/v1/projects/{p2}/jobs/{job}", headers=root).status_code == 404
        assert client.delete(f"/v1/projects/{p2}/jobs/{job}", headers=root).status_code == 404

    @pytest.mark.parametrize("code", ["", "has space", "-lead", "x" * 33])
    def test_bad_codes_are_refused(self, root, code):
        r = post(root, f"/v1/projects/{self._project()}/jobs", code=code, name="A")
        assert r.status_code == 422

    def test_jobs_page_by_name(self, root):
        project = self._project()
        for i, name in enumerate(("Echo", "Alpha", "Delta", "Bravo", "Charlie")):
            post(root, f"/v1/projects/{project}/jobs", code=f"J{i}", name=name)
        seen, cursor = [], None
        while True:
            url = f"/v1/projects/{project}/jobs?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [j["name"] for j in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert seen == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]

    def test_a_site_admin_manages_jobs_of_projects_at_their_site_only(self, clock):
        s1, s2 = make_site("One"), make_site("Two")
        mine, theirs = make_project("P1", "Mine", [s1]), make_project("P2", "Theirs", [s2])
        h = signed_in(client, clock, "bob", ("admin_l3", "site", s1))
        assert post(h, f"/v1/projects/{mine}/jobs", code="J1", name="A").status_code == 201
        assert post(h, f"/v1/projects/{theirs}/jobs", code="J2", name="A").status_code == 404
        assert client.get(f"/v1/projects/{theirs}/jobs", headers=h).status_code == 404

    def test_staff_cannot_change_jobs(self, root, clock):
        project = self._project()
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert post(h, f"/v1/projects/{project}/jobs", code="J1", name="A").status_code == 403


def test_the_chain_still_verifies_after_all_that(root):
    site = make_site("One")
    project = make_project("P1", "Mine", [site])
    post(root, f"/v1/projects/{project}/jobs", code="J1", name="A")
    make_user("someone")
    report = client.get("/v1/audit-events/verify", headers=root).json()
    assert report["valid"] is True


def test_the_signed_out_are_kept_out():
    assert client.get("/v1/projects").status_code == 401
    assert client.post("/v1/projects", json={"code": "P", "name": "N"}).status_code == 401
