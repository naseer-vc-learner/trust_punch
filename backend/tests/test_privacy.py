"""Consent, and face templates that are only kept with it, sealed, and never returned."""

import json
import math

import pytest
from fastapi.testclient import TestClient

from app.core import crypto
from app.core.config import DEFAULT_TENANT_ID as T1
from app.core.db import engine
from app.main import app
from app.modules.audit import service as audit
from app.modules.privacy import service
from app.modules.privacy.notices import NOTICES, Notice
from tests.helpers import make_employee, make_site, make_team, signed_in

client = TestClient(app)
ADMIN = ("admin_l1", "tenant", None)


def post(h, path, **body):
    return client.post(path, headers=h, json=body)


def patch(h, path, **body):
    return client.patch(path, headers=h, json=body)


def emb(seed: int = 0, n: int = 192) -> list[float]:
    """A made-up face: deterministic numbers, not all the same, none huge."""
    return [round(((i * 7 + seed) % 13 - 6) / 10, 4) for i in range(n)]


def sets(count: int = 6, **over) -> list[dict]:
    return [{"embedding": emb(i), **over} for i in range(count)]


@pytest.fixture
def root(clock):
    return signed_in(client, clock, "root", ADMIN)


@pytest.fixture
def asha(clock, root):
    """Asha: an employee at a site, with her own staff account."""
    site = make_site("One")
    employee = make_employee("E1", "Asha", site=site)
    h = signed_in(client, clock, "asha.w", ("staff", "tenant", None))
    patch(root, f"/v1/employees/{employee}", userId=client.get("/v1/me", headers=h).json()["id"])
    return {"h": h, "e": employee, "site": site}


def agree(h, employee, kind="face", version=None, **extra):
    version = version or NOTICES[kind].version
    return post(h, f"/v1/employees/{employee}/consents", kind=kind, textVersion=version, **extra)


def enrol(h, employee, consent, count=6, **over):
    return post(h, f"/v1/employees/{employee}/face-templates", consentId=consent,
                model="mobilefacenet-192", templates=sets(count), **over)  # fmt: skip


def _events(**kw):
    with engine().connect() as conn:
        return audit.list_events(conn, T1, limit=300, **kw).items


def _rows(sql: str, *args):
    with engine().connect() as conn:
        return conn.exec_driver_sql(sql, args).fetchall()


class TestNotices:
    def test_anyone_signed_in_reads_the_wording(self, clock):
        h = signed_in(client, clock, "sam", ("staff", "tenant", None))
        body = client.get("/v1/privacy/notices", headers=h).json()
        assert {n["kind"] for n in body} == {"face", "location"}
        for n in body:
            assert n["version"] == NOTICES[n["kind"]].version
            assert n["title"] and len(n["text"]) > 200
        face = next(n for n in body if n["kind"] == "face")
        assert "withdraw" in face["text"].lower() and "photos are not sent" in face["text"]

    def test_signed_out(self):
        assert client.get("/v1/privacy/notices").status_code == 401


class TestConsent:
    def test_a_person_agrees_for_themselves(self, asha):
        r = agree(asha["h"], asha["e"])
        assert r.status_code == 201, r.text
        c = r.json()
        assert (c["kind"], c["source"], c["active"], c["current"]) == ("face", "self", True, True)
        assert c["withdrawnAt"] is None and c["deviceId"] is None
        assert client.get(f"/v1/employees/{asha['e']}/consents", headers=asha["h"]).json() == [c]
        events = [e for e in _events(site_ids=[asha["site"]]) if e["action"].startswith("privacy.")]
        assert [e["action"] for e in events] == ["privacy.consent.recorded"]

    def test_agreeing_again_to_the_same_wording_changes_nothing(self, asha):
        first = agree(asha["h"], asha["e"]).json()
        again = agree(asha["h"], asha["e"])
        assert again.status_code == 200 and again.json()["id"] == first["id"]
        assert len(client.get(f"/v1/employees/{asha['e']}/consents", headers=asha["h"]).json()) == 1
        assert [e["action"] for e in _events() if e["action"] == "privacy.consent.recorded"] == [
            "privacy.consent.recorded"
        ]

    def test_the_wrong_wording_is_refused_and_says_what_is_current(self, asha):
        r = agree(asha["h"], asha["e"], version="1999-01-01")
        assert r.status_code == 409 and r.json()["code"] == "notice_changed"
        assert NOTICES["face"].version in r.json()["detail"]
        assert client.get(f"/v1/employees/{asha['e']}/consents", headers=asha["h"]).json() == []

    def test_newer_wording_replaces_the_old_agreement_and_keeps_it_as_record(
        self, asha, monkeypatch
    ):
        old = agree(asha["h"], asha["e"]).json()
        monkeypatch.setitem(
            service.NOTICES, "face", Notice("face", "2027-06-01", "Face", "New wording")
        )
        new = agree(asha["h"], asha["e"], version="2027-06-01")
        assert new.status_code == 201 and new.json()["current"] is True
        rows = client.get(f"/v1/employees/{asha['e']}/consents", headers=asha["h"]).json()
        by_id = {c["id"]: c for c in rows}
        assert (
            by_id[old["id"]]["active"] is False
            and by_id[old["id"]]["replacedBy"] == new.json()["id"]
        )
        assert by_id[old["id"]]["current"] is False  # for the old wording
        assert sum(c["active"] for c in rows) == 1

    def test_the_two_kinds_are_separate(self, asha):
        face, loc = (
            agree(asha["h"], asha["e"]).json(),
            agree(asha["h"], asha["e"], "location").json(),
        )
        assert face["id"] != loc["id"] and face["active"] and loc["active"]

    @pytest.mark.parametrize(
        "body",
        [
            {"kind": "voice", "textVersion": "x"},
            {"kind": "face", "textVersion": ""},
            {"kind": "face", "textVersion": "x" * 33},
            {"kind": "face"},
            {"kind": "face", "textVersion": "2026-12-01", "admin": True},
        ],
    )
    def test_bad_bodies(self, asha, body):
        assert post(asha["h"], f"/v1/employees/{asha['e']}/consents", **body).status_code == 422

    def test_the_phone_it_was_given_on(self, root, asha):
        pair = client.post("/v1/pair-codes", headers=root, json={}).json()["code"]
        device = client.post(
            "/v1/devices/pair", json={"code": pair, "deviceName": "P", "platform": "ios"}
        ).json()["deviceId"]
        assert agree(asha["h"], asha["e"], deviceId=device).json()["deviceId"] == device
        assert agree(asha["h"], asha["e"], "location", deviceId="nope").status_code == 422

    def test_a_site_admin_records_it_with_the_person_and_it_says_so(self, clock, asha):
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", asha["site"]))
        r = agree(bob, asha["e"])
        assert r.status_code == 201 and r.json()["source"] == "assisted"
        far = make_employee("E9", site=make_site("Far"))
        assert agree(bob, far).status_code == 404

    def test_nobody_agrees_for_someone_else_by_having_an_account(self, clock, asha):
        eve = signed_in(client, clock, "eve", ("staff", "tenant", None))
        assert agree(eve, asha["e"]).status_code == 404
        assert client.get(f"/v1/employees/{asha['e']}/consents", headers=eve).status_code == 404

    def test_those_without_the_right_are_refused(self, clock, asha):
        team = make_team("Crew", asha["site"])
        tom = signed_in(client, clock, "tom", ("manager_l3", "team", team))
        assert agree(tom, asha["e"]).status_code == 403

    def test_inactive_people_cannot_agree(self, root, asha):
        client.post(f"/v1/employees/{asha['e']}/deactivate", headers=root)
        assert agree(root, asha["e"]).status_code == 409

    def test_signed_out_and_unknown(self, root, asha):
        assert client.get(f"/v1/employees/{asha['e']}/consents").status_code == 401
        assert agree(root, "nope").status_code == 404


class TestWithdrawing:
    def test_withdrawing_the_face_agreement_deletes_the_templates_at_once(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        assert enrol(asha["h"], asha["e"], c["id"]).status_code == 201
        r = post(asha["h"], f"/v1/employees/{asha['e']}/consents/{c['id']}/withdraw")
        assert r.status_code == 200, r.text
        assert r.json()["templatesDeleted"] == 6
        assert r.json()["consent"]["withdrawnAt"] and r.json()["consent"]["active"] is False
        status = client.get(f"/v1/employees/{asha['e']}/face-templates", headers=asha["h"]).json()
        assert status == {"enrolled": False, "count": 0, "templates": []}
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 0
        withdrawn = [
            e
            for e in _events(site_ids=[asha["site"]])
            if e["action"] == "privacy.consent.withdrawn"
        ]
        assert len(withdrawn) == 1 and '"templates_deleted":6' in withdrawn[0]["detail"]

    def test_withdrawing_twice_changes_and_logs_nothing_more(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"])
        path = f"/v1/employees/{asha['e']}/consents/{c['id']}/withdraw"
        post(asha["h"], path)
        again = post(asha["h"], path)
        assert again.status_code == 200 and again.json()["templatesDeleted"] == 0
        assert len([e for e in _events() if e["action"] == "privacy.consent.withdrawn"]) == 1

    def test_withdrawing_location_only_records_it(self, asha):
        face = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], face["id"])
        loc = agree(asha["h"], asha["e"], "location").json()
        r = post(asha["h"], f"/v1/employees/{asha['e']}/consents/{loc['id']}/withdraw")
        assert r.json()["templatesDeleted"] == 0
        assert (
            client.get(f"/v1/employees/{asha['e']}/face-templates", headers=asha["h"]).json()[
                "count"
            ]
            == 6
        )

    def test_after_withdrawing_nothing_can_be_uploaded_until_they_agree_again(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        post(asha["h"], f"/v1/employees/{asha['e']}/consents/{c['id']}/withdraw")
        refused = enrol(asha["h"], asha["e"], c["id"])
        assert refused.status_code == 409 and refused.json()["code"] == "consent_required"
        fresh = agree(asha["h"], asha["e"])
        assert fresh.status_code == 201 and fresh.json()["id"] != c["id"]
        assert enrol(asha["h"], asha["e"], fresh.json()["id"]).status_code == 201

    def test_not_anyone_elses_and_not_a_made_up_one(self, clock, root, asha):
        other = make_employee("E2", site=asha["site"])
        mine = agree(asha["h"], asha["e"]).json()
        theirs = agree(root, other).json()
        path = lambda e, c: f"/v1/employees/{e}/consents/{c}/withdraw"  # noqa: E731
        assert post(asha["h"], path(asha["e"], theirs["id"])).status_code == 404
        assert post(asha["h"], path(asha["e"], "nope")).status_code == 404
        assert post(asha["h"], path(other, mine["id"])).status_code == 404
        eve = signed_in(client, clock, "eve", ("staff", "tenant", None))
        assert post(eve, path(asha["e"], mine["id"])).status_code == 404

    def test_a_manager_can_record_a_withdrawal_for_someone_with_them(self, clock, asha):
        c = agree(asha["h"], asha["e"]).json()
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", asha["site"]))
        assert (
            post(bob, f"/v1/employees/{asha['e']}/consents/{c['id']}/withdraw").status_code == 200
        )


class TestUploading:
    def test_templates_are_stored_sealed_and_the_numbers_never_come_back(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        r = enrol(asha["h"], asha["e"], c["id"])
        assert r.status_code == 201, r.text
        body = r.json()
        assert (body["enrolled"], body["count"]) == (True, 6)
        t = body["templates"][0]
        assert set(t) == {"id", "model", "angle", "source", "keyId", "consentId", "createdAt"}
        assert (
            t["model"] == "mobilefacenet-192"
            and t["keyId"] == "master-v1"
            and t["consentId"] == c["id"]
        )
        assert "embedding" not in r.text and str(emb(0)[0]) not in r.text.replace("0.0", "")
        read = client.get(f"/v1/employees/{asha['e']}/face-templates", headers=asha["h"])
        assert read.json() == body
        # What is in the database is sealed: no plain number list, no photo.
        stored = _rows("SELECT ciphertext FROM face_templates")
        assert len(stored) == 6 and all(row[0].startswith("v1.") for row in stored)
        assert all("0.1" not in row[0] and "[" not in row[0] for row in stored)

    def test_it_decrypts_back_to_what_was_sent(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"])
        with engine().connect() as conn:
            rows = service.templates_of(conn, asha["e"])
        got = sorted(service.read_template(T1, r) for r in rows)
        want = sorted(emb(i) for i in range(6))
        for a, b in zip(got, want, strict=True):
            assert all(math.isclose(x, y, abs_tol=1e-6) for x, y in zip(a, b, strict=True))

    def test_a_sealed_template_cannot_be_moved_to_another_row_or_company(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"], count=2)
        with engine().connect() as conn:
            a, b = service.templates_of(conn, asha["e"])
        # Swap the sealed text between two rows: each now fails its own binding.
        swapped = dict(b) | {"ciphertext": a["ciphertext"]}
        with pytest.raises(crypto.DecryptionError):
            service.read_template(T1, swapped)
        # Another company's key can't open it.
        with pytest.raises(crypto.DecryptionError):
            service.read_template("another-company", a)

    def test_each_company_has_its_own_key_even_with_the_same_binding(self, asha):
        """The binding text already names the company, so this checks the key on its
        own: the right binding, another company's key, must still fail."""
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"], count=1)
        with engine().connect() as conn:
            (row,) = service.templates_of(conn, asha["e"])
        aad = service._aad(T1, row["employee_id"], row["id"])
        assert len(crypto.decrypt(service.PURPOSE, T1, row["ciphertext"], aad)) == 192 * 4
        with pytest.raises(crypto.DecryptionError):
            crypto.decrypt(service.PURPOSE, "another-company", row["ciphertext"], aad)

    @pytest.mark.parametrize(
        ("what", "numbers"),
        [
            ("too short", [0.1] * 191),
            ("too long", [0.1] * 193),
            ("a huge number", [0.1] * 191 + [1000.5]),
            ("a huge negative number", [0.1] * 191 + [-1000.5]),
            ("all zeros", [0.0] * 192),
        ],
    )
    def test_the_service_checks_the_numbers_itself(self, asha, what, numbers):
        """Not only the route's checks: other code calls the service directly."""
        from app.core.actor import OPERATOR
        from app.core.domain import Invalid
        from app.modules.employees import service as employees

        c = agree(asha["h"], asha["e"]).json()
        with engine().connect() as conn:
            person = employees.get(conn, T1, asha["e"])
            with pytest.raises(Invalid):
                service.upload_templates(
                    conn, T1, OPERATOR, person, consent_id=c["id"],
                    model="mobilefacenet-192", templates=[(None, None, numbers)],
                )  # fmt: skip
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 0, what

    def test_a_number_exactly_at_the_limit_is_accepted(self, asha):
        from app.core.actor import OPERATOR
        from app.modules.employees import service as employees

        c = agree(asha["h"], asha["e"]).json()
        with engine().connect() as conn:
            person = employees.get(conn, T1, asha["e"])
            rows = service.upload_templates(
                conn, T1, OPERATOR, person, consent_id=c["id"],
                model="mobilefacenet-192",
                templates=[(None, None, [service.MAX_ABS_VALUE] + [0.5] * 191)],
            )  # fmt: skip
        assert len(rows) == 1

    def test_a_new_upload_replaces_the_old_templates(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        first = enrol(asha["h"], asha["e"], c["id"], count=6).json()
        second = enrol(asha["h"], asha["e"], c["id"], count=3).json()
        assert second["count"] == 3
        assert not ({t["id"] for t in first["templates"]} & {t["id"] for t in second["templates"]})
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 3

    def test_angle_and_source_labels_are_optional(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        r = post(asha["h"], f"/v1/employees/{asha['e']}/face-templates", consentId=c["id"],
                 model="mobilefacenet-192",
                 templates=[{"embedding": emb(1), "angle": "left", "source": "frame"},
                            {"embedding": emb(2)}])  # fmt: skip
        got = {(t["angle"], t["source"]) for t in r.json()["templates"]}
        assert got == {("left", "frame"), (None, None)}

    @pytest.mark.parametrize(
        ("what", "templates"),
        [
            ("none", []),
            ("too many", [{"embedding": emb(i)} for i in range(13)]),
            ("too short", [{"embedding": emb(1, 191)}]),
            ("too long", [{"embedding": emb(1, 193)}]),
            ("out of range", [{"embedding": [1001.0] + emb(1)[1:]}]),
            ("all zeros", [{"embedding": [0.0] * 192}]),
            ("not numbers", [{"embedding": ["a"] * 192}]),
            ("bad angle", [{"embedding": emb(1), "angle": "up"}]),
            ("extra", [{"embedding": emb(1), "photo": "x"}]),
        ],
    )
    def test_bad_templates_are_refused_and_nothing_is_kept(self, asha, what, templates):
        c = agree(asha["h"], asha["e"]).json()
        r = post(asha["h"], f"/v1/employees/{asha['e']}/face-templates", consentId=c["id"],
                 model="mobilefacenet-192", templates=templates)  # fmt: skip
        assert r.status_code == 422, what
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 0

    def test_not_a_number_is_refused(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        body = {"consentId": c["id"], "model": "mobilefacenet-192",
                "templates": [{"embedding": emb(1)[:-1] + ["NAN_HERE"]}]}  # fmt: skip
        raw = json.dumps(body).replace('"NAN_HERE"', "NaN")  # JSON text Python would accept
        r = client.post(
            f"/v1/employees/{asha['e']}/face-templates",
            headers={**asha["h"], "content-type": "application/json"},
            content=raw,
        )
        assert r.status_code == 422
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 0

    def test_an_unknown_model_is_refused(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        r = post(asha["h"], f"/v1/employees/{asha['e']}/face-templates", consentId=c["id"],
                 model="other-128", templates=sets(1))  # fmt: skip
        assert r.status_code == 422

    def test_no_agreement_no_templates(self, root, asha):
        r = enrol(asha["h"], asha["e"], "nope")
        assert r.status_code == 409 and r.json()["code"] == "consent_required"
        location = agree(asha["h"], asha["e"], "location").json()
        assert enrol(asha["h"], asha["e"], location["id"]).status_code == 409  # the wrong kind
        other = make_employee("E2", site=asha["site"])
        theirs = agree(root, other).json()
        assert enrol(asha["h"], asha["e"], theirs["id"]).status_code == 409  # someone else's
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 0

    def test_a_replaced_agreement_no_longer_counts(self, asha, monkeypatch):
        old = agree(asha["h"], asha["e"]).json()
        monkeypatch.setitem(service.NOTICES, "face", Notice("face", "2027-06-01", "F", "New"))
        new = agree(asha["h"], asha["e"], version="2027-06-01").json()
        assert enrol(asha["h"], asha["e"], old["id"]).status_code == 409
        assert enrol(asha["h"], asha["e"], new["id"]).status_code == 201

    def test_an_inactive_person_cannot_enrol(self, root, asha):
        c = agree(asha["h"], asha["e"]).json()
        client.post(f"/v1/employees/{asha['e']}/deactivate", headers=root)
        assert enrol(root, asha["e"], c["id"]).status_code == 409

    def test_the_numbers_never_reach_the_audit_log(self, asha):
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"])
        events = _events()
        up = [e for e in events if e["action"] == "privacy.face_templates.uploaded"]
        assert len(up) == 1 and '"count":6' in up[0]["detail"]
        assert "0.1" not in str(events) and "embedding" not in str(events)

    def test_who_may_enrol_whom(self, clock, asha):
        c = agree(asha["h"], asha["e"]).json()
        team = make_team("Crew", asha["site"])
        member = make_employee("E3", site=asha["site"], team=team)
        outsider = make_employee("E4", site=asha["site"])
        sup = signed_in(client, clock, "sup", ("supervisor", "team", team))
        mc = agree(sup, member).json()
        assert enrol(sup, member, mc["id"]).status_code == 201  # their crew
        assert agree(sup, outsider).status_code == 404
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", asha["site"]))
        assert enrol(bob, asha["e"], c["id"]).status_code == 201
        eve = signed_in(client, clock, "eve", ("staff", "tenant", None))
        assert enrol(eve, asha["e"], c["id"]).status_code == 404
        tom = signed_in(client, clock, "tom", ("manager_l3", "team", team))
        assert enrol(tom, member, mc["id"]).status_code == 403

    def test_other_companies_people_are_invisible(self, root):
        from sqlalchemy import text

        with engine().begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, created_at, locale, version) VALUES ('t2', 'O', 'x', 'en', 1)"
                )
            )
        theirs = make_employee("T2E", tenant="t2")
        for resp in (
            agree(root, theirs),
            client.get(f"/v1/employees/{theirs}/consents", headers=root),
            client.get(f"/v1/employees/{theirs}/face-templates", headers=root),
            client.delete(f"/v1/employees/{theirs}/face-templates", headers=root),
        ):
            assert resp.status_code == 404

    def test_signed_out(self, asha):
        assert client.get(f"/v1/employees/{asha['e']}/face-templates").status_code == 401
        assert client.post(f"/v1/employees/{asha['e']}/face-templates", json={}).status_code == 401
        assert client.delete(f"/v1/employees/{asha['e']}/face-templates").status_code == 401


class TestDeleting:
    def test_an_administrator_deletes_them_all(self, clock, asha):
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"])
        bob = signed_in(client, clock, "bob", ("admin_l3", "site", asha["site"]))
        assert (
            client.delete(f"/v1/employees/{asha['e']}/face-templates", headers=bob).status_code
            == 204
        )
        assert (
            client.get(f"/v1/employees/{asha['e']}/face-templates", headers=bob).json()["count"]
            == 0
        )
        deleted = [
            e
            for e in _events(site_ids=[asha["site"]])
            if e["action"] == "privacy.face_templates.deleted"
        ]
        assert len(deleted) == 1 and '"count":6' in deleted[0]["detail"]
        # Deleting nothing is harmless and writes nothing.
        assert (
            client.delete(f"/v1/employees/{asha['e']}/face-templates", headers=bob).status_code
            == 204
        )
        assert len([e for e in _events() if e["action"] == "privacy.face_templates.deleted"]) == 1
        # The agreement is still in force: she can enrol again without agreeing again.
        assert enrol(asha["h"], asha["e"], c["id"]).status_code == 201

    def test_only_those_with_the_right_may(self, clock, asha):
        c = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], c["id"])
        team = make_team("Crew", asha["site"])
        for name, grant in (
            ("sam", ("staff", "tenant", None)),  # a person erases their own by withdrawing
            ("tom", ("manager_l3", "team", team)),
            ("sup", ("supervisor", "team", team)),
        ):
            h = signed_in(client, clock, name, grant)
            assert (
                client.delete(f"/v1/employees/{asha['e']}/face-templates", headers=h).status_code
                == 403
            ), name
        far = signed_in(client, clock, "far", ("admin_l3", "site", make_site("Far")))
        assert (
            client.delete(f"/v1/employees/{asha['e']}/face-templates", headers=far).status_code
            == 404
        )
        assert (
            client.get(f"/v1/employees/{asha['e']}/face-templates", headers=asha["h"]).json()[
                "count"
            ]
            == 6
        )


class TestLeaving:
    def test_a_leaver_loses_their_templates_and_agreements_in_one_step(self, root, asha):
        face = agree(asha["h"], asha["e"]).json()
        loc = agree(asha["h"], asha["e"], "location").json()
        enrol(asha["h"], asha["e"], face["id"])
        out = client.post(f"/v1/employees/{asha['e']}/deactivate", headers=root)
        assert out.status_code == 200
        assert _rows("SELECT COUNT(*) FROM face_templates")[0][0] == 0
        rows = _rows("SELECT id, withdrawn_at, withdrawn_by FROM consents ORDER BY kind")
        assert all(r[1] is not None for r in rows) and {r[0] for r in rows} == {
            face["id"],
            loc["id"],
        }
        ended = [
            e
            for e in _events(site_ids=[asha["site"]])
            if e["action"] == "privacy.consent.ended_on_leaving"
        ]
        assert (
            len(ended) == 1
            and '"templates_deleted":6' in ended[0]["detail"]
            and '"consents_withdrawn":2' in ended[0]["detail"]
        )

    def test_coming_back_needs_a_fresh_agreement(self, root, asha):
        face = agree(asha["h"], asha["e"]).json()
        enrol(asha["h"], asha["e"], face["id"])
        client.post(f"/v1/employees/{asha['e']}/deactivate", headers=root)
        client.post(f"/v1/employees/{asha['e']}/reactivate", headers=root)
        # Her account stays off until someone turns it on; an administrator acts for her.
        assert enrol(root, asha["e"], face["id"]).status_code == 409
        fresh = agree(root, asha["e"]).json()
        assert fresh["id"] != face["id"] and enrol(root, asha["e"], fresh["id"]).status_code == 201

    def test_someone_who_never_enrolled_leaves_quietly(self, root, asha):
        client.post(f"/v1/employees/{asha['e']}/deactivate", headers=root)
        assert not [e for e in _events() if e["action"].startswith("privacy.")]
