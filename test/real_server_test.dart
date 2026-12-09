import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:trust_punch/src/connected/core/session/auth_session.dart';
import 'package:trust_punch/src/connected/core/session/device_token.dart';
import 'package:trust_punch/src/connected/core/session/session_store.dart';
import 'package:trust_punch/src/connected/data/roster_database.dart';
import 'package:trust_punch/src/connected/rbac/permissions.dart';
import 'package:trust_punch/src/connected/sync/roster_sync.dart';
import 'package:trust_punch/src/connected/sync/punch_sync.dart';
import 'package:trust_punch/src/connected/core/api/server_api.dart';
import 'package:trust_punch/src/models/attendance.dart';
import 'package:trust_punch/src/store/attendance_store.dart';

/// Phone → real FastAPI server, end to end. Skipped unless pointed at one:
///
///     cd backend && TRUSTPUNCH_DB=/tmp/tp-e2e.db \
///       .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8765 &
///     CODE=$(TRUSTPUNCH_DB=/tmp/tp-e2e.db .venv/bin/python -m app.cli pair-code | grep -o '[0-9]\{6\}')
///     cd .. && TRUSTPUNCH_TEST_SERVER=http://127.0.0.1:8765 \
///       TRUSTPUNCH_PAIR_CODE=$CODE flutter test test/real_server_test.dart
final _server = Platform.environment['TRUSTPUNCH_TEST_SERVER'];
final _code = Platform.environment['TRUSTPUNCH_PAIR_CODE'];

/// From `backend/scripts/seed_e2e.py`, run on the same throwaway database.
final _user = Platform.environment['TRUSTPUNCH_TEST_USER'];
final _password = Platform.environment['TRUSTPUNCH_TEST_PASSWORD'];

/// The seed script's site manager (same password as the staff account).
final _manager =
    Platform.environment['TRUSTPUNCH_TEST_MANAGER'] ?? 'e2e.manager';

void main() {
  test(
    'pair, upload a day, resend it, and see the server flag a bad fix',
    () async {
      SharedPreferences.setMockInitialValues({});
      final store = await AttendanceStore.load();
      const site = Site(
        id: 'e2e-site',
        name: 'Gate A',
        latitude: 25.2048,
        longitude: 55.2708,
        projectId: 'p1',
      );
      const asha = Worker(
        id: 'e2e-w1',
        // The person the seed script put on the company's roster.
        employeeId: 'E2E-E1',
        name: 'Asha',
        embeddings: [],
        projectId: 'p1',
      );
      await store.addSite(site);
      await store.addWorker(asha);
      final n = DateTime.now();
      final day = DateTime(n.year, n.month, n.day - 1);
      for (final (type, h, lat) in [
        (PunchType.checkIn, 7, 25.2049),
        // Claims to be at the gate but the fix is ~1 km away.
        (PunchType.checkOut, 16, 25.2140),
      ]) {
        final at = day.add(Duration(hours: h));
        await store.recordPunch(
          store.planAt(asha.id, site, now: at),
          Punch(
            type: type,
            at: at,
            workerId: asha.id,
            employeeId: asha.employeeId,
            workerName: asha.name,
            siteId: site.id,
            siteName: site.name,
            latitude: lat,
            longitude: 55.2708,
            distanceMeters: 11,
          ),
        );
      }

      final sync = PunchSync(
        store: store,
        api: ServerApi(baseUrl: Uri.parse(_server!)),
        tokens: MemoryTokenStore(),
        every: const Duration(hours: 1),
      );
      await sync.start();
      await sync.checkHealth();
      expect(sync.health?.ok, isTrue);
      await sync.pair(_code!, 'e2e test');
      await sync.syncNow();

      expect(sync.problem, isNull);
      expect(sync.waiting, 0);
      final both = store.punchesFor(asha.id, day);
      expect(
        sync.flags[both.first.id],
        isNull,
        reason: 'a known person at the company\'s gate: nothing to flag',
      );
      expect(
        sync.flags[both.last.id],
        containsAll(['far_from_site', 'distance_mismatch', 'unknown_site']),
      );
      expect(sync.flags[both.last.id], isNot(contains('unknown_employee')));

      // Resend everything: the server answers "already have it".
      final again = await sync.api.uploadPunches((await sync.tokens.read())!, [
        for (final p in store.punchesFor(asha.id, day)) sync.toServer(p),
      ]);
      expect(again.accepted, isEmpty);
      expect(again.duplicates, hasLength(2));
      sync.dispose();
    },
    skip: _server == null || _code == null
        ? 'Set TRUSTPUNCH_TEST_SERVER and TRUSTPUNCH_PAIR_CODE to run'
        : false,
  );

  test(
    'sign in, download the roster, answer a shift, sign out',
    () async {
      final api = ServerApi(baseUrl: Uri.parse(_server!));
      final store = MemorySessionStore();
      final database = RosterDatabase.inMemory();
      late final RosterSync sync;
      final session = AuthSession(
        api: api,
        store: store,
        onSignedOut: () async => sync.clear(),
      );
      sync = RosterSync(api: api, session: session, database: database);

      // The version check works and this app is new enough.
      final meta = await api.meta();
      expect(meta.minAppVersion, isNotEmpty);

      // A wrong password is refused, and keeps nothing.
      await expectLater(
        session.signIn(_user!, 'not the password'),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.badCredentials,
          ),
        ),
      );
      expect(store.session, isNull);

      // The right one signs in, and says who and what role.
      expect(await session.signIn(_user!, _password!), SignInStep.done);
      expect(session.signedIn, isTrue);
      expect(homeFor(session.me!.roles), HomeKind.staff);
      expect(session.me!.employeeId, isNotNull);
      expect(session.me!.passwordChangeRequired, isFalse);
      expect(store.session!.tokens.refreshToken, isNotEmpty);

      // The roster: her place and its zone, her shifts, her work.
      await sync.refresh();
      expect(sync.lastProblem, isNull);
      final roster = sync.roster!;
      expect(roster.me.employeeId, session.me!.employeeId);
      final site = roster.sites.singleWhere((s) => s.name == 'E2E Gate');
      expect(site.geofences.single.radiusM, 80);
      expect(roster.myShifts.length, greaterThanOrEqualTo(2));
      expect(roster.myShifts.first.status, 'pending');
      expect(
        roster.template(roster.myShifts.first.templateId)!.timeRange,
        '09:00–17:00',
      );
      expect(roster.myAssignments.single.projectName, 'E2E Tower');

      // Asking again with the same ETag downloads nothing.
      final token = (await session.accessToken())!;
      final etag = database.read(session.me!.id)!.etag;
      expect(etag, isNotNull);
      expect((await api.roster(token, etag: etag)).notModified, isTrue);

      // Accept her first shift: the server records it and the roster follows.
      final first = roster.myShifts.first;
      await session.authorized(
        (t) => api.answerShift(t, first.id, accept: true),
      );
      await sync.refresh();
      expect(
        sync.roster!.myShifts.singleWhere((s) => s.id == first.id).status,
        'accepted',
      );
      expect(database.read(session.me!.id)!.etag, isNot(etag));

      // Her phone number, the one thing she changes.
      await session.setPhone('+971501234567');
      expect(session.me!.phone, '+971501234567');
      await session.setPhone(null);

      // Renewal, on a separate sign-in so it can't disturb the one above: the new
      // token works, the old access token is dead, and spending the old refresh
      // token again (what two overlapping refreshes would do) ends the session.
      final other = (await api.login(_user!, _password!)).tokens!;
      final renewed = await api.refresh(other.refreshToken);
      expect((await api.me(renewed.accessToken)).username, _user);
      await expectLater(
        api.me(other.accessToken),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.signedOut,
          ),
        ),
      );
      await expectLater(
        api.refresh(other.refreshToken),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.signedOut,
          ),
        ),
      );
      await expectLater(
        api.me(renewed.accessToken),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.signedOut,
          ),
        ),
        reason: 'reuse of a spent refresh token ends the whole session',
      );

      // Signing out ends it on the server and wipes the phone.
      final live = store.session!.tokens.accessToken;
      await session.signOut();
      expect(store.session, isNull);
      expect(sync.roster, isNull);
      await expectLater(
        api.me(live),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.signedOut,
          ),
        ),
      );
    },
    skip: _server == null || _user == null || _password == null
        ? 'Set TRUSTPUNCH_TEST_SERVER and the seed script\'s user and password to run'
        : false,
  );

  test(
    'privacy: nothing without agreeing, sealed upload, withdrawing deletes',
    () async {
      final api = ServerApi(baseUrl: Uri.parse(_server!));
      final session = AuthSession(api: api, store: MemorySessionStore());
      await session.signIn(_user!, _password!);
      final employee = session.me!.employeeId!;
      Future<T> call<T>(Future<T> Function(String) f) => session.authorized(f);
      List<List<double>> faces(int n) => [
        for (var k = 0; k < n; k++)
          [for (var i = 0; i < 192; i++) ((i * 7 + k) % 13 - 6) / 10],
      ];

      // The wording comes from the server, with a version.
      final notices = await call(api.privacyNotices);
      expect(notices.map((n) => n.kind), containsAll(['face', 'location']));
      final face = notices.singleWhere((n) => n.kind == 'face');
      expect(face.text, contains('withdraw'));

      // A fresh person has agreed to nothing and has no face on file.
      expect(await call((t) => api.consents(t, employee)), isEmpty);
      expect(
        (await call((t) => api.faceStatus(t, employee))).enrolled,
        isFalse,
      );

      // Old wording is refused, and says so.
      await expectLater(
        call(
          (t) => api.giveConsent(
            t,
            employee,
            kind: 'face',
            textVersion: '1999-01-01',
          ),
        ),
        throwsA(
          isA<ServerException>().having(
            (e) => e.code,
            'code',
            'notice_changed',
          ),
        ),
      );

      // Nothing can be uploaded without an agreement in force.
      await expectLater(
        call(
          (t) => api.uploadFaceTemplates(
            t,
            employee,
            consentId: 'nope',
            embeddings: faces(3),
          ),
        ),
        throwsA(
          isA<ServerException>().having(
            (e) => e.code,
            'code',
            'consent_required',
          ),
        ),
      );

      // Agree, then upload; the server keeps them sealed and tells us a count.
      final agreed = await call(
        (t) => api.giveConsent(
          t,
          employee,
          kind: 'face',
          textVersion: face.version,
        ),
      );
      expect(agreed.active && agreed.current, isTrue);
      final status = await call(
        (t) => api.uploadFaceTemplates(
          t,
          employee,
          consentId: agreed.id,
          embeddings: faces(6),
        ),
      );
      expect((status.enrolled, status.count), (true, 6));
      expect((await call((t) => api.faceStatus(t, employee))).count, 6);

      // Bad numbers are refused and the stored ones are untouched.
      await expectLater(
        call(
          (t) => api.uploadFaceTemplates(
            t,
            employee,
            consentId: agreed.id,
            embeddings: [List.filled(10, 0.1)],
          ),
        ),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.invalid,
          ),
        ),
      );
      expect((await call((t) => api.faceStatus(t, employee))).count, 6);

      // Withdrawing deletes the face data at the same moment.
      final out = await call(
        (t) => api.withdrawConsent(t, employee, agreed.id),
      );
      expect(out.templatesDeleted, 6);
      expect(out.consent.active, isFalse);
      expect(
        (await call((t) => api.faceStatus(t, employee))).enrolled,
        isFalse,
      );
      await expectLater(
        call(
          (t) => api.uploadFaceTemplates(
            t,
            employee,
            consentId: agreed.id,
            embeddings: faces(1),
          ),
        ),
        throwsA(
          isA<ServerException>().having(
            (e) => e.code,
            'code',
            'consent_required',
          ),
        ),
      );

      // Location is a separate agreement, and withdrawing it deletes nothing.
      final location = notices.singleWhere((n) => n.kind == 'location');
      final loc = await call(
        (t) => api.giveConsent(
          t,
          employee,
          kind: 'location',
          textVersion: location.version,
        ),
      );
      final gone = await call((t) => api.withdrawConsent(t, employee, loc.id));
      expect(gone.templatesDeleted, 0);
      await session.signOut();
    },
    skip: _server == null || _user == null || _password == null
        ? 'Set TRUSTPUNCH_TEST_SERVER and the seed script\'s user and password to run'
        : false,
  );

  test(
    'the server worked out her days: she reads them, but not the board',
    () async {
      final api = ServerApi(baseUrl: Uri.parse(_server!));
      final session = AuthSession(api: api, store: MemorySessionStore());
      await session.signIn(_user!, _password!);
      String key(DateTime d) =>
          '${d.year}-${d.month.toString().padLeft(2, '0')}-'
          '${d.day.toString().padLeft(2, '0')}';
      final n = DateTime.now();
      final days = await session.authorized(
        (t) => api.attendanceDays(
          t,
          from: key(n.subtract(const Duration(days: 7))),
          to: key(n),
        ),
      );
      // Set after the first test has uploaded a day and the worker has run
      // once (`python -m app.worker --once`).
      if (Platform.environment['TRUSTPUNCH_EXPECT_DAYS'] == '1') {
        final d = days.firstWhere((d) => d.punchCount == 2);
        expect(d.workedMinutes, greaterThan(0));
        expect(d.status, 'present');
        expect(d.employeeId, session.me!.employeeId);
        // The check-out from a place 1 km away carries the server's findings.
        expect(d.exceptions, contains('far_from_site'));
        expect(d.verified, isFalse);
      }

      Matcher refused() => throwsA(
        isA<ServerException>().having(
          (e) => e.problem,
          'problem',
          ServerProblem.refused,
        ),
      );
      // A worker is not who looks at the board or the queue, or verifies.
      await expectLater(session.authorized((t) => api.liveBoard(t)), refused());
      await expectLater(
        session.authorized((t) => api.attendanceExceptions(t)),
        refused(),
      );
      await expectLater(
        session.authorized((t) => api.verifyDay(t, 'made-up', version: 1)),
        refused(),
      );
    },
    skip: _server == null || _user == null || _password == null
        ? 'Set TRUSTPUNCH_TEST_SERVER and the seed script\'s user and password to run'
        : false,
  );

  test(
    'she asks for a fix, her manager approves it, and the server fixes her day',
    () async {
      final api = ServerApi(baseUrl: Uri.parse(_server!));
      final worker = AuthSession(api: api, store: MemorySessionStore());
      await worker.signIn(_user!, _password!);
      final manager = AuthSession(api: api, store: MemorySessionStore());
      await manager.signIn(_manager, _password!);
      String key(DateTime d) =>
          '${d.year}-${d.month.toString().padLeft(2, '0')}-'
          '${d.day.toString().padLeft(2, '0')}';
      final n = DateTime.now();
      final fixDay = key(n.subtract(const Duration(days: 3)));
      final takenBackDay = key(n.subtract(const Duration(days: 4)));

      Matcher refused() => throwsA(
        isA<ServerException>().having(
          (e) => e.problem,
          'problem',
          ServerProblem.refused,
        ),
      );

      // She asks to fix a forgotten check-in; nothing changes yet.
      final asked = await worker.authorized(
        (t) => api.requestCorrection(
          t,
          day: fixDay,
          type: 'checkIn',
          time: '08:00',
          reason: 'e2e: forgot to check in',
        ),
      );
      expect(asked.status, 'pending');
      expect(asked.localTime, '08:00');
      final mine = await worker.authorized((t) => api.corrections(t));
      expect(mine.map((c) => c.id), contains(asked.id));

      // She cannot decide, recommend, or read the overtime queue herself.
      await expectLater(
        worker.authorized(
          (t) => api.approveCorrection(t, asked.id, version: 1),
        ),
        refused(),
      );
      await expectLater(
        worker.authorized(
          (t) => api.recommendCorrection(t, asked.id, version: 1),
        ),
        refused(),
      );
      await expectLater(
        worker.authorized((t) => api.overtimeDays(t)),
        refused(),
      );

      // She can take one back.
      final spare = await worker.authorized(
        (t) => api.requestCorrection(
          t,
          day: takenBackDay,
          type: 'checkOut',
          time: '17:00',
          reason: 'e2e: changed my mind',
        ),
      );
      final back = await worker.authorized(
        (t) => api.withdrawCorrection(t, spare.id),
      );
      expect(back.status, 'withdrawn');

      // The manager sees hers, and approves it. A stale version is refused.
      final waiting = await manager.authorized((t) => api.corrections(t));
      final theirs = waiting.firstWhere((c) => c.id == asked.id);
      expect(theirs.name, isNotEmpty);
      await expectLater(
        manager.authorized(
          (t) =>
              api.approveCorrection(t, asked.id, version: theirs.version + 5),
        ),
        throwsA(
          isA<ServerException>().having(
            (e) => e.code,
            'code',
            'version_conflict',
          ),
        ),
      );
      final done = await manager.authorized(
        (t) => api.approveCorrection(
          t,
          asked.id,
          version: theirs.version,
          note: 'e2e: checked',
        ),
      );
      expect(done.status, 'approved');
      expect(done.decideNote, 'e2e: checked');
      // Decisions are final.
      await expectLater(
        manager.authorized(
          (t) => api.rejectCorrection(
            t,
            asked.id,
            version: done.version,
            note: 'too late',
          ),
        ),
        throwsA(isA<ServerException>()),
      );

      // Overtime waiting for the manager reads fine (there may be none).
      await manager.authorized((t) => api.overtimeDays(t));

      // After the worker has run once (`python -m app.worker --once`), her day
      // shows the corrected check-in.
      if (Platform.environment['TRUSTPUNCH_EXPECT_CORRECTION'] == '1') {
        final days = await worker.authorized(
          (t) => api.attendanceDays(t, from: fixDay, to: fixDay),
        );
        expect(days.single.punchCount, 1);
        expect(days.single.flags, contains('corrected'));
      }
    },
    skip: _server == null || _user == null || _password == null
        ? 'Set TRUSTPUNCH_TEST_SERVER and the seed script\'s user and password to run'
        : false,
  );
}
