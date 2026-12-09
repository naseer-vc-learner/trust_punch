# TrustPunch

Attendance module of an HRMS, built as a **demonstration**. Two apps from one
codebase (Flutter flavors), installable side by side:

- **Trust Punch** (`demo` flavor, `lib/main.dart`): the offline demo. No
  backend, no network (except the supervisor's map), no accounts. Must always
  be demo-ready; it never imports anything under `lib/src/connected/`.
- **TrustPunch Connected** (`connected` flavor, `lib/main_connected.dart`):
  the same app plus uploading punches to the local FastAPI server in
  `backend/` (see `backend/README.md`). Own bundle id and data.

Everything lives on the device: records in SQLite (`attendance.db` in the app
support folder), small settings in `shared_preferences`.

Target device is a physical iPhone — the iOS simulator has no camera, so
enrollment and check-in cannot run there.

## Run it

```bash
flutter run -d 00008101-00042D461105001E --debug     # demo app on the iPhone
flutter devices                                      # if the id changed
dart analyze lib                                     # must stay clean
flutter test                                         # app tests
(cd backend && .venv/bin/pytest -q)                  # server tests

# Connected app (server running: backend/scripts/run-dev.sh)
flutter run -d 00008101-00042D461105001E --flavor connected \
  -t lib/main_connected.dart \
  --dart-define=API_BASE_URL=https://$(ipconfig getifaddr en0):8443 \
  --dart-define=API_DEV_CA=$(base64 -i backend/certs/dev-ca.pem)
```

Plain `flutter run`/`build` is the demo (`default-flavor: demo` in
pubspec). `main_connected.dart` refuses to start in the demo flavor, so the
demo's data can never be uploaded.

**Only ever have one `flutter run` alive.** Two sessions fight over the device
and the second hangs on "Installing and launching…" forever with no error.
Kill first:

```bash
pkill -f "dartvm.*run -d"; pkill -f "devicectl device process launch"
```

## Layout

```
lib/
  main.dart                      app root; rebuilds on language change, applies RTL
  src/
    models/attendance.dart       Worker, Site, Punch, WorkerStatus, cosineSimilarity
    models/leave.dart            LeaveRequest (annual/sick/unpaid; pending/approved/rejected)
    models/project.dart          Project (jobs = activities, roles); Site carries projectId + shift
    models/requests.dart         OvertimeDecision, CorrectionRequest (pending/approved/rejected)
    store/attendance_store.dart  all state, in-memory punch index, hours/break/flag maths
    store/attendance_database.dart  SQLite: one row per punch / record, WAL;
                                 punch ids + upload outbox (schema 2)
    connected/                   connected app only (see backend/README.md):
      app/connected_gate.dart      sign-in -> role home; update-needed, forced
                                 password change, two-factor notices
      core/api/                  server_api (HTTPS, dev CA pin; device-token and
                                 session calls), models
      core/session/              auth_session (one-at-a-time renewal, sign-out
                                 wipes), session_store (Keychain), device_token
      sync/                      punch_sync (outbox upload), roster_sync (ETag)
      data/                      roster (typed snapshot), roster_database
                                 (connected.db, separate from attendance.db)
      rbac/permissions.dart      role -> which home (the server decides access)
      features/                  auth, staff_home, overview (supervisor / manager
                                 / admin placeholders), profile, privacy (agree to
                                 the notice, enrol, withdraw), server_panel
    i18n/phrases.dart            spoken lines + language list
    i18n/ui_text.dart            on-screen text (enum T), isRtl()
    services/
      face_recognizer.dart       TFLite embeddings, 1:1 verify + 1:N identify + duplicate check
      face_capture_service.dart  front camera + ML Kit stream
      liveness_detector.dart     head-turn verdict (left or right, 20°, ≥ 8 frames)
      location_service.dart      GPS fix, 50 m geofence, site ranking
      integrity_service.dart     jailbreak / emulator check
      speech_service.dart        TTS, voice availability, fallback voices
      supervisor_lock.dart       supervisor PIN: salted hash, lockout after 5 tries
      punch_photo_store.dart     small selfie per punch, app support dir, delete-all
      shift_reminders.dart       shift-end notification on "My own phone" (local, inexact)
    screens/
      role_root.dart             role picker + which home to show; supervisor idle lock
      worker_home.dart           "My own phone" (1:1): next-action button, my calendar/leave
      kiosk_home.dart            "Gate phone" (1:N): scan face, request leave, today's list
      supervisor_home.dart       on-site board, leave approvals, calendar, workers, projects
      project_screens.dart       projects: Today dashboard tab + Setup tab (jobs,
                                 roles, locations + shifts, workers)
      punch_result_screen.dart   full-screen green success / red failure, photo thumb
      approvals_screens.dart     overtime + correction approvals; "Fix a missed punch" form
      location_map.dart          OpenStreetMap preview of locations with the 50 m circle
    demo/demo_data.dart          load / remove a tagged demo week (supervisor flask menu)
      shared_widgets.dart        runPunch(), WorkerCard, ClockCard, VoiceBar, formatHours
                                 + verify, enroll, workers, sites, calendar, leave,
                                 supervisor_pin (PIN dialogs)
test/                            lock, shift flags, leave, roles, projects, punch
                                 evidence + dashboard, approvals, reminders,
                                 demo data, map (`flutter test`)
assets/models/mobilefacenet.tflite   112×112 → 192-dim embedding
_old_firebase_app/               the previous Firebase version, kept for reference
```

## How a punch works

`runPunch()` (worker or kiosk home) → `VerifyScreen` proves four things in order, and refuses at the first
failure: device not jailbroken → GPS fix is real, precise to ±30 m, and
within 50 m of a known site → liveness challenge passed → face matches
someone enrolled.

**The liveness challenge is a head turn**, left or right at random (no
"blink twice": it was the slowest, 0.4–3.9 s, and a photo with the eyes cut
out can blink). The screen shows a big arrow (pinned left-to-right so Urdu
doesn't flip it), two words (`T.turnLeftNow`/`turnRightNow`) and a bar that
fills as the head turns; speech says the same. Pass = yaw ≥ 20°
(`LivenessDetector.turnDegrees`, deliberately not lowered) after at least 8
frames. The timings add the camera/ML Kit rate (`StreamStats`: frames
checked of arrived, per second, ms per detection) and how long the frame
minimum held a finished turn back (`Turn reached → passed +…`).

Once the face is known, `siteFor(worker, locations in range)` picks which
location the punch belongs to: only the worker's own projects count
(`canPunchAt`), and where several share the place the shift decides; it
refuses when none is theirs. Then `planAt(worker, site)` decides what is
legal next, and any automatic check-out (and shift-handover check-in) to
record first. **The worker chooses before the scan** (`PunchButton`): own
phone shows buttons for its owner's status (start / finish + break / back to
work + finish); the gate phone shows **IN / OUT** and **BREAK**.
`PunchPlan.resolve` turns the button into the punch (BREAK before checking in
is refused), and `allows` also lets a worker finish straight from a break.
`runPunch()` plans again at save time and writes the automatic check-out and
the punch together (`recordPunch`).

The face is matched from the **most frontal open-eyed frame of the liveness
challenge itself** (same ML Kit tracking id), not a separate photo:
`embedFromFrame` reads only the face's pixels straight from the camera
bytes (`cropFrameFace`, byte-identical to turning/cropping/resizing with
`package:image`, which a test proves, so older templates still match) and
runs the model on a flat `Float32List` with `modelThreads` (2) CPU threads
(no GPU delegate: half precision would shift scores). The selfie is made in
an isolate after the match (`FrameFace.makeSelfie`); the punch is saved at
once with its file name and the file is written when ready. 1:N matching
uses `FaceIndex`: all templates unit-length in one `Float32List`, rebuilt
only when a worker record changes. `FramePicker` keeps up to 3 frontal
frames from different moments (≥ 200 ms apart; the most frontal can be
blurred), tried in turn before the photo, each under the same threshold and
margin; once liveness passes, only that tracked face counts. If the challenge ended without a
frontal frame (eyes shut, or a turn too quick to catch one), the screen watches up to 0.5 s more
(`frontalWait`) before falling back. The camera (and the model) start
opening during the GPS fix; `FaceCaptureService.initialize` is shared, so
waiting on it again is free. If there is no usable frame or it does not match
(also tried mirrored), it falls back to the old still photo
(`embedFromPhoto`), so a frame problem costs speed, never a wrong match. On iOS the camera plugin delivers stream frames already upright
and mirrored (front camera), so they are not rotated again (`LiveFrame.rotation`
0); Android frames are rotated by the sensor orientation. The timings show
the frame size, face box and match scores so the frame path can be checked
on a new phone. **Enrolment stores each angle twice**, from the live frame at the
tap and from the still photo (6 templates per person): a live frame scored
only 0.44–0.67 against photo-only templates (below the 0.65 needed), so
workers enrolled before this match through the photo fallback until they
are enrolled again. The threshold was deliberately not lowered. The
gate phone keeps its camera open between people (released when the app is
hidden). It shows no full green screen: the result is a green
`GateResultBanner` in the clock's place for 6 s, above the IN / OUT and
BREAK buttons, which stay live, so the next person presses theirs at once
(`runPunch(fullScreenResult: false)` returns a `PunchResult`). Own phone
keeps the 5 s green screen. The model and the
device check warm up when a punching home opens. Debug and profile builds
time every step (`PunchTimings`) on the result screens and as `TIMING` lines
in the console; release builds collect nothing.

## Decisions worth not re-litigating

- **Demo and connected are separate apps** (flavors `demo` / `connected`).
  iOS: build configurations `Debug|Release|Profile-demo|connected` with
  their own `Flutter/*.xcconfig`, schemes `demo` and `connected`, bundle id
  `com.example.trustPunch[.connected]`, name from `APP_DISPLAY_NAME`.
  Android: `productFlavors`, `applicationIdSuffix ".connected"`, label from
  `resValue app_name` (`buildFeatures.resValues = true`, needed on AGP 9).
  Podfile maps every configuration. The demo app keeps its old id, so its
  data on the phone is untouched.
- **One session, one way.** A worker checked in on the gate phone finishes
  on the gate phone (break, check-out, moving location), and the same for
  their own phone; after their check-out either way is fine again. Each live
  punch records `via` (ownPhone/gate, schema 3); `viaAllowed` decides, and
  `recordPunch` refuses too, so no screen can slip past. Automatic and
  corrected punches carry no `via` and never lock; a session left open on an
  earlier day doesn't either. Across phones (connected app): before a punch
  the phone asks `GET /v1/devices/me/open-session?workerId=…` (3 s) through
  `PunchGuards.checkedInElsewhere`; offline or unpaired it can't tell and
  lets the punch through, and the server flags `other_phone` on upload. A
  checkout not yet uploaded from phone A can still block phone B briefly.
- **Two credentials in the connected app:** the phone's own
  device token (pairing code; uploads punches, as before) and the person's
  session (sign-in; roster, shifts). Punching still uses the local workers; the
  roster doesn't feed it yet. The session lives in the Keychain/Keystore and
  is renewed one request at a time (the server treats a reused refresh token as
  theft); signing out wipes the tokens and the saved roster. With no
  `API_BASE_URL` the connected app opens straight on the punching screens.
- **Days are worked out by a background worker.** `backend/app/worker.py`
  runs jobs that `modules/outbox` queues in the same transaction as a punch
  or a published rule; `modules/timesheets` writes `attendance_days` (also
  the live board and the exception queue). A punch belongs to the day its
  **session started** (`core/sessions.py`, `policy/sessions.py`; 12 h gap
  = abandoned), so night shifts are one day. No worker running = days stop
  updating. The connected app's "Today" and "To check" tabs and the worker's
  "My last 7 days" read them (`connected/features/timesheets/`).
- **Corrections and overtime are approvals with no self-approval.**
  `backend/app/modules/corrections` (supervisor recommends, manager approves,
  recommending is a step not a gate; nobody decides a request about
  themselves, one they filed, or approves one they recommended; approving
  needs a fresh two-factor code from anyone who has two-factor on) and
  `timesheets.decide_overtime` (minutes 1..that day's overtime, final, also
  by database triggers). Approving a correction goes through
  `attendance.add_corrected_punch`: a server-made punch with no device, only
  if the day stays in → out valid (the evening before counted, so night
  shifts work). The phone: "Fix a missed punch" on the worker home, an
  "Approvals" tab by permission (`connected/features/approvals/`), and
  `withStepUp` for the code box.
- **Day maths exists three times and is held together by
  `contracts/policy-cases/`:** the server (`modules/policy/engine.py`), the
  connected app (`connected/policy/day_rules.dart`) and, for the default
  rules, the demo's `AttendanceStore`. `test/policy_cases_test.dart` fails if
  hours or flags change in one of them only.
- **Never run `dart format lib`** (or on any folder you didn't write): it
  reformats the demo's files. Format only `lib/src/connected` and new tests.
- **Server sync is offline-first** (connected app only): every saved punch
  has a permanent id (`newPunchId`, UUID v4) and sits in the outbox
  (`punches.synced`) until the server has it; resends are harmless. Pairing
  is a one-time 6-digit code printed by the server; the token goes to the
  Keychain/Keystore. Demo-data punches are marked "kept on phone", never
  sent. A correction carries `replaces` (the replaced punch's id). The
  server re-checks and flags (clock skew, future time, distance, moved site,
  out of order across phones) but never refuses an honest punch.

- **No Firebase.** It was removed deliberately; App Check could not work
  against a placeholder project and its failures were corrupting auth headers.
  The old code is in `_old_firebase_app/` if you need to look.
- **Git repo, remote is public on GitHub** (`origin` →
  `naseer-vc-learner/trust_punch`). Check what a commit adds before pushing;
  `.gitignore` covers build output, secrets, signing files and office docs.
  `_old_firebase_app/` predates git, so still move files aside rather than
  deleting them when unsure.
- **SPM is disabled** (`flutter config --no-enable-swift-package-manager`).
  ML Kit is CocoaPods-only, and the hybrid SPM+CocoaPods setup produced
  missing-XCFramework build failures. If those return:
  `rm -rf build/ios/SourcePackages && cd ios && pod install`.
- **Podfile forces every pod to iOS 15.5.** Xcode 27 treats a lower deployment
  target as a hard error, and this Flutter SDK's helper predates it.
- **Android needs minSdk 26** for `tflite_flutter` (already set).
- **`android/build.gradle.kts` pins `tflite_flutter`'s Kotlin to JVM 11.** The
  plugin sets Java 11 but no Kotlin target, so on JDK 25 the build fails with
  "Inconsistent JVM Target Compatibility". Remove only if the plugin fixes it.
- **Three roles, picked on a start screen** (demo choice): Worker "My own
  phone" (1:1 against the owner the supervisor sets), Gate kiosk (1:N), and
  Supervisor. Worker and kiosk are remembered across restarts; supervisor
  never is. "Change user" returns to the picker from any home, with no PIN.
- **Supervisor PIN is entered once, at the picker**, and opens an in-memory
  session (`SupervisorLock.beginSession`) so screens inside don't ask again.
  It ends on "Change user", on restart, or after 2 min in the background.
  Only the supervisor home reaches Workers, Sites, the phone's owner, leave
  decisions and "Delete all attendance". Set on first use; a forgotten PIN
  means reinstalling the app (which wipes all data).
- **The kiosk never lists leave**, only files requests: a gate screen anyone
  can read is no place for other people's sick-leave reasons.
- **Leave: anyone may request, only the supervisor PIN decides.** The worker
  may be the one asking at a gate phone. Approve / reject / delete ask for the
  PIN once per visit to the Leave screen. Only *approved* leave marks a worker
  away; a worker can't hold two pending/approved requests sharing a day, and a
  decided request can't be re-decided.
- **Work and break never overlap.** Break time is excluded from worked hours,
  not contained in it.
- **A session left open on a past day stops accruing.** Only today keeps
  counting, or a forgotten check-out would add whole days.
- **Projects own locations; workers can be on several projects**, with a
  role and a job (activity) on each (`Worker.projectId/role/job` is the
  first, `otherProjects` the rest; `assignments` lists all). They may punch
  at the locations of any of their projects, no other. "Assign worker"
  adds a project, never moves; "Remove from this project" refuses the last
  one. Overtime, the 8 h day, leave and corrections stay per person, across
  projects; each project's dashboard counts only hours at its own
  locations and lists the worker under "At another project now" when they
  are on the clock elsewhere. Lateness is still judged on the day's first
  check-in only. Sites and workers from before projects existed are moved
  into "General" on first load (`generalProjectId`). A project with
  locations or workers can't be deleted.
- **One place, several projects = one location record per project**, each
  with its own shift ("Same place as another project" copies the place).
  Locations within 50 m of each other count as the same place. At a punch
  the shift decides (`siteFor`): on the clock there and within that shift
  → stay; otherwise the shift running now (counting 30 min early,
  `earlyCheckIn`); none running → nearest shift in time; **two running
  (overlap) → the worker taps the project**. Staying on past one project's
  shift while the other's runs **splits the session at that shift end**
  on the next punch: auto check-out there + auto check-in at the other
  project's location, same minute, no travel (`PunchPlan.autoOpen`). Until
  that next punch the dashboard still shows them on the first project,
  under "after shift".
- **Moving location without checking out closes the old one automatically**
  (replaces the old "check-out is pinned to its site" rule). The close time
  is the new check-in minus estimated travel (straight-line distance at
  30 km/h), never before the last punch there. The gap is shown as Travel,
  not counted as work; the punch is marked `auto` and the day gets an
  "Auto check-out" flag for the supervisor.
- **A session left open on an earlier day is closed at that location's
  shift end** when the worker next checks in, instead of accruing.
- **Each location has its own shift** (default 09:00–17:00). Late = first
  check-in of the day after that location's start + 10 min. Overtime/short
  stay against a fixed 8 h day across all locations.

## Known limits (matters before this is used for real)

- **Translations outside English are machine-written** — `phrases.dart` and
  `ui_text.dart` both need a native speaker. Wrong register reads worse than
  plain English.
- **iOS has no Malayalam or Urdu voice.** Urdu is spoken with the Hindi voice
  (same spoken language, different script); Malayalam is silent and its chip
  shows a mute icon. Telugu, Kannada and Arabic voices *are* available if
  needed.
- **Face thresholds are untuned defaults**: match 0.65, 1:N runner-up margin
  0.06, duplicate 0.58 (looser on purpose — refusing a re-registration costs a
  retry, allowing two identities for one face defeats the app). Test with real
  people and adjust in `face_recognizer.dart`.
- **2D recognition works within roughly 30–45° of frontal.** Three enrolled
  angles help; a true profile will not match.
- **Team mode (1:N) is inherently riskier than individual mode (1:1)** — every
  extra worker is another chance to be the closest match by accident.
- Grace (10 min), the 8 h day and the 30 km/h travel speed are constants in
  `attendance_store.dart`. Overnight shifts (end before start) are refused.
- **Travel is an estimate**: straight-line distance ignores roads, so real
  journeys are longer; the auto check-out time is shown as estimated.
- **Project screens are English-only**, like the other supervisor screens.
- **Storage is SQLite, reads are from memory.** `package:sqlite3` (FFI,
  synchronous, SQLite bundled by build hooks; pinned 3.5.2 because 3.6+
  needs a newer Flutter than 3.44). Punches are real columns with indexes
  on (worker, time) and day; workers/sites/projects/leave/corrections/
  overtime are JSON rows in `records`. A punch is one insert (~0.04 ms,
  flat however long the history); the old `shared_preferences` storage
  re-encoded everything on every punch. In memory, punches are indexed by
  worker and by day, each in time order (corrections insert in the past;
  every hours calculation walks a day in order). Older installs are
  imported from preferences once (`importedPrefs` marker), then the old
  keys are removed. `secure_delete` is on so deleted rows are overwritten.
- **Only the last 35 days of punches are in memory** (`punchMemoryDays`),
  plus each worker's newest punch however old, so an open session is never
  missed. The calendar loads an older month on demand
  (`ensureMonthLoaded`); a correction loads its day's month before judging
  it. Pending overtime covers the window only. A gate phone left running
  drops days that leave the window on the first punch of a new day.
- **Tests get a fresh in-memory database each** (`test/flutter_test_config.dart`
  via `AttendanceDatabase.debugUse`); reloading the store within a test
  reads the same database, as a restart would. `storage_scale_test.dart`
  runs 3,000 workers × 4 punches × 7 days on a real file and prints timings.
- **Overtime = worked beyond 8 h/day; paid only once approved.** Finished
  days with overtime wait in "Overtime approvals". `payableOn` = up to 8 h
  plus the approved minutes (capped at that day's overtime). Decisions are
  final, like leave.
- **Corrections cover a missed check-in or check-out only**, need a reason,
  and change nothing until approved. An approved check-out replaces the
  closing punch of the session its time falls in (usually an automatic
  one); an approved check-in replaces a later check-in that started the same
  session; otherwise the punch is added. The day must still pass
  `validDay`, or approval is refused and the request stays pending. Approved
  punches are marked `corrected`; the request keeps what it replaced.
- **Clock checks:** a punch is refused when the phone's clock is more than
  2 min earlier than the newest punch on the phone (clock set back). It is
  flagged `clockSuspect` (not refused) when the phone's clock differs from
  the GPS fix time by more than 5 min.
- **Demo data is tagged and removable.** The supervisor's flask menu loads
  project `demo-project` ("Al Wasl Tower (demo)") plus `demo-project-evening`
  sharing Gate A 16:00–22:00 (Joseph is on both; one day he stays on and
  the hours split at 16:00), sites `demo-site-a/b` in
  Dubai, workers `demo-w1..5` with **no face data** (so no real face can
  match them), and the last six working days plus today up to now —
  generated through `planAt`/`recordPunch`, so auto check-outs and travel
  are real. "Remove demo data" deletes exactly those ids and their records
  (`removeRecordsOf`). Bulk writes use `AttendanceStore.batch`: one
  database transaction, listeners told once at the end.
- **Shift-end reminders only on "My own phone"**: check-in / end of break
  schedules one for that location's shift end (if still ahead), check-out
  cancels it; gate phones never schedule. Inexact scheduling, so no
  exact-alarm permission; failures never block a punch. Android needs
  desugaring + the two receivers in the manifest; iOS sets the
  notification delegate in `AppDelegate.swift`.
- **A small selfie is kept per punch** (≤360 px, JPEG 70, file name on
  `Punch.photo`) as evidence; the full-size camera photo and the rotated
  temp copy are deleted right after use, at check-in and enrolment alike.
  Selfies live in the app support folder, show in the calendar and the
  green result screen, and are removed by "Delete all attendance" — there
  is no age-based retention yet. Android backup and device transfer are off
  (`allowBackup=false` + `data_extraction_rules.xml`); **iOS files are not
  yet excluded from iCloud/computer backup.**
- **Locations can be added by typed coordinates** (supervisor only, range
  checked; a "lat, long" pair pasted from a map app is split). They skip the
  30 m GPS check, so a typo puts the 50 m circle in the wrong place — the
  coordinates show under each location to check against a map.
- **Supervisor screens are English-only** (PIN dialogs, delete-all); `t()`
  falls back to English. Worker-facing text is in all six languages.
- **The PIN lock stops casual misuse, not a rooted phone**: the hash sits in
  plain `shared_preferences` and the attendance database is not encrypted
  (app-private folder only; SQLCipher would be the step up).
- **Leave is a record, not a policy**: no balances or entitlements, days are
  calendar days (weekends included), and approved leave does not stop a
  check-in (both chips show). The Leave screen is English-only; only the
  "On leave" chip is in all six languages.
- **GPS accuracy limit is 30 m** (`maxFixAccuracyMeters`), also applied when
  saving a site. It may refuse honest check-ins indoors; tune with real sites.
- **The GPS clock check only means something on Android**: iOS reports fix
  times from the phone's own clock, so it never disagrees. The
  "clock set back" check works on both, but only after at least one punch.
- **Reminders can arrive a few minutes late** (inexact scheduling) and only
  if the worker allowed notifications. Correction and overtime screens are
  English-only, like the other supervisor screens; the "Fix a missed punch"
  button and the reminder text are in all six languages.
- **The location map is the app's only network use**, and only when a
  supervisor opens it: OpenStreetMap tiles (identified as
  `com.example.trust_punch`, credit shown as the licence requires). Fine
  for a demo; OSM's tile policy does not allow heavy production use, so a
  real deployment needs its own or a commercial tile provider. Offline it
  shows a banner; nothing else depends on it.

## Possible next steps

Server, next steps: supervisor login (then a web view instead of the CLI
report), server-owned projects/locations/workers downloaded by phones,
several gate phones sharing one roster, PostgreSQL.

Discussed but not built: CSV/Excel payroll export (with payable hours),
photo-based site and worker identity, iOS backup exclusion for selfies and
data (now including `attendance.db`).

For a busy gate (~12,000 punches/day), storage is done; still to do, in
order of what people at the gate feel: keep camera/detector warm between
people, cache the kiosk's GPS fix, TFLite in an isolate with `Float32List`
embeddings, passive liveness (active challenge only when borderline),
badge/QR + 1:1 instead of 1:N over thousands, and several kiosks synced
through the backend. Measure with `flutter run --profile`, not `--debug`.
