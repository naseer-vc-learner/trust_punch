"""Operator commands, run on the server's own machine.

    .venv/bin/python -m app.cli pair-code [--site-id <id>]   # a code to pair one phone
    .venv/bin/python -m app.cli devices            # paired phones
    .venv/bin/python -m app.cli block <device-id>  # stop a phone uploading
    .venv/bin/python -m app.cli unblock <device-id>
    .venv/bin/python -m app.cli report [--day YYYY-MM-DD]
    .venv/bin/python -m app.cli migrate            # bring the database up to date
    .venv/bin/python -m app.cli recompute-days FROM TO   # queue everyone's days (then run app.worker)
    .venv/bin/python -m app.cli create-admin --username <name> [--display-name "<name>"]
    .venv/bin/python -m app.cli disable-user <username>   # signs them out everywhere
    .venv/bin/python -m app.cli enable-user <username>
    .venv/bin/python -m app.cli grant-role <username> <role> [--scope-type site --scope-id <id>]
    .venv/bin/python -m app.cli roles <username>          # what someone holds
    .venv/bin/python -m app.cli mfa-setup <username>      # set up two-factor here, at the terminal
    .venv/bin/python -m app.cli mfa-reset <username>      # lost phone AND recovery codes
    .venv/bin/python -m app.cli audit-verify              # recompute the audit chain
    .venv/bin/python -m app.cli audit-head                # newest audit seq + hash, to copy elsewhere

Every command first brings the database up to date. Passwords are always
asked for interactively, never taken as arguments (they would end up in the
shell history). The operator on the server machine is trusted: grant-role
skips the "only ranks below your own" rule that applies through the API.
"""

import argparse
import getpass
import sys
from datetime import date, datetime, timedelta

from app.core.actor import OPERATOR
from app.core.config import DEFAULT_TENANT_ID
from app.core.db import engine, migrate
from app.core.domain import Invalid, NotFound
from app.modules.attendance import service as attendance
from app.modules.audit import service as audit
from app.modules.auth import service as auth
from app.modules.devices import service as devices
from app.modules.mfa import service as mfa
from app.modules.roles import service as roles
from app.modules.timesheets import service as timesheets
from app.modules.users import service as users
from app.rbac.permissions import ROLES


def _create_admin(username: str, display_name: str | None) -> int:
    password = getpass.getpass("Password (12+ characters): ")
    if getpass.getpass("Same password again: ") != password:
        print("The two passwords differ; nothing was created.", file=sys.stderr)
        return 1
    with engine().connect() as conn:
        try:
            user_id = users.create_user(
                conn, DEFAULT_TENANT_ID, username, display_name or username, password
            )
        except users.WeakPassword as e:
            print("Choose a stronger password: " + "; ".join(e.reasons), file=sys.stderr)
            return 1
        except (users.InvalidUsername, users.UsernameTaken) as e:
            print(f"Username not accepted: {e}", file=sys.stderr)
            return 1
        conn.commit()
        roles.grant(conn, None, DEFAULT_TENANT_ID, user_id, "admin_l1", "tenant", None)
    print(f"Created user {users.normalise_username(username)} ({user_id}) as admin_l1.")
    print(f"Admin accounts must use two-factor. Set it up now: mfa-setup {username}")
    return 0


def _grant_role(username: str, role: str, scope_type: str, scope_id: str | None) -> int:
    with engine().connect() as conn:
        user = users.find(conn, DEFAULT_TENANT_ID, username)
        if user is None:
            print("No such user", file=sys.stderr)
            return 1
        try:
            roles.grant(conn, None, DEFAULT_TENANT_ID, user["id"], role, scope_type, scope_id)
        except roles.InvalidGrant as e:
            print(f"Not granted: {e}", file=sys.stderr)
            return 1
    print(f"{user['username']} now holds {role} ({scope_type}{' ' + scope_id if scope_id else ''})")
    return 0


def _recompute_days(first: str, last: str) -> int:
    try:
        date.fromisoformat(first)
        date.fromisoformat(last)
    except ValueError:
        print("Days are written YYYY-MM-DD", file=sys.stderr)
        return 1
    with engine().connect() as conn:
        try:
            timesheets.enqueue_range(conn, DEFAULT_TENANT_ID, first, last)
        except Invalid as e:
            print(f"Not queued: {e.detail}", file=sys.stderr)
            return 1
    print("Queued. Run:  .venv/bin/python -m app.worker --once")
    return 0


def _pair_code(site_id: str | None) -> int:
    with engine().connect() as conn:
        try:
            code, _ = devices.new_pair_code(conn, DEFAULT_TENANT_ID, OPERATOR, site_id=site_id)
        except Invalid as e:
            print(f"Not made: {e.detail}", file=sys.stderr)
            return 1
    minutes = int(devices.CODE_LIFETIME.total_seconds() // 60)
    print(f"Pairing code: {code}  (works once, for {minutes} minutes)")
    return 0


def _list_devices() -> int:
    with engine().connect() as conn:
        rows, _ = devices.list_devices(
            conn, DEFAULT_TENANT_ID, site_ids=None, limit=200, cursor=None
        )
    if not rows:
        print("No phones paired yet.")
    for r in rows:
        state = "BLOCKED" if r["blocked"] else "ok"
        site = f"  site {r['site_id']}" if r["site_id"] else ""
        print(
            f"{r['id']}  {r['name']} ({r['platform']})  {state}{site}"
            f"  last seen {r['last_seen_at'] or 'never'}"
        )
    return 0


def _block(device_id: str, blocked: bool) -> int:
    with engine().connect() as conn:
        try:
            devices.set_blocked(conn, DEFAULT_TENANT_ID, OPERATOR, device_id, blocked)
        except NotFound:
            print("No such device")
            return 1
    print("blocked" if blocked else "unblocked")
    return 0


def _mfa_setup(username: str) -> int:
    """Walks the operator through enrolling someone's authenticator app."""
    with engine().connect() as conn:
        user = users.find(conn, DEFAULT_TENANT_ID, username)
        if user is None:
            print("No such user", file=sys.stderr)
            return 1
        try:
            setup = mfa.begin_setup(conn, user["id"], user["tenant_id"], user["username"])
        except mfa.AlreadyEnrolled:
            print("Two-factor is already on. To start over: mfa-reset " + username, file=sys.stderr)
            return 1
        grouped = " ".join(setup.secret[i : i + 4] for i in range(0, len(setup.secret), 4))
        print(f"\nIn the authenticator app, add an account by typing this key:\n\n  {grouped}\n")
        print(f"  account: {setup.account}   issuer: {setup.issuer}   (time-based, 6 digits)\n")
        try:
            code = input("Code the app now shows: ")
            codes = mfa.confirm_setup(
                conn, user["id"], user["tenant_id"], code, user["username"], by_operator=True
            )
        except mfa.BadCode:
            print(
                "That code is not right; nothing was turned on. Run the command again.",
                file=sys.stderr,
            )
            return 1
    print("\nTwo-factor is on. Recovery codes, shown only now, each works once;")
    print("keep them somewhere safe and apart from the phone:\n")
    for c in codes:
        print(f"  {c}")
    print()
    return 0


def _mfa_reset(username: str) -> int:
    with engine().connect() as conn:
        user = users.find(conn, DEFAULT_TENANT_ID, username)
        if user is None:
            print("No such user", file=sys.stderr)
            return 1
        mfa.reset(conn, user["id"], user["tenant_id"], "operator")
        auth.end_all_sessions(conn, user["id"], "mfa_reset")
    print(f"Two-factor removed for {user['username']} and they are signed out everywhere.")
    print("They set it up again at their next sign-in.")
    return 0


def _audit_verify() -> int:
    with engine().connect() as conn:
        v = audit.verify(conn, DEFAULT_TENANT_ID)
    if v.valid:
        print(f"Audit chain OK: {v.events} events, head #{v.head_seq} {v.head_hash}")
        return 0
    print(f"AUDIT CHAIN BROKEN at event #{v.problem_seq}: {v.problem}", file=sys.stderr)
    return 2


def _audit_head() -> int:
    with engine().connect() as conn:
        seq, head_hash = audit.head(conn, DEFAULT_TENANT_ID)
    print(f"#{seq} {head_hash}")
    return 0


def _show_roles(username: str) -> int:
    with engine().connect() as conn:
        user = users.find(conn, DEFAULT_TENANT_ID, username)
        if user is None:
            print("No such user", file=sys.stderr)
            return 1
        rows = roles.assignments(conn, user["id"])
    if not rows:
        print(f"{user['username']} holds no roles.")
    for r in rows:
        print(f"{r['id']}  {r['role']:<11} {r['scope_type']:<7} {r['scope_id']}")
    return 0


def _set_disabled(username: str, disabled: bool) -> int:
    with engine().connect() as conn:
        user = users.find(conn, DEFAULT_TENANT_ID, username)
        if user is None:
            print("No such user", file=sys.stderr)
            return 1
        users.set_disabled(conn, user["id"], disabled)
        conn.commit()
    print(("Disabled " if disabled else "Enabled ") + user["username"])
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("pair-code")
    pair.add_argument("--site-id", help="pair the phone for this site")
    sub.add_parser("devices")
    sub.add_parser("migrate")
    recompute = sub.add_parser("recompute-days")
    recompute.add_argument("first")
    recompute.add_argument("last")
    for name in ("block", "unblock"):
        sub.add_parser(name).add_argument("device_id")
    report = sub.add_parser("report")
    report.add_argument("--day", default=date.today().isoformat())
    admin = sub.add_parser("create-admin")
    admin.add_argument("--username", required=True)
    admin.add_argument("--display-name")
    sub.add_parser("audit-verify")
    sub.add_parser("audit-head")
    for name in ("disable-user", "enable-user", "roles", "mfa-reset", "mfa-setup"):
        sub.add_parser(name).add_argument("username")
    grant_p = sub.add_parser("grant-role")
    grant_p.add_argument("username")
    grant_p.add_argument("role", choices=ROLES)
    grant_p.add_argument(
        "--scope-type", default="tenant", choices=("tenant", "region", "site", "team")
    )
    grant_p.add_argument("--scope-id")
    args = parser.parse_args(argv)

    migrate()
    if args.command == "migrate":
        print("Database is up to date.")
        return 0
    if args.command == "create-admin":
        return _create_admin(args.username, args.display_name)
    if args.command in ("disable-user", "enable-user"):
        return _set_disabled(args.username, args.command == "disable-user")
    if args.command == "grant-role":
        return _grant_role(args.username, args.role, args.scope_type, args.scope_id)
    if args.command == "roles":
        return _show_roles(args.username)
    if args.command == "mfa-setup":
        return _mfa_setup(args.username)
    if args.command == "mfa-reset":
        return _mfa_reset(args.username)
    if args.command == "pair-code":
        return _pair_code(args.site_id)
    if args.command == "devices":
        return _list_devices()
    if args.command in ("block", "unblock"):
        return _block(args.device_id, args.command == "block")
    if args.command == "audit-verify":
        return _audit_verify()
    if args.command == "audit-head":
        return _audit_head()

    if args.command == "recompute-days":
        return _recompute_days(args.first, args.last)
    if args.command == "report":
        with engine().connect() as conn:
            rows = attendance.report_day(conn, DEFAULT_TENANT_ID, args.day)
            if not rows:
                print(f"No punches for {args.day}.")
            for r in rows:
                notes = [
                    n
                    for n in (
                        "auto" if r["auto"] else "",
                        "corrected" if r["corrected"] else "",
                        "replaced" if r["superseded_by"] else "",
                        r["flags"],
                    )
                    if n
                ]
                # The phone's local time, as the worker saw it.
                local = datetime.fromisoformat(r["at_utc"]) + timedelta(minutes=r["offset_minutes"])
                # The operator's own terminal is this report's purpose.
                print(
                    f"{r['worker_name']:<20} {r['employee_id']:<8} {r['type']:<10}"
                    f" {local:%H:%M}  {r['site_name']:<20} {' '.join(notes)}"
                )
    return 0


if __name__ == "__main__":
    sys.exit(main())
