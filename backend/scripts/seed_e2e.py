"""Fills a THROWAWAY database with a small company for the phone's end-to-end
test.

    TRUSTPUNCH_DB=/tmp/tp-e2e.db TRUSTPUNCH_TEST_PASSWORD='<a password you choose>' \
        python scripts/seed_e2e.py

Makes: a site with a zone, a shift, a project and a job, one employee (Asha) on
all of them with a shift today and tomorrow, her staff account `e2e.staff`, and a
site manager `e2e.manager` (who decides her corrections and overtime), both with
the password you give. The password is **only read from the environment**
and never printed or written anywhere; the script prints just the user name.

It refuses to run on the server's normal database, or on any database that
already has accounts (a throwaway one is empty), or without a password.
"""

import os
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.actor import OPERATOR  # noqa: E402 - after the path setup above
from app.core.config import DEFAULT_TENANT_ID  # noqa: E402
from app.core.db import db_path, engine, migrate  # noqa: E402
from app.modules.employees import service as employees  # noqa: E402
from app.modules.jobs import service as jobs  # noqa: E402
from app.modules.org import service as org  # noqa: E402
from app.modules.roles import service as roles  # noqa: E402
from app.modules.shifts import service as shifts  # noqa: E402
from app.modules.users import service as users  # noqa: E402

USERNAME = "e2e.staff"
MANAGER = "e2e.manager"


def main() -> int:
    path = Path(db_path()).resolve()
    if path.name == "trustpunch.db":
        print(
            "Refusing: this is the normal database. Point TRUSTPUNCH_DB at a throwaway file.",
            file=sys.stderr,
        )
        return 1
    migrate()
    with engine().connect() as conn:
        accounts = conn.exec_driver_sql("SELECT COUNT(*) FROM users").scalar_one()
    if accounts:
        print(
            f"Refusing: this database already has {accounts} account(s). Use a fresh, empty file.",
            file=sys.stderr,
        )
        return 1
    password = os.environ.get("TRUSTPUNCH_TEST_PASSWORD", "")
    if not password:
        print(
            "Refusing: set TRUSTPUNCH_TEST_PASSWORD to the password for the test account "
            "(it is never printed).",
            file=sys.stderr,
        )
        return 1
    if users.password_problems(password, USERNAME) or users.password_problems(password, MANAGER):
        # Checked before anything is made, so a refusal leaves the database empty.
        # A fixed message: nothing worked out from the password is ever printed.
        print(
            "Refusing: choose a stronger password (at least 12 characters, not a "
            "common or simple one, and not containing the user name).",
            file=sys.stderr,
        )
        return 1
    tenant = DEFAULT_TENANT_ID
    with engine().connect() as conn:
        site = org.create_site(
            conn, tenant, OPERATOR, name="E2E Gate", code=None, region_id=None,
            timezone=None, address=None,
        )  # fmt: skip
        org.add_geofence(
            conn, tenant, OPERATOR, site["id"], name="Main gate", lat=25.2048, lng=55.2708,
            radius_m=80, max_accuracy_m=None,
        )  # fmt: skip
        template = shifts.create_template(
            conn, tenant, OPERATOR, site_id=site["id"], name="Day", start_time="09:00",
            duration_minutes=480, grace_minutes=10, break_minutes=30, days=[1, 2, 3, 4, 5, 6, 7],
        )  # fmt: skip
        project = jobs.create_project(
            conn, tenant, OPERATOR, code="E2E-1", name="E2E Tower", site_ids=[site["id"]]
        )
        job = jobs.create_job(
            conn, tenant, OPERATOR, project["id"], code="E2E-J1", name="Villa", cost_code=None
        )
        person = employees.create(
            conn, tenant, OPERATOR, code="E2E-E1", name="Asha E2E", type_="employee",
            agency_id=None, department_id=None, team_id=None, home_site_id=site["id"],
            phone=None, joined_on=None,
        )  # fmt: skip
        employees.add_assignment(
            conn, tenant, OPERATOR, person["id"], project_id=project["id"], role="Mason",
            job_id=job["id"],
        )  # fmt: skip
        user_id = users.create_user(conn, tenant, USERNAME, "Asha E2E", password)
        conn.commit()
        roles.grant(conn, None, tenant, user_id, "staff", "tenant", None)
        manager_id = users.create_user(conn, tenant, MANAGER, "Mona E2E", password)
        conn.commit()
        roles.grant(conn, None, tenant, manager_id, "manager_l2", "site", site["id"])
        employees.update(conn, tenant, OPERATOR, person["id"], {"user_id": user_id}, None)
        today = datetime.now(UTC).date()
        for offset in (0, 1):
            shifts.assign_one(
                conn, tenant, OPERATOR, employees.get(conn, tenant, person["id"]),
                template_id=template["id"], site_id=site["id"],
                day=(today + timedelta(days=offset)).isoformat(),
            )  # fmt: skip
    print(f"TRUSTPUNCH_TEST_USER={USERNAME}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
