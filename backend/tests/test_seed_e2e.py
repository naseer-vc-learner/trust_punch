"""The end-to-end seed script: it makes the throwaway company, never prints the
password, and refuses to touch anything that looks real."""

import importlib.util
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.db import engine
from app.main import app
from tests.helpers import make_user

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seed_e2e.py"
PASSWORD = "a long throwaway phrase 4471"

client = TestClient(app)


def run_seed(monkeypatch, password: str | None = PASSWORD) -> int:
    spec = importlib.util.spec_from_file_location("seed_e2e", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if password is None:
        monkeypatch.delenv("TRUSTPUNCH_TEST_PASSWORD", raising=False)
    else:
        monkeypatch.setenv("TRUSTPUNCH_TEST_PASSWORD", password)
    return module.main()


def counts() -> dict[str, int]:
    with engine().connect() as conn:
        return {
            t: conn.exec_driver_sql(f"SELECT COUNT(*) FROM {t}").scalar_one()  # noqa: S608
            for t in ("users", "sites", "employees", "shift_templates", "shift_assignments")
        }


def test_it_makes_the_company_and_an_account_that_can_sign_in(monkeypatch, capsys):
    assert run_seed(monkeypatch) == 0
    out = capsys.readouterr()
    assert out.out.strip() == "TRUSTPUNCH_TEST_USER=e2e.staff"
    assert counts() == {
        "users": 2, "sites": 1, "employees": 1, "shift_templates": 1, "shift_assignments": 2,
    }  # fmt: skip

    login = client.post("/v1/auth/login", json={"username": "e2e.staff", "password": PASSWORD})
    assert login.status_code == 200 and not login.json()["mfaRequired"]
    h = {"Authorization": "Bearer " + login.json()["accessToken"]}
    roster = client.get("/v1/sync/roster", headers=h).json()
    assert roster["me"]["employeeName"] == "Asha E2E"
    assert len(roster["myShifts"]) == 2 and roster["myAssignments"][0]["projectName"] == "E2E Tower"


def test_the_site_manager_can_sign_in_and_decide_her_corrections(monkeypatch, capsys):
    assert run_seed(monkeypatch) == 0
    login = client.post("/v1/auth/login", json={"username": "e2e.manager", "password": PASSWORD})
    assert login.status_code == 200 and not login.json()["mfaRequired"]
    h = {"Authorization": "Bearer " + login.json()["accessToken"]}
    me = client.get("/v1/me", headers=h).json()
    assert {"corrections.approve", "overtime.approve"} <= set(me["permissions"])
    assert [r["role"] for r in me["roles"]] == ["manager_l2"]


def test_the_password_is_never_printed(monkeypatch, capsys):
    run_seed(monkeypatch)
    out = capsys.readouterr()
    assert PASSWORD not in out.out + out.err


def test_without_a_password_it_refuses_and_makes_nothing(monkeypatch, capsys):
    assert run_seed(monkeypatch, password=None) == 1
    assert "TRUSTPUNCH_TEST_PASSWORD" in capsys.readouterr().err
    assert counts()["sites"] == 0


@pytest.mark.parametrize("weak", ["short", "password1234", "e2e.staff and more text"])
def test_a_weak_password_is_refused_before_anything_is_made(monkeypatch, capsys, weak):
    assert run_seed(monkeypatch, password=weak) == 1
    err = capsys.readouterr().err
    assert "stronger" in err and weak not in err
    assert counts()["sites"] == 0 and counts()["users"] == 0


def test_a_database_with_accounts_is_left_alone(monkeypatch, capsys):
    make_user("someone.real")
    assert run_seed(monkeypatch) == 1
    assert "already has 1 account" in capsys.readouterr().err
    assert counts()["sites"] == 0


def test_the_normal_database_name_is_refused_outright(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("TRUSTPUNCH_DB", str(tmp_path / "trustpunch.db"))
    assert run_seed(monkeypatch) == 1
    assert "normal database" in capsys.readouterr().err
    assert not (tmp_path / "trustpunch.db").exists()  # not even created
