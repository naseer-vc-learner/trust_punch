import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/app/connected_gate.dart';
import 'package:trust_punch/src/connected/core/session/auth_session.dart';
import 'package:trust_punch/src/connected/core/session/session_store.dart';
import 'package:trust_punch/src/connected/data/roster_database.dart';
import 'package:trust_punch/src/connected/sync/roster_sync.dart';

import 'support/fake_api.dart';

const _password = 'correct horse battery';

/// Everything a screen needs, wired the way main_connected.dart wires it.
class _Rig {
  _Rig({
    List<String> roles = const ['staff'],
    String? mfaCode,
    bool mustChange = false,
    bool mfaSetupRequired = false,
    Map<String, dynamic>? roster,
  }) {
    api.accounts['asha'] = FakeAccount(
      username: 'asha',
      password: _password,
      displayName: 'Asha Nair',
      roles: roles,
      mfaCode: mfaCode,
      mustChange: mustChange,
      mfaSetupRequired: mfaSetupRequired,
      employeeId: 'e1',
    );
    api.rosterBody = roster ?? sampleRoster();
    store = MemorySessionStore();
    database = RosterDatabase.inMemory();
    session = AuthSession(
      api: api,
      store: store,
      clock: () => api.now,
      onSignedOut: () async => sync.clear(),
    );
    sync = RosterSync(
      api: api,
      session: session,
      database: database,
      clock: () => api.now,
    );
  }

  final api = FakeApi();
  late final MemorySessionStore store;
  late final RosterDatabase database;
  late final AuthSession session;
  late final RosterSync sync;
  int punchingOpened = 0;

  Widget app({String today = '2026-12-01', String currentVersion = '1.0.0'}) =>
      MaterialApp(
        home: ConnectedGate(
          api: api,
          session: session,
          rosterSync: sync,
          openPunching: (_) => punchingOpened++,
          currentVersion: currentVersion,
          clock: () => DateTime.parse('${today}T09:30:00'),
        ),
      );

  Future<void> signIn() => session.signIn('asha', _password);
}

Future<void> _show(
  WidgetTester tester,
  _Rig rig, {
  bool signedIn = true,
  String today = '2026-12-01',
  String version = '1.0.0',
  Size size = const Size(800, 1800),
}) async {
  // A tall screen, so a list shows all of its rows (it builds only what is on
  // screen); the small-phone test asks for its own size.
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  if (signedIn) await rig.signIn();
  await tester.pumpWidget(rig.app(today: today, currentVersion: version));
  await tester.pumpAndSettle();
}

Future<void> _end(WidgetTester tester) async {
  // Remove the app so its timers stop before the test ends.
  await tester.pumpWidget(const SizedBox());
}

void main() {
  testWidgets('signed out: the sign-in screen, then the staff home', (
    tester,
  ) async {
    final rig = _Rig();
    await _show(tester, rig, signedIn: false);
    expect(find.text('Sign in'), findsWidgets);
    expect(find.byKey(const Key('open-punching')), findsOneWidget);

    await tester.enterText(find.byKey(const Key('username')), 'asha');
    await tester.enterText(find.byKey(const Key('password')), _password);
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('greeting')), findsOneWidget);
    expect(find.text('Hi Asha'), findsOneWidget);
    expect(find.byKey(const Key('username')), findsNothing);
    await _end(tester);
  });

  testWidgets('a wrong password shows a message and stays on sign-in', (
    tester,
  ) async {
    final rig = _Rig();
    await _show(tester, rig, signedIn: false);
    await tester.enterText(find.byKey(const Key('username')), 'asha');
    await tester.enterText(find.byKey(const Key('password')), 'wrong');
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('error')), findsOneWidget);
    expect(find.textContaining('Wrong username or password'), findsOneWidget);
    expect(find.byKey(const Key('username')), findsOneWidget);
    await _end(tester);
  });

  testWidgets('no server: a clear message, not a crash', (tester) async {
    final rig = _Rig();
    rig.api.unreachable = true;
    await _show(tester, rig, signedIn: false);
    await tester.enterText(find.byKey(const Key('username')), 'asha');
    await tester.enterText(find.byKey(const Key('password')), _password);
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(find.textContaining('Can\'t reach the server'), findsOneWidget);
    await _end(tester);
  });

  testWidgets('a role with two-factor asks for the code, then opens its home', (
    tester,
  ) async {
    final rig = _Rig(roles: ['admin_l1'], mfaCode: '123456');
    await _show(tester, rig, signedIn: false);
    await tester.enterText(find.byKey(const Key('username')), 'asha');
    await tester.enterText(find.byKey(const Key('password')), _password);
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('code')), findsOneWidget);
    expect(find.byKey(const Key('password')), findsNothing);

    await tester.enterText(find.byKey(const Key('code')), '000000');
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('error')), findsOneWidget); // still waiting

    await tester.enterText(find.byKey(const Key('code')), '123456');
    await tester.tap(find.byKey(const Key('submit')));
    await tester.pumpAndSettle();
    expect(find.text('Company'), findsWidgets);
    await _end(tester);
  });

  group('the home for each role', () {
    for (final (role, title) in [
      ('supervisor', 'My crew'),
      ('manager_l3', 'My team'),
      ('manager_l1', 'My team'),
      ('admin_l3', 'Company'),
      ('admin_l1', 'Company'),
    ]) {
      testWidgets('$role gets "$title", with the roster and the way to punch', (
        tester,
      ) async {
        final rig = _Rig(
          roles: [role],
          roster: sampleRoster(
            people: [
              {
                'id': 'e1',
                'code': 'E1',
                'name': 'Asha Nair',
                'type': 'employee',
                'homeSiteId': 's1',
                'teamId': null,
              },
              {
                'id': 'e2',
                'code': 'E2',
                'name': 'Ben',
                'type': 'employee',
                'homeSiteId': 's1',
                'teamId': null,
              },
            ],
          ),
        );
        await _show(tester, rig);
        expect(find.text(title), findsWidgets);
        expect(find.text('Hi Asha'), findsOneWidget);
        expect(find.byKey(const Key('role-label')), findsOneWidget);
        expect(find.text('Gate A'), findsOneWidget);
        expect(
          find.descendant(
            of: find.byKey(const Key('count-people')),
            matching: find.text('2'),
          ),
          findsOneWidget,
        );
        expect(
          find.descendant(
            of: find.byKey(const Key('count-sites')),
            matching: find.text('1'),
          ),
          findsOneWidget,
        );
        expect(find.byKey(const Key('coming-soon')), findsOneWidget);
        await tester.ensureVisible(find.byKey(const Key('open-punching')));
        await tester.tap(find.byKey(const Key('open-punching')));
        expect(rig.punchingOpened, 1);
        await _end(tester);
      });
    }

    testWidgets('someone with no role gets "no access yet"', (tester) async {
      final rig = _Rig(roles: []);
      await _show(tester, rig);
      expect(find.text('No access yet'), findsOneWidget);
      expect(find.byKey(const Key('greeting')), findsNothing);
      await _end(tester);
    });

    testWidgets('the highest role wins', (tester) async {
      final rig = _Rig(roles: ['staff', 'supervisor', 'manager_l2']);
      await _show(tester, rig);
      expect(find.text('My team'), findsWidgets);
      await _end(tester);
    });
  });

  group('before the home', () {
    testWidgets('a password someone else chose must be changed first', (
      tester,
    ) async {
      final rig = _Rig(mustChange: true);
      await _show(tester, rig);
      expect(find.text('Choose your password'), findsOneWidget);
      expect(find.byKey(const Key('greeting')), findsNothing);

      await tester.enterText(find.byKey(const Key('current')), _password);
      await tester.enterText(
        find.byKey(const Key('new')),
        'a brand new password',
      );
      await tester.enterText(
        find.byKey(const Key('again')),
        'something different',
      );
      await tester.tap(find.byKey(const Key('save')));
      await tester.pumpAndSettle();
      expect(find.textContaining('are different'), findsOneWidget);

      await tester.enterText(
        find.byKey(const Key('again')),
        'a brand new password',
      );
      await tester.tap(find.byKey(const Key('save')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('greeting')), findsOneWidget);
      await _end(tester);
    });

    testWidgets('a weak new password shows the server\'s reason', (
      tester,
    ) async {
      final rig = _Rig(mustChange: true);
      await _show(tester, rig);
      await tester.enterText(find.byKey(const Key('current')), _password);
      await tester.enterText(find.byKey(const Key('new')), 'short');
      await tester.enterText(find.byKey(const Key('again')), 'short');
      await tester.tap(find.byKey(const Key('save')));
      await tester.pumpAndSettle();
      expect(
        tester.widget<Text>(find.byKey(const Key('error'))).data,
        contains('at least 12'),
      );
      expect(find.text('Choose your password'), findsOneWidget);
      await _end(tester);
    });

    testWidgets('a role that must use two-factor but has not set it up', (
      tester,
    ) async {
      final rig = _Rig(roles: ['admin_l2'], mfaSetupRequired: true);
      await _show(tester, rig);
      expect(find.text('Two-factor sign-in needed'), findsOneWidget);
      await tester.tap(find.text('Sign out'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('username')), findsOneWidget);
      await _end(tester);
    });

    testWidgets('an app older than the server accepts is stopped', (
      tester,
    ) async {
      final rig = _Rig();
      rig.api.minAppVersion = '2.0.0';
      await _show(tester, rig, signedIn: false, version: '1.0.0');
      expect(find.text('Update needed'), findsOneWidget);
      expect(find.textContaining('2.0.0'), findsOneWidget);
      expect(find.byKey(const Key('username')), findsNothing);
      await _end(tester);
    });

    testWidgets('an app that is new enough carries on', (tester) async {
      final rig = _Rig();
      rig.api.minAppVersion = '1.0.0';
      await _show(tester, rig, signedIn: false, version: '1.0.0');
      expect(find.text('Update needed'), findsNothing);
      expect(find.byKey(const Key('username')), findsOneWidget);
      await _end(tester);
    });

    testWidgets(
      'not reaching the server for the version check does not block',
      (tester) async {
        final rig = _Rig();
        rig.api.unreachable = true;
        await _show(tester, rig, signedIn: false);
        expect(find.byKey(const Key('username')), findsOneWidget);
        await _end(tester);
      },
    );
  });

  group('the staff home', () {
    testWidgets('today\'s shift, what is coming, and the work', (tester) async {
      final rig = _Rig();
      await _show(tester, rig);
      expect(find.text('Tuesday, 1 December'), findsOneWidget);
      expect(find.text('Day'), findsOneWidget);
      expect(find.textContaining('09:00–17:00'), findsOneWidget);
      expect(
        find.text('Waiting for you'),
        findsNWidgets(2),
      ); // today and tomorrow
      expect(find.textContaining('Night'), findsOneWidget);
      expect(find.textContaining('22:00–06:00 (next day)'), findsOneWidget);
      expect(find.text('Tower'), findsOneWidget);
      expect(find.text('Mason · Villa'), findsOneWidget);
      expect(find.text('Gate A'), findsWidgets);
      await _end(tester);
    });

    testWidgets('no shift today, and nothing coming up', (tester) async {
      final rig = _Rig();
      await _show(tester, rig, today: '2026-12-20');
      expect(find.byKey(const Key('no-shift-today')), findsOneWidget);
      expect(find.byKey(const Key('no-upcoming')), findsOneWidget);
      await _end(tester);
    });

    testWidgets('accepting a shift tells the server and updates the card', (
      tester,
    ) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.byKey(const Key('accept-a-today')));
      await tester.pumpAndSettle();
      expect(rig.api.answers, ['a-today:accept']);
      expect(find.text('Accepted'), findsOneWidget);
      expect(find.byKey(const Key('accept-a-today')), findsNothing);
      await _end(tester);
    });

    testWidgets('declining asks for an optional reason first', (tester) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.byKey(const Key('decline-a-today')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('decline-reason')), 'family');
      await tester.tap(find.byKey(const Key('decline-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.answers, ['a-today:decline:family']);
      expect(find.text('Declined'), findsOneWidget);
      await _end(tester);
    });

    testWidgets('cancelling the decline sends nothing', (tester) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.byKey(const Key('decline-a-today')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(rig.api.answers, isEmpty);
      await _end(tester);
    });

    testWidgets('a holiday shows on the day', (tester) async {
      final rig = _Rig(
        roster: sampleRoster(
          holidays: [
            {
              'id': 'h1',
              'siteId': null,
              'day': '2026-12-01',
              'name': 'National Day',
            },
          ],
        ),
      );
      await _show(tester, rig);
      expect(find.byKey(const Key('holiday-chip')), findsOneWidget);
      expect(find.text('National Day'), findsOneWidget);
      await _end(tester);
    });

    testWidgets('a weekly off shows on the day', (tester) async {
      final rig = _Rig(
        roster: sampleRoster(
          weeklyOffs: [
            {
              'id': 'w1',
              'siteId': null,
              'teamId': null,
              'days': [2],
              'startsOn': '2026-01-01',
              'endsOn': null,
            },
          ],
        ),
      );
      await _show(tester, rig); // 1 December 2026 is a Tuesday
      expect(find.byKey(const Key('off-chip')), findsOneWidget);
      await _end(tester);
    });

    testWidgets('offline, it shows what was saved and says so', (tester) async {
      final rig = _Rig();
      await rig.signIn();
      await rig.sync.refresh(); // the roster is saved
      rig.api.unreachable = true;
      await tester.pumpWidget(rig.app());
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('offline-banner')), findsOneWidget);
      expect(find.textContaining('offline'), findsWidgets);
      expect(
        find.text('Day'),
        findsOneWidget,
        reason: 'the saved roster still shows',
      );
      await _end(tester);
    });

    testWidgets('before the first download it says so', (tester) async {
      final rig = _Rig();
      rig.api.failNextRoster = true;
      rig.api.rosterEtag = '"v0"';
      await _show(tester, rig);
      expect(find.textContaining('not been downloaded'), findsOneWidget);
      await _end(tester);
    });

    testWidgets('the punching button opens the existing punching screens', (
      tester,
    ) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.byKey(const Key('open-punching')));
      expect(rig.punchingOpened, 1);
      await _end(tester);
    });

    testWidgets('it fits a small phone', (tester) async {
      final rig = _Rig();
      await _show(tester, rig, size: const Size(360, 640));
      expect(tester.takeException(), isNull);
      await tester.drag(find.byType(ListView).first, const Offset(0, -400));
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
      await _end(tester);
    });
  });

  group('the profile', () {
    testWidgets('shows who is signed in and changes the phone number', (
      tester,
    ) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.text('Profile').last);
      await tester.pumpAndSettle();
      expect(find.text('Asha Nair'), findsWidgets);
      expect(find.text('Not set'), findsOneWidget);

      await tester.tap(find.byKey(const Key('edit-phone')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const Key('phone-field')),
        '+971501234567',
      );
      await tester.tap(find.byKey(const Key('phone-save')));
      await tester.pumpAndSettle();
      expect(find.text('+971501234567'), findsOneWidget);
      expect(rig.api.accounts['asha']!.phone, '+971501234567');
      await _end(tester);
    });

    testWidgets('a number the server refuses is explained, not saved', (
      tester,
    ) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.text('Profile').last);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('edit-phone')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('phone-field')), 'call me');
      await tester.tap(find.byKey(const Key('phone-save')));
      await tester.pumpAndSettle();
      expect(find.textContaining('doesn\'t look like a phone'), findsOneWidget);
      expect(rig.api.accounts['asha']!.phone, isNull);
      await _end(tester);
    });

    testWidgets('signing out wipes the session and the saved roster', (
      tester,
    ) async {
      final rig = _Rig();
      await _show(tester, rig);
      expect(rig.database.read('user-asha'), isNotNull);
      await tester.tap(find.text('Profile').last);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('sign-out')));
      await tester.pumpAndSettle();
      expect(find.text('Sign out?'), findsOneWidget);
      await tester.tap(find.byKey(const Key('confirm-sign-out')));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('username')), findsOneWidget);
      expect(rig.store.session, isNull);
      expect(rig.database.read('user-asha'), isNull);
      expect(rig.sync.roster, isNull);
      expect(rig.api.loggedOut, ['asha']);
      await _end(tester);
    });

    testWidgets('cancelling the sign-out keeps everything', (tester) async {
      final rig = _Rig();
      await _show(tester, rig);
      await tester.tap(find.text('Profile').last);
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('sign-out')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(rig.store.session, isNotNull);
      expect(rig.api.logouts, 0);
      await _end(tester);
    });
  });

  testWidgets('the session ending on the server returns to sign-in', (
    tester,
  ) async {
    final rig = _Rig();
    await _show(tester, rig);
    rig.api.endSessions('asha');
    rig.api.now = rig.api.now.add(const Duration(minutes: 14, seconds: 30));
    await rig.sync.refresh(); // the next background refresh finds it ended
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('username')), findsOneWidget);
    expect(rig.store.session, isNull);
    await _end(tester);
  });
}
