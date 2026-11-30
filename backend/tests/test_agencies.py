"""Contractor agencies: the cap on contractors, documents that expire, who may do what."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from tests.helpers import (
    make_agency,
    make_employee,
    make_region,
    make_site,
    make_team,
    signed_in,
)

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


def day(offset: int) -> str:
    return (datetime.now(UTC).date() + timedelta(days=offset)).isoformat()


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=200, **kw).items


class TestAgencies:
    def test_create_read_change_archive(self, root):
        made = post(
            root, "/v1/agencies", name=" Gulf   Staffing ", contact="Ravi 050 111", headcountCap=5
        )
        assert made.status_code == 201, made.text
        agency = made.json()
        assert agency["name"] == "Gulf Staffing"
        assert (agency["headcountCap"], agency["headcount"], agency["version"]) == (5, 0, 1)
        assert client.get(f"/v1/agencies/{agency['id']}", headers=root).json() == agency

        changed = patch(
            root, f"/v1/agencies/{agency['id']}", name="Gulf Staffing LLC", headcountCap=None
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["headcountCap"] is None and changed.json()["version"] == 2

        assert client.delete(f"/v1/agencies/{agency['id']}", headers=root).status_code == 204
        assert client.delete(f"/v1/agencies/{agency['id']}", headers=root).status_code == 204
        assert client.get("/v1/agencies", headers=root).json()["items"] == []
        shown = client.get("/v1/agencies?includeArchived=true", headers=root).json()["items"]
        assert [a["id"] for a in shown] == [agency["id"]] and shown[0]["archivedAt"]
        actions = [e["action"] for e in _events(object_id=agency["id"])]
        assert actions == [
            "agencies.agency.archived",
            "agencies.agency.updated",
            "agencies.agency.created",
        ]

    def test_names_are_unique_and_extra_fields_refused(self, root):
        make_agency("Gulf")
        assert post(root, "/v1/agencies", name="Gulf").status_code == 409
        assert post(root, "/v1/agencies", name="X", admin=True).status_code == 422
        assert post(root, "/v1/agencies", name="Y", headcountCap=-1).status_code == 422

    def test_a_stale_edit_is_refused(self, root):
        agency = make_agency("Gulf")
        assert patch(root, f"/v1/agencies/{agency}", contact="A").status_code == 200
        r = patch(root, f"/v1/agencies/{agency}", contact="B", version=1)
        assert r.status_code == 409 and r.json()["code"] == "version_conflict"

    def test_agencies_page_by_name(self, root):
        for name in ("Echo", "Alpha", "Delta", "Bravo", "Charlie"):
            make_agency(name)
        seen, cursor = [], None
        while True:
            url = "/v1/agencies?limit=2" + (f"&cursor={cursor}" if cursor else "")
            page = client.get(url, headers=root).json()
            seen += [a["name"] for a in page["items"]]
            cursor = page["nextCursor"]
            if not cursor:
                break
        assert seen == ["Alpha", "Bravo", "Charlie", "Delta", "Echo"]

    def test_only_company_wide_roles_change_agencies_but_site_admins_can_read(self, clock):
        agency = make_agency("Gulf")
        site = make_site("One")
        h = signed_in(client, clock, "bob", ("admin_l3", "site", site))
        assert client.get("/v1/agencies", headers=h).status_code == 200
        assert client.get(f"/v1/agencies/{agency}", headers=h).status_code == 200
        assert client.get(f"/v1/agencies/{agency}/documents", headers=h).status_code == 200
        assert post(h, "/v1/agencies", name="Mine").status_code == 403
        assert patch(h, f"/v1/agencies/{agency}", name="X").status_code == 403
        assert client.delete(f"/v1/agencies/{agency}", headers=h).status_code == 403
        assert (
            post(h, f"/v1/agencies/{agency}/documents", kind="licence", title="L").status_code
            == 403
        )

    def test_staff_and_the_signed_out_see_nothing(self, clock):
        make_agency("Gulf")
        staff = signed_in(client, clock, "sam", ("staff", "tenant", None))
        assert client.get("/v1/agencies", headers=staff).status_code == 403
        assert client.get("/v1/agency-documents", headers=staff).status_code == 403
        assert client.get("/v1/agencies").status_code == 401


class TestHeadcountCap:
    def test_a_contractor_over_the_cap_is_refused(self, root):
        agency = make_agency("Gulf", cap=2)
        make_employee("C1", agency=agency)
        make_employee("C2", agency=agency)
        r = post(root, "/v1/employees", code="C3", name="Third", type="contractor", agencyId=agency)
        assert r.status_code == 409 and r.json()["code"] == "headcount_cap_reached"
        shown = client.get(f"/v1/agencies/{agency}", headers=root).json()
        assert (shown["headcount"], shown["headcountCap"]) == (2, 2)

    def test_leavers_free_a_place_and_reactivating_takes_one(self, root):
        agency = make_agency("Gulf", cap=1)
        first = make_employee("C1", agency=agency)
        assert post(root, f"/v1/employees/{first}/deactivate").status_code == 200
        second = post(
            root, "/v1/employees", code="C2", name="Two", type="contractor", agencyId=agency
        )
        assert second.status_code == 201
        back = post(root, f"/v1/employees/{first}/reactivate")
        assert back.status_code == 409 and back.json()["code"] == "headcount_cap_reached"

    def test_moving_a_contractor_into_a_full_agency_is_refused(self, root):
        full, other = make_agency("Full", cap=1), make_agency("Other")
        make_employee("C1", agency=full)
        mover = make_employee("C2", agency=other)
        r = patch(root, f"/v1/employees/{mover}", agencyId=full)
        assert r.status_code == 409 and r.json()["code"] == "headcount_cap_reached"
        assert client.get(f"/v1/employees/{mover}", headers=root).json()["agencyId"] == other

    def test_the_cap_cannot_go_below_whoever_is_active(self, root):
        agency = make_agency("Gulf", cap=3)
        for code in ("C1", "C2"):
            make_employee(code, agency=agency)
        assert patch(root, f"/v1/agencies/{agency}", headcountCap=1).status_code == 422
        assert patch(root, f"/v1/agencies/{agency}", headcountCap=2).status_code == 200
        assert patch(root, f"/v1/agencies/{agency}", headcountCap=0).status_code == 422

    def test_a_cap_of_zero_takes_nobody_and_no_cap_takes_anyone(self, root):
        closed, open_ = make_agency("Closed", cap=0), make_agency("Open")
        assert post(root, "/v1/employees", code="C1", name="A", type="contractor",
                    agencyId=closed).status_code == 409  # fmt: skip
        for i in range(6):
            made = post(root, "/v1/employees", code=f"O{i}", name=f"P{i}", type="contractor",
                        agencyId=open_)  # fmt: skip
            assert made.status_code == 201

    def test_an_archived_agency_takes_no_one_and_cannot_be_archived_while_in_use(self, root):
        agency = make_agency("Gulf", cap=5)
        person = make_employee("C1", agency=agency)
        assert client.delete(f"/v1/agencies/{agency}", headers=root).status_code == 409
        post(root, f"/v1/employees/{person}/deactivate")
        assert client.delete(f"/v1/agencies/{agency}", headers=root).status_code == 204
        r = post(root, "/v1/employees", code="C2", name="B", type="contractor", agencyId=agency)
        assert r.status_code == 409

    def test_a_missing_agency_is_a_bad_request_not_a_crash(self, root):
        r = post(root, "/v1/employees", code="C1", name="A", type="contractor", agencyId="nope")
        assert r.status_code == 422


class TestDocuments:
    def test_add_list_change_remove(self, root):
        agency = make_agency("Gulf")
        made = post(
            root, f"/v1/agencies/{agency}/documents",
            kind="licence", title="Trade licence", reference="TL-889", expiresOn=day(200),
        )  # fmt: skip
        assert made.status_code == 201, made.text
        doc = made.json()
        assert (doc["kind"], doc["status"], doc["agencyId"]) == ("licence", "valid", agency)

        listed = client.get(f"/v1/agencies/{agency}/documents", headers=root).json()
        assert [d["id"] for d in listed] == [doc["id"]]

        path = f"/v1/agencies/{agency}/documents/{doc['id']}"
        changed = patch(root, path, expiresOn=day(10))
        assert changed.json()["status"] == "expiring" and changed.json()["version"] == 2
        assert patch(root, path, expiresOn=None).json()["status"] == "no_expiry"
        assert patch(root, path, title=None).status_code == 422
        assert client.delete(path, headers=root).status_code == 204
        assert client.delete(path, headers=root).status_code == 404
        assert client.get(f"/v1/agencies/{agency}/documents", headers=root).json() == []
        actions = [e["action"] for e in _events(object_id=agency)]
        assert actions[:3] == [
            "agencies.document.removed",
            "agencies.document.updated",
            "agencies.document.updated",
        ]

    @pytest.mark.parametrize(
        ("offset", "status"),
        [(-1, "expired"), (0, "expiring"), (30, "expiring"), (31, "valid"), (400, "valid")],
    )
    def test_the_status_follows_the_day(self, root, offset, status):
        agency = make_agency("Gulf")
        r = post(root, f"/v1/agencies/{agency}/documents", kind="insurance", title="Cover",
                 expiresOn=day(offset))  # fmt: skip
        assert r.json()["status"] == status  # a document runs out at the end of its day

    @pytest.mark.parametrize("bad", ["2026-02-30", "2026-1-1", "tomorrow", "", "2026-13-01"])
    def test_bad_dates_and_kinds_are_refused(self, root, bad):
        agency = make_agency("Gulf")
        assert post(root, f"/v1/agencies/{agency}/documents", kind="licence", title="L",
                    expiresOn=bad).status_code == 422  # fmt: skip
        assert post(root, f"/v1/agencies/{agency}/documents", kind="passport",
                    title="L").status_code == 422  # fmt: skip

    def test_a_document_belongs_to_its_agency(self, root):
        a, b = make_agency("A"), make_agency("B")
        doc = post(root, f"/v1/agencies/{a}/documents", kind="contract", title="C").json()["id"]
        assert patch(root, f"/v1/agencies/{b}/documents/{doc}", title="X").status_code == 404
        assert client.delete(f"/v1/agencies/{b}/documents/{doc}", headers=root).status_code == 404
        archived = make_agency("Old")
        client.delete(f"/v1/agencies/{archived}", headers=root)
        assert post(root, f"/v1/agencies/{archived}/documents", kind="contract",
                    title="C").status_code == 409  # fmt: skip

    def test_agencies_summarise_their_documents(self, root):
        agency = make_agency("Gulf")
        for kind, offset in (("licence", -5), ("insurance", 5), ("contract", 90), ("other", None)):
            body = {"kind": kind, "title": kind}
            if offset is not None:
                body["expiresOn"] = day(offset)
            post(root, f"/v1/agencies/{agency}/documents", **body)
        shown = client.get(f"/v1/agencies/{agency}", headers=root).json()
        assert (shown["expiredDocuments"], shown["expiringDocuments"]) == (1, 1)

    def test_the_expiring_list_is_soonest_first_and_skips_archived_agencies(self, root):
        a, b, gone = make_agency("A"), make_agency("B"), make_agency("Gone")
        late = post(root, f"/v1/agencies/{a}/documents", kind="licence", title="late",
                    expiresOn=day(20)).json()["id"]  # fmt: skip
        early = post(root, f"/v1/agencies/{b}/documents", kind="licence", title="early",
                     expiresOn=day(-3)).json()["id"]  # fmt: skip
        post(root, f"/v1/agencies/{a}/documents", kind="licence", title="far", expiresOn=day(100))
        post(root, f"/v1/agencies/{a}/documents", kind="licence", title="never")
        post(root, f"/v1/agencies/{gone}/documents", kind="licence", title="x", expiresOn=day(1))
        client.delete(f"/v1/agencies/{gone}", headers=root)

        due = client.get("/v1/agency-documents", headers=root).json()
        assert [d["id"] for d in due] == [early, late]
        only = client.get("/v1/agency-documents?onlyExpired=true", headers=root).json()
        assert [d["id"] for d in only] == [early]
        wide = client.get("/v1/agency-documents?withinDays=365", headers=root).json()
        assert len(wide) == 3
        assert client.get("/v1/agency-documents?withinDays=-1", headers=root).status_code == 422


class TestWhoReadsWhat:
    def test_team_managers_and_region_admins_read_but_do_not_change(self, clock):
        agency = make_agency("Gulf")
        region = make_region("North")
        site = make_site("One", region)
        team = make_team("Crew", site)
        for name, grant in (
            ("dana", ("admin_l2", "region", region)),
            ("tom", ("manager_l3", "team", team)),
        ):
            h = signed_in(client, clock, name, grant)
            assert client.get("/v1/agencies", headers=h).status_code == 200, name
            assert post(h, "/v1/agencies", name="N").status_code == 403, name
            assert client.get(f"/v1/agencies/{agency}", headers=h).json()["id"] == agency
