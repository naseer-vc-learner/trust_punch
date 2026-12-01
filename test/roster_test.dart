import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/server_api.dart';
import 'package:trust_punch/src/connected/core/session/auth_session.dart';
import 'package:trust_punch/src/connected/core/session/session_store.dart';
import 'package:trust_punch/src/connected/data/roster.dart';
import 'package:trust_punch/src/connected/data/roster_database.dart';
import 'package:trust_punch/src/connected/sync/roster_sync.dart';

import 'support/fake_api.dart';

void main() {
  group('the snapshot', () {
    final roster = Roster.fromJson(
      sampleRoster(
        holidays: [
          {
            'id': 'h1',
            'siteId': null,
            'day': '2026-12-02',
            'name': 'National Day',
          },
          {
            'id': 'h2',
            'siteId': 'other',
            'day': '2026-12-03',
            'name': 'Elsewhere',
          },
        ],
        weeklyOffs: [
          {
            'id': 'w1',
            'siteId': null,
            'teamId': null,
            'days': [5, 6],
            'startsOn': '2026-01-01',
            'endsOn': null,
          },
          {
            'id': 'w2',
            'siteId': 'other',
            'teamId': null,
            'days': [1],
            'startsOn': '2026-01-01',
            'endsOn': null,
          },
        ],
      ),
    );

    test('parses places, zones, shifts and the person\'s own work', () {
      expect(roster.me.employeeName, 'Asha Nair');
      expect(roster.site('s1')!.name, 'Gate A');
      expect(roster.site('s1')!.geofences.single.radiusM, 80);
      expect(roster.template('t-day')!.timeRange, '09:00–17:00');
      expect(roster.myAssignments.single.projectName, 'Tower');
      expect(roster.myAssignments.single.jobName, 'Villa');
    });

    test('a night shift says it ends the next day', () {
      final night = roster.template('t-night')!;
      expect(night.endTime, '06:00');
      expect(night.overnight, isTrue);
      expect(night.timeRange, '22:00–06:00 (next day)');
      expect(roster.template('t-day')!.overnight, isFalse);
    });

    test('a person\'s shifts by day', () {
      expect(roster.shiftsOn('2026-12-01').single.id, 'a-today');
      expect(roster.shiftsOn('2026-12-05'), isEmpty);
      expect(roster.shiftsAfter('2026-12-01').single.id, 'a-tomorrow');
      expect(roster.shiftsAfter('2026-12-02'), isEmpty);
    });

    test('only holidays that apply to them', () {
      expect(roster.holidayOn('2026-12-02')!.name, 'National Day');
      expect(roster.holidayOn('2026-12-03'), isNull); // another site's
    });

    test('weekly offs: the company\'s count, another site\'s do not', () {
      expect(roster.weeklyOffOn(DateTime(2026, 12, 4)), isTrue); // a Friday
      expect(
        roster.weeklyOffOn(DateTime(2026, 12, 7)),
        isFalse,
      ); // Monday: site "other"
      expect(roster.weeklyOffOn(DateTime(2026, 12, 2)), isFalse);
    });

    test('a smaller snapshot parses too', () {
      final small = Roster.fromJson({
        'me': {'userId': 'u'},
      });
      expect(small.sites, isEmpty);
      expect(small.shiftsOn('2026-12-01'), isEmpty);
      expect(small.weeklyOffOn(DateTime(2026, 12, 4)), isFalse);
    });
  });

  group('the roster database', () {
    test('keeps one snapshot, for one person', () {
      final db = RosterDatabase.inMemory();
      expect(db.read('u1'), isNull);
      db.write(
        CachedRoster(
          userId: 'u1',
          etag: '"a"',
          json: '{"x":1}',
          fetchedAt: DateTime.utc(2026, 12, 1, 8),
        ),
      );
      final saved = db.read('u1')!;
      expect((saved.etag, saved.json), ('"a"', '{"x":1}'));
      expect(saved.fetchedAt, DateTime.utc(2026, 12, 1, 8));
      expect(db.read('someone-else'), isNull, reason: 'never someone else\'s');

      db.write(
        CachedRoster(
          userId: 'u1',
          etag: '"b"',
          json: '{"x":2}',
          fetchedAt: DateTime.utc(2026, 12, 1, 9),
        ),
      );
      expect(db.read('u1')!.json, '{"x":2}');
    });

    test('touch moves the time only, clear forgets everything', () {
      final db = RosterDatabase.inMemory();
      db.write(
        CachedRoster(
          userId: 'u1',
          etag: '"a"',
          json: '{}',
          fetchedAt: DateTime.utc(2026, 12, 1, 8),
        ),
      );
      db.touch('u1', DateTime.utc(2026, 12, 1, 10));
      expect(db.read('u1')!.fetchedAt, DateTime.utc(2026, 12, 1, 10));
      expect(db.read('u1')!.etag, '"a"');
      db.touch('someone-else', DateTime.utc(2027));
      expect(db.read('u1')!.fetchedAt, DateTime.utc(2026, 12, 1, 10));
      db.clear();
      expect(db.read('u1'), isNull);
    });
  });

  group('syncing', () {
    late FakeApi api;
    late AuthSession session;
    late RosterDatabase db;
    late RosterSync sync;

    setUp(() async {
      api = FakeApi();
      api.accounts['asha'] = FakeAccount(
        username: 'asha',
        password: 'correct horse battery',
        displayName: 'Asha Nair',
      );
      api.rosterBody = sampleRoster();
      session = AuthSession(
        api: api,
        store: MemorySessionStore(),
        clock: () => api.now,
      );
      db = RosterDatabase.inMemory();
      sync = RosterSync(
        api: api,
        session: session,
        database: db,
        clock: () => api.now,
      );
      await session.signIn('asha', 'correct horse battery');
    });

    test('the first refresh downloads and saves the roster', () async {
      expect(sync.roster, isNull);
      await sync.refresh();
      expect(sync.roster!.me.employeeName, 'Asha Nair');
      expect(sync.fetchedAt, api.now);
      expect(sync.lastProblem, isNull);
      expect(db.read('user-asha')!.etag, '"v1"');
      expect(jsonDecode(db.read('user-asha')!.json)['schema'], 1);
    });

    test('asking again with nothing changed downloads nothing', () async {
      await sync.refresh();
      api.now = api.now.add(const Duration(minutes: 3));
      var tells = 0;
      sync.addListener(() => tells++);
      await sync.refresh();
      expect(api.rosterCalls, 2);
      expect(sync.fetchedAt, api.now, reason: 'checked again, still current');
      expect(db.read('user-asha')!.fetchedAt, api.now);
      expect(sync.roster!.shiftsOn('2026-12-01'), hasLength(1));
      expect(tells, greaterThan(0));
    });

    test('a changed roster replaces the saved one', () async {
      await sync.refresh();
      api.rosterBody = sampleRoster(todayStatus: 'accepted');
      api.rosterEtag = '"v2"';
      await sync.refresh();
      expect(sync.roster!.shiftsOn('2026-12-01').single.status, 'accepted');
      expect(db.read('user-asha')!.etag, '"v2"');
    });

    test('a restart shows the saved roster before any network', () async {
      await sync.refresh();
      final again = RosterSync(
        api: api,
        session: session,
        database: db,
        clock: () => api.now,
      );
      expect(again.roster, isNull);
      api.unreachable = true;
      again.loadSaved();
      expect(again.roster!.me.employeeName, 'Asha Nair');
      expect(again.fetchedAt, isNotNull);
    });

    test('offline keeps what was saved and says so', () async {
      await sync.refresh();
      api.unreachable = true;
      await sync.refresh();
      expect(sync.offline, isTrue);
      expect(sync.roster!.me.employeeName, 'Asha Nair');
      api.unreachable = false;
      await sync.refresh();
      expect(sync.offline, isFalse);
    });

    test('a server error leaves the saved roster alone', () async {
      await sync.refresh();
      api.failNextRoster = true;
      api.rosterEtag = '"v9"';
      await sync.refresh();
      expect(sync.lastProblem, ServerProblem.other);
      expect(sync.offline, isFalse);
      expect(sync.roster, isNotNull);
    });

    test('someone else\'s saved roster is never shown', () async {
      await sync.refresh();
      api.accounts['ben'] = FakeAccount(
        username: 'ben',
        password: 'another good phrase',
      );
      await session.signOut();
      await session.signIn('ben', 'another good phrase');
      final other = RosterSync(
        api: api,
        session: session,
        database: db,
        clock: () => api.now,
      );
      other.loadSaved();
      expect(other.roster, isNull);
    });

    test(
      'a saved roster this version cannot read is dropped, not shown',
      () async {
        db.write(
          CachedRoster(
            userId: 'user-asha',
            etag: '"x"',
            json: '{"not": "a roster"}',
            fetchedAt: api.now,
          ),
        );
        sync.loadSaved();
        expect(sync.roster, isNull);
        expect(db.read('user-asha'), isNull);
      },
    );

    test('clear forgets the roster', () async {
      await sync.refresh();
      sync.clear();
      expect(sync.roster, isNull);
      expect(db.read('user-asha'), isNull);
    });

    test('nothing happens without a signed-in person', () async {
      await session.signOut();
      await sync.refresh();
      expect(api.rosterCalls, 0);
    });
  });
}
