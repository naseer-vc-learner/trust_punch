# TrustPunch local server

A FastAPI service on your Mac that the **TrustPunch Connected** app sends
punches to. The offline demo app ("Trust Punch") never talks to it.

The phone stays where attendance happens: face match, liveness and GPS all
run on the phone, which keeps working with no server at all. The server
keeps its own copy, stores each punch exactly once, and re-checks what the
phone claims.

## One-time setup

```bash
cd backend
/opt/homebrew/bin/python3.14 -m venv .venv
.venv/bin/pip install --require-hashes -r requirements-dev.txt
.venv/bin/pytest -q                      # all tests should pass
scripts/make-dev-cert.sh                 # HTTPS certificate for this Mac
```

Run `make-dev-cert.sh` again whenever the Mac's Wi-Fi address changes. It
keeps the same private CA, so the app's trust setting stays valid.
`certs/` holds private keys and is never committed.

## Dependencies

`requirements.in` (runtime) and `requirements-dev.in` (tests) list what we
depend on directly. `requirements.txt` and `requirements-dev.txt` are
**generated lock files**: every package, including the ones those pull in, at
an exact version with SHA-256 hashes. Never edit them by hand. CI fails if
they drift from the `.in` files, and the vulnerability scan reads the lock,
so it sees exactly what gets installed.

```bash
.venv/bin/pip install pip-tools==7.7.0
# after editing requirements.in or requirements-dev.in:
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras \
  --output-file=requirements.txt requirements.in
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras \
  --output-file=requirements-dev.txt requirements-dev.in
.venv/bin/pip-sync requirements-dev.txt      # make .venv match exactly
# to take a security fix in a package you don't list directly:
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras \
  --upgrade-package <name> --output-file=requirements.txt requirements.in
```

## Run the server

```bash
scripts/run-dev.sh
```

It prints a **6-digit pairing code** first, then listens on
`https://<mac-ip>:8443` on your Wi-Fi. Only run it on a network you trust.

## Run the connected app on the iPhone

From the project root, with the server running:

```bash
flutter run -d 00008101-00042D461105001E --flavor connected \
  -t lib/main_connected.dart \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
```

On the role picker, tap the **Server** line, then **Pair with server**, and
enter the code. Punches made from then on (and any made before) upload on
their own, within a few seconds when online and every minute otherwise.

The first time, iOS asks to allow **Local Network** access: allow it, or
the phone cannot reach the Mac.

## Operator commands

```bash
.venv/bin/python -m app.cli pair-code [--site-id <id>]   # another code (one phone each)
.venv/bin/python -m app.cli devices            # paired phones
.venv/bin/python -m app.cli block <device-id>  # stop a lost phone uploading
.venv/bin/python -m app.cli unblock <device-id>
.venv/bin/python -m app.cli report --day 2026-11-27
.venv/bin/python -m app.cli migrate            # bring the database up to date
.venv/bin/python -m app.cli recompute-days 2026-12-01 2026-12-07   # queue everyone's days again
.venv/bin/python -m app.cli create-admin --username admin --display-name "Site Admin"
.venv/bin/python -m app.cli disable-user <username>   # cut someone off at once
.venv/bin/python -m app.cli enable-user <username>
.venv/bin/python -m app.cli grant-role <username> <role> [--scope-type site --scope-id <id>]
.venv/bin/python -m app.cli roles <username>
```

The report lists each punch with the server's findings. Every command (and
the server at start-up) first brings the database up to date. Passwords are
always typed at a prompt, never passed as arguments.

## Signing in (people)

| Endpoint | What it does |
|---|---|
| `POST /v1/auth/login` | `{"username", "password"}` → access token (15 min) + refresh token (30 days) |
| `POST /v1/auth/refresh` | `{"refreshToken"}` → a new pair; the old refresh token is spent |
| `POST /v1/auth/logout` | ends this session; `?everywhere=true` ends all of them |
| `GET /v1/me` | who is signed in |
| `POST /v1/me/password` | needs the current password; signs out every other session |

Send the access token as `Authorization: Bearer tp_at_…`. Device tokens
(from pairing) and user tokens are separate and can't be swapped.

- Passwords: argon2id; 12–128 characters, no well-known passwords,
  sequences or the username.
- 5 wrong passwords lock an account for 15 minutes; 20 failures from one
  address in 15 minutes answer 429. Unknown users, wrong passwords and
  locked accounts all answer the same way, at the same speed.
- A refresh token used twice means a copy exists: every session in its
  family is ended.
- Only SHA-256 hashes of tokens are stored.

## Roles and permissions

Eight roles, highest first: `admin_l1` (whole company), `admin_l2`
(regions), `admin_l3` (sites), `manager_l1` (regions), `manager_l2` (sites),
`manager_l3` (teams), `supervisor` (a team's crew), `staff` (own records).
The full matrix is `app/rbac/permissions.py`; `GET /v1/roles` returns it.

```bash
.venv/bin/python -m app.cli grant-role <username> admin_l1
.venv/bin/python -m app.cli grant-role <username> manager_l2 --scope-type site --scope-id <site-id>
.venv/bin/python -m app.cli roles <username>
```

- **Deny by default.** Every route declares who may call it (`public`,
  `device`, `self` or a permission); the server refuses to start otherwise.
- **Out of scope looks missing.** Without the permission at all: 403. With
  it, but for an object in another site, team or company: 404, the same as
  an object that doesn't exist.
- **No escalation.** Through the API you can grant or remove only roles
  ranked below your own (within the scope you manage), never your own, and
  the last `admin_l1` can't be removed. The CLI operator is trusted and
  skips the rank rule.
- `GET /v1/me` lists your roles and permission codes, so the app can hide
  what you can't use. The server still checks every request.

## Two-factor authentication

Admin L1 and L2 must use an authenticator app; anyone else can opt in. Until
an admin has set it up, their session can do nothing but set it up.

```bash
.venv/bin/python -m app.cli mfa-setup <username>   # at the server: type the printed key into the app
.venv/bin/python -m app.cli mfa-reset <username>   # lost phone AND recovery codes: they set up again
```

Over the API (what the app does, from Day 9): `POST /v1/me/mfa/totp/setup`
returns the secret and an `otpauth://` link; `POST /v1/me/mfa/totp/confirm`
with a code turns it on and returns 10 one-time recovery codes (shown once).
After that a sign-in is two steps: `POST /v1/auth/login` answers
`{"mfaRequired": true, "mfaToken": ...}`, and `POST /v1/auth/mfa/verify` with
the token and a code (or a recovery code) returns the tokens.

- A code works once: the same one is refused even inside its 30 seconds.
- 5 wrong codes in a row lock two-factor checks for 15 minutes, and a correct
  password does not reset that count.
- **Sensitive actions** (granting or removing a role, for now) need a code
  from the last 10 minutes. The server answers `403` with
  `"code": "mfa_step_up_required"`; the app sends a code to
  `POST /v1/auth/mfa/step-up` and retries.
- Other refusals carry a stable `code` too: `mfa_setup_required`,
  `mfa_code_invalid`, `mfa_locked`, `mfa_challenge_invalid`.

## The master key

Two-factor secrets are stored encrypted (AES-256-GCM) with keys derived from
one master key in `data/master.key` (or `TRUSTPUNCH_MASTER_KEY_FILE`). It is
created on first use with owner-only permissions; the server refuses to use a
key file other users can read. **Back it up apart from the database.** If it
is lost, nothing encrypted with it can be read and people set up their
authenticator apps again. Never commit it (`data/` is git-ignored). Face
templates (Day 10) use the same key.

## The company's structure (regions, sites, teams, projects)

Managed through the API (`/v1/tenant`, `/regions`, `/sites`,
`/sites/{id}/geofences`, `/teams`, `/departments`, `/projects`,
`/projects/{id}/jobs`; see `docs/openapi.json`). Each role reaches only its own
scope: out of scope looks like "not found", no permission is 403. Sites and
projects are archived, not deleted. Lists take `limit` and `cursor` and return
`nextCursor`. Sending the `version` you read with a change refuses it (409,
`version_conflict`) if someone else changed the record first.

Phones are paired from the API too: `POST /v1/pair-codes` (optionally with a
`siteId`), `GET /v1/devices`, `POST /v1/devices/{id}/block` and `/unblock`.

## People: employees, contractors, accounts

An **employee** is someone who punches (staff, or a contractor supplied by an
agency). A sign-in **account** (`/v1/users`) is separate: most workers have none,
and an admin may have no employee record. When both exist they are linked, one
to one, and the account sits where its employee sits, so a site admin reaches
the accounts of the people at their site.

- `/v1/employees` (list with `siteId`, `teamId`, `agencyId`, `type`, `status`,
  `q`; create; change; `deactivate` and `reactivate`) and
  `/v1/employees/{id}/assignments` (project + role + optional job).
- `/v1/agencies` (a `headcountCap` on active contractors) and
  `/v1/agencies/{id}/documents` (kind, title, reference, `expiresOn`);
  `GET /v1/agency-documents` lists what is expired or runs out within
  `withinDays` (default 30).
- `/v1/users` (list, create, change, `disable`, `enable`). An account made for
  someone has a first password chosen by whoever made it; until the person
  changes it (`POST /v1/me/password`) every other call answers 403
  `password_change_required`. Accounts for employees need a right over that
  employee; accounts for nobody in particular are for company-wide roles.
- `PATCH /v1/me` changes the person's own phone number and nothing else.

A leaver (`deactivate`) keeps their record, gets a leaving day, and the linked
account is switched off at once. Reactivating a person does **not** switch the
account back on; use `POST /v1/users/{id}/enable`. Nobody can deactivate or
disable themselves, or the last Admin L1.

## Scheduling

- `/v1/shifts`: shift templates (start time + duration, so a night shift is a
  long one; grace, break, weekdays). A site's own, or company-wide. Once anyone
  is rostered on one its times can't change; make a new one.
- `/v1/shift-assignments`: put a person on a shift for a day at a site (list,
  assign one, remove) and `POST /v1/shift-assignments:bulk` for many people over
  a range (at most 5,000 person-days; skips weekly offs, holidays, people already
  on it and overlaps, and tells you how many of each). The person answers with
  `POST .../{id}/accept` or `/decline` until the shift starts.
- `GET /v1/employees/{id}/schedule?from=&to=`: each day's shifts, weekly off and
  holiday (up to 93 days).
- `/v1/weekly-offs` (company, site or team) and `/v1/holidays` (company or site).

Nothing is rostered in the past, overlapping shifts are refused (a night shift
counts into the next morning), and "today" is the site's own date. Rostering
needs the right over both the site and the person.

## Attendance rules

Rules are data, not code: grace, the normal day, overtime approval, break
deductions, rounding, absence, half days (see `app/modules/policy/rules.py`;
the defaults are what the demo app does).

- `/v1/policies`: one rule set each for the company, a region or a site. A person
  gets their home site's, else its region's, else the company's, else the defaults.
- `PATCH /v1/policies/{id}` changes the **draft** only.
  `POST /v1/policies/{id}/publish` (`{"effectiveFrom": "YYYY-MM-DD", "version": n}`)
  puts it in force from today or later. Published versions never change.
- `POST /v1/policies:simulate` (`{"rules": {...}, "from": ..., "to": ..., "siteId": ...}`)
  shows which past days would have come out differently. It writes nothing.
- `GET /v1/sync/config`: the rules and holidays that apply to the signed-in person.

The maths is in `app/modules/policy/engine.py` and, for the phone, in
`lib/src/connected/policy/day_rules.dart`. Both run the cases in
`contracts/policy-cases/`: change one, change the other, and add a case.

## Days, the live board and the worker

`attendance_days` holds one row per person per day, worked out from the punches,
the roster and the rules in force that day (see "Attendance rules"). It is a result,
not a source: it can always be rebuilt.

**A background worker keeps it current, and must be running** or the days, the
board and the queue stop moving (punches are still taken):

```bash
.venv/bin/python -m app.worker             # run it next to the server; Ctrl-C or SIGTERM stops it
.venv/bin/python -m app.worker --once      # do what is due and exit (cron, tests)
.venv/bin/python -m app.worker --interval 10
```

The server writes a job in the same transaction as the change that needs one (a punch
stored, a rule published). The worker takes jobs, works the days out and deletes the
job; one that fails is tried again after 30 s, 1, 2, 4... minutes and given up after 8
tries. Every pass also queues each new day, so a rostered day nobody punched on becomes
*absent*, and re-works days still moving (every 5 minutes). If the roster, a weekly off
or a holiday changes for days that are already over, ask for them again with
`recompute-days FROM TO`.

**A punch belongs to the day its session started** (a night shift is one day). A
session ends at a check-out the person made; after more than 12 hours with no punch it
is treated as abandoned.

- `GET /v1/attendance/days?from=&to=` (at most 93 days; `employeeId`, `siteId`, `status`,
  `verified`, `withExceptions`): newest first. A worker sees their own days.
- `GET /v1/attendance/live[?siteId=]`: on the clock, on break, finished, expected, absent.
- `GET /v1/attendance/exceptions`: finished days with something to look at, not verified.
- `POST /v1/attendance/days/{id}/verify` (`{"version": n, "note": "..."}`): not your own
  day; a day that later works out differently is reopened.

## Corrections and overtime approval

**Fixing a missed punch.** A worker (or, with the right, someone who looks after them)
asks for a forgotten check-in or check-out to be put right; a supervisor may recommend
it; a manager or admin approves or rejects it. Nobody decides a request about
themselves, one they filed, or (to approve) one they recommended. A decision is final,
and approving needs a fresh two-factor code from anyone who has two-factor on.

- `POST /v1/corrections` (`{"employeeId"?, "day", "type": "checkIn"|"checkOut", "time":
  "HH:MM", "placeId"?, "reason"}`): `time` is the clock at the place; not older than 31
  days, not in the future, one open request per person, day and kind.
- `GET /v1/corrections` (`status`, `employeeId`, `siteId`, `from`, `to`): newest first.
- `POST /v1/corrections/{id}/recommend` | `approve` (`{"version": n, "note"?}`) and
  `reject` (`{"version": n, "note"}`: a reason is needed); `.../withdraw` by whoever
  filed it or the person it is for, while it waits.

Approving adds a punch made by the server (marked `corrected`, on no phone) only if the
person's day would still be in → (break) → out, counting a session left open the evening
before; otherwise the answer is 422 and the request stays open. The worker then works the
day out again.

**Overtime.** On a finished day, overtime the rules say needs approval is `pending`
(`overtimeState` on the day). `GET /v1/overtime[?state=pending|approved|rejected&siteId=]`
lists those days. `POST /v1/overtime/{dayId}/approve` (`{"version": n, "minutes"?,
"note"?}`: 1 up to that day's overtime, all of it if left out; fresh two-factor code) and
`/reject` decide it, finally and never your own. The day is worked out again at once, so
`payableMinutes` is right in the answer. Decisions can't be changed or deleted, not even
in the database.

## What a phone keeps (roster) and which phone is whose

`GET /v1/sync/roster` gives the signed-in person one snapshot of what they may see:
places with their zones, teams, people (never phone numbers), shifts, weekly offs,
holidays, projects with jobs, and **their own** shifts, assignments and record.
Each part follows the permission that governs it. The answer carries an `ETag`;
send it back as `If-None-Match` and an unchanged roster is `304 Not Modified`.

`POST /v1/devices/{id}/bind` (`{"userId": ...}`) and `/unbind` make a phone one
person's own phone (one person per phone; the devices list shows `boundUserId`).

To try the phone app against a throwaway company, `scripts/seed_e2e.py` makes a
site, a shift, a project, a staff account `e2e.staff` and a site manager
`e2e.manager`. You give it the password in `TRUSTPUNCH_TEST_PASSWORD` (the same
for both); it never prints it. It refuses a database
that already has accounts (use a fresh, empty file) or the normal one.

## Consent and face data

Face and location are used only after the person agrees to the exact wording.

- `GET /v1/privacy/notices` gives the wording and its version (the server owns both;
  the text in `app/modules/privacy/notices.py` is a **draft that needs legal review**).
- `POST /v1/employees/{id}/consents` (`{"kind": "face", "textVersion": ...}`) records
  agreement. An old version is refused with `409 notice_changed`. One agreement per kind
  is in force. `POST .../consents/{id}/withdraw` ends it.
- `POST /v1/employees/{id}/face-templates` takes 1–12 templates (192 numbers each) and
  needs a face agreement in force (`409 consent_required`). They replace the earlier set
  and are stored sealed (AES-256-GCM, a key per company derived from the master key,
  bound to the row). `GET` shows counts and labels only; **no route returns the numbers**.
  The photo never reaches the server.
- Templates are deleted when the face agreement is withdrawn (same transaction), when
  the employee is deactivated, and by `DELETE .../face-templates` (`face.delete`).
  Staff erase their own data by withdrawing.
- Numbers are never logged or written to the audit log; it records only the count.

## The audit log

Every sign-in, failure, sign-out, password change, two-factor change, account
change and role change is recorded in the same transaction as the change.

```bash
.venv/bin/python -m app.cli audit-verify   # recompute the whole chain
.venv/bin/python -m app.cli audit-head     # newest number + hash: copy it somewhere safe
```

`GET /v1/audit-events` (needs `audit.read`) lists events, newest first, with
`limit`, `cursor`, `action` (prefix), `actorUserId` and `objectId` filters
(site admins see events for their own sites, region admins for their region's);
`GET /v1/audit-events/verify` checks the chain.

- **Append-only:** the database refuses to change or delete an event.
- **Tamper-evident:** each event includes the previous event's hash. An edited
  or removed event, or events cut off the end, are found. Someone who can
  write the database and rewrites the whole chain and the stored head leaves no
  trace, which is why you keep a copy of `audit-head` elsewhere.
- **No secrets:** passwords, tokens and codes are never written, and a failed
  sign-in with an unknown username does not keep what was typed.
- Each person can see and end their own sign-ins: `GET /v1/me/sessions`,
  `DELETE /v1/me/sessions/{id}`.

## How the code is laid out

```
app/main.py          app factory: middleware, error handlers, routers, migrations at start-up
app/core/            config (TRUSTPUNCH_*), database + migrations, RFC 9457 errors,
                     request ids, security headers, JSON access log
app/modules/<name>/  router.py (HTTP) → service.py (rules) → repo.py (SQL)
                     deps.py: dependencies other modules may use
migrations/          Alembic: 0001 schema before migrations, 0002 tenants, 0003 users + sessions,
                     0004 roles, 0005 two-factor + audit log,
                     0006 org structure, projects/jobs, device sites,
                     0007 employees, agencies, account phone + forced password change,
                     0008 shift templates, assignments, weekly offs, holidays,
                     0009 a phone bound to one person,
                     0010 consent records and sealed face templates,
                     0011 punches know the roster person and site,
                     0012 attendance rule sets and their published versions,
                     0013 the job list and the computed days,
                     0014 correction requests, overtime decisions, punches the server makes
app/worker.py        the background worker (python -m app.worker)
```

Another module may import only a module's `service.py` or `deps.py`;
`tests/unit/test_architecture.py` fails the build otherwise.

Every route is under `/v1` and only there: the first app's unversioned paths
(`/devices/pair`, `/punches/batch`, `/workers/{id}/open-session`, …) were removed
on Day 11 and answer 404. `GET /v1/health/ready` answers 200 only when
the database is reachable and fully migrated; `GET /v1/meta/version` gives
the oldest app version the server accepts (`TRUSTPUNCH_MIN_APP_VERSION`).

Errors are RFC 9457 problem details (`application/problem+json`) with a
`requestId`, also sent as the `X-Request-ID` header, which matches the
server's log line. Logs are JSON with route templates only: no names,
employee ids, locations or tokens.

## Checks to run before committing

```bash
.venv/bin/ruff check . && .venv/bin/ruff format --check .
.venv/bin/mypy
.venv/bin/pytest -q
.venv/bin/python scripts/export_openapi.py > ../docs/openapi.json   # when the API changed
```

## What the server checks

| Flag | Meaning |
|---|---|
| `clock_skew` | The phone's clock was more than 2 minutes off the server's when it sent |
| `future_time` | The punch is dated later than the server's current time |
| `far_from_site` | The GPS fix is outside the location's 50 m circle |
| `distance_mismatch` | The distance the phone reported isn't the real distance |
| `site_moved` | A location turned up with coordinates other than first seen |
| `out_of_order` | The day breaks in → (break) → out, e.g. checked in on two phones |
| `other_phone` | A session continued on a different phone than it started on |
| `unknown_employee` | The company's roster has no one with that employee code (or id) |
| `inactive_employee` | The person has left or been deactivated |
| `unknown_site` | The punch is at none of the company's sites (by id or by zone) |
| `rooted_device` | The phone says it is rooted or jailbroken |
| `mock_location` | The phone says the location was faked |
| `low_match_margin` | The face was less than 0.10 ahead of the runner-up (gate phones) |

Who and where come from the **company's roster** (the device's own company only):
the punch's `employeeId` is matched to an employee code or id (ignoring case), and
the place is the phone's site id if the company has that site, otherwise the nearest
site zone the position falls in. What is found is stored on the punch (`person_id`,
`place_id`). A phone **bound to one person** (`POST /v1/devices/{id}/bind`) speaks
only for them: its punches are theirs whatever they name, and a punch naming
another employee is refused (`wrong_person`); if the owner has no employee record,
`no_employee_record`. These two refusals and `conflict` (the id already belongs to a
different punch, possibly another company's) are the only ones; nothing else is
ever refused. Unlike flags, a refused punch is not stored. The phone's own reports
(`rooted`, `mockLocation`, `matchMargin`) are optional fields of a punch.

`POST /v1/punches:batch` takes up to 500 punches, any age, in any order and any
number of pieces: each is stored once (a resend is a "duplicate"), and each day is
re-read whole after every batch, so a flag for a gap that a later piece filled in
goes away. `GET /v1/devices/me/open-session?workerId=…&day=YYYY-MM-DD` says whether
that worker is on the clock and on which phone.

These are flags for a supervisor, not refusals: an honest punch is never
lost because a phone's clock drifted. Automatic and corrected punches skip
the location checks. A correction names the punch it replaces, and the
server sets that one aside.

## Security in this step

- **HTTPS only.** The app trusts only this Mac's development CA when you
  build it with one.
- **Pairing codes** work once, for 10 minutes. Five wrong guesses close
  every open code, and one address gets 5 wrong guesses per 10 minutes.
- **Device tokens** are stored as SHA-256 only. On the phone, the token is
  kept in the Keychain or Keystore, not in the app's files.
- **Input checks:** every field is checked, unknown fields are refused, a
  batch is at most 500 punches, and a request at most 2 MB.
- **No docs page** unless `TRUSTPUNCH_DEBUG=1`. The access log shows paths,
  never attendance data.
- **Server data:** the database is `data/trustpunch.db` (move it with
  `TRUSTPUNCH_DB`). It is not encrypted and not committed.

## Not yet

- **Supervisor login:** reading attendance on the server is CLI-only until
  then.
- **Server-owned projects, locations and workers**, which phones would
  download.
- **Several gate phones sharing one roster.**
- **PostgreSQL** for a real deployment. Migrations are already portable;
  the queries move from sqlite3 to SQLAlchemy module by module.
