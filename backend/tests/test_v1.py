"""/v1 routes, and what every response carries (errors, ids, headers)."""

from datetime import UTC, datetime

from fastapi.testclient import TestClient

from app.main import app, create_app
from tests.helpers import pair_code

client = TestClient(app)


def _code() -> str:
    return pair_code()


def _pair(path: str = "/v1/devices/pair") -> str:
    r = client.post(path, json={"code": _code(), "deviceName": "Gate", "platform": "android"})
    assert r.status_code == 200, r.text
    return r.json()["token"]


class TestVersionedRoutes:
    def test_pair_and_identify_under_v1(self):
        token = _pair()
        me = client.get("/v1/devices/me", headers={"Authorization": f"Bearer {token}"})
        assert me.status_code == 200
        assert me.json()["name"] == "Gate"

    def test_the_first_apps_unversioned_paths_are_gone(self):
        token = _pair()
        auth = {"Authorization": f"Bearer {token}"}
        body = {"sentAt": datetime.now(UTC).isoformat(), "punches": []}
        assert client.get("/devices/me", headers=auth).status_code == 404
        assert client.post("/devices/pair", json={"code": "000000"}).status_code == 404
        assert client.post("/punches/batch", headers=auth, json=body).status_code == 404
        assert client.get("/v1/punches/batch", headers=auth).status_code in (404, 405)
        assert client.post("/v1/punches/batch", headers=auth, json=body).status_code == 404
        assert (
            client.get("/workers/w1/open-session?day=2026-01-01", headers=auth).status_code == 404
        )
        assert (
            client.get("/v1/workers/w1/open-session?day=2026-01-01", headers=auth).status_code
            == 404
        )

    def test_upload_under_v1(self):
        token = _pair()
        r = client.post(
            "/v1/punches:batch",
            headers={"Authorization": f"Bearer {token}"},
            json={"sentAt": datetime.now(UTC).isoformat(), "punches": []},
        )
        assert r.status_code == 200
        assert r.json()["accepted"] == []

    def test_api_description_lists_only_v1_and_health(self):
        schema = create_app().openapi()
        paths = set(schema["paths"])
        assert "/v1/devices/pair" in paths
        assert "/v1/punches:batch" in paths
        assert "/v1/devices/me/open-session" in paths
        assert not {"/devices/pair", "/punches/batch", "/v1/punches/batch"} & paths
        assert all(p.startswith("/v1/") or p == "/health" for p in paths)


class TestHealth:
    def test_ready_when_migrated(self):
        r = client.get("/v1/health/ready")
        assert r.status_code == 200
        assert r.json() == {"ready": True, "database": "ok", "migrations": "current"}

    def test_not_ready_when_the_database_is_behind(self, tmp_path, monkeypatch):
        monkeypatch.setenv("TRUSTPUNCH_DB", str(tmp_path / "empty.db"))
        r = client.get("/v1/health/ready")
        assert r.status_code == 503
        assert r.json()["ready"] is False

    def test_meta_reports_minimum_app_version(self, monkeypatch):
        monkeypatch.setenv("TRUSTPUNCH_MIN_APP_VERSION", "1.4.0")
        body = client.get("/v1/meta/version").json()
        assert body["minAppVersion"] == "1.4.0"
        assert body["apiVersions"] == ["v1"]


class TestErrors:
    def test_unknown_route_is_problem_json(self):
        r = client.get("/v1/nope")
        assert r.status_code == 404
        assert r.headers["content-type"].startswith("application/problem+json")
        body = r.json()
        assert body["status"] == 404 and body["title"] == "Not Found"
        assert body["requestId"] == r.headers["x-request-id"]

    def test_validation_error_lists_fields_without_echoing_values(self):
        r = client.post(
            "/v1/devices/pair",
            json={"code": "12ab56", "deviceName": "Secret Name", "platform": "ios"},
        )
        assert r.status_code == 422
        body = r.json()
        assert isinstance(body["detail"], str)
        assert body["errors"][0]["loc"] == ["body", "code"]
        assert "12ab56" not in r.text and "Secret Name" not in r.text

    def test_missing_token_says_bearer(self):
        r = client.get("/v1/devices/me")
        assert r.status_code == 401
        assert r.json()["detail"] == "Not paired"
        assert r.headers["www-authenticate"] == "Bearer"

    def test_too_large_body_is_refused_before_reading(self):
        r = client.post(
            "/v1/punches:batch",
            content=b"x",
            headers={"content-length": "999999999", "content-type": "application/json"},
        )
        assert r.status_code == 413
        assert r.json()["detail"] == "Request too large"


class TestEveryResponse:
    def test_gets_a_request_id(self):
        r = client.get("/health")
        assert len(r.headers["x-request-id"]) >= 8

    def test_keeps_a_sane_incoming_request_id(self):
        r = client.get("/health", headers={"X-Request-ID": "phone-abc-12345"})
        assert r.headers["x-request-id"] == "phone-abc-12345"

    def test_replaces_a_hostile_request_id(self):
        r = client.get("/health", headers={"X-Request-ID": "x\r\nSet-Cookie: a=b"})
        assert r.headers["x-request-id"] != "x\r\nSet-Cookie: a=b"
        assert "\n" not in r.headers["x-request-id"]

    def test_has_security_headers(self):
        h = client.get("/health").headers
        assert h["x-content-type-options"] == "nosniff"
        assert h["x-frame-options"] == "DENY"
        assert h["cache-control"] == "no-store"
        assert h["referrer-policy"] == "no-referrer"
        assert "default-src 'none'" in h["content-security-policy"]


class TestRefusalsAreDocumented:
    """The API description says what the server really answers, refusals included."""

    def test_every_operation_lists_the_standard_refusals_as_problem_details(self):
        schema = create_app().openapi()
        problem = {"$ref": "#/components/schemas/Problem"}
        for path, operations in schema["paths"].items():
            for method, operation in operations.items():
                responses = operation["responses"]
                for code in ("400", "401", "403", "404", "409", "422", "429"):
                    assert code in responses, (method, path, code)
                    content = responses[code]["content"]["application/problem+json"]
                    assert content["schema"] == problem, (method, path, code)
                if method in ("post", "put", "patch"):
                    assert "413" in responses, (method, path)

    def test_the_problem_shape_matches_what_the_server_sends(self):
        schema = create_app().openapi()
        shape = schema["components"]["schemas"]["Problem"]
        r = client.post("/v1/auth/login", json={})  # invalid body: a real 422
        assert r.status_code == 422
        assert r.headers["content-type"].startswith("application/problem+json")
        assert set(r.json()) <= set(shape["properties"])
        assert set(shape["required"]) <= set(r.json())
        assert "HTTPValidationError" not in schema["components"]["schemas"]


class TestWrongMethod:
    def test_a_405_lists_every_method_the_path_answers(self):
        r = client.options("/v1/agencies")
        assert r.status_code == 405
        allowed = {m.strip() for m in r.headers["allow"].split(",")}
        assert {"GET", "POST"} <= allowed
        r = client.options("/v1/agencies/some-id")
        assert {"GET", "PATCH", "DELETE"} <= {m.strip() for m in r.headers["allow"].split(",")}

    def test_the_phone_must_send_real_booleans(self):
        token = _pair()
        punch = {
            "id": "e3e70682-c209-4a09-8a5d-2f346baa9455", "type": "checkIn",
            "at": "2026-12-01T05:00:00Z", "offsetMinutes": 240, "workerId": "w", "employeeId": "",
            "workerName": "W", "siteId": "s", "siteName": "S", "lat": 0.0, "lng": 0.0,
            "distance": 0.0,
        }  # fmt: skip
        send = lambda extra: client.post(  # noqa: E731
            "/v1/punches:batch",
            headers={"Authorization": f"Bearer {token}"},
            json={"sentAt": datetime.now(UTC).isoformat(), "punches": [punch | extra]},
        )
        for field in ("auto", "corrected", "clockSuspect"):
            assert send({field: 0}).status_code == 422, field
            assert send({field: "true"}).status_code == 422, field
        assert send({"clockSuspect": False}).status_code == 200

    def test_a_true_or_false_is_not_a_number(self):
        token = _pair()
        for field in ("distance", "lat", "offsetMinutes"):
            r = client.post(
                "/v1/punches:batch",
                headers={"Authorization": f"Bearer {token}"},
                json={
                    "sentAt": datetime.now(UTC).isoformat(),
                    "punches": [
                        {
                            "id": "e3e70682-c209-4a09-8a5d-2f346baa9455", "type": "checkIn",
                            "at": "2026-12-01T05:00:00Z", "offsetMinutes": 240, "workerId": "w",
                            "employeeId": "", "workerName": "W", "siteId": "s", "siteName": "S",
                            "lat": 0.0, "lng": 0.0, "distance": 0.0, field: False,
                        }
                    ],
                },
            )  # fmt: skip
            assert r.status_code == 422, field

    def test_a_number_is_not_a_moment_in_time(self):
        token = _pair()
        r = client.post(
            "/v1/punches:batch",
            headers={"Authorization": f"Bearer {token}"},
            json={"sentAt": 0, "punches": []},
        )
        assert r.status_code == 422
