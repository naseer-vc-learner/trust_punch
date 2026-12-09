# TrustPunch Connected — platform plan

The **connected app** (`lib/main_connected.dart`, "TrustPunch Connected") and its
**server** (`backend/`) grow into a multi-site attendance platform: face + GPS
punches, kiosk mode, scheduling, leave, job time, approvals, policy engine,
payroll-ready exports, anomaly alerts, with role-based access for eight roles.

The **demo app** (`lib/main.dart`, "Trust Punch") stays exactly as it is:
offline, no accounts, no server.

This is a clean-room product. Commercial attendance products were a
*functional* reference only: no code, names, wording, screenshots, logos or
assets from them go into this repository.

Everything in this plan is run by you. Each day ends with what is done and the
exact commands, git included.

---

## Contents

1. [Ground rules](#1-ground-rules)
2. [Where we start (Day 0)](#2-where-we-start-day-0)
3. [MVP scope](#3-mvp-scope)
4. [Architecture](#4-architecture)
5. [Roles, scopes and the permission matrix](#5-roles-scopes-and-the-permission-matrix)
6. [API list](#6-api-list)
7. [Data model](#7-data-model)
8. [Security programme (MASVS, MASTG, API, privacy)](#8-security-programme)
9. [CI/CD with GitHub Actions](#9-cicd-with-github-actions)
10. [Daily task plan (MVP, 25 working days)](#10-daily-task-plan)
11. [V1 and V2 roadmap](#11-v1-and-v2-roadmap)
12. [MVP acceptance checklist](#12-mvp-acceptance-checklist)

---

## 1. Ground rules

**The demo app does not change.**

- Its app id, name, data folder and behaviour stay as they are.
- `lib/main.dart` never imports `lib/src/connected/`. `tool/check_demo_isolation.sh` enforces this, in CI and before every commit.
- Shared code (`lib/src/screens`, `lib/src/store`, `lib/src/services`) may gain *optional* hooks (parameters, interfaces). Their defaults must reproduce today's demo behaviour exactly.
- Every existing test passes unchanged, and `flutter build apk --flavor demo -t lib/main.dart` keeps building.
- Server features live in `lib/src/connected/` only.

**The phone captures; the server keeps the record.**

- Face match, liveness and GPS run on the phone, and a punch is saved on the phone first.
- The phone keeps working with no server for at least 7 days.
- The server stores each punch exactly once (the phone makes the id), re-checks what it can, and becomes the source of truth for the roster, policies, approvals and payroll.

**Security is a feature with a test.**

- Every control in [section 8](#8-security-programme) names the check that proves it: an automated test, a CI job, or a manual MASTG step.
- Security findings block a merge the same way failing tests do.

**Small, reviewable steps.**

- One branch per day, a pull request, CI green, squash merge.
- The repository is public: never commit keys, certificates, databases, `.env` files or real employee data.

---

## 2. Where we start (Day 0)

**Already built:**

| Area | State |
|---|---|
| Demo app | Complete offline app: roles, face + liveness, GPS geofence, projects, shifts, leave, corrections, overtime, SQLite storage |
| Connected flavour | Android `connected` flavour and iOS `connected` scheme, separate app id (`.connected`), entry `lib/main_connected.dart` |
| Connected code | `lib/src/connected/`: `server_api.dart` (HTTPS only; plain HTTP to loopback only), `device_token.dart` (Keychain/Keystore), `punch_sync.dart` (upload queue), `server_panel.dart` (pairing UI) |
| Server | FastAPI 0.165 + SQLite: `/health`, `/devices/pair`, `/devices/me`, `/workers/{id}/open-session`, `/punches/batch` (the Day 0 starting point; all under `/v1` since Day 11) |
| Server checks | Clock skew, future time, far from site, distance mismatch, site moved, out-of-order day; flags only, never refusals |
| Server security | HTTPS with a dev CA, one-time pairing codes (10 min, lockout), SHA-256-hashed device tokens, strict input models, 2 MB body limit, docs off by default |
| Tests | Flutter tests incl. `connected_test`, `server_panel_test`, `real_server_test` (e2e, runs when a server is set); backend `pytest` (health, pairing, punches) |
| Prototype | `prototype/attendance_prototype.html`: the worker-app screens the connected app should end up with |

**Not built yet:**

- User accounts and roles on the server
- A server-owned roster: sites, employees, shifts
- Kiosk allowlist sync
- Policy engine, leave and approvals on the server
- Reports, payroll export, audit log, alerts
- A web admin
- CI

**Open issues to settle on Day 1:**

- All current work is uncommitted on `main`.
- `.fvm` pins Flutter 3.47.9, but the `flutter` on your PATH is 3.44.2. `sqlite3` is pinned to 3.5.2 because of 3.44. CI currently uses 3.44.2.

---

## 3. MVP scope

The MVP is "one company, several sites, on a local server", but built
multi-tenant from the first table so the cloud later is a deployment change, not a
rewrite.

**In the MVP:**

| Module | MVP content |
|---|---|
| Auth | Username + password (argon2id), rotating sessions, TOTP MFA for admins, device pairing (exists), per-user device binding |
| RBAC | All 8 roles, scopes (tenant → region → site → team → shift → self), deny-by-default API, permission matrix as code |
| Org | Regions, sites, geofences (centre + radius + accuracy limit), teams, departments, projects, jobs (activities) |
| People | Employees, users, role assignment, contractor agencies (headcount cap, document expiry dates) |
| Time capture | Staff phone (1:1 face) and kiosk (1:N face), GPS geofence, offline queue ≥ 7 days, idempotent upload, server re-checks |
| Kiosk | Kiosk device registration, site allowlist (roster + encrypted face templates), offline, admin override with reason + audit |
| Scheduling | Shift templates, bulk assignment, weekly offs, holidays; staff see their schedule |
| Policy engine | Versioned rule sets: grace, late/early, OT threshold, breaks, rounding, auto-absence, weekly off/holiday; same maths on phone and server |
| Corrections & OT | Regularization requests, supervisor recommend → manager approve, overtime approval, audit |
| Leave | Types, allotments, balances, half day/hourly, apply/cancel, multi-level approval, leave & holiday calendars |
| Jobs | Tag punch to job (search, recent, QR), activity timesheet (draft/submit/approve), job-hours report |
| Reports | Attendance summary, late/early, overtime, leave, job hours; CSV + XLSX |
| Payroll | Period run, lock, reconciliation, export from approved data only |
| Alerts | Rule-based anomalies with reasons + review workflow (no ML in MVP) |
| Audit | Append-only, hash-chained audit events for every change and export |
| Privacy | Consent for face + location, retention jobs, per-employee export and erase |
| Mobile UI | Role-adaptive connected app: Staff (prototype screens), Supervisor board + exception queue, Manager approvals + dashboard, Admin-lite |

**Not in the MVP** (see [section 11](#11-v1-and-v2-roadmap)):

- Web admin dashboard
- SSO/SAML
- Push notifications (in-app only in the MVP)
- Live GPS tracking
- Play Integrity / App Attest
- PDF exports
- Webhooks to outside systems (built, but switched off)
- PostgreSQL row-level security
- ML anomaly model and AI daily summaries
- Cloud hosting

---

## 4. Architecture

### 4.1 System view

```mermaid
flowchart LR
  subgraph Phones
    D["Demo app (offline, unchanged)"]
    S["Connected app: Staff/Supervisor/Manager/Admin-lite"]
    K["Connected app in kiosk mode (Android tablet)"]
  end
  subgraph Server["TrustPunch server (one deployable)"]
    API["FastAPI /v1 (modules)"]
    W["Worker process (outbox, retention, alerts, exports)"]
    DB[("SQLite dev / PostgreSQL prod")]
    F[("Encrypted files: exports, evidence")]
  end
  WEB["Web admin (V1)"]
  EXT["Payroll / HRMS (webhooks, V1)"]
  S -- "HTTPS + pinned CA, user session + device token" --> API
  K -- "HTTPS, kiosk device token" --> API
  WEB -- HTTPS --> API
  API --> DB
  W --> DB
  W --> F
  W -- "signed webhooks" --> EXT
  D -. never .- API
```

### 4.2 Decisions

| # | Decision | Why |
|---|---|---|
| A1 | **Modular monolith** (one FastAPI app, one worker), not microservices | One team, one local server. The spec's 16 "services" become modules with enforced boundaries; one could be split out later behind the same API. |
| A2 | **SQLAlchemy 2 + Alembic**, SQLite in dev/tests, **PostgreSQL in production** | Migrations from day one; same code on both databases; Postgres gives row-level security and concurrency for V1 |
| A3 | **`tenant_id` on every row**, taken from the session, never from the request | Multi-tenant later without a rewrite; tests prove one tenant cannot see another |
| A4 | **Opaque tokens, stored hashed** (access 15 min, refresh 30 days, rotated, reuse → revoke family), not JWTs | Instant revocation on a lost phone, same model as today's device tokens, nothing to leak in a JWT body |
| A5 | **Two credentials for a staff punch**: device token (this phone is paired and not blocked) + user session (this person is signed in). A kiosk has a device token with a `kiosk` principal | A stolen token alone cannot punch; a kiosk can only punch at its own site |
| A6 | **Phone-made UUIDv7 ids + `Idempotency-Key`** on every write | Offline retries never duplicate; order is recoverable |
| A7 | **Policy rules as versioned data** (JSON validated by Pydantic), evaluated by a pure function; results store the policy version | Payroll is reproducible; "what if" runs on past data; the same fixtures test the Dart and Python maths |
| A8 | **Face templates = encrypted embeddings only** (AES-256-GCM, per-tenant data key), raw face images never stored on the server; consent record required before enrolment | Biometric data is special-category data (UAE PDPL, GDPR, DPDP). Kiosks need templates to work offline. |
| A9 | **Transactional outbox + worker** for webhooks, notifications, exports, retention | No lost side effects, no work inside request handlers, retries with backoff |
| A10 | **Append-only, hash-chained audit log** | Tampering with history becomes detectable; required for corrections and payroll |
| A11 | **Problem Details errors (RFC 9457), cursor pagination, ETags** | Predictable clients, cheap roster sync |
| A12 | **Connected app follows the existing app's patterns** (`ChangeNotifier` store, plain `HttpClient`, `flutter_secure_storage`) | No second state-management style in one codebase |
| A13 | **Web admin in V1 = React + TypeScript (Vite) SPA** on the same `/v1` API | Tables, filters and exports are the web admin's job; the phone keeps "admin-lite" |

### 4.3 Server layout (target)

```
backend/
  app/
    main.py                 app factory: middleware, routers, startup checks
    core/
      config.py             settings from environment (pydantic-settings)
      db.py                 engine, session, tenant filter
      security.py           argon2id, token hashing, TOTP, encryption (AES-GCM)
      errors.py             RFC 9457 problem responses
      logging.py            structured JSON logs, request id, no personal data
      ratelimit.py          per principal + per IP
      idempotency.py        Idempotency-Key store
      pagination.py         cursor pagination
    rbac/
      permissions.py        permission codes + the matrix in section 5 (data)
      deps.py               require("leave.approve") dependency, scope check
    modules/                one folder per domain, same shape each:
      <module>/             router.py · schemas.py · service.py · repo.py · models.py
        auth  tenancy  users  devices  kiosks  org  employees  agencies
        shifts  attendance  policy  corrections  leave  jobs  reports
        payroll  alerts  notifications  audit  privacy  integrations
    worker/                 outbox runner, retention, alert rules, export jobs
    cli.py                  operator commands (exists; grows)
  migrations/               Alembic (0001 = today's schema exactly)
  tests/
    unit/ api/ authz/ contract/ e2e/
```

Layer rules, enforced by `tests/unit/test_architecture.py`:
- `router` → `service` → `repo` → `models`. Never the other way.
- A module only reaches another module through that module's `service`.
- `core` imports no module.

### 4.4 Connected app layout (target)

```
lib/
  main.dart                       demo — unchanged
  main_connected.dart             connected entry
  src/connected/
    app/        connected_app.dart, role router (which home for which role)
    core/       api/ (server_api, problem, retry), session/ (auth_session, secure token store), config
    sync/       outbox (punches, leave, corrections, timesheets), roster_sync (ETag), scheduler
    data/       repositories per feature over the local cache
    rbac/       permission codes mirrored from the server (only to hide UI; the server decides)
    features/   auth  staff_home  attendance  schedule  leave  timesheet  corrections
                supervisor_board  approvals  manager_dashboard  admin_lite  kiosk
                notifications  profile  settings  privacy
```

Today's four files move into this layout on Day 9 with `git mv`, so their history is kept.

---

## 5. Roles, scopes and the permission matrix

### 5.1 Roles

| Code | Role | Rank | Typical scope |
|---|---|---|---|
| `admin_l1` | Platform / super admin | 100 | Tenant |
| `admin_l2` | Org / HR-payroll admin | 90 | Assigned regions |
| `admin_l3` | Site / unit admin | 80 | Assigned sites |
| `manager_l1` | Regional manager | 70 | Assigned regions |
| `manager_l2` | Site / project manager | 60 | Assigned sites |
| `manager_l3` | Team manager | 50 | Assigned teams |
| `supervisor` | Shift / crew supervisor | 40 | Assigned teams, current shift |
| `staff` | Employee / contractor | 10 | Self |
| `kiosk` | *Device principal, not a person* | — | One site |

A person can hold several role assignments, each with its own scope. Example: a staff member at site A who is also a supervisor at site B.

**How this maps from today's app:**
- Worker "My own phone" → `staff` on a paired phone.
- Gate kiosk → a `kiosk` device.
- Supervisor PIN → `supervisor` or a manager signing in. The PIN stays as the offline unlock for an already signed-in session.

### 5.2 Scope codes in the matrix

`T` tenant · `R` assigned regions · `S` assigned sites · `M` own team(s) · `F` own crew on the current shift · `O` own records only · `—` none.

`Rd` = read only. `Rc` = recommend (a first-level opinion, not a decision). `*` = see note.

### 5.3 Permission matrix

| Permission | A-L1 | A-L2 | A-L3 | M-L1 | M-L2 | M-L3 | Sup | Staff |
|---|---|---|---|---|---|---|---|---|
| **Org / billing / global** | | | | | | | | |
| `tenant.read` / `tenant.update` | T / T | Rd / — | — | — | — | — | — | — |
| `billing.read` / `billing.update` | T / T | T* / — | — | — | — | — | — | — |
| `integrations.manage` (webhooks, API keys) | T | R | — | — | — | — | — | — |
| **Users & roles** | | | | | | | | |
| `users.read` | T | R | S | R | S | M | F | O |
| `users.create` / `users.update` | T | R | S | — | S* | — | — | O* |
| `users.deactivate` | T | R | S | — | — | — | — | — |
| `users.erase` (privacy erase) | T | R | — | — | — | — | — | — |
| `roles.assign` (only ranks below own) | T | R | S | R* | S* | — | — | — |
| **Sites / geofences / kiosks / devices** | | | | | | | | |
| `sites.read` | T | R | S | R | S | M | F | O |
| `sites.create` / `sites.delete` | T | R | — | — | — | — | — | — |
| `sites.update` / `geofences.manage` | T | R | S | — | S | — | — | — |
| `kiosks.read` | T | R | S | R | S | M | F | — |
| `kiosks.manage` (register, revoke) | T | R | S | — | S | — | — | — |
| `kiosks.override` (manual punch at kiosk) | T | R | S | — | S | — | F* | — |
| `devices.block` | T | R | S | — | S | — | — | O* |
| **Policies** | | | | | | | | |
| `policies.read` | T | R | S | Rd | Rd | — | — | — |
| `policies.edit` / `policies.publish` | T | R | — | — | — | — | — | — |
| **Shifts** | | | | | | | | |
| `shifts.read` | T | R | S | R | S | M | F | O |
| `shifts.manage` (templates, weekly offs, holidays) | T | R | S | R | S | — | — | — |
| `shifts.assign` | T | R | S | R | S | M | F* | — |
| `shifts.respond` (accept/decline own) | O | O | O | O | O | O | O | O |
| **Attendance** | | | | | | | | |
| `punch.create` (self, phone) | O | O | O | O | O | O | O | O |
| `attendance.read` | T | R | S | R | S | M | F | O |
| `attendance.live` (board) | T | R | S | R | S | M | F | — |
| `attendance.verify` (exception queue) | T | R | S | — | S | M | F | — |
| **Corrections & overtime** | | | | | | | | |
| `corrections.request` (self) | O | O | O | O | O | O | O | O |
| `corrections.request_for` (on behalf) | T | R | S | — | S | M | F | — |
| `corrections.recommend` | — | — | — | — | — | — | F | — |
| `corrections.approve` / `overtime.approve` | T | R | S | R | S | M | — | — |
| **Leave** | | | | | | | | |
| `leave.apply` (self) / `leave.cancel` (own, pending) | O | O | O | O | O | O | O | O |
| `leave.apply_for` | T | R | S | — | S | M | — | — |
| `leave.recommend` | — | — | — | — | — | — | F | — |
| `leave.approve` | T | R | S | R | S | M | — | — |
| `leave.configure` (types, allotments) | T | R | — | — | — | — | — | — |
| **Jobs / activities** | | | | | | | | |
| `jobs.read` | T | R | S | R | S | M | F | O |
| `jobs.manage` | T | R | S | R | S | — | — | — |
| `jobs.assign` (tasks) | T | R | S | R | S | M | F | — |
| `activity.submit` (own timesheet) | O | O | O | O | O | O | O | O |
| `activity.approve` | T | R | S | R | S | M | F* | — |
| **Reports & exports** | | | | | | | | |
| `reports.read` | T | R | S | R | S | M | F | O |
| `reports.export` (CSV/XLSX) | T | R | S | R | S | M | — | O |
| **Payroll** | | | | | | | | |
| `payroll.read` | T | R | Rd | Rd | Rd | — | — | — |
| `payroll.run` / `payroll.lock` / `payroll.export` | T | R | — | — | — | — | — | — |
| **Audit / AI alerts / privacy** | | | | | | | | |
| `audit.read` | T | R | S | R | S | — | — | — |
| `alerts.read` | T | R | S | R | S | M | F | O* |
| `alerts.review` (confirm / dismiss) | T | R | S | R | S | M | — | — |
| `face.enroll` (for others) / `face.delete` | T | R | S | — | S | — | F* / — | O* / — |
| `privacy.export` / `privacy.erase` (per employee) | T | R | — | — | — | — | — | O* (request) |

**Notes (`*` in the matrix):**

- `billing` for A-L2: only when A-L1 has delegated it (a tenant setting).
- `users.update`:
  - M-L2 may edit supervisors and staff at its sites, nobody else.
  - Staff may edit only their own phone number and photo; other fields are locked, as the prototype shows.
- `roles.assign`:
  - Only roles of a lower rank than your own, and never to yourself.
  - M-L1 may assign M-L2/M-L3/Supervisor in its regions.
  - M-L2 may assign M-L3/Supervisor/Staff at its sites.
- `kiosks.override` for a supervisor: only on the kiosk at their own site during their shift, with a reason, and it raises an alert for review.
- `devices.block` for staff: your own lost phone only.
- `shifts.assign` for a supervisor: moving crew between slots of their own shift. A supervisor cannot create shifts.
- `activity.approve` for a supervisor: verification of crew entries. The manager's approval is final.
- `alerts.read` for staff: only alerts about yourself, shown as notifications.
- `face.enroll`:
  - A supervisor enrols their crew on site.
  - Staff may self-enrol only if tenant policy allows it.
  - Every enrolment needs a consent record.
- `privacy` for staff: you can request an export or erasure of your own data; an admin carries it out.

### 5.4 API authorization rules

1. **Deny by default.** Every route declares a permission with `Depends(require("leave.approve"))`. At startup the app refuses to start if any route has none, except `GET /health`, `GET /v1/meta/version`, `POST /v1/auth/login`, `POST /v1/auth/refresh` and `POST /v1/devices/pair`. A test also lists every route and checks this.
2. **Tenant isolation.**
   - `tenant_id` comes from the session only.
   - Every repository query is tenant-filtered by the session object, not by hand.
   - V1 adds PostgreSQL row-level security as a second wall.
3. **Object-level checks (OWASP API1 / BOLA).**
   - The service loads the object's `(tenant, region, site, team, employee)` first, then checks it against the caller's grants for that permission.
   - Out of scope returns **404**, not 403, so ids cannot be probed.
4. **Function-level checks (API5).** Approve, export, lock, override and assign are separate permissions, never implied by "update".
5. **Property-level checks (API3).**
   - Request models forbid unknown fields (as today).
   - Response models are per role, e.g. staff never receive other people's leave reasons, and a kiosk never receives phone numbers.
6. **No privilege escalation.**
   - You can assign only roles ranked below your own, never to yourself.
   - You can't edit your own role assignments or your own attendance.
7. **Segregation of duties.**
   - Nobody approves their own correction, leave, overtime or timesheet.
   - Payroll lock needs a different person from the payroll run when the tenant enables "four eyes" (V1 default on).
8. **Multi-level approval.**
   - Level *n* can decide only after level *n − 1* has decided.
   - Decisions are final. Reversal is a new, audited request.
9. **Device binding for punches.**
   - A staff punch needs a device token and a user session.
   - The device must be bound to that user (1:1 phone), or be a kiosk at the punch's site.
   - A blocked device is refused everywhere.
10. **Rate limits.**
    - Login: 5 per account per 15 minutes.
    - Pairing: as today.
    - Writes: per principal.
    - Exports: 10 per hour per user.
    - `429` responses carry `Retry-After`.
11. **Every export and every approval writes an audit event**, recording who, what, the filters, the row count and the time.

---

## 6. API list

### Conventions

| Topic | Rule |
|---|---|
| Base | `/v1/...`, JSON, UTF-8, HTTPS only (plain HTTP to loopback for tests only) |
| Auth | `Authorization: Bearer <access token>`; phones and kiosks also send `X-Device-Token: <device token>` from Day 9 |
| Writes | `Idempotency-Key: <uuid>` required on every `POST` that creates; repeats return the first response for 24 h |
| Ids | UUIDv7; ids of offline records are made on the phone |
| Lists | `?limit=50&cursor=…` → `{ "items": [], "next_cursor": "…" }`; max `limit` 200 |
| Sync | `ETag` / `If-None-Match` on roster and allowlist; `?since=<cursor>` for changes |
| Errors | RFC 9457 `application/problem+json` with `type`, `title`, `status`, `detail`, `errors[]` |
| Times | RFC 3339 with offset; days as `YYYY-MM-DD` in the site's timezone |
| Versioning | Breaking change → `/v2`; `GET /v1/meta/version` gives the minimum app version (forced update) |
| Docs | OpenAPI at `/openapi.json` only with `TRUSTPUNCH_DEBUG=1`; a copy is committed at `docs/openapi.json` and CI fails if it drifts |

**Phase:** `Built` already works · `D-n` = MVP day it is built · `V1` / `V2` = later.

### 6.1 Platform, auth, devices

| Method | Path | Purpose | Permission | Phase |
|---|---|---|---|---|
| GET | `/health` | Liveness | public | Built |
| GET | `/v1/health/ready` | Readiness (database, migrations) | public | D-2 |
| GET | `/v1/meta/version` | Server version, minimum app version | public | D-2 |
| POST | `/v1/auth/login` | Password login → tokens, or an MFA challenge (`mfaRequired` + `mfaToken`) | public, rate-limited | D-3 (challenge D-5) |
| POST | `/v1/auth/mfa/verify` | Challenge + app code or recovery code → tokens | challenge token | D-5 |
| POST | `/v1/auth/mfa/step-up` | Confirm this session with a code (sensitive actions, valid 10 min) | session | D-5 |
| POST | `/v1/auth/refresh` | Rotate refresh token | refresh token | D-3 |
| POST | `/v1/auth/logout` | Revoke this session (or all with `?all=true`) | session | D-3 |
| GET | `/v1/me` | Me, my role assignments, scopes, permission codes | session | D-4 |
| PATCH | `/v1/me` | Own phone number / photo only | `users.update` (O) | D-7 |
| POST | `/v1/me/password` | Change password (old password required) | session | D-3 |
| GET | `/v1/me/mfa` | Is two-factor on / required, recovery codes left | session | D-5 |
| POST | `/v1/me/mfa/totp/setup` · `/confirm` | New secret for an authenticator app; a code turns it on and returns recovery codes (once) | session | D-5 |
| POST | `/v1/me/mfa/totp/disable` | Password + code turns it off (refused for Admin L1/L2) | session | D-5 |
| POST | `/v1/me/mfa/recovery-codes` | New recovery codes (needs an app code) | session | D-5 |
| GET | `/v1/me/sessions` · DELETE `/v1/me/sessions/{id}` | Where I'm signed in (one entry per sign-in, `id` = sign-in), sign one out | session | D-5 |
| POST | `/devices/pair` → `/v1/devices/pair` | Pairing code → device token | public, rate-limited | Built → D-2 |
| GET | `/devices/me` → `/v1/devices/me` | This device | device token | Built → D-2 |
| POST | `/v1/pair-codes` | Make a one-time pairing code (replaces the CLI) | `kiosks.manage` | Built → D-6 |
| GET | `/v1/devices` | Devices in scope | `devices.block` | Built → D-6 |
| POST | `/v1/devices/{id}/block` · `/unblock` | Stop a lost phone | `devices.block` | Built → D-6 |
| POST | `/v1/devices/{id}/bind` | Bind a phone to one user (1:1) · `/unbind` | `users.update` (+ the phone's `devices.block` reach) | Built → D-9 |
| POST | `/v1/auth/otp/request` · `/verify` | SMS / email OTP login | public | V1 |
| GET | `/v1/auth/sso/{provider}/start` · `/callback` | OIDC / SAML | public | V1 |

### 6.2 Tenancy, org, people

| Method | Path | Purpose | Permission | Phase |
|---|---|---|---|---|
| GET / PATCH | `/v1/tenant` | Company settings, timezone, locale, feature flags | `tenant.read` / `tenant.update` | Built → D-6 |
| CRUD | `/v1/regions` | Regions | `sites.create` (write) / `sites.read` | Built → D-6 |
| CRUD | `/v1/sites` | Sites (timezone, address) | `sites.*` | Built → D-6 |
| CRUD | `/v1/sites/{id}/geofences` | Circle (centre, radius, max GPS accuracy) per site / zone | `geofences.manage` | Built → D-6 |
| CRUD | `/v1/teams` · `/v1/departments` | Teams, departments | `users.create` | Built → D-6 |
| CRUD | `/v1/projects` · `/v1/projects/{id}/jobs` | Projects and their jobs (activities, cost codes, QR value) | `jobs.manage` | Built → D-6 |
| CRUD | `/v1/users` | Sign-in accounts (list, create, change, disable / enable) | `users.*` | Built → D-7 |
| POST / DELETE | `/v1/users/{id}/roles` | Assign / remove a role with its scope | `roles.assign` | D-7 |
| CRUD | `/v1/employees` | Employee records (code, name, type, agency, department, team, home site) | `users.*` | Built → D-7 |
| POST / DELETE | `/v1/employees/{id}/assignments` | Project + role + job assignments | `users.update` | Built → D-7 |
| POST | `/v1/employees/{id}/deactivate` | Leaver: stops punching, disables the account, starts retention clock | `users.deactivate` | Built → D-7 |
| CRUD | `/v1/agencies` | Contractor agencies, headcount cap | `users.create` | Built → D-7 |
| CRUD | `/v1/agencies/{id}/documents` | Agency documents with expiry date (metadata; file in V1) | `users.update` | Built → D-7 |
| GET | `/v1/privacy/notices` | The wording and version in force (face, location) | any signed-in user | Built → D-10 |
| POST / GET | `/v1/employees/{id}/consents` | Record / list face and location agreements (text version, time, phone, self or assisted) | `face.enroll` (own record for Staff) | Built → D-10 |
| POST | `/v1/employees/{id}/consents/{cid}/withdraw` | Withdraw; face withdrawal deletes the templates | `face.enroll` | Built → D-10 |
| POST / GET | `/v1/employees/{id}/face-templates` | Upload sealed embeddings (agreement in force required) / see what is stored (counts only) | `face.enroll` | Built → D-10 |
| DELETE | `/v1/employees/{id}/face-templates` | Delete all templates | `face.delete` | Built → D-10 |

### 6.3 Sync, attendance, kiosks

| Method | Path | Purpose | Permission | Phase |
|---|---|---|---|---|
| GET | `/v1/sync/roster` | Sites, zones, shifts, projects, jobs, people this person may see, and their own shifts (ETag; a kiosk's version comes with Day 16) | `sites.read` (each part by its own permission) | Built → D-9 |
| GET | `/v1/sync/config` | The rules that apply to you (today's and the next published), your holidays (ETag; a kiosk's version comes with Day 16) | `sites.read` | Built → D-12 |
| POST | `/v1/punches:batch` | Upload up to 500 punches; idempotent by id; roster identity, device binding; returns per-punch flags | device token | Built → D-11 |
| GET | `/v1/devices/me/open-session?workerId=` | Is this worker on the clock somewhere (this company) | device token | Built → D-11 |
| GET | `/v1/punches` | Punches by employee / site / day range | `attendance.read` | D-11 |
| GET | `/v1/attendance/days` | Computed day records (worked, break, travel, late, early, OT, flags) | `attendance.read` | Built → D-13 |
| GET | `/v1/attendance/live` | Live board: on site, on break, late, absent, at another site | `attendance.live` | Built → D-13 |
| GET | `/v1/attendance/exceptions` | Exception queue (flags, missing punches, overrides) | `attendance.verify` | Built → D-13 |
| POST | `/v1/attendance/days/{id}/verify` | Supervisor confirms or flags a day | `attendance.verify` | Built → D-13 |
| CRUD | `/v1/kiosks` | Register (returns pairing code), rename, revoke | `kiosks.manage` | D-16 |
| GET | `/v1/kiosks/self/allowlist` | Site roster + encrypted templates for this kiosk (ETag) | kiosk | D-16 |
| POST | `/v1/kiosks/self/overrides` | Manual punch at kiosk: admin PIN + reason; raises an alert | kiosk + `kiosks.override` | D-16 |
| POST | `/v1/location-pings` | Live location during shift (consent required) | `punch.create` | V1 |
| GET | `/v1/tracking/live` | Live field map | `attendance.live` | V1 |

### 6.4 Corrections, overtime, scheduling, leave

| Method | Path | Purpose | Permission | Phase |
|---|---|---|---|---|
| POST | `/v1/corrections` | Missed check-in/out request with reason | `corrections.request` / `_for` | Built → D-14 |
| GET | `/v1/corrections` | List by status / employee / site | `attendance.read` | Built → D-14 |
| POST | `/v1/corrections/{id}/recommend` · `/approve` · `/reject` | Decisions (final, audited) | `corrections.*` | Built → D-14 |
| POST | `/v1/corrections/{id}/withdraw` | Requester withdraws while pending | O | Built → D-14 |
| GET | `/v1/overtime` | Days with overtime waiting | `overtime.approve` | Built → D-14 |
| POST | `/v1/overtime/{dayId}/approve` · `/reject` | Approve minutes (≤ that day's overtime) | `overtime.approve` | Built → D-14 |
| CRUD | `/v1/shifts` | Shift templates (start, duration, grace, break, weekdays) | `shifts.manage` | Built → D-8 |
| POST | `/v1/shift-assignments:bulk` | Assign many people × days | `shifts.assign` | Built → D-8 |
| GET | `/v1/shift-assignments` | Schedule by person / site / range (+ `GET /v1/employees/{id}/schedule`) | `shifts.read` | Built → D-8 |
| POST | `/v1/shift-assignments/{id}/accept` · `/decline` | Staff response | `shifts.respond` | Built → D-8 |
| CRUD | `/v1/weekly-offs` · `/v1/holidays` | Weekly-off rules (company, site, team), holiday calendar (company, site) | `shifts.manage` | Built → D-8 |
| CRUD | `/v1/rotations` | Rotating shift patterns | `shifts.manage` | V1 |
| CRUD | `/v1/leave-types` | Types (paid, unpaid, half day, hourly, sandwich rule, carry forward) | `leave.configure` | D-15 |
| CRUD | `/v1/leave-allotments` | Yearly allotment per type / employee group | `leave.configure` | D-15 |
| GET | `/v1/employees/{id}/leave-balances` | Used / pending / balance per type | `attendance.read` (O for self) | D-15 |
| POST | `/v1/leave-requests` | Apply (type, range, half day / hours, reason, attachment ref) | `leave.apply` / `_for` | D-15 |
| GET | `/v1/leave-requests` | History by status | `attendance.read` | D-15 |
| POST | `/v1/leave-requests/{id}/cancel` · `/recommend` · `/approve` · `/reject` | Workflow | `leave.*` | D-15 |
| GET | `/v1/leave-calendar` | Who is away, by site / month | `attendance.read` | D-15 |

### 6.5 Jobs, policies, reports, payroll, alerts, audit, privacy, integrations

| Method | Path | Purpose | Permission | Phase |
|---|---|---|---|---|
| POST | `/v1/activity-entries:batch` | Activity timesheet rows (job, activity, hours) | `activity.submit` | D-17 |
| GET | `/v1/activity-entries` | By person / job / range | `jobs.read` | D-17 |
| POST | `/v1/activity-days/{date}/submit` · `/approve` · `/reject` | Day workflow | `activity.*` | D-17 |
| CRUD | `/v1/tasks` | Assign a task / job to a person or crew for a day | `jobs.assign` | D-17 |
| GET | `/v1/policies` · `/v1/policies/{id}` | Rule sets and versions | `policies.read` | Built → D-12 |
| POST | `/v1/policies` · PATCH (draft only) | Create / edit a draft (one per company, region or site) | `policies.edit` | Built → D-12 |
| POST | `/v1/policies/{id}/publish` | Publish a new version, from today or later | `policies.publish` + two-factor step-up | Built → D-12 |
| POST | `/v1/policies:simulate` | Try rules on past days (up to 31); show the differences | `policies.edit` | Built → D-12 |
| GET | `/v1/reports/attendance-summary` · `/late-early` · `/overtime` · `/leave` · `/job-hours` | Report data (paginated) | `reports.read` | D-18 |
| POST | `/v1/exports` | Start an export job (report, filters, `csv` / `xlsx`) | `reports.export` | D-18 |
| GET | `/v1/exports/{id}` · `/v1/exports/{id}/file` | Status, then a one-time download | `reports.export` (owner) | D-18 |
| POST | `/v1/payroll-runs` | Calculate a period from approved data | `payroll.run` | D-19 |
| GET | `/v1/payroll-runs` · `/{id}` · `/{id}/reconciliation` | Results, reconciliation against attendance | `payroll.read` | D-19 |
| POST | `/v1/payroll-runs/{id}/lock` · `/export` | Lock the period, export the payroll file | `payroll.lock` / `payroll.export` | D-19 |
| GET | `/v1/alerts` · `/v1/alerts/{id}` | Anomalies with reasons and evidence | `alerts.read` | D-20 |
| POST | `/v1/alerts/{id}/review` | Confirm / dismiss with a note | `alerts.review` | D-20 |
| GET | `/v1/notifications` · POST `/{id}/read` | In-app notifications | session | D-20 |
| GET / PUT | `/v1/me/notification-preferences` | App / email / SMS preferences | session | D-20 |
| POST | `/v1/me/push-tokens` | FCM / APNs token | session | V1 |
| GET | `/v1/insights/daily-summary` | Manager assist summary (explainable) | `alerts.read` | V1 |
| GET | `/v1/audit-events` | Audit trail (filter by actor, object, action) | `audit.read` | D-5 |
| GET | `/v1/audit-events/verify` | Check the hash chain | `audit.read` | D-5 |
| POST | `/v1/privacy/employees/{id}/export` | Personal data export job | `privacy.export` | D-24 |
| POST | `/v1/privacy/employees/{id}/erase` | Erase / anonymise (keeps legally required payroll totals) | `privacy.erase` | D-24 |
| GET / PUT | `/v1/privacy/retention` | Retention periods (selfies, templates, punches, logs) | `tenant.update` | D-24 |
| CRUD | `/v1/webhooks` · GET `/{id}/deliveries` · POST `/redeliver` | Signed (HMAC-SHA256) outgoing events | `integrations.manage` | D-19 (off) / V1 |
| CRUD | `/v1/api-keys` | Server-to-server keys for HRMS / payroll | `integrations.manage` | V1 |

---

## 7. Data model

Every table has:
- `id` (UUIDv7)
- `tenant_id` (except the `tenants` table itself)
- `created_at`, `updated_at`
- `version` (optimistic locking; a stale update returns `409`)

Soft delete is used only where history needs the row (employees, sites, jobs).

| Entity | Key fields |
|---|---|
| Tenant | name, timezone, locale, settings (JSON), feature flags |
| User | username, email, password_hash (argon2id), mfa_secret (encrypted), status, failed_logins, locked_until |
| RoleAssignment | user_id, role, scope_type (`tenant` / `region` / `site` / `team`), scope_id, granted_by |
| Session | user_id, device_id, access_hash, refresh_hash, family_id, expires_at, revoked_at |
| Device | name, platform, token_hash, kind (`phone` / `kiosk`), bound_user_id, site_id (kiosk), blocked, last_seen_at, app_version |
| Region / Site / Geofence | Site: timezone, address. Geofence: lat, lng, radius_m, max_accuracy_m, zone name |
| Team / Department | name, site_id, manager user ids |
| Project / Job | project; job: code, name, cost_code, qr_value, active |
| Employee | code, names, type (`employee` / `contractor`), agency_id, team_id, home_site_id, user_id, status, joined_on, left_on |
| Assignment | employee_id, project_id, role, job_id |
| ContractorAgency / AgencyDocument | headcount_cap; document type, number, expires_on |
| Consent | employee_id, kind (`face` / `location`), text_version, given_at, withdrawn_at, device_id |
| FaceTemplate | employee_id, model (`mobilefacenet-192`), ciphertext, nonce, key_id, angle, consent_id |
| ShiftTemplate / ShiftAssignment / WeeklyOff / Holiday | times, grace, break rule; assignment: employee, day, status |
| Punch | phone-made id, device_id, employee_id, site_id, type, at, gps (lat, lng, accuracy), distance_m, source (`phone` / `kiosk` / `override` / `correction` / `auto`), job_id, flags[], replaced_by |
| AttendanceDay | employee, day, worked/break/travel minutes, late/early minutes, overtime, policy_version, status, verified_by |
| Correction / OvertimeDecision | requested_by, decisions[] (level, actor, decision, note, at) |
| LeaveType / LeaveAllotment / LeaveRequest | rules; allotment per year; request: type, from, to, part, hours, status, decisions[] |
| ActivityEntry / ActivityDay / Task | job, activity, hours, status |
| Policy / PolicyVersion | name, scope (site / type / department / agency), rules (JSON), effective_from, published_by |
| PayrollRun / PayrollLine | period, status (`draft` / `locked` / `exported`), totals; line per employee |
| Alert | kind, subject employee/device, score, reasons[] (human-readable), evidence refs, status, reviewed_by |
| Notification | user_id, kind, payload, read_at |
| AuditEvent | actor, action, object type/id, before/after (diff), ip, device, prev_hash, hash |
| OutboxEvent | topic, payload, attempts, next_attempt_at, done_at |
| IdempotencyRecord | key, principal, request hash, response, expires_at |
| Export | requested_by, report, filters, format, file path (encrypted), row_count, expires_at |

---

## 8. Security programme

### 8.1 Mobile: OWASP MASVS v2 → controls → MASTG verification

**Status:** ✅ done today · 🔜 planned (the day number is in brackets) · ⚠️ known gap.

**MASVS-STORAGE**

- **STORAGE-1** Sensitive data stored securely
  - ✅ Tokens in Keychain/Keystore (`flutter_secure_storage`).
  - 🔜 Session tokens, same store (D9).
  - 🔜 Connected database encrypted with SQLCipher, key in Keychain/Keystore (D21).
  - **How we check it:** MASTG storage tests. On a rooted/jailbroken test device, inspect the app sandbox: no token, password or embedding in plain files, prefs or logs. Search the APK/IPA with `jadx` and `strings`.
- **STORAGE-2** No leakage
  - ✅ Android backup off.
  - ⚠️ iOS backup exclusion not done; fixed on D21.
  - 🔜 Screenshot blocking on sensitive screens, no attendance data in logs (D21).
  - **How we check it:** `idevicebackup2` backup and search; `adb logcat` while using the app; MobSF.

**MASVS-CRYPTO**

- **CRYPTO-1** Strong, current cryptography
  - 🔜 Server: argon2id, AES-256-GCM, SHA-256 token hashes.
  - Phone: platform keystores only, no hand-written cryptography.
  - **How we check it:** mobsfscan / MobSF crypto rules; code review checklist.
- **CRYPTO-2** Key management
  - ✅ Master key in a file outside the database; per-purpose, per-tenant keys derived with HKDF; AES-256-GCM with the row bound as associated data (`app/core/crypto.py`, D5). Used first for two-factor secrets; face templates reuse it (D10).
  - ⚠️ Key rotation and an external KMS are not built (V1); a lost key file means people re-enrol their authenticator apps.
  - Keys are never in the repository; gitleaks guards that.
  - **How we check it:** gitleaks in CI; review of key rotation.

**MASVS-AUTH**

- **AUTH-1** Secure authentication
  - ✅ Device pairing.
  - ✅ Password + rotating sessions (D3); TOTP two-factor with replay protection, lockout that a correct password can't reset, recovery codes; required for Admin L1/L2 (D5).
  - **How we check it:** API tests (refresh-reuse revokes the family, lockout, logout invalidates); MASTG auth tests with a proxy.
- **AUTH-2** Local auth done safely
  - 🔜 Biometric / PIN unlock only unlocks a stored session, bound to the Keystore/Keychain (D9).
  - **How we check it:** MASTG local-auth tests with Frida/objection: bypassing the prompt gives no token.
- **AUTH-3** Step-up for sensitive actions
  - ✅ Mechanism done (D5): `require(permission, step_up=True)` demands a code in the last 10 minutes; role grants and removals use it.
  - 🔜 Approvals, payroll and erase adopt it on their days (D14, D19, D24).
  - **How we check it:** API tests.

**MASVS-NETWORK**

- **NETWORK-1** Secure traffic
  - ✅ HTTPS only (except loopback).
  - 🔜 Android `network_security_config` without cleartext; iOS ATS on (D21).
  - **How we check it:** MobSF manifest/plist checks; mitmproxy shows no plain HTTP.
- **NETWORK-2** Pinning
  - ✅ The dev build trusts only the dev CA.
  - 🔜 Production pins the server's SPKI (2 pins, rotation plan) (D21).
  - **How we check it:** MASTG pinning test: mitmproxy with a user CA fails; `objection … android sslpinning disable` must be needed to intercept.

**MASVS-PLATFORM**

- **PLATFORM-1** IPC safe
  - 🔜 No exported Android components except the launcher; no custom URL schemes in the MVP (D21).
  - **How we check it:** `apktool d` and a manifest review; MobSF.
- **PLATFORM-2** WebViews safe
  - ✅ No WebView. The OSM map is tiles only.
  - **How we check it:** MobSF.
- **PLATFORM-3** UI safe
  - 🔜 Sensitive screens hidden in the app switcher; no personal data in notifications on the lock screen (D21).
  - **How we check it:** Manual MASTG UI test.

**MASVS-CODE**

- **CODE-1** Up-to-date platform
  - Android minSdk 26, iOS 15.5.
  - 🔜 The server refuses app versions below `minimum_app_version` (D2).
  - **How we check it:** CI; API test.
- **CODE-2** Update mechanism
  - 🔜 `GET /v1/meta/version` drives forced updates (D9).
  - **How we check it:** Widget test.
- **CODE-3** No vulnerable components
  - ✅ (from Day 1) OSV-Scanner, pip-audit, Dependabot.
  - **How we check it:** CI jobs.
- **CODE-4** Input validated
  - ✅ Strict server models.
  - 🔜 The phone validates QR / job codes and server payloads (D9, D17).
  - **How we check it:** Schemathesis and ZAP nightly; Dart unit tests.

**MASVS-RESILIENCE**

- **RESILIENCE-1** Platform integrity
  - ✅ Jailbreak/emulator check.
  - 🔜 The signal is sent with each punch; the server flags the punch (D21).
  - 🔜 Play Integrity / App Attest (V1).
  - **How we check it:** MASTG resilience tests on a rooted device: the punch is flagged.
- **RESILIENCE-2** Anti-tampering
  - 🔜 Release builds signed in CI from secrets; signature checked at runtime (V1).
  - **How we check it:** Repackage with `apktool b` + re-sign: the app refuses or the server flags it.
- **RESILIENCE-3** Anti-static analysis
  - 🔜 `--obfuscate --split-debug-info` (already in CI builds); no secrets in the binary.
  - **How we check it:** `jadx`, `strings`, `blutter` / `reFlutter` review.
- **RESILIENCE-4** Anti-dynamic analysis
  - 🔜 Debugger / Frida detection as a *signal* (flag, not crash) (D21).
  - **How we check it:** Frida attach: the punch is flagged.

**MASVS-PRIVACY**

- **PRIVACY-1** Minimise access
  - Location only while punching; camera only at capture.
  - 🔜 No background location in the MVP.
  - **How we check it:** Permission review; MobSF.
- **PRIVACY-2** No unnecessary identification
  - 🔜 Embeddings, not photos; selfies are evidence with a retention limit (D10, D24).
  - **How we check it:** Data-flow review; API tests.
- **PRIVACY-3** Transparency
  - 🔜 Consent screens for face and location, a privacy notice, and a "what we store" screen (D10, D24).
  - **How we check it:** Manual test against the notice.
- **PRIVACY-4** User control
  - 🔜 Withdraw consent, request export/erase (D24).
  - **How we check it:** API + e2e tests.

### 8.2 Server: OWASP API Security Top 10 (2023)

| Risk | Control | Test |
|---|---|---|
| API1 Broken object level authorization | Scoped repositories, 404 outside scope | `tests/authz/test_matrix.py`: every role × every endpoint × in/out-of-scope object |
| API2 Broken authentication | argon2id, lockout, rotating refresh, MFA, hashed tokens | Auth tests; Schemathesis |
| API3 Broken object property level authorization | `extra="forbid"` requests, per-role response models | Property tests per role |
| API4 Unrestricted resource consumption | Body limit, batch ≤ 500, pagination max 200, rate limits, export quotas | Load tests (D23), Schemathesis |
| API5 Broken function level authorization | Every route declares a permission; startup refuses missing ones | Route-coverage test |
| API6 Unrestricted access to sensitive flows | Rate limits on login, pairing, OTP, exports; kiosk override raises an alert | API tests |
| API7 SSRF | The server makes no outbound calls except webhooks: https only, no private IP ranges, no redirects | Unit tests on the URL validator |
| API8 Security misconfiguration | Docs off, security headers, CORS closed (open only to the web admin origin in V1), TLS 1.2+ | ZAP nightly |
| API9 Improper inventory management | Committed `docs/openapi.json`, CI drift check, legacy paths removed on D11 | CI |
| API10 Unsafe consumption of APIs | Validate every inbound webhook / SSO response (V1) | Contract tests |

### 8.3 Attendance-specific threats (STRIDE)

| Threat | Example | Control |
|---|---|---|
| Spoofing | Photo, video or mask in front of the camera | Liveness challenge (exists); passive liveness (V2); the kiosk 1:N runner-up margin; alert on low-margin matches |
| Spoofing | Buddy punching with a friend's phone | Device bound to one user; a face match is required; alert when one device punches for many people |
| Spoofing | Fake GPS app | Android `isMock` / iOS `isSimulatedBySoftware` flags; accuracy limit; server distance re-check; impossible-travel alert |
| Tampering | Phone clock moved | Existing clock checks + server clock-skew flag |
| Tampering | Admin edits attendance quietly | Every change is a new audited record; hash-chained audit; segregation of duties |
| Repudiation | "I never approved that" | Audit event with actor, device, IP and time; step-up MFA on approvals |
| Information disclosure | Kiosk screen shows other people's data | Kiosk responses carry the minimum fields; no leave reasons at the gate (existing rule) |
| Information disclosure | Stolen server disk | Encrypted templates and exports; Postgres on an encrypted volume; backups encrypted |
| Denial of service | Flood of punch uploads | Rate limits per device, batch caps, body limit |
| Elevation of privilege | Manager gives themselves admin | Rank rule, no self-assignment, audit + alert |

### 8.4 When each security test runs

| When | What | Where |
|---|---|---|
| Every commit (local) | `tool/check_demo_isolation.sh`, `dart analyze lib`, `pytest -q`, `gitleaks git --pre-commit --staged` | Your Mac |
| Every pull request | Demo isolation, Flutter tests, backend tests, Bandit, pip-audit, e2e, gitleaks, OSV, CodeQL (Python + Actions), mobsfscan | `ci.yml`, `security.yml` |
| Nightly | Schemathesis fuzzing, OWASP ZAP API scan, MobSF on the release APK | `security.yml` (scheduled) |
| Weekly | Dependabot pull requests (pub, pip, actions) | `dependabot.yml` |
| Each release candidate | Manual MASTG pass ([8.5](#85-manual-mastg-pass-run-it-yourself)), authz matrix review, threat model update | You, Day 22 + every release |
| Before real employee data | An independent penetration test of the app and the API | External |

### 8.5 Manual MASTG pass (run it yourself)

**One-time tools:**

```bash
brew install apktool jadx mitmproxy libimobiledevice
python3 -m pip install --user pipx && python3 -m pipx ensurepath
pipx install frida-tools
pipx install objection
```

**1. Build the release APK you will test (obfuscated, like CI):**

```bash
flutter build apk --release --flavor connected -t lib/main_connected.dart \
  --obfuscate --split-debug-info=build/symbols/connected \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
APK=build/app/outputs/flutter-apk/app-connected-release.apk
```

**2. Static checks (STORAGE, CODE, PLATFORM, RESILIENCE-3):**

```bash
apktool d -f "$APK" -o /tmp/tp-apk
grep -nE 'debuggable|allowBackup|exported|usesCleartextTraffic|networkSecurityConfig' /tmp/tp-apk/AndroidManifest.xml
jadx -d /tmp/tp-jadx "$APK"
grep -rniE 'BEGIN (EC |RSA )?PRIVATE KEY|api[_-]?key|secret|password' /tmp/tp-jadx /tmp/tp-apk | head
strings -n 8 /tmp/tp-apk/lib/arm64-v8a/libapp.so | grep -iE 'https?://|token|secret' | head
```

Expected:
- Not debuggable, `allowBackup=false`.
- Only the launcher activity is exported.
- No cleartext traffic, no keys.
- The only URL is the one passed with `API_BASE_URL`.

**3. Network (NETWORK-1/2):**

1. Start `mitmweb --listen-port 8080`.
2. Set the phone's Wi-Fi proxy to your Mac on port 8080 and install the mitmproxy CA on the phone.
3. Open the app and punch.

Expected: the app's requests **fail**, because it does not trust the user CA. Then:

```bash
objection -g com.example.trust_punch.connected explore     # rooted test device or emulator
# inside objection:
android sslpinning disable
```

Only after this can traffic be read, and the server must still refuse a replayed or edited punch (idempotency + validation).

**4. Storage (STORAGE-1/2), on a rooted emulator:**

```bash
adb shell
su
ls -R /data/data/com.example.trust_punch.connected
```

Look for tokens, passwords or embeddings in `shared_prefs`, `files` and `databases`.

For iOS backups (the known gap until D21):

```bash
idevicebackup2 backup --full /tmp/tp-ios-backup
grep -rl "attendance" /tmp/tp-ios-backup | head
```

**5. Logs (STORAGE-2):**

```bash
adb logcat | grep -iE 'trust|punch|token|employee'
```

Expected: no attendance data, no tokens.

**6. Resilience (RESILIENCE-1/4):**

```bash
frida-ps -Uai
frida -U -f com.example.trust_punch.connected
```

Punch on a rooted device or with Frida attached. Expected: the punch is saved and **flagged** on the server (`rooted_device`, `instrumented`).

**7. Record results** in `docs/security/mastg-results-YYYY-MM-DD.md`, one row per MASVS control with these columns: test, result, evidence, fix ticket.

### 8.6 Privacy and compliance

- **Lawful basis and notice.**
  - Face and location data are biometric and location personal data (UAE PDPL Federal Decree-Law 45/2021, GDPR art. 9, India DPDP 2023).
  - Collect them only with an explicit, recorded consent, or with the employer's documented legal basis, plus a written notice shown in the app.
- **Minimise.**
  - Embeddings, not photos.
  - Evidence selfies are kept for a set period (default 90 days) and then deleted by the worker process.
  - Location is captured at punch time only.
- **Retention defaults** (adjustable per tenant):

  | Data | Kept for |
  |---|---|
  | Punches and attendance days | 7 years (payroll records) |
  | Selfies | 90 days |
  | Face templates | Until the person leaves + 30 days, or until consent is withdrawn |
  | Audit events | 7 years |
  | Request logs | 30 days |

- **Rights.** Export and erase per employee (D24). Erasure keeps anonymised payroll totals where the law requires them.
- **Real data.** Before using real employee data, get a DPIA (data protection impact assessment) signed off by the company.

---

## 9. CI/CD with GitHub Actions

Files (already written, not yet committed):

| File | What it does |
|---|---|
| `.github/workflows/ci.yml` | On every push / pull request:<br>• **demo isolation**<br>• **Flutter** (`dart analyze lib`, `flutter test`)<br>• **backend** (`pytest`, Bandit, pip-audit)<br>• **e2e** (starts the server on loopback, pairs, runs `test/real_server_test.dart`)<br>On `main` only: **Android builds** of both flavours (obfuscated) as artifacts |
| `.github/workflows/security.yml` | On every pull request: gitleaks (full history), OSV-Scanner (pub + pip), CodeQL (Python + Actions), mobsfscan (native Android/iOS code) → Security tab.<br>Nightly and manual: **Schemathesis** + **OWASP ZAP** against the API, **MobSF** on the release APK, reports as artifacts |
| `.github/dependabot.yml` | Weekly update pull requests for actions, pub and pip |
| `tool/check_demo_isolation.sh` | Fails if anything but the connected entry imports `lib/src/connected/` |

**Hardening already in the workflows:**

- Every action is pinned to a full commit SHA (tag in a comment).
- Default `permissions: contents: read`; write only where SARIF upload needs `security-events: write`.
- `persist-credentials: false` on checkout.
- `step-security/harden-runner` audits outbound traffic.
- Tool versions are pinned (Bandit 1.9.4, pip-audit 2.10.1, mobsfscan 1.2.0, Schemathesis 4.34.4).
- Pairing codes and tokens are masked in logs.

**Not yet verified:** these workflows have not run yet. Expect to fix small things on the first run (Day 1).

**Release pipeline (Day 25):**

- On a `v*` tag: build signed Android release APK/AAB.
  - The keystore comes from repository secrets: `ANDROID_KEYSTORE_BASE64`, `ANDROID_KEYSTORE_PASSWORD`, `ANDROID_KEY_ALIAS`, `ANDROID_KEY_PASSWORD`.
- Attach build provenance with `actions/attest-build-provenance`.
- Upload the symbols as a private artifact.
- Build the server Docker image, scan it with Trivy, and push it to GHCR.
- iOS signing in CI is V1: it needs an Apple Developer account and an App Store Connect API key.

---

## 10. Daily task plan

### How each day runs

Start of every day (from the project root):

```bash
git switch main && git pull --ff-only
git switch -c day-NN-topic            # the branch name is given for each day
cd backend && .venv/bin/pip-sync requirements-dev.txt && cd ..   # .venv = the lock, exactly
flutter pub get
```

Before every commit:

```bash
bash tool/check_demo_isolation.sh
dart analyze lib
flutter test
(cd backend && .venv/bin/ruff check . && .venv/bin/pytest -q)   # ruff from Day 2
gitleaks git --pre-commit --staged -v                            # after `git add`
```

End of every day:

```bash
git push -u origin day-NN-topic
gh pr create --fill --base main
gh pr checks --watch
gh pr merge --squash --delete-branch
git switch main && git pull --ff-only
```

**Rules:**
- Stage files by name (as each day shows), never `git add -A`.
- Check `git status` and `git diff --staged` before committing.
- If a day overruns, it carries over; don't merge red CI.

---

### Day 0 — Baseline (today's work, committed safely)

**What is done:** connected flavour, pairing, punch upload and server checks (see [section 2](#2-where-we-start-day-0)), plus this plan and the CI files. Everything is still uncommitted on `main`.

**Commands:**

```bash
cd ~/Developer/work/trust_punch
git switch -c day-00-baseline            # takes the uncommitted work with it, off main

# 1. Make sure the secret files are ignored (each line must print a .gitignore rule)
git check-ignore -v backend/certs/server-key.pem backend/certs/dev-ca-key.pem \
  backend/data/trustpunch.db backend/.venv
brew install gitleaks

# 2. Keep FVM's local SDK links out of git
printf '\n# FVM: local SDK links, never committed\n.fvm/\n' >> .gitignore

# 3. Commit in reviewable pieces; scan exactly what is staged before each commit
#    (gitleaks must say "no leaks found"; if not, `git restore --staged <file>` and fix)
git add .gitignore
gitleaks git --pre-commit --staged -v
git commit -m "chore: ignore local FVM SDK links"

git add backend/
git diff --staged --stat                 # no certs/, data/ or .venv/ in the list
gitleaks git --pre-commit --staged -v
git commit -m "feat(server): local FastAPI server with pairing, punch upload and server-side checks"

git add lib/ test/ pubspec.yaml pubspec.lock analysis_options.yaml \
        android/ ios/ macos/ linux/ windows/
gitleaks git --pre-commit --staged -v
git commit -m "feat(app): connected flavour that pairs with the server and uploads punches; demo unchanged"

git add prototype/
gitleaks git --pre-commit --staged -v
git commit -m "docs: clickable HTML prototype of the worker app"

chmod +x tool/check_demo_isolation.sh
git add tool/ .github/ docs/ CLAUDE.md
gitleaks git --pre-commit --staged -v
git commit -m "ci: CI and security workflows, Dependabot, demo isolation check; platform plan"

gitleaks git -v                          # whole history, the same scan CI runs

git push -u origin day-00-baseline
gh pr create --fill --base main --title "Baseline: connected app, local server, CI"
```

**Conclusion:** current work is on a branch, reviewed, pushed, with a pull request open. `main` gets it only after Day 1's CI is green.

---

### Week 1 — Foundation and safety net

### Day 1 — CI green, Flutter version settled, repository protected

**Build**
- **Pick one Flutter version:**
  - Either keep 3.44.2 (as today; `sqlite3` stays pinned at 3.5.2),
  - or move to 3.47.9 (what `.fvm` says; then `sqlite3` can be unpinned). Update `FLUTTER_VERSION` in both workflows, and CLAUDE.md, to match.
- Fix whatever the first CI run reports. Likely: Linux-only test differences, or Bandit findings (fix, or `# nosec <id>` with a reason).
- Turn on GitHub security features and branch protection.

**Commands**

```bash
git switch day-00-baseline
gh run list --limit 5
gh run view --log-failed                 # read failures, fix, commit, push again

# Option B only (move to 3.47.9):
brew install fvm && fvm use 3.47.9 --force
fvm flutter --version
# then edit FLUTTER_VERSION in .github/workflows/ci.yml + security.yml

# GitHub security features (public repo: free)
gh api -X PUT repos/naseer-vc-learner/trust_punch/vulnerability-alerts
gh api -X PUT repos/naseer-vc-learner/trust_punch/automated-security-fixes
gh api -X PATCH repos/naseer-vc-learner/trust_punch --input - <<'JSON'
{"security_and_analysis":{"secret_scanning":{"status":"enabled"},
 "secret_scanning_push_protection":{"status":"enabled"}}}
JSON

# Branch protection on main (after the first green run, so the check names exist)
gh api -X PUT repos/naseer-vc-learner/trust_punch/branches/main/protection --input - <<'JSON'
{
  "required_status_checks": {"strict": true, "contexts": [
    "Demo app stays offline", "Flutter analyze + test", "Backend lint + test + audit",
    "Phone code against a real server", "Secret scan (gitleaks, full history)",
    "Vulnerable dependencies (OSV)"]},
  "enforce_admins": false,
  "required_pull_request_reviews": null,
  "restrictions": null,
  "required_linear_history": true,
  "allow_force_pushes": false,
  "allow_deletions": false
}
JSON
```

**Conclusion:**
- CI and Security workflows green.
- Flutter version decided and identical locally and in CI.
- Push protection and Dependabot on; `main` protected.

```bash
git add .github/workflows/ci.yml .github/workflows/security.yml CLAUDE.md   # plus any fixed files
git commit -m "ci: green first run; pin Flutter <version>"
git push
gh pr checks --watch && gh pr merge --squash --delete-branch
git switch main && git pull --ff-only
```

### Day 2 — Server skeleton: config, layers, migrations, `/v1`

**Built** (written and verified; you run the commands below):
- **Layout** ([4.3](#43-server-layout-target)):
  - `app/core/`: settings, database and migrations, RFC 9457 errors, request ids, security headers, JSON access log.
  - `app/modules/{health,devices,attendance}/`: router → service → repo, with `deps.py` for "who is calling".
- **Migrations (Alembic):**
  - `0001` recreates the Day-0 schema with "create if missing", so your existing `data/trustpunch.db` upgrades in place with no `stamp` step.
  - `0002` adds `tenants` plus `tenant_id` on every table; existing rows go to the default tenant.
  - The server migrates at start-up; the CLI migrates before every command.
- **Routes:**
  - Every route is under `/v1`.
  - The old paths still answer for today's app, hidden from the API description, until Day 11.
  - New: `GET /v1/health/ready` and `GET /v1/meta/version` (`TRUSTPUNCH_MIN_APP_VERSION`).
- **Tests:** 51 in total, the 30 existing unchanged plus 21 new for `/v1`, errors, headers, request ids, migrations of an old database, and the layer rules.
- **CI:** ruff, mypy, and an OpenAPI drift check against `docs/openapi.json`.
- **Dependencies:**
  - Added only what Day 2 uses: `sqlalchemy==2.1.9`, `alembic==1.20.1`, `pydantic-settings==2.16.3`; dev: `ruff==0.17.6`, `mypy==2.4.1`.
  - The others arrive on the day they are needed: `argon2-cffi` (Day 3), `pyotp` (Day 5), `openpyxl` (Day 18), `psycopg` (Day 25).
  - Logging uses the standard library, not structlog: one dependency less.
- **Queries:** existing ones stay on sqlite3 for now. Each module moves to SQLAlchemy when its day rebuilds it.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git switch -c day-02-server-skeleton           # the uncommitted Day-2 files come along
cd backend
cp data/trustpunch.db data/trustpunch.db.bak-day02 2>/dev/null || true   # backup first
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements.txt requirements.in
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-dev.txt requirements-dev.in
.venv/bin/pip-sync requirements-dev.txt
.venv/bin/ruff check --fix . && .venv/bin/ruff format .
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # 51 passed
.venv/bin/python -m app.cli migrate                            # your real database: 0001 → 0002
.venv/bin/alembic current                                      # 0002 (head)
.venv/bin/python scripts/export_openapi.py > ../docs/openapi.json
cd ..
```

**Conclusion:**
- The server is layered with enforced boundaries.
- Migrations own the schema, and existing data is kept.
- Every route is under `/v1` while today's app keeps working.
- There are readiness and version endpoints.
- Errors are RFC 9457 with request ids.
- Logs never hold personal data.
- CI checks lint, types, the layer rules and API drift.

```bash
git add backend/app backend/migrations backend/alembic.ini backend/pyproject.toml backend/README.md \
        backend/requirements.in backend/requirements.txt backend/requirements-dev.in backend/requirements-dev.txt \
        backend/scripts backend/tests docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md .github/workflows/ci.yml
git status --short                                             # review: nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(server): layered modules, Alembic migrations, /v1 routes, RFC 9457 errors, readiness, API drift check"
git push -u origin day-02-server-skeleton
gh pr create --fill --base main
gh pr checks --watch
gh pr merge --squash --delete-branch
git switch main && git pull --ff-only
```

### Day 3 — Users, passwords, sessions

**Built** (written and verified; you run the commands below):
- **Tables:** `users` and `sessions` (migration `0003`), written with **SQLAlchemy Core** (`models.py` per module), so they run unchanged on PostgreSQL. `tests/test_models_match_migrations.py` fails if a model and its migration drift apart.
- **Passwords:**
  - argon2id (64 MiB, 3 passes), re-hashed at login when the parameters change.
  - Policy per NIST 800-63B: 12–128 characters, no well-known passwords, no repeated characters or simple sequences (including 1234567890123…), no username.
- **Tokens:**
  - Opaque, with `tp_at_` (access, 15 min) and `tp_rt_` (refresh, 30 days) prefixes, stored as SHA-256 only.
  - Refresh rotates the token atomically. A spent refresh token presented again revokes the whole session family (`reuse_detected`).
- **Lockout:**
  - 5 wrong passwords lock the account for 15 min; the database itself decides, so simultaneous guesses can't slip under the limit.
  - 20 failures per client address per 15 min gives a 429.
  - Unknown users, wrong passwords and locked accounts get the same answer at the same cost (no username probing).
- **Endpoints:** `POST /v1/auth/login`, `/v1/auth/refresh`, `/v1/auth/logout` (`?everywhere=true`), `GET /v1/me`, `POST /v1/me/password`. Changing the password needs the current one and signs out every other session.
- **CLI:**
  - `create-admin` asks for the password twice and never takes it as an argument.
  - `disable-user` / `enable-user` cut a person off immediately.
- **Separation:** device tokens and user tokens can't be swapped.
- **Shared pieces:** sortable UUIDv7 ids (`core/ids.py`) and a reusable failure limiter (`core/ratelimit.py`).
- **Tests:** 97 (46 new).

**Commands**

```bash
cd ~/Developer/work/trust_punch/backend
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements.txt requirements.in
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-dev.txt requirements-dev.in
.venv/bin/pip-sync requirements-dev.txt
.venv/bin/ruff check --fix . && .venv/bin/ruff format .
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # 97 passed
cp data/trustpunch.db data/trustpunch.db.bak-day03 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # 0003 (head)
.venv/bin/python -m app.cli create-admin --username admin --display-name "Site Admin"
.venv/bin/python scripts/export_openapi.py > ../docs/openapi.json
cd ..
```

Try it against your running server (`scripts/run-dev.sh` in another terminal):

```bash
B=https://$(ipconfig getifaddr en0):8443; CA=backend/certs/dev-ca.pem
read -rs -p "admin password: " PW; echo
# printf is a shell builtin: the password never appears in the process list
printf '{"username":"admin","password":"%s"}' "$PW" \
  | curl -s --cacert $CA $B/v1/auth/login -H 'content-type: application/json' --data @- \
  | python3 -m json.tool | head -5
unset PW
```

**Conclusion:**
- People can sign in.
- Sessions are short, rotate, and can be revoked everywhere.
- Copied refresh tokens are detected.
- Guessing is slowed and locked out.
- Passwords and tokens are never stored in a usable form.

```bash
git add backend/app backend/migrations backend/tests backend/requirements.in backend/requirements.txt \
        backend/requirements-dev.txt backend/README.md docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(auth): accounts with argon2id, rotating refresh tokens with reuse detection, lockout, password change"
git push -u origin day-03-auth
gh pr create --fill --base main
gh pr checks --watch
gh pr merge --squash --delete-branch
git switch main && git pull --ff-only
```

### Day 4 — RBAC engine and the permission matrix as code

**Built** (written and verified; you run the commands below):
- **`app/rbac/`**: pure rules, no database and no HTTP.
  - `permissions.py` holds the eight roles with ranks, where each can be assigned, and the [5.3](#53-permission-matrix) matrix as data.
  - `policy.py` holds the decision: `allows(actor, permission, object)`, `reach()` for filtering lists, and `rank_over()` for "only ranks below your own".
  - Cell meanings: `T` = whole tenant, `O` = own records, the role's home letter (R/S/M/F) = what the role is assigned to.
- **`app/modules/roles/`**: the `role_assignments` table (migration `0004`), grant and revoke, and `require("permission")`.
  - No permission at all: 403.
  - Has the permission, but the object is out of scope (or another tenant's): **404**, the same as a missing object (OWASP API1).
- **No escalation:**
  - Grant or remove only roles ranked below your own highest role that reaches the target scope.
  - Never your own roles.
  - Each role only at its scope types (supervisor → team, site admin → site, …).
  - The last Admin L1 can't be removed.
- **Deny by default** (`app/core/access.py`):
  - Every route declares `public`, `device`, `self` or `perm:<code>`, and the app refuses to start otherwise.
  - **Finding fixed today:** FastAPI 0.165 keeps included routers as wrappers, so a naive check saw *zero* routes and "passed". The walk now follows the wrappers, and the app also refuses to start if it can't see any routes, so a future FastAPI change can't make the check pass silently.
- **Endpoints:**
  - `GET /v1/me` now includes roles and permission codes, for the app's UI.
  - `GET /v1/roles` returns the role catalogue.
  - `GET|POST /v1/users/{id}/roles` and `DELETE /v1/users/{id}/roles/{assignment}`.
- **CLI:** `create-admin` now grants `admin_l1`; `grant-role` (operator, no rank rule) and `roles <username>`.
- **Tests:** 1093 in total, including all 488 matrix cells checked against four objects each (inside scope, elsewhere, own record, other tenant), the role HTTP rules, and the route-access walk.
- **Limits until Day 6/7:**
  - ~~Region, site and team ids are not checked against real org records yet.~~ Fixed on Day 6.
  - ~~A region grant doesn't yet reach the sites inside it.~~ Fixed on Day 6.
  - ~~People don't have sites or teams yet, so managers reach users only tenant-wide.~~ Fixed on Day 7.

**Commands**

```bash
cd ~/Developer/work/trust_punch/backend
.venv/bin/ruff check --fix . && .venv/bin/ruff format .
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # 1093 passed
cp data/trustpunch.db data/trustpunch.db.bak-day04 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # 0004 (head)
.venv/bin/python -m app.cli grant-role admin admin_l1          # your Day-3 admin account
.venv/bin/python -m app.cli roles admin
.venv/bin/python scripts/export_openapi.py > ../docs/openapi.json
cd ..
```

**Conclusion:**
- Every route says who may call it, or the server won't start.
- The permission matrix is executable and proven cell by cell.
- Objects outside your scope look exactly like missing ones.
- Nobody can raise their own or anyone's privileges to their own level.

```bash
git add backend/app backend/migrations backend/tests backend/README.md docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(rbac): eight roles with scopes, executable permission matrix, deny-by-default routes, no-escalation role grants"
git push -u origin day-04-rbac
gh pr create --fill --base main
gh pr checks --watch
gh pr merge --squash --delete-branch
git switch main && git pull --ff-only
```

### Day 5 — Two-factor authentication, the audit log, session list; week 1 review

**Built** (written and verified; you run the commands below):
- **Two-factor (TOTP, RFC 6238)** in `app/modules/mfa/`:
  - 6 digits, 30-second steps, works with any authenticator app. The current step and one either side are accepted, and **a step is never accepted twice**, so a seen or logged code can't be replayed.
  - 5 wrong codes in a row lock two-factor checks for 15 minutes. **A correct password does not reset that counter**, otherwise someone who knows the password gets five guesses per sign-in, forever.
  - 10 single-use recovery codes, shown once, stored only as keyed hashes (HMAC; a copy of the database can't be brute-forced).
- **Who must use it:** Admin L1 and L2 (`MFA_REQUIRED_ROLES`). Until they have enrolled, their session is **limited**: it can reach the enrolment endpoints and nothing else (`403` with `code: "mfa_setup_required"`). Gaining such a role later limits an already signed-in session immediately. Everyone else can opt in.
- **Sign-in with a code:** a correct password returns `mfaRequired` + a 5-minute, single-use `mfaToken` (5 tries); `POST /v1/auth/mfa/verify` trades it plus a code for tokens.
- **Step-up:** `require(permission, step_up=True)`. A person with two-factor on must have confirmed the session with a code in the last 10 minutes (`403`, `code: "mfa_step_up_required"`, then `POST /v1/auth/mfa/step-up`). Role grants and removals use it. A refresh carries the confirmation forward instead of renewing it.
- **Encrypted secrets** (`app/core/crypto.py`): AES-256-GCM, keys derived with HKDF from a master key in `data/master.key` (owner-only, created on first use; set `TRUSTPUNCH_MASTER_KEY_FILE` to keep it elsewhere). The row's id is bound into the ciphertext, so a stolen secret can't be moved to another account.
- **Audit log** (`app/modules/audit/`):
  - Append-only: the database itself refuses UPDATE and DELETE (SQLite triggers now; revoked privileges on PostgreSQL).
  - Each event stores the previous event's hash; `GET /v1/audit-events/verify` (and `app.cli audit-verify`) recomputes the whole chain and compares it with the stored head.
  - Written in the **same transaction** as the change it records.
  - Records who, what, object, address, user agent, request id. **Never secrets:** keys containing `password`, `token` or `secret` are refused, and a failed sign-in with an unknown username doesn't keep what was typed.
  - Concurrent writers queue on the tenant's head row, so the chain can't fork (tested with 4 threads).
  - Honest limit: it exposes edits, removals and truncation. Someone who can write the database and rewrites the whole chain *and* the head leaves no trace, so copy `app.cli audit-head` somewhere they can't reach.
  - Events so far: sign-ins and failures (with reason), two-factor enrolment/use/lockout, refresh-token reuse, sign-out, password changes, account creation/disable, role grants/removals, session revocation.
- **Sessions:** `GET /v1/me/sessions` (one entry per sign-in: where, when, whether it passed a code) and `DELETE /v1/me/sessions/{id}`. Someone else's sign-in looks like it doesn't exist.
- **Reading the log:** `GET /v1/audit-events` (newest first, `limit`, `cursor`, `action`, `actorUserId`, `objectId`). Until events carry a site a site admin gets an empty list; since Day 6 they do (see Day 6).
- **Operator commands:** `mfa-setup <user>` (enrol at the terminal; recorded as the operator's action), `mfa-reset <user>` (lost phone *and* recovery codes; signs them out everywhere), `audit-verify`, `audit-head`.
- **New dependencies:** `pyotp==2.12.2`, `cryptography==50.0.2`.
- **Tests:** 1186 (93 new). I also broke the code on purpose in 9 ways (no replay protection, password resetting the lockout, no step-up, no limited session, challenge reuse, unchecked hashes, unchecked head, secrets allowed in the log, revoking anyone's session) and every one is caught.

**Your admin account:** after this day your Day-3 admin (Admin L1) is in the limited state until it has two-factor. Step 1 of the commands below does that.

**Commands**

```bash
cd ~/Developer/work/trust_punch/backend
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements.txt requirements.in
.venv/bin/pip-compile --generate-hashes --allow-unsafe --strip-extras --output-file=requirements-dev.txt requirements-dev.in
.venv/bin/pip-sync requirements-dev.txt
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1186 passed
cp data/trustpunch.db data/trustpunch.db.bak-day05 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0005 (head)

# 1. Two-factor for your admin: type the printed key into an authenticator app
#    (1Password, Google Authenticator, Authy...), then the code it shows
.venv/bin/python -m app.cli mfa-setup admin
ls -l data/master.key                                          # expect: -rw-------
#    BACK UP data/master.key somewhere safe (password manager). Lose it and
#    everyone re-enrols their authenticator app. Never commit it (data/ is ignored).

# 2. Keep a copy of the audit head somewhere the server's machine can't change
.venv/bin/python -m app.cli audit-verify && .venv/bin/python -m app.cli audit-head

.venv/bin/python scripts/export_openapi.py > ../docs/openapi.json
cd ..
```

**Conclusion:**
- Admins use two-factor, and a code can't be replayed or guessed around.
- Sensitive actions need a fresh code.
- Every security-relevant action lands in a log that shows tampering.
- People can see and end their own sign-ins.

```bash
git add backend/app backend/migrations backend/tests backend/README.md backend/requirements.in \
        backend/requirements.txt backend/requirements-dev.txt docs/openapi.json \
        docs/CONNECTED_PLATFORM_PLAN.md docs/progress/
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(security): TOTP two-factor with step-up, encrypted secrets, hash-chained append-only audit log, session list"
git push -u origin day-05-mfa-audit
gh pr create --fill --base main
gh pr checks --watch
```

**Then, once the pull request is merged: the week-1 review.** The slow scans (API fuzzing, OWASP ZAP, MobSF on the APK) normally run at night; run them now and read what they say.

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only

gh workflow run Security --ref main
sleep 10 && gh run watch "$(gh run list --workflow Security --limit 1 --json databaseId --jq '.[0].databaseId')"
RUN=$(gh run list --workflow Security --limit 1 --json databaseId --jq '.[0].databaseId')
gh run download "$RUN" --name api-dast-reports --dir /tmp/tp-dast && open /tmp/tp-dast
gh run download "$RUN" --name mobsf-report --dir /tmp/tp-mobsf && open /tmp/tp-mobsf
```

Read the ZAP report (`zap-report.html`), the Schemathesis output and the MobSF score, and note anything new in `docs/progress/`. **Known limit:** the nightly API scan signs in with a *device* token only, so it exercises the pairing and punch routes but gets "401" on every person-facing route. Giving it a signed-in admin (with a code) is planned for Day 23.

Then start Day 6: `git switch -c day-06-org`.


---

### Week 2 — The server owns the roster

### Day 6 — Org: tenant, regions, sites, geofences, teams, projects, jobs

**Built** (written and verified; you run the commands below):
- **Company structure** (`app/modules/org/`): tenant settings, **regions, sites, geofences, teams, departments**. Hierarchy: company › region › site › team.
  - `GET|PATCH /v1/tenant` (name, locale, time zone), `/v1/regions`, `/v1/sites`, `/v1/sites/{id}/geofences`, `/v1/teams`, `/v1/departments`: list, create, read, change, remove.
  - **Geofences:** radius 20–1000 m; `max_accuracy_m` 5–100, default 30 (as in the app); latitude/longitude range-checked, NaN and Infinity refused.
  - **Sites and projects are archived, never deleted**, so history keeps pointing at something. Regions and teams can be deleted only when nothing uses them (no role granted there).
  - **Who can do what is by scope**: a site admin lists, reads and changes only their site; a region admin everything in their region; company-wide actions (new region, new department, a site with no region, moving a site out of its region) need a company-wide role. Out of scope looks like "not found" (404); no permission is 403.
  - **Reading follows team membership, writing does not**: a team manager can read their team's site, geofences and projects, but not change them.
  - Names and codes are tidied (whitespace, case) and checked on the way in (`core/schemas.py`); a stale edit is refused with `409 version_conflict` when the caller sends the `version` they read.
- **Projects and jobs** (`app/modules/jobs/`): a project can run at several sites (or none = company-wide); jobs inside it have a code, optional cost code and a **QR value** (`TPJ-` + 12 characters) that is unique and never changes. Project and job codes are unique company-wide and fixed once made. `/v1/projects`, `/v1/projects/{id}/sites`, `/v1/projects/{id}/jobs`.
- **Devices through the API** (`app/modules/devices/`): `POST /v1/pair-codes` (optionally for a site), `GET /v1/devices` (only those in your scope), `POST /v1/devices/{id}/block` and `/unblock`. The code is shown once and **never written to the audit log**. A device paired with a site code is tied to that site. The unversioned `/devices/pair` the app uses today still works. The CLI got `pair-code --site-id`.
- **Roles now check real places:** granting a role at a site, region or team that doesn't exist is refused; a region role reaches the sites inside the region (this was the Day-4 gap).
- **Audit events carry a site**, so a site admin can read events for their own site (`GET /v1/audit-events`); region admins see events for sites in their region. `site_id` is part of an event's hash **only when set**, so every event written before today keeps its hash and the chain still verifies (tested on a Day-5 database).
- **Lists** are paged by a keyset cursor (`limit` up to 200, `nextCursor`), not offsets, so rows aren't skipped or repeated while others are added.
- **Database (migration 0006):** the old `sites` table (places phones reported, used by the punch checks) is renamed `reported_sites`; Day 11 retires it. New tables: regions, sites, geofences, teams, departments, projects, project_sites, jobs; new columns on tenants, devices, pair_codes, audit_events. Forward-only, like the others.
- **Dependency:** `tzdata==2026.6` (time-zone names are checked against it; the lock files already include it).
- **Tests:** 1358 (172 new): org 61, tenant 5, jobs 25, device admin 29, migration and hash compatibility 6, cursors and field types 43, route gating 2, plus the updated older tests. I also broke the code on purpose in 6 ways (a manager changing a device without permission, no version check, a site admin seeing every site, another company's device reachable, an archived project taking jobs, a pair code not logged at its site) and every one is caught. One of them was first missed (the route's own tenant check hid a missing check in the service); a test now covers the service directly.
- **Checked end to end:** the phone's real-server test passes against this server; the OpenAPI file and both lock files match what CI regenerates.

**Honest limits**
- Geofences are circles only; nothing checks a punch against them yet (Day 11, when punches take the roster from the server).
- People don't belong to sites or teams yet (Day 7), so a team's manager still reads users company-wide only.
- The old `reported_sites` table stays until Day 11.
- No `Idempotency-Key` on the new `POST`s yet: a repeated create returns `409` (duplicate name or code) rather than the first answer.

**Commands**

```bash
cd ~/Developer/work/trust_punch/backend
git branch --show-current                                      # expect: day-06-org
.venv/bin/pip-sync requirements-dev.txt                        # lock files already updated (tzdata)
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1358 passed
cp data/trustpunch.db data/trustpunch.db.bak-day06 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0006 (head)
.venv/bin/python -m app.cli audit-verify                       # the Day-5 chain must still verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

**Conclusion:**
- The company's structure lives on the server, and each role can read and change only its own part.
- Phones are paired and blocked through the API, for a site, with the code never logged.
- Admins at a site see the audit trail of their site, and the chain from before today still verifies.

```bash
git add backend/app backend/migrations backend/tests backend/README.md backend/requirements.in \
        backend/requirements.txt backend/requirements-dev.txt docs/openapi.json \
        docs/CONNECTED_PLATFORM_PLAN.md docs/progress/
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(org): tenant, regions, sites with geofences, teams, departments, projects and jobs; device admin API; site-scoped audit events"
git push -u origin day-06-org
gh pr create --fill --base main
gh pr checks --watch
```

**Then, once all checks are green:**

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Only after it says MERGED: `git switch -c day-07-employees`.

---

### Day 7 — Employees, users, role assignment, contractor agencies

**Built** (written and verified; you run the commands below):
- **Employees** (`app/modules/employees/`): `/v1/employees` (list with filters and search, create, change), `deactivate` / `reactivate`, and `/v1/employees/{id}/assignments` (project + role + optional job, one per project, as the app's `Worker.assignments`).
  - An employee is `employee` or `contractor` (fixed once made, like the code). Where they work is a **home site** and optionally a **team** of that site; naming a team alone moves them to the team's site, moving the site drops a team that works elsewhere. Someone with no site is company-wide.
  - **Who sees whom:** a site admin the people at their site, a region admin the region's, a team manager their team, a person only themselves. Out of reach looks like "not found".
  - **Nobody changes their own record:** changes are judged on where the person works, never on "it's me", so staff can't move or promote themselves.
  - A **leaver** (`deactivate`) keeps the record, gets a leaving day, and the linked account is switched off at once. Reactivating does not switch the account back on. You can't deactivate yourself or the last Admin L1.
  - Teams and departments that still have people can't be deleted (409).
- **Contractor agencies** (`app/modules/agencies/`): `/v1/agencies` with a **headcount cap** on active contractors, and `/v1/agencies/{id}/documents` (licence, insurance, contract, certificate, other; title, reference, expiry day). `GET /v1/agency-documents?withinDays=30` lists what is expired or running out.
  - Adding, reactivating or moving a contractor over the cap is refused (`409 headcount_cap_reached`); the cap can't be set below the number already active. The agency's row is locked before counting, so two people adding at once can't both take the last place.
  - A document runs out at the end of its expiry day (`valid` / `expiring` within 30 days / `expired` / `no_expiry`). The server reports this; it does not stop a contractor working.
  - Anyone whose `users.read` reaches a place can read agencies (a site admin has to pick one); changing them is for company-wide roles.
- **Accounts** (`/v1/users`): list, create, change, `disable`, `enable`. An account sits where its employee sits; one with no employee is company-wide. Making one for an employee needs the right over that employee.
  - **First password:** the creator chooses it, so the person **must change it before doing anything else**: every other call answers `403 password_change_required` until `POST /v1/me/password`. (The server doesn't send invitations yet.)
  - Disabling ends every session at once; you can't disable yourself or the last Admin L1.
  - `GET /v1/users/{id}/roles` now follows the person's place (a Day-4 limit).
- **`PATCH /v1/me`:** the person's own phone number and nothing else; `GET /v1/me` now shows `phone`, `employeeId` and `passwordChangeRequired`. The number never goes into the audit log.
- **Audit:** every change carries the person's site, so site admins read the trail for their own people.
- **Database (migration 0007):** agencies, agency_documents, employees, employee_assignments; users gain `phone` and `must_change_password` (0 for everyone existing, so nobody is locked out by the upgrade).
- **Small things:** `core/svc.py` (shared service helpers), phone and day field types, `roles.is_last_admin`.
- **Tests:** 1464 (106 new): agencies 28, employees 52, accounts and `/me` 24, migration 2, plus the route-gating list. I also broke the code on purpose in 12 ways (cap off, cap lowered below headcount, a document expiring a day early, a site admin seeing everyone, people editing their own record, moving people to any site, a leaver keeping their account, deactivating yourself, no forced password change, disabling the last admin, the user list showing everyone, a team alone not moving the site). 11 were caught at once; one was hidden by the last-admin rule, so there is now a test with two admins. All 12 are caught.
- **Checked end to end:** the phone's real-server test passes; the OpenAPI copy and both lock files match what CI regenerates (no new packages).

**Honest limits**
- **No photo yet:** `PATCH /v1/me` takes the phone only. A photo needs file storage; it comes with face enrolment (Day 10).
- **Agency documents are metadata only;** the file itself is V1. Expiry is judged on the server's UTC date, not each site's.
- **Accounts have no invitation flow:** whoever makes one hands over the first password. Email or SMS invitations are V1.
- **Role grants stay when someone leaves.** The account is disabled, so they do nothing; remove the roles too if the account is ever re-enabled.
- **Accounts made before today** (your admin) are not linked to an employee, so only company-wide roles reach them.
- The headcount cap is serialised by a row lock; it is tested one request at a time, not with parallel requests. PostgreSQL (later) uses a true row lock.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git switch -c day-07-employees                                 # the work is uncommitted on main; it comes with you
cd backend
git branch --show-current                                      # expect: day-07-employees
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1464 passed
cp data/trustpunch.db data/trustpunch.db.bak-day07 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0007 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

**Conclusion:**
- People, contractors and their accounts are managed on the server, each role seeing and changing only its own.
- Contractor agencies are capped, and lapsing documents are visible before they matter.
- Leavers lose access at once; new accounts must be made the person's own before use.

```bash
git add backend/app backend/migrations backend/tests backend/README.md docs/openapi.json \
        docs/CONNECTED_PLATFORM_PLAN.md docs/progress/
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(people): employees and contractors with assignments, agencies with headcount cap and document expiry, accounts with forced first-password change, own phone"
git push -u origin day-07-employees
gh pr create --fill --base main
gh pr checks --watch
```

**Then, only when every required check shows pass** (the backend job and "Phone code against a real server" are the slow ones):

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Then start Day 8 only after it says MERGED.

---

### Day 8 — Shifts, assignments, weekly offs, holidays

**Built** (written and verified; you run the commands below):
- **Shift templates** (`app/modules/shifts/`): `/v1/shifts`. A shift starts at a time of day and lasts 30 minutes to 24 hours, so a **night shift is just a long one** (22:00 + 8 h ends 06:00 next morning, shown as `overnight`). Grace 0–120 min, break 0–240 min, and the weekdays it normally runs (ISO 1 = Monday). A template belongs to one site or to the whole company.
  - Archived, never deleted. **Once anyone is rostered, its times, grace and break are fixed** (history can't shift under people); name and days can still change.
- **Rostering** (`/v1/shift-assignments`): one person on one shift on one day at a site. Refused: a day in the past, an inactive person, an archived shift or site, a shift that belongs to another site, the same shift twice, and **any overlap, including a night shift running into the next morning**. Removing a shift that has already started is refused: it is record.
  - **Bulk** (`POST /v1/shift-assignments:bulk`): many people × a range, one transaction, at most 5,000 person-days and 93 days. Only on the shift's weekdays; **skips weekly offs, holidays, people already on it and overlaps, and says how many of each**. One audit event, not thousands. `includeOffDays` rosters people on weekly offs and holidays anyway.
  - **Answering:** the person accepts or declines (with a reason) until the shift starts; changing their mind is allowed; only they can answer their own shift.
- **Weekly offs and holidays** (`/v1/weekly-offs`, `/v1/holidays`): a weekly-off rule is for the company, a site or a team, from a day to a day (or open-ended); a holiday is for the company or a site, one per day per place.
- **Schedule** (`GET /v1/employees/{id}/schedule?from=&to=`): for each day the shifts, whether it is a weekly off, and any holiday (company-wide or at their home site), up to 93 days.
- **Who may do what:**
  - Reading follows `shifts.read`: a site admin sees their site's shifts and rosters, a team manager their team's people, a person their own days.
  - Making templates, weekly offs and holidays needs `shifts.manage` at that site; company-wide ones need a company-wide role.
  - Rostering needs `shifts.assign` over **both** the site worked at and the person, so a site admin can't roster someone from another site (a company or region role does that).
  - Out of reach looks like "not found" (or "no such site" when naming one).
- **Housekeeping:** a team that a weekly-off rule names can't be deleted; "today" for all the past/started checks is the site's own date (its time zone).
- **Database (migration 0008):** `shift_templates`, `shift_assignments`, `weekly_offs`, `holidays`. Nothing existing changes.
- **Tests:** 1545 (81 new): templates and rostering and answering 43, bulk/listing/schedule/weekly offs/holidays 36, migration 2, plus the route-gating list. I also broke the code on purpose in 17 ways (overlaps allowed, a night shift ending at its start, times changing under people, rostering in the past, inactive people rostered, a shift fitting any site, bulk ignoring weekly offs, bulk ignoring holidays, no size limit, removing past shifts, answering a started shift, ignoring a rule's dates, a team rule hitting everyone, another site's holiday applying, anyone answering any shift, rostering needing only the site, everyone seeing every shift) and every one is caught.
- **Checked end to end:** the phone's real-server test passes; the OpenAPI copy and both lock files match what CI regenerates (no new packages).

**Honest limits**
- **Supervisor ("F*") nuance not built:** a supervisor rosters their team like a team manager does, rather than only "moving crew between slots of their own shift". They still can't create shifts.
- **A leaver's future shifts stay** until someone removes them (deactivating a person doesn't clear their roster); nobody inactive can be rostered.
- **Weekly offs and holidays follow the person's home site,** not the site of one particular shift.
- **Editing or deleting a weekly-off rule or holiday changes how past days read** (there is no history of rules yet; the policy engine on Day 12 will freeze what it needs).
- **No notifications** when someone is rostered (Day 20), and no rotating patterns, half days or swaps (V1). Overnight shifts exist on the server; the phone app still refuses them.
- **Company-wide template names** are checked in code, not by the database, so two simultaneous requests could both pass.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-08-scheduling (already created here)
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1545 passed
cp data/trustpunch.db data/trustpunch.db.bak-day08 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0008 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

**Conclusion:**
- Schedules exist on the server: shifts (night ones included), rosters made one by one or in bulk, weekly offs and holidays.
- People answer their own shifts; managers see only their own part.
- Overlaps, past days and hand-overs between sites are refused.

```bash
git add backend/app backend/migrations backend/tests backend/README.md docs/openapi.json \
        docs/CONNECTED_PLATFORM_PLAN.md docs/progress/
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(scheduling): shift templates incl. overnight, rostering one or in bulk with overlap checks, accept/decline, weekly offs, holidays, schedule view"
git push -u origin day-08-scheduling
gh pr create --fill --base main
gh pr checks --watch
```

**Then, only when every required check shows pass** (the backend job and "Phone code against a real server" are the slow ones):

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Start Day 9 only after it says MERGED.

---

### Day 9 — Connected app: sign-in, session, roster sync, role-adaptive home

**Built** (written and verified; you run the commands below and try it on the phone):

*Server*
- **`GET /v1/sync/roster`** (`app/modules/sync/`): one snapshot of what the signed-in person may see: places with their zones, teams, people (name, code, type, place; **never phone numbers**), shifts, weekly offs, holidays, projects with jobs and QR values, plus **their own** shifts (7 days back, 6 weeks ahead), assignments and employee record. Each part follows the permission that governs it, so a phone never holds more than the API would show that person. A person who can't list things still gets their own site and zone, team, shift times, calendars and project.
  - **ETag** is a fingerprint of the content, not of the moment it was made; `If-None-Match` gets `304 Not Modified` with no body (weak marks and lists understood). Each person has their own tag.
- **`POST /v1/devices/{id}/bind`** and `/unbind` (migration 0009: `devices.bound_user_id`): make a phone one person's own phone. One person per phone at a time; needs the right over the phone and over the person; audited at the phone's site. (The app starts using it on Day 11.)

*Phone (connected app only; the demo is unchanged)*
- **Layout:** the four connected files moved into the plan's folders (`app/`, `core/api`, `core/session`, `sync/`, `data/`, `rbac/`, `features/`). `main.dart` gained one optional `home:` parameter and nothing else; `check_demo_isolation.sh` passes.
- **Sign-in:** username and password, then a code from the authenticator app for roles that use two-factor. The session (tokens and the last answer from `/me`) lives in the Keychain/Keystore next to the phone's own token.
  - **Renewal** happens just before the access token ends, **one at a time**: the server spends a refresh token on use and treats a second use as theft, so overlapping callers share one renewal (tested). A renewal the server refuses signs the person out; one that can't reach the server doesn't (offline is normal).
  - **Sign-out** deletes the tokens, the saved roster and the cached "who am I", and tells the server.
- **Roster sync:** the snapshot is kept in the connected app's **own database** (`connected.db`, one row, replaced whole, remembering whose it is, `secure_delete` on). It shows at once on start, refreshes every 5 minutes and on pull-down with the ETag, and keeps the saved copy (with an "offline" note) when the server can't be reached. Someone else's saved roster is never shown.
- **Role-adaptive home:** the highest role decides.
  - **Staff:** today's shift (accept / decline with an optional reason), weekly off and holiday chips, what is coming up (night shifts say "next day"), the projects they work on, and a Punch button into the existing punching screens; Profile tab with their phone number (the one thing they may edit) and Sign out.
  - **Supervisor / Manager / Admin:** a placeholder home showing the roster (places, people) and the way into punching; their real tools arrive on later days. No role yet: "No access yet".
- **Before the home:** a password someone else chose must be changed first; a role that must use two-factor but hasn't set it up is told so; an app older than the server's `minAppVersion` is stopped with "Update needed".
- **Tests:** backend 1584 (39 new); Flutter 268 (90 new: session 16, roster and sync 18, roles and version 8, screens 33, the HTTP calls 15) plus two real-server tests. I also broke the code on purpose in 19 ways (server: inactive people in the roster, an ETag that moves with the clock, a matching ETag never giving 304, a window too long, a person getting no place or calendars of their own, a phone rebound over someone, binding ignoring the phone's reach; phone: two overlapping renewals, sign-out keeping the tokens, offline renewal signing out, an expired session restored, no retry after renewal, someone else's roster shown, another site's holiday or weekly off, the lowest role getting the home, a backwards version check, the forced password change skipped) and every one is caught.
- **End to end:** `real_server_test` now also signs in against a real server, downloads the roster, checks the ETag, accepts a shift, changes the phone number, shows that a reused refresh token ends the session, and signs out. `backend/scripts/seed_e2e.py` makes the throwaway company it needs. It **takes the test password from the environment and never prints it** (an earlier version printed it, which CodeQL rightly flagged), and **refuses any database that already has accounts**; CI runs it with a masked random password.

**Honest limits**
- **Not tried on the iPhone by me.** Everything above is tested with widget tests, a loopback server and a real server, but the first run on the phone is yours (commands below).
- **Biometric / PIN unlock of an existing session is not built.** It needs a native plugin (`local_auth`) that would be linked into the demo app too, plus an iOS usage description. I left it for the mobile-hardening day (21), where it belongs with the other app-lock controls.
- **Two credentials coexist until Day 11:** the phone's own token (uploading punches, as before) and the person's session (roster). Punching still uses the local workers; the roster doesn't feed it yet.
- **Two-factor set-up is not in the app.** An admin who hasn't set it up is told to ask for it (`app.cli mfa-setup`); a full enrolment screen comes with the admin tools.
- **The roster is a whole snapshot,** not changes since a time (no `since`); fine for a site, to be revisited for very large companies. Managers' snapshots hold people and places, not other people's shifts (those are fetched on demand from Day 13).
- "Today" on the staff home is the phone's own date, not the site's time zone; the new screens are English only.
- Supervisor, manager and admin homes are placeholders by design.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-09-app-session (already created here)
flutter pub get                                                # no new packages
bash tool/check_demo_isolation.sh && dart analyze lib test && flutter test    # expect: 268 passed, 2 skipped
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1584 passed
cp data/trustpunch.db data/trustpunch.db.bak-day09 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0009 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

**Try it on the phone** (a throwaway database, so your real data isn't touched):

```bash
cd ~/Developer/work/trust_punch/backend
export TRUSTPUNCH_DB=/tmp/tp-phone.db
rm -f /tmp/tp-phone.db*                      # the seed script needs an empty database
export TRUSTPUNCH_TEST_PASSWORD='choose-a-password-12+-chars'   # yours to pick; the script never prints it
.venv/bin/python scripts/seed_e2e.py         # makes the company and the account e2e.staff
scripts/run-dev.sh                           # leave this running (second terminal)
# first terminal:
cd ~/Developer/work/trust_punch
pkill -f "dartvm.*run -d"; pkill -f "devicectl device process launch"
flutter run -d 00008101-00042D461105001E --flavor connected -t lib/main_connected.dart \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
```

Sign in as `e2e.staff` with the password you chose. You should see "Hi Asha", today's shift waiting for you, tomorrow's below it, the project "E2E Tower", and a Punch button that opens the old punching screens. Try accept and decline, turn the server off and pull down (the offline note appears), then sign out. Then check the demo still runs: `flutter run -d 00008101-00042D461105001E --flavor demo -t lib/main.dart`.

**Conclusion:**
- The connected app signs people in safely, keeps the session, and shows the home for their role.
- The roster is kept in sync (cheaply, when nothing changed) and works offline.
- The demo app is unchanged in behaviour.

```bash
git add lib test backend/app backend/migrations backend/tests backend/scripts backend/README.md \
        docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md docs/progress/ .github/workflows/ci.yml CLAUDE.md
git status --short                                             # nothing from data/ or certs/; the four old connected files show as moved
gitleaks git --pre-commit --staged -v
git commit -m "feat(app): sign-in with secure session and one-at-a-time renewal, roster sync with ETag into its own database, role-adaptive homes; server roster endpoint and device binding"
git push -u origin day-09-app-session
gh pr create --fill --base main
gh pr checks --watch
```

**Then, only when every required check shows pass** (the backend job, "Flutter analyze + test" and "Phone code against a real server" are the slow ones):

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Start Day 10 only after it says MERGED.

---

### Day 10 — Consent and face templates; week 2 review

**Built** (written and verified; you run the commands below and try it on the phone):

*Server* (`app/modules/privacy/`, migration 0010)
- **Consent records** for `face` and `location`: the wording and its version belong to the **server** (`notices.py`; `GET /v1/privacy/notices`), the phone sends back the version it showed, and a stale one is refused (`409 notice_changed`) so nobody agrees to words they did not read. Each record holds who agreed, when, on which phone, and whether the person did it themselves or someone helped them (`assisted`). One agreement per kind is in force; agreeing again replaces the old one (the old row is kept, marked replaced). Withdrawing is `POST …/consents/{id}/withdraw`.
- **Face templates** (`POST/GET/DELETE /v1/employees/{id}/face-templates`): the phone uploads the numbers (1–12 templates of 192 numbers each) after enrolling; **the photo never leaves the phone**. A template is accepted only with a face agreement in force (`409 consent_required`), replaces the person's earlier set, and is stored **sealed with AES-256-GCM**. The sealed text is bound to company, person and row, so it cannot be moved to another row or company. The numbers are never returned, never logged, and never put in the audit log (it records only the count).
- **Deleting:** withdrawing the face agreement deletes the templates **in the same transaction**; so does deactivating a leaver (`employees.deactivate` calls `privacy.end_all`, which also ends the location agreement); `DELETE …/face-templates` removes them on request (people with `face.delete`).
- **Who may do what:** `face.enroll` for upload, agreeing and reading status (Staff only for their own record, others within their scope); `face.delete` for the erase button. A staff member erases their own data by withdrawing (they do not hold `face.delete`). Out of scope is `404`, no permission is `403`.
- **Week-2 review: cross-company sweep** (`tests/test_cross_tenant.py`, OWASP API1): a second company with one of everything; every route that takes an id answers `404` for the other company's ids, the second company's tables are byte-for-byte unchanged afterwards, ids planted in request bodies are refused, and lists never show the other company. A completeness test walks every route (`route_access`) so a **new route without a case fails the test**.
- **Week-2 review: scans.** The nightly scans were failing for two reasons, both fixed here (below).

*Phone* (connected app only; the demo is unchanged)
- **Profile → Privacy:** for people who may enrol and have a record. Two cards, face and location. "Read and agree" opens the full wording; only "I agree" records anything ("Not now" sends nothing). If the wording changed while it was open, the person is told and reads it again; an agreement to older wording asks to read the new notice. "Enrol my face" appears only after agreeing and only where there is a camera: it opens the **existing** enrolment screen and uploads only the numbers. "Withdraw and delete" asks first and says what it deletes. No face number is ever shown on screen.

*Week-2 review fixes*
- **Fuzzing (Schemathesis) was failing** because the API description did not list refusals. Every operation now documents `400 401 403 404 409 422 429` (and `413` for bodies) as `application/problem+json` with a `Problem` schema that matches what the server sends. Running the real fuzzer locally afterwards found three more real faults, now fixed: a `405` listed only some of a path's methods in `Allow`; `true`/`false` was accepted where a number is expected, and a number where a date is expected (Python's lenient reading). Request models now refuse both. Three seeds × 60 examples are clean.
- **Secret scan (gitleaks, full history) was failing** on two placeholder Google API keys in the old Firebase files from before this repo had a history. They are not real; `.gitleaksignore` lists those two exact findings and nothing else. (Local gitleaks was already clean; the CI result is confirmed by running the Security workflow by hand after merging.)

*Tests:* backend **1655** (+1 expected failure that documents a known gap, below); Flutter **292** (3 skipped) plus 3 real-server tests. I also broke the code on purpose in **22 ways** (server: any wording accepted, an upload without an agreement, withdrawing keeping the face data, a leaver keeping it, an upload adding instead of replacing, sealed text not bound to its row, one key for all companies, wrong-sized or huge or all-zero templates, a replaced agreement still counting, inactive people agreeing, the phone not checked, an agreement recorded for someone else; phone: enrolling without agreeing, a made-up wording version, a changed wording not fetched, withdrawing not refreshing, an old message covering the button, withdrawing without asking, everyone seeing the section). 20 were caught at once; **two were missed** (one key for every company, huge numbers) and now have their own tests, which then catch them.

**Differences from the plan**
- **The company key is derived, not stored.** The plan said a per-company data key wrapped by the master key. I used the Day-5 `crypto.py`: one key per purpose and company derived from the master key file (HKDF). The effect is the same (a different key for every company, nothing key-like in the database) and there is no wrapped key to lose or rotate separately. `key_id` is recorded on every template so a new master key can be introduced later.
- `core/security.py` was not needed; `core/crypto.py` already exists.
- `GET …/face-templates` returns **metadata only** (count, angle, source, model); there is deliberately **no download of the numbers**. `read_template()` exists for the matching that comes later.

**Honest limits**
- **The notice wording is a draft.** It must be reviewed by a lawyer for the country you operate in before real people's faces are enrolled.
- **Not tried on the iPhone by me.** Tested with widget tests, a loopback server and a real server; the first real run is yours (commands below).
- **The phone's local enrolment is unchanged** (the workers on the phone still enrol and match locally until Day 11 feeds punching from the roster). Enrolling from Profile uploads the numbers; it does not yet replace the local copy. Nothing on the server matches faces yet.
- **Legacy punch routes are not company-aware** (`/punches/batch`, `/workers/{id}/open-session`). Harmless with one company; with two, a phone of one could ask about the other's worker ids. A strict `xfail` test records it and turns into a failure the day it is fixed (Day 11 removes those routes).
- **Nightly API fuzzing runs with a phone token,** so most operations answer `401` and are only checked for that. Fuzzing as a signed-in admin (it needs a seeded account with two-factor set up) is planned for Day 23.
- Face data for staff who leave is deleted at once, but **backups of the database** keep it until they expire; the retention policy comes with the payroll/retention work.
- The new screens are English only.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-10-consent-templates
bash tool/check_demo_isolation.sh && dart analyze lib test && flutter test    # expect: 292 passed, 3 skipped
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1655 passed, 1 xfailed
cp data/trustpunch.db data/trustpunch.db.bak-day10 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0010 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

**Try it on the phone** (same throwaway company as Day 9):

```bash
cd ~/Developer/work/trust_punch/backend
export TRUSTPUNCH_DB=/tmp/tp-phone.db
rm -f /tmp/tp-phone.db*
export TRUSTPUNCH_TEST_PASSWORD='choose-a-password-12+-chars'
.venv/bin/python scripts/seed_e2e.py
scripts/run-dev.sh                           # leave running (second terminal)
# first terminal:
cd ~/Developer/work/trust_punch
pkill -f "dartvm.*run -d"; pkill -f "devicectl device process launch"
flutter run -d 00008101-00042D461105001E --flavor connected -t lib/main_connected.dart \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
```

Sign in as `e2e.staff`, open **Profile → Privacy**. "Read and agree" shows the notice; agree, then "Enrol my face" (the usual capture screen), and the card says how many templates are stored. "Withdraw and delete" asks first, then the card goes back to "Not set up". Nothing is stored on the server until you tap "I agree".

**Conclusion:**
- Face data is collected only after a recorded agreement to the exact wording, stored sealed, never shown or logged, and deleted on withdrawal, on leaving, or on request.
- The cross-company sweep and a completeness test make "another company's data" a failing test for every current and future route.
- The nightly scans' two failures are fixed at the cause.

```bash
git add .gitleaksignore backend/app backend/migrations backend/tests backend/scripts backend/README.md \
        lib test docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md docs/progress/ .github/workflows/ci.yml CLAUDE.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(privacy): consent records, sealed face templates, upload after enrolment, delete on withdrawal or leaving; cross-company sweep; documented refusals and stricter inputs"
git push -u origin day-10-consent-templates
gh pr create --fill --base main
gh pr checks --watch
```

**Then, only when every required check shows pass:**

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
gh workflow run Security --ref main     # confirms the nightly secret scan and fuzzing now pass
```

Start Day 11 only after it says MERGED.

---

### Week 3 — Attendance and the policy engine

### Day 11 — Punches v1: identity from the roster, offline ≥ 7 days

**Built** (written and verified; you run the commands below):

*Server* (`app/modules/attendance/`, migration 0011)
- **`POST /v1/punches:batch`** (replaces `/punches/batch`) and **`GET /v1/devices/me/open-session?workerId=…&day=…`** (replaces `/workers/{id}/open-session`). Both are for a paired phone and act **only inside that phone's company**: its roster, its sites, its punches. They are rebuilt on SQLAlchemy like the rest (the last data module on raw sqlite3).
- **Who and where come from the roster.** The punch's `employeeId` is matched to an employee code or id of the phone's company (ignoring case and spaces); the place is the phone's site id if the company has that site, otherwise the **nearest site zone the position falls in** (archived sites excluded). What is found is stored on the punch (`person_id`, `place_id`). A person or place the roster doesn't have is **kept and flagged** (`unknown_employee`, `unknown_site`), never lost; a leaver's punch is kept and flagged `inactive_employee`.
- **Device binding is enforced.** A phone bound to one person (Day 9) speaks only for them: its punches are theirs whatever they name, and a punch naming another employee is **refused** (`wrong_person`, not stored); an owner with no employee record is refused too (`no_employee_record`). An unbound gate phone may punch anyone on its company's roster. A punch id that already belongs to a different punch (or another company's) is `conflict`. Everything else stays "flag, never refuse".
- **New flags** from what the phone reports about itself, three optional fields of a punch: `rooted` → `rooted_device`, `mockLocation` → `mock_location`, `matchMargin` (gate phones: how far the best face was ahead of the runner-up) below 0.10 → `low_match_margin`. The existing checks (clock skew, future time, far from site, distance mismatch, site moved, out of order, other phone) are unchanged.
- **A week offline arrives once and in order.** A batch is any age, in any order, in any number of pieces (up to 500 each); every punch is stored once (a resend is a duplicate); and **each day is re-read whole after every batch**, so an `out_of_order` or `other_phone` flag caused only by a gap that a later piece filled in goes away. (This was a real bug the new shuffled-arrival test found: such flags used to stay for ever.)
- **Legacy routes are gone** (`/devices/pair`, `/devices/me`, `/punches/batch`, `/workers/…`, and the `/v1/punches/batch` spelling): they answer 404 (tested), and the legacy-routes `xfail` from Day 10 is retired with real cross-company tests. The nightly workflow's pairing call moved to `/v1`.
- **Stricter bodies:** `auto`, `corrected`, `clockSuspect`, `rooted`, `mockLocation` accept only real booleans.

*Phone* (connected app only)
- Calls `/v1/devices/pair`, `/v1/punches:batch` and `/v1/devices/me/open-session`.
- **Exponential back-off:** after a failed attempt the phone's own tries (the one-minute timer, a new punch) wait 30 s, then 1, 2, 4, 8, 16 min, then 30 min at most, until one gets through; "Send now" always tries. A phone that is not paired is never backed off. The panel says "trying again in …".
- **The queue** (the outbox in the phone's database) was already durable; it is now tested at **a week offline** (28 punches over 7 days with the server down: none lost, one sync sends all, once, in the order they happened) and **10,000 waiting punches** (50 batches of 200, each once).

*Tests:* backend **1696** (nothing expected to fail); Flutter **298** (3 skipped) plus 3 real-server tests (the real-server test now punches as the seeded roster person: no flags at the gate, `far_from_site` and friends 1 km away). I broke the code on purpose in **26** ways (identity from the owner's phone, wrong person accepted, unknown/left person or unknown site unflagged, another company's id treated as a duplicate, the phone's reports ignored, stale order flags, punches stored under the default company, open-session or corrections or people or sites crossing companies, archived sites matching, case-sensitive codes, first zone instead of nearest, margin boundary, rooted unflagged, an old path served again; phone: back-off never reset or never applied or unlimited, an unpaired phone backed off, the old upload path, open-session without the worker): 24 were caught at once; **two were missed** (another company's id counted as a resend, and another company's site zone placing a punch) and now have their own tests, which then catch them.

**Differences from the plan**
- **Open-session is `GET /v1/devices/me/open-session?workerId=`**, not `/v1/employees/{id}/open-session`: the phone still knows its own worker ids until punching reads the roster. It is device-authenticated and company-scoped.
- **`/v1/punches:batch` does not yet reject a punch from a bound phone for a site the person isn't assigned to,** nor look at shifts: that is the policy engine (Day 12–13).
- The three new flags work server-side now, but **the phone does not send `rooted`, `mockLocation` or `matchMargin` yet**: they need new columns on the shared punch table (which the demo app also uses). They come with the mobile hardening day (21). Until then those flags can only come from a modified phone.

**Honest limits**
- **Punching still uses the phone's own workers.** The server matches a punch to the roster by the worker's **Employee ID**, so enter the employee's code from the roster when enrolling a worker; otherwise the punch is stored and flagged `unknown_employee` (nothing is lost). Feeding the phone's workers from the roster is the Day 13+ app work.
- **Not tried on the iPhone by me.** Tested with a loopback fake server, a real server and 10,000 queued punches; the first run on the phone is yours.
- **Back-off has no random jitter,** so many phones coming back after one outage retry at the same moments; add jitter before a large fleet.
- **`reported_sites` is keyed by the phone's site id alone** (older table), so two companies using the same phone-made id would share the "site moved" hint. Harmless (it is a hint) and ids are UUIDs; fixed when that table is folded into the roster.
- The phone keeps only the last 35 days in memory; the outbox is in the database, so a longer outage still sends everything, but screens show only recent days.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-11-punches-v1
bash tool/check_demo_isolation.sh && dart analyze lib test && flutter test    # expect: 298 passed, 3 skipped
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1696 passed
cp data/trustpunch.db data/trustpunch.db.bak-day11 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0011 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

**Try it on the phone** (same throwaway company as Days 9–10). The seed's roster person is `E2E-E1` at "E2E Gate" (25.2048, 55.2708):

```bash
cd ~/Developer/work/trust_punch/backend
export TRUSTPUNCH_DB=/tmp/tp-phone.db
rm -f /tmp/tp-phone.db*
export TRUSTPUNCH_TEST_PASSWORD='choose-a-password-12+-chars'
.venv/bin/python scripts/seed_e2e.py
scripts/run-dev.sh                           # leave running (second terminal); note the pairing code it prints
# first terminal:
cd ~/Developer/work/trust_punch
pkill -f "dartvm.*run -d"; pkill -f "devicectl device process launch"
flutter run -d 00008101-00042D461105001E --flavor connected -t lib/main_connected.dart \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
```

In the app: pair the phone with the code, enrol a worker with Employee ID `E2E-E1`, punch in (it has to be near the gate, or use the supervisor's "type coordinates" for a location at 25.2048, 55.2708). Then on the Mac: `cd backend && TRUSTPUNCH_DB=/tmp/tp-phone.db .venv/bin/python -m app.cli report $(date +%F)` shows the punch with no flags. Turn the server off, punch twice, turn it on: the panel says "trying again in …" and then sends both once.

**Conclusion:**
- Staff can punch offline for a week and sync later with no duplicates and the order kept; the queue holds 10,000.
- Punches are tied to the company's own people and sites, and a one-person phone speaks only for that person.
- The first app's routes are gone (API9, improper inventory); a company can't see or collide with another's punches.

```bash
git add backend/app backend/migrations backend/tests backend/README.md lib test \
        docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md docs/progress/ .github/workflows/security.yml CLAUDE.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(attendance): v1 punch upload tied to the company's roster and bound phones, new flags, 7-day offline queue with back-off, legacy routes removed"
git push -u origin day-11-punches-v1
gh pr create --fill --base main
gh pr checks --watch
```

**Then, only when every required check shows pass:**

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Start Day 12 only after it says MERGED.

---

### Day 12 — Policy engine

**Built** (written and verified; you run the commands below):

*The maths* (`app/modules/policy/engine.py`, `lib/src/connected/policy/day_rules.dart`)
- `evaluate(day, rules)` is pure (no database, clock or time zone): punches, the shift, whether it is a weekly off or a holiday → status, worked / break / travel / late / early-leave / overtime / payable minutes and flags.
- **Written twice, tested once.** Python on the server, Dart in the connected app, both running the **51 shared cases** in `contracts/policy-cases/`. 13 of them are also played into the **demo app's own `AttendanceStore`**, which gives the same hours, breaks, travel, lateness, overtime and pay as the default rules. No demo file changed.
- **Rules** (all with defaults equal to the demo): grace, early-leave grace, overtime threshold (the normal day) and whether it needs approval, up to 5 break rules (unpaid "after X deduct Y", or paid breaks), rounding of the day's worked time, auto-absence, half day, "work on a day off is all overtime".
- Choices worth knowing: an unpaid break rule deducts only **what was not taken**, and never takes the day below the rule's threshold (so 6 h 05 never pays less than 6 h); several break rules don't add up, the biggest wins; a rostered shift's own grace wins over the rules' grace; with no shift nobody is late; on a day off nobody is "short" or "half day".

*Server* (`app/modules/policy/`, migration 0012)
- **One rule set per place:** the company, a region or a site. A person gets their home site's, else its region's, else the company's, else the built-in defaults.
- **Draft, then publish.** `PATCH` changes only the draft. Publishing makes a numbered version from **today (the site's own date) or later**, never before the version already published, and asks for a fresh two-factor code. **A published version can't be changed or deleted: the database itself refuses.**
- **Simulate** (`POST /v1/policies:simulate`): up to 31 past days and 5,000 person-days. It compares each day under the rules then in force with the rules you propose, lists the days that change (up to 500) and totals before and after. Days a more specific place's own rules decide are left alone and counted. It writes nothing.
- **`GET /v1/sync/config`:** today's rules for the signed-in person, the next ones if already published, their holidays; with an ETag.
- A region with rules can't be deleted. Creating, drafting and publishing are in the audit log.

*Tests:* backend **1820**; Flutter **363** (3 skipped) plus the real-server tests. I broke the code on purpose in **30** ways (break threshold and cap, rounding, grace, approval cap, publishing backwards or from a stale draft, wrong precedence, other companies' rules, writing outside one's site or region, no step-up, simulate ignoring overrides, declined shifts, clock offset or replaced punches; the same in the Dart maths): 26 were caught at once. **Three misses were real gaps** (no case sat exactly on a paid-break threshold, in either language, and the replaced-punch test gave the same total either way) and now have tests that catch them; the fourth is covered by a second version check further down.

**Differences from the plan**
- **`late_after` is gone** from the example rule set (it could only ever say "shift start + grace"), and `auto_absence.no_punch_by: "shift_start+120"` is `auto_absence.after_minutes: 120`: numbers, not little expressions to parse.
- **Added** `early_leave_grace_minutes` and `off_day_work_is_overtime`.
- **`/v1/sync/config` has no "app settings"** yet (there are none), and no kiosk login until Day 16.
- **The phone doesn't download the config yet.** No screen would use it before Day 13's staff dashboard; the endpoint and the Dart maths are ready for it.

**Honest limits**
- **Nothing is judged and stored yet.** Day results (with the policy version) are Day 13's `attendance_days`; today the engine runs in simulate only. Until then, changing a weekly off or holiday still changes how past days read.
- **A night shift is split at midnight** in simulate: punches are grouped by their own calendar day, so a night worker shows a missing check-out. *(Fixed on Day 13: a punch belongs to the day its session started.)*
- **No overtime approvals on the server yet,** so simulate's "payable" leaves out overtime wherever approval is required.
- **A rule set can't be removed** once published, only replaced: a site that should follow the company again has to publish the same rules.
- Simulate uses each person's **current** home site and team, not where they were then.
- Anyone who has not turned two-factor on is not asked for a code to publish (admins must have it, so in practice every publisher is).

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-12-policy-engine
bash tool/check_demo_isolation.sh && dart analyze lib test && flutter test    # expect: 363 passed, 3 skipped
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1820 passed
cp data/trustpunch.db data/trustpunch.db.bak-day12 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0012 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
cd ..
```

There is nothing new to try on the iPhone today (no screen changed).

**Conclusion:** attendance rules are data, versioned, tried on real past days before publishing, and proven identical on phone and server.

```bash
git add backend/app backend/migrations backend/tests backend/README.md contracts lib/src/connected/policy \
        test/policy_cases_test.dart docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md docs/progress/ CLAUDE.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(policy): versioned rule engine with simulate, shared golden cases for phone and server"
git push -u origin day-12-policy-engine
gh pr create --base main --title "feat(policy): versioned rule engine with simulate, shared golden cases for phone and server" \
  --body "Day 12: attendance rules as versioned data, the same day maths on server and phone, draft/publish/simulate and /v1/sync/config. See docs/CONNECTED_PLATFORM_PLAN.md."
gh pr checks --watch
```

**Then, only when every required check shows pass:**

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Start Day 13 only after it says MERGED.

---

### Day 13 — Timesheets, live board, exception queue

**Built** (written and verified; you run the commands below):

*Night shifts first, because everything else depends on them* (`app/core/sessions.py`, `policy/sessions.py`)
- **A punch belongs to the day its session started.** A night worker who checks in at 22:00 and out at 06:00 worked one shift, on the first day. A session ends at a check-out the person made; the phone's own automatic check-outs (moving place) do not end it; more than **12 hours with no punch** means the session was abandoned and the next punch starts a new one.
- The same rule now decides what is "out of order" on upload and what `open-session` answers, so the morning check-out of a night shift is no longer flagged, while a check-out with nothing open, or one 26 hours after the check-in, still is.
- Simulate (Day 12) uses it too, which removes Day 12's "night shifts are split at midnight" limit.

*The job list and the worker* (`app/modules/outbox/`, `app/worker.py`, migration 0013)
- **Jobs are written in the same transaction as the change that needs them** (a punch stored, a rule published), so a crash can't lose one and a change can't commit without one. Punches of the same person that arrive before the worker runs share one job.
- `python -m app.worker` claims due jobs, runs them, deletes them. A job that fails comes back after **30 s, 1, 2, 4... minutes (an hour at most)** and is **given up after 8 tries** (and counted). Only the *kind* of error is stored, never its message (it could name a person). A worker that dies holding a job loses it after 10 minutes. Several workers are safe. `--once` does what is due and exits; `--interval` sets the pause (default 5 s); SIGTERM stops it cleanly.
- Every pass also does housekeeping: queues the company for each new day (so a rostered day nobody punched on becomes *absent* instead of having no record), catches up after the worker was down (up to 31 days), and re-works days still moving (someone working, or a shift not started) every 5 minutes so hours keep counting and "pending" turns into "absent" at the right time.

*Computed days* (`app/modules/timesheets/`)
- **`attendance_days`:** one row per person per day: status, worked / payable / overtime / late / early-leave / break-deducted minutes, first in and last out, how many punches, whether they are working or on break now, where, the day's flags, **which rule set and version judged it**, and who verified it. It is a result, rebuilt from punches + roster + rules, and rebuilt whenever one of them changes: a punch or correction arriving (a correction is an upload that names the punch it replaces), a rule published for today, or `python -m app.cli recompute-days FROM TO`.
- `GET /v1/attendance/days?from&to` (at most 93 days; filters `employeeId`, `siteId`, `status`, `verified`, `withExceptions`; newest first, paged). `attendance.read`: a worker sees their own, a team lead their team's, a site admin their site's.
- `GET /v1/attendance/live` (`attendance.live`, optional `siteId`, at most 2,000 people): on the clock, on break, finished, expected and not in, absent, and a session still running from last evening.
- `GET /v1/attendance/exceptions` (`attendance.verify`): **finished** days with something worth a look and nobody has verified: no check-out, an automatic check-out, a suspect clock, absent, or any finding the server put on a punch (far from the place, another phone, rooted phone, faked location, close face match...). Late, early leave, overtime and short days are facts about a day, not problems with it, so they are not in the queue.
- `POST /v1/attendance/days/{id}/verify` (`{version, note?}`): only a finished day, once, **never your own** (403 `self_verification`), a stale version is refused. **A verified day that is later worked out to a different result is reopened** (verification removed, `reopenedAt` set, audit event), so a verification never vouches for numbers that have moved.
- A row is **filed under the person's site and team as they were when it was last worked out**; reach is checked on that. All four routes are in the cross-company sweep and the permission matrix.

*Phone (connected app only; the demo is unchanged)*
- **Worker home:** "My last 7 days" (status, hours, late) from the server, with a retry when offline.
- **Supervisor, manager and admin homes:** a **Today** tab (counts and the people under each heading, pull to refresh) and a **To check** tab (each day with its reasons in plain words, "Mark as checked" with an optional note). Each tab appears only if the person's permissions include it (`attendance.live`, `attendance.verify`); the server decides every request anyway.

*Tests:* backend **1886**; Flutter **387** (4 skipped) plus the real-server tests, which now include a worker reading their own days produced by the worker process and being refused the board, the queue and verifying. I broke the code on purpose in **26** ways (session gap boundary, automatic check-outs ending a session, carry-over, reopening, self-verification, team and own-record filters, retry back-off, the 8-try limit, error text kept, publish not queuing, upload not queuing, verifying a running day, yesterday on the board, empty days written, nothing flagged, widening a job a worker already holds; on the phone: both tabs' permission checks, stale version, list not updated, conflict not reloading, notes untrimmed, wrong week, wrong dates, wrong minutes): **4 were missed at first** (a site move after midnight, yesterday's finished day on the board, a running job being widened, and the client's date order) and now have tests that catch them.

**Differences from the plan**
- **No "recomputed on every correction" code of its own:** a correction already reaches the server as a punch that replaces another, so it takes the punch's path.
- **The phone doesn't download `/v1/sync/config` yet** (as Day 12 said it would): the staff dashboard shows what the *server* worked out, so it needs no rules on the phone. The Dart rule maths is still unused by a screen.
- **The staff dashboard is the last 7 days, not "recent punches"**; punch photos and times per day come with the reports on Day 18.
- The queue also lists **absent** days (the plan said flags and missing punches).

**Honest limits**
- **Nothing updates unless the worker runs.** The server takes punches without it, but days, the board and the queue stop moving. Start `python -m app.worker` next to the server (the README says how).
- **Days lag a few seconds** behind a punch (the worker's pause), up to 5 minutes for running hours.
- **A shift that runs more than 12 hours with no punch in between is treated as abandoned** (the long gap splits it). Fine for a gap between check-in and a first break punch; not for a 14-hour stretch with nothing in it.
- **Changing a roster, weekly off or holiday does not requeue days that are already over.** Today's and running days refresh within 5 minutes; for older ones run `recompute-days`.
- **Moving a person to another site doesn't rewrite the days already filed**; their old site's managers keep seeing those days.
- **Overtime approval is Day 14:** until then `payable` leaves out overtime wherever approval is required, as in simulate. *(Done in Day 14.)*
- **The new day's records are made on the company's clock:** a site in a time zone ahead of the company's gets its "not in yet" rows some hours late.
- A day's **verifier is shown as an id**, not a name, until the people list reaches the phone's day screens.
- **Manager L1 (region) can read the board but not verify**, as in the permission matrix since Day 4; their phone shows only the Today tab.
- The staff card needs the server (it is the server's reckoning); offline it says so and offers a retry.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-13-timesheets-live
bash tool/check_demo_isolation.sh && dart analyze lib test && flutter test    # expect: 387 passed, 4 skipped
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1886 passed
cp data/trustpunch.db data/trustpunch.db.bak-day13 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0013 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
.venv/bin/python -m app.worker --once                          # works out any days now; prints what it did
cd ..
```

To try it with the server running: start the worker in a second terminal (`cd backend && .venv/bin/python -m app.worker`), punch on the phone, and within a few seconds the day appears under "My last 7 days" for that worker and under **Today** for a supervisor.

**Conclusion:** every person's day is worked out on the server, with night shifts joined, the rule version recorded, and the live state and the days that need a look in front of the people who look after them; a verification never outlives a change.

```bash
git add backend/app backend/migrations backend/tests backend/README.md lib/src/connected test/ \
        docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md docs/progress/ CLAUDE.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(attendance): computed day records, live board, exception queue, outbox worker"
git push -u origin day-13-timesheets-live
gh pr create --base main --title "feat(attendance): computed day records, live board, exception queue, outbox worker" \
  --body "Day 13: night shifts joined into one session; attendance_days kept current by a background worker; live board, exception queue and verification; phone screens for them. See docs/CONNECTED_PLATFORM_PLAN.md."
gh pr checks --watch
```

**Then, only when every required check shows pass:**

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Start Day 14 only after it says MERGED.

---

### Day 14 — Corrections and overtime approvals (multi-level)

**Built** (written and verified; you run the commands below):

*Corrections: "I forgot to punch"* (`app/modules/corrections/`, migration 0014)
- **`POST /v1/corrections`** (`{employeeId?, day, type: checkIn|checkOut, time, placeId?, reason}`): for yourself, or, with `corrections.request_for`, for someone you look after (an admin or manager within their reach, a supervisor for their crew; anyone else's id looks missing). `time` is the clock at the place; the place defaults to the person's home site. The reason is 3–500 characters. Only a **missed check-in or check-out** can be corrected, not older than **31 days**, not in the future, for a person who is still on the roster, and **one open request per person, day and kind** (a second is a 409).
- **Two steps, then final.** A supervisor may **recommend** (once, with an optional note); a manager or admin **approves** or **rejects** (a rejection needs a reason, because the person is told why). **A recommendation is a step, not a gate:** a manager may approve a request nobody recommended. Every decision carries the version that was read, so a request that changed meanwhile is refused (409), and **a decision can't be undone** (`approved`/`rejected`; a request still waiting can be **withdrawn** by whoever filed it or the person it is for).
- **Nobody decides their own.** You can't recommend, approve or reject a request **about you** (403 `self_approval`), **one you filed** (403 `segregation_of_duties`), and you can't approve **one you recommended** (same code). Approving also needs a **fresh two-factor code** from anyone who has two-factor on (company and region admins must), asked for the same way as publishing a rule: 403 `mfa_step_up_required`, then `POST /v1/auth/mfa/step-up`.
- **Approving is only allowed if the day would still be valid.** The server applies the same in → (break) → out order check as the demo's `validDay`, **with a night shift's evening before counted**, so a 06:00 check-out fixes last night's check-in. If it would not fit, the answer is 422 "does not fit", **nothing is written and the request stays open**.
- **What approving does** (the demo's rules): a check-out **replaces the closing punch of the session its time falls in** (often an automatic one), a check-in replaces a later check-in that started the same session, otherwise the punch is simply added. The server makes the punch itself: marked `corrected`, **on no phone** (`device_id` empty, migration 0014 allows it), the old one set aside, the day's findings re-checked, and the person's days queued. **The worker then rebuilds the day** (the missing-check-out finding goes, the `corrected` flag appears).
- `GET /v1/corrections` (`attendance.read`; filters `status`, `employeeId`, `siteId`, `from`, `to`; newest first, paged): a worker sees their own, a team lead their team's. Out of reach is a 404, like everywhere else.
- Audited: `correction.requested|recommended|approved|rejected|withdrawn`.

*Overtime approval* (`app/modules/timesheets/`, migration 0014)
- `attendance_days` now says **`overtimeState`** (`none`, `pending`, `approved`, `rejected`) and **`overtimeApprovedMinutes`**. Overtime is `pending` only on a **finished** day, and only where the company's rules say overtime needs approval; elsewhere it is just paid (`none`).
- **`GET /v1/overtime`** (`overtime.approve`; `state` pending by default, `siteId`, paged): finished days waiting for a decision, in the caller's reach.
- **`POST /v1/overtime/{dayId}/approve`** (`{version, minutes?, note?}`): approves **1 up to that day's overtime** (all of it if `minutes` is left out). **`/reject`** turns it down. **Final** (also by the database: triggers refuse changing or deleting a decision), **never your own** (403 `self_approval`), stale version 409, and approving asks for the fresh code (rejecting does not, since it can't pay anyone).
- **The day is worked out again in the same request,** so what is payable is right at once: 10 h worked is 8 h payable while pending, 9 h after approving 60 minutes, 8 h after rejecting. The engine already knew `approved_overtime_minutes` from Day 12; Day 14 gives it the decision.
- Audited: `overtime.approved|rejected`. A verified day that overtime is decided on **stays verified** (`payable` is no longer one of the numbers a verification vouches for).

*Phone (connected app only; the demo is unchanged)*
- **Worker home:** "Missed a punch?" with a **Fix a missed punch** form (day, check-in or check-out, time, what happened) and **my requests** with their state in plain words and **Take back** while one is waiting.
- **Supervisor, manager and admin homes:** an **Approvals** tab, shown only if the permissions include `corrections.recommend`, `corrections.approve` or `overtime.approve`: missed punches (**Recommend** for a supervisor; **Approve** / **Turn down** for a manager, who also sees what a supervisor backed and why) and overtime (approve all or a number of minutes, or turn down). A request changed by someone else reloads the list; the server's own words are shown for "your own request" refusals.
- **The two-factor box:** when the server asks for a fresh code, the phone asks for it, sends it, and tries once more; a wrong code approves nothing, backing out is silent.

*Tests:* backend **1958**; Flutter **418** (5 skipped) plus the real-server tests, which now include **a worker asking for a fix, being refused approving, recommending and the overtime queue, taking one back, a manager approving it (a stale version refused, a second decision refused) and the worker's day showing the corrected check-in after the worker ran**. The seed script now also makes a site manager `e2e.manager`. I broke the code on purpose in **65** ways (backend 32: each self-approval and segregation check, the recommend-once rule, stale versions, deciding twice, the 31-day limit, the future check, the open-request check, the day-validity check, the night-shift carry-over, which punch a correction replaces, setting the old punch aside, the punch's phone and `corrected` mark, the day not being queued, overtime state and amounts, recomputing at once, and both step-up requirements; phone 33: who sees which button, each rule on the forms, the step-up retry and its cancel path, the request paths and bodies, and the tab permissions): **4 were missed at first** (approving 0 minutes, which the request schema blocks before the service does; a Recommend button on a request already backed, for someone who holds both permissions; a code box that accepted a short code; the 31-day date picker limit) and now have tests that catch them. **Writing the tests found one real bug:** for a day with no punch yet, the night-shift carry-over measured the gap to *now*, so approving a night-shift check-out two days later was refused as "abandoned"; it now measures to the punch being added.

**Differences from the plan**
- **The recommendation is not required** (see above): the plan said "supervisor recommend → manager approve"; a manager can approve directly, because a team without a supervisor would otherwise be stuck.
- **A supervisor can recommend but not reject**, as the permission matrix has had it since Day 4 (`corrections.approve` has no supervisor).
- **Overtime has no "recommend" step**, only a manager's decision.
- **A request is for a place, not a project.** The server doesn't check that the place belongs to one of the person's projects.
- The seed script gained a manager account (it is only for the throwaway test database).

**Honest limits**
- **A server-made punch has no phone, photo or GPS fix.** Its position is the place's own zone centre at distance 0, and its worker id is borrowed from the punch it replaces (or the person's latest one, or their code). Nothing flags it except `corrected`.
- **Overtime decided once is not reopened.** If the day later changes (another correction makes it longer), the approved minutes stand, the extra overtime is not asked about again, and a shorter day pays at most what it worked.
- **Filing for someone else is in the API but not on the phone yet:** a supervisor's "fix a missed punch for my crew" form comes with the crew screens.
- A request has no pictures or attachments, and **nobody is notified** when it is decided: the worker sees it when they open the app.
- A supervisor's list shows only what waits for them; once recommended, a request leaves it.
- **Correction and approval screens are English-only,** like the other supervisor screens.
- **Step-up asks only people who have two-factor on** (company and region admins must; others may). A manager or site admin without it approves without a code.
- 31 days is a constant, not a company setting.

**Commands**

```bash
cd ~/Developer/work/trust_punch
git branch --show-current                                      # expect: day-14-corrections-overtime
bash tool/check_demo_isolation.sh && dart analyze lib test && flutter test    # expect: 418 passed, 5 skipped
cd backend
.venv/bin/ruff check . && .venv/bin/ruff format --check . && .venv/bin/mypy
.venv/bin/pytest -q                                            # expect: 1958 passed
cp data/trustpunch.db data/trustpunch.db.bak-day14 2>/dev/null || true
.venv/bin/python -m app.cli migrate && .venv/bin/alembic current   # expect: 0014 (head)
.venv/bin/python -m app.cli audit-verify
.venv/bin/python scripts/export_openapi.py | diff -q ../docs/openapi.json - && echo "openapi in sync"
.venv/bin/python -m app.worker --once                          # works out any days now
cd ..
```

To try it with the server and the worker running: as a worker, open **Fix a missed punch** and ask for a check-out on a day you forgot; sign in as a manager on another phone (or the same one after "Sign out"), open **Approvals**, approve it, and within a few seconds the worker's day shows the hours.

**Conclusion:** missed punches and overtime go through audited approval where nobody can decide their own, a correction can only be made if the day still makes sense, overtime pays exactly what was approved, and decisions can't be undone.

```bash
git add backend/app backend/migrations backend/tests backend/scripts backend/README.md lib/src/connected test/ \
        docs/openapi.json docs/CONNECTED_PLATFORM_PLAN.md docs/progress/ CLAUDE.md
git status --short                                             # nothing from data/ or certs/
gitleaks git --pre-commit --staged -v
git commit -m "feat(approvals): multi-level corrections and overtime approval with audit and no self-approval"
git push -u origin day-14-corrections-overtime
gh pr create --base main --title "feat(approvals): multi-level corrections and overtime approval with audit and no self-approval" \
  --body "Day 14: missed-punch corrections (supervisor recommends, manager approves, nobody decides their own, the day must still be valid) and overtime approval (minutes capped at that day's overtime, final), all audited; phone form and approvals tab. See docs/CONNECTED_PLATFORM_PLAN.md."
gh pr checks --watch
```

**Then, only when every required check shows pass:**

```bash
gh pr merge --squash --delete-branch
[ "$(gh pr view --json state --jq .state)" = "MERGED" ] || echo "NOT MERGED: stop here"
git switch main && git pull --ff-only
```

Start Day 15 only after it says MERGED.

---

### Day 15 — Leave; week 3 review

**Build**
- **Leave types:**
  - Paid, unpaid, half day, hourly.
  - Sandwich rule and carry-forward as type settings.
- Yearly allotments and balances (used / pending / balance).
- **Workflow:** apply, cancel, recommend, approve, reject. No overlapping requests (the app's existing rule).
- Leave calendar and holiday calendar.
- **App (prototype screens):** apply (type sheet, range calendar, attachment), history with cancel, balance, leave calendar, holidays.
- **Week 3 review:**
  - Run the golden cases and authz matrix; nightly scans clean.
  - Update the threat model with anything new.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-15-leave
cd backend && .venv/bin/alembic revision --autogenerate -m "0015 leave" \
  && .venv/bin/alembic upgrade head && .venv/bin/pytest -q && cd ..
flutter test
```

**Conclusion:** leave works end to end with balances and multi-level approval.

```bash
git add backend/app/modules/leave backend/migrations/versions backend/tests lib/src/connected test/ docs/openapi.json
git commit -m "feat(leave): types, allotments, balances, multi-level approval, leave and holiday calendars"
git push -u origin day-15-leave && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

---

### Week 4 — Kiosk, jobs, reports, payroll

### Day 16 — Kiosk mode

**Build**
- **Server:**
  - Kiosk registration (returns a pairing code) with the `kiosk` principal, bound to one site.
  - `GET /v1/kiosks/self/allowlist`: site roster + encrypted templates, ETag.
  - Override endpoint (admin PIN on the kiosk + reason; raises an alert).
- **App:**
  - Kiosk mode = the existing 1:N gate screen fed from the allowlist.
  - Android lock task (screen pinning) while in kiosk mode.
  - Offline queue; the allowlist cache is encrypted.
  - Measure match time on the tablet (target < 2 s p95).

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-16-kiosk
cd backend && .venv/bin/pytest -q && cd ..
flutter run --profile -d <android-tablet-id> --flavor connected -t lib/main_connected.dart \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
flutter devices                          # find <android-tablet-id>
```

**Conclusion:** a tablet works as a site kiosk, online or offline, with overrides audited and alerted; match time measured and recorded in the PR.

```bash
git add backend/app/modules/kiosks backend/tests lib/src/connected android/app/src/main/AndroidManifest.xml test/ docs/openapi.json
git commit -m "feat(kiosk): site-bound kiosk devices, encrypted allowlist sync, audited override, lock task mode"
git push -u origin day-16-kiosk && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 17 — Jobs and activity time

**Build**
- **Job at punch:** a job picker at clock-in (search, recent, QR, skip), as in the prototype. QR values are validated against the roster.
- **Activity timesheet:**
  - Rows per job/activity in 0.5 h steps; draft / submit.
  - Supervisor verifies, manager approves.
- Tasks assigned to a person or crew.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-17-jobs
cd backend && .venv/bin/alembic revision --autogenerate -m "0017 activity time" \
  && .venv/bin/alembic upgrade head && .venv/bin/pytest -q && cd ..
flutter test
```

**Conclusion:** time can be tagged to jobs at the punch and in a daily activity timesheet, and approved.

```bash
git add backend/app/modules/jobs backend/migrations/versions backend/tests lib/src/connected test/ docs/openapi.json
git commit -m "feat(jobs): job tagging at clock-in with QR, activity timesheets with approval, task assignment"
git push -u origin day-17-jobs && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 18 — Reports and exports

**Build**
- **Reports:** attendance summary, late/early, overtime, leave, job hours (paginated JSON).
- **Export jobs:**
  - CSV and XLSX (`openpyxl`), built by the worker.
  - Files encrypted at rest, one-time download link, expire after 24 h.
- **CSV/formula injection guard:** prefix `'` to any cell that starts with `= + - @ \t \r`.
- Each export is audited with its filters and row count. Export quota per user.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-18-reports
cd backend && .venv/bin/pytest -q tests/api/test_reports.py tests/unit/test_csv_injection.py && cd ..
```

**Conclusion:** managers and admins can see and export reports within their scope, safely.

```bash
git add backend/app/modules/reports backend/app/worker backend/tests docs/openapi.json
git commit -m "feat(reports): attendance, late/early, overtime, leave and job-hour reports with safe CSV/XLSX export"
git push -u origin day-18-reports && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 19 — Payroll run, lock, reconciliation, export

**Build**
- **Payroll run:**
  - Uses approved data only: approved overtime, approved leave, verified days.
  - Lock (four-eyes option); a locked period refuses changes, so corrections become next-period adjustments.
- **Reconciliation:** the sum of the day records equals the payroll lines; the API shows any difference.
- **Payroll file:** a generic CSV layout documented in `docs/payroll-export.md`.
- **Webhooks:** module built (HMAC-SHA256 signature, https-only, no private IPs), switched off by default.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-19-payroll
cd backend && .venv/bin/alembic revision --autogenerate -m "0019 payroll" \
  && .venv/bin/alembic upgrade head && .venv/bin/pytest -q && cd ..
```

**Conclusion:** a payroll period can be calculated, reconciled, locked and exported, and it always matches approved attendance.

```bash
git add backend/app/modules/payroll backend/app/modules/integrations backend/migrations/versions backend/tests docs/
git commit -m "feat(payroll): period runs from approved data, reconciliation, lock with four-eyes, export; signed webhooks (off)"
git push -u origin day-19-payroll && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 20 — Alerts and notifications; week 4 review

**Build**
- **Rule-based anomaly alerts.** Each alert carries readable reasons and evidence links. Rules:
  - impossible travel
  - mock location
  - rooted / instrumented device
  - repeated corrections (more than 3 in 7 days)
  - one device punching for many people (buddy punching risk)
  - low face-match margin
  - clock skew
  - kiosk overrides
- **Review workflow:** confirm or dismiss with a note. Payroll warns on unreviewed alerts in the period.
- **Notifications:** in-app list, read state, preferences (app / email / SMS; only app is active in the MVP).
- **Week 4 review:** full e2e from punch → day → approval → payroll on a test tenant.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-20-alerts
cd backend && .venv/bin/alembic revision --autogenerate -m "0020 alerts notifications" \
  && .venv/bin/alembic upgrade head && .venv/bin/pytest -q && cd ..
flutter test
```

**Conclusion:** suspicious patterns are flagged with explanations and reviewed by people before payroll.

```bash
git add backend/app/modules/alerts backend/app/modules/notifications backend/app/worker backend/migrations/versions backend/tests lib/src/connected test/ docs/openapi.json
git commit -m "feat(alerts): explainable rule-based anomaly alerts with review workflow; in-app notifications"
git push -u origin day-20-alerts && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

---

### Week 5 — Hardening and release

### Day 21 — Mobile hardening (MASVS controls)

**Build (connected flavour only, unless noted)**
- **Network:**
  - SPKI pinning with two pins (current + backup).
  - Android `network_security_config.xml` without cleartext; iOS ATS on.
- **Storage:**
  - SQLCipher for the connected database (key in Keychain/Keystore).
  - iOS: exclude the database and selfies from backup (`isExcludedFromBackup`). This closes the known gap.
- **Screens:** block screenshots and the app-switcher preview on sensitive screens (approvals, payroll, reports).
- **Integrity signals:** root/jailbreak, debugger, Frida and mock-location signals sent with each punch.
- Remove debug logging of personal data.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-21-mobile-hardening
flutter test && bash tool/check_demo_isolation.sh
flutter build apk --release --flavor connected -t lib/main_connected.dart --obfuscate \
  --split-debug-info=build/symbols/connected --dart-define=API_BASE_URL=https://trustpunch.invalid:8443
gh workflow run Security && gh run watch && gh run download --name mobsf-report --dir /tmp/tp-mobsf
```

**Conclusion:** the connected app meets the MASVS L1 controls planned for the MVP; the MobSF score is recorded in the PR.

```bash
git add lib/src/connected android/app/src/main/res/xml android/app/src/main/AndroidManifest.xml ios/Runner pubspec.yaml pubspec.lock test/
git commit -m "feat(security): SPKI pinning, no cleartext, SQLCipher, backup exclusion, screen protection, integrity signals"
git push -u origin day-21-mobile-hardening && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 22 — Manual MASTG pass

**Build:** none. Run [8.5](#85-manual-mastg-pass-run-it-yourself) on Android (rooted emulator) and iOS (your iPhone, plus backup inspection). Record the results, then fix the findings on this branch, or open issues for anything bigger.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-22-mastg
mkdir -p docs/security
# run section 8.5 step by step; write docs/security/mastg-results-$(date +%F).md
gh issue create --title "MASTG: <finding>" --body "<control, evidence, fix>" --label security
```

**Conclusion:** every MASVS control has a recorded MASTG result with evidence; findings fixed or tracked.

```bash
git add docs/security/ lib/src/connected test/
git commit -m "docs(security): MASTG results for the MVP release candidate; fixes"
git push -u origin day-22-mastg && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 23 — API security and load testing

**Build:** none. Test and fix.
- **Authz matrix:** complete across all routes; review the out-of-scope 404s.
- **Fuzzing and DAST:** Schemathesis with every role's token; a ZAP full API scan.
- **Rate limits:** login, pairing, exports.
- **Load test:**
  - 12,000 punches/day burst (a gate at shift change): 500 kiosk uploads per minute.
  - Payroll run on 3,000 employees × 30 days.
  - Record p95 timings.

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-23-api-security
cd backend && TRUSTPUNCH_DEBUG=1 TRUSTPUNCH_DB=/tmp/tp-fuzz.db .venv/bin/uvicorn app.main:app --port 8765 &
pipx install schemathesis==4.34.4
schemathesis run http://127.0.0.1:8765/openapi.json --checks all --header "Authorization: Bearer <token per role>"
brew install k6 && k6 run tests/load/punch_burst.js
kill %1; cd ..
```

**Conclusion:** the API holds against fuzzing, scans and the access matrix, and meets its load targets.

```bash
git add backend/app backend/tests docs/security/
git commit -m "test(security): full authz matrix, fuzzing and DAST fixes, load tests with recorded p95"
git push -u origin day-23-api-security && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 24 — Privacy: retention, export, erase, notice

**Build**
- **Retention jobs in the worker:**
  - selfies (90 days)
  - templates (leaver + 30 days / consent withdrawn)
  - request logs (30 days)
- Per-employee data export (JSON + CSV zip) and erase (anonymise, keep legal payroll totals).
- In-app privacy notice and a "What we store about you" screen.
- `docs/privacy.md` (notice text, retention table, DPIA template).

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-24-privacy
cd backend && .venv/bin/pytest -q tests/api/test_privacy.py && .venv/bin/python -m app.worker --once && cd ..
flutter test
```

**Conclusion:** location and face data handling meets the consent and retention rules, and people can get or erase their data.

```bash
git add backend/app/modules/privacy backend/app/worker backend/tests lib/src/connected test/ docs/privacy.md docs/openapi.json
git commit -m "feat(privacy): retention jobs, personal data export and erase, privacy notice"
git push -u origin day-24-privacy && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
```

### Day 25 — Release candidate

**Build**
- **`docker-compose.yml`** with three services:
  - `db`: PostgreSQL with an encrypted volume
  - `api`: uvicorn behind Caddy, which handles TLS
  - `worker`
- Backups (`pg_dump`, encrypted) and a restore test.
- `docs/runbook.md`: install, upgrade, backup and restore, key rotation, blocking a lost phone.
- **Release workflow** (`.github/workflows/release.yml`) on `v*` tags:
  - Signed Android build from secrets, provenance attestation.
  - Server image built, scanned with Trivy, and pushed to GHCR.
- Run [12. MVP acceptance checklist](#12-mvp-acceptance-checklist).

**Commands**

```bash
git switch main && git pull --ff-only && git switch -c day-25-release
# one-time: release keystore (keep it OUT of the repo and backed up)
keytool -genkeypair -v -keystore ~/trustpunch-release.jks -keyalg RSA -keysize 4096 -validity 9125 -alias trustpunch
base64 -i ~/trustpunch-release.jks | gh secret set ANDROID_KEYSTORE_BASE64
gh secret set ANDROID_KEYSTORE_PASSWORD
gh secret set ANDROID_KEY_ALIAS --body trustpunch
gh secret set ANDROID_KEY_PASSWORD
docker compose up -d && docker compose ps && curl -k https://localhost/v1/health/ready
```

**Conclusion:** MVP release candidate built by CI from a tag, deployable with one command, with backups and a runbook.

```bash
git add docker-compose.yml backend/Dockerfile deploy/ docs/runbook.md .github/workflows/release.yml android/app/build.gradle.kts
git commit -m "build: release pipeline with signed Android build, provenance, scanned server image; compose deployment"
git push -u origin day-25-release && gh pr create --fill --base main && gh pr checks --watch && gh pr merge --squash --delete-branch
git switch main && git pull --ff-only
git tag -a v0.5.0-mvp -m "MVP release candidate" && git push origin v0.5.0-mvp
# (use `git tag -s` instead once you have set up GPG or SSH commit signing)
```

---

## 11. V1 and V2 roadmap

**V1** (about 5 weeks after the MVP):
- **Web admin.** React + TypeScript + Vite over `/v1`, with OWASP ASVS L2 controls: CSP, cookies `HttpOnly` + `SameSite=Strict`, CSRF tokens.
- **Sign-in.** SSO (OIDC first, then SAML); MFA for all managers.
- **Notifications.** Push via FCM/APNs, plus email and SMS.
- **App attestation.** Play Integrity and App Attest, checked on the server for each session.
- **Exports.** PDF reports; webhooks switched on; API keys for HRMS/payroll.
- **Database.** PostgreSQL row-level security per tenant.
- **Scheduling.** Rotating shifts, overnight shifts in the app, shift swap requests.
- **Field work.** Live GPS during the shift (consent, work hours only, visible indicator) and a field map.
- **AI.** Manager assist with daily summaries generated from the alert and timesheet data. Every statement links to its source rows, and nothing reaches payroll without a human review.
- **Release.** iOS signing in CI (App Store Connect API key).

**V2:**
- **Hosting.** Managed cloud deployment (containers, managed Postgres, KMS for keys), data residency per tenant.
- **Face.** Passive liveness model. Badge/QR + 1:1 at large gates instead of 1:N over thousands.
- **Anomaly detection.** An ML model trained on reviewed alerts, with explanations kept.
- **Integrations.** HRMS/ERP connectors.
- **Assurance.** Accessibility audit (WCAG 2.2 AA for the web, platform accessibility for mobile), more languages reviewed by native speakers, SOC 2-style controls.

---

## 12. MVP acceptance checklist

| # | Criterion | How it is proven |
|---|---|---|
| 1 | Each role sees only permitted data and actions | `tests/authz/test_matrix.py` green; manual check with one account per role |
| 2 | Staff clock in offline (face + GPS) and sync later without duplicates | 7-day offline test (Day 11); replayed batch returns the same result |
| 3 | Kiosk identifies authorized people quickly and blocks spoofs | p95 match < 2 s recorded on Day 16; liveness test with a photo and a video refused |
| 4 | Policy engine computes overtime, breaks, late/early and leave correctly | Golden cases pass in both `pytest` and `flutter test` |
| 5 | Managers/supervisors approve corrections and leave; audit trail visible | API + widget tests; `GET /v1/audit-events/verify` returns valid |
| 6 | Admins configure sites, geofences, policies, roles | API tests; mobile admin-lite (web admin in V1) |
| 7 | Payroll export reconciles with attendance after approvals | Reconciliation endpoint reports zero difference on the test tenant |
| 8 | Anomalies flagged with reasons and reviewed | Alert tests; payroll warns on unreviewed alerts |
| 9 | Location and face data follow consent and retention rules | Privacy tests; retention job run; MASTG PRIVACY results |
| 10 | Demo app unchanged | Demo isolation check green; all original tests pass; demo build installs and behaves as before |
| 11 | Security gates | CI + Security workflows green; MobSF report reviewed; MASTG results recorded; no open high findings |
