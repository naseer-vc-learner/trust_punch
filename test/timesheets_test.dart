import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/models.dart';
import 'package:trust_punch/src/connected/features/timesheets/day_text.dart';

import 'support/rig.dart';

AttendanceDay day(
  String id,
  String date, {
  String name = 'Asha Nair',
  String status = 'present',
  int worked = 480,
  int late = 0,
  int punches = 2,
  List<String> exceptions = const [],
  bool live = false,
  bool reopened = false,
  int version = 1,
}) => AttendanceDay(
  id: id,
  version: version,
  employeeId: 'e1',
  code: 'E1',
  name: name,
  day: date,
  status: status,
  workedMinutes: worked,
  overtimeMinutes: 0,
  lateMinutes: late,
  punchCount: punches,
  state: 'off',
  flags: exceptions,
  exceptions: exceptions,
  live: live,
  verified: false,
  reopened: reopened,
);

const watcher = ['sites.read', 'attendance.live', 'attendance.verify'];

void main() {
  group('reading what the server sends', () {
    test('a day, with fields it did not send filled in safely', () {
      final d = AttendanceDay.fromJson({
        'id': 'd1',
        'employeeId': 'e1',
        'day': '2026-12-01',
        'status': 'present',
        'workedMinutes': 485,
        'reopenedAt': '2026-12-02T08:00:00+00:00',
        'exceptions': ['missing_check_out'],
      });
      expect(d.workedMinutes, 485);
      expect(d.version, 1);
      expect(d.state, 'off');
      expect(d.exceptions, ['missing_check_out']);
      expect(d.reopened, isTrue);
      expect(d.verified, isFalse);
    });

    test('the board and its counts', () {
      final b = LiveBoard.fromJson({
        'day': '2026-12-01',
        'counts': {'working': 2, 'done': 1},
        'people': [
          {
            'employeeId': 'e1',
            'code': 'E1',
            'name': 'Asha',
            'state': 'working',
            'workedMinutes': 50,
            'lateMinutes': 12,
            'since': '2026-12-01T04:00:00+00:00',
          },
        ],
      });
      expect(b.count('working'), 2);
      expect(b.count('absent'), 0);
      expect(b.people.single.lateMinutes, 12);
      expect(b.people.single.since!.isUtc, isTrue);
    });
  });

  group('plain words', () {
    test('hours', () {
      expect(hoursText(0), '0 min');
      expect(hoursText(45), '45 min');
      expect(hoursText(485), '8 h 05 min');
      expect(hoursText(600), '10 h 00 min');
    });

    test('statuses and findings have words, and unknown ones still read', () {
      expect(statusLabel('in_progress'), 'Working now');
      expect(statusLabel('half_day'), 'Half day');
      expect(exceptionLabel('missing_check_out'), 'No check-out');
      expect(exceptionLabel('something_new'), 'something new');
      expect(dayLabel('2026-12-08'), 'Tue 8 Dec');
      expect(dayLabel('garbage'), 'garbage');
    });
  });

  group('a worker\'s last week', () {
    testWidgets('lists the days the server worked out, today first', (
      tester,
    ) async {
      final rig = Rig();
      rig.api.days = [
        day('d2', '2026-12-01', status: 'in_progress', worked: 95, punches: 1),
        day('d1', '2026-11-30', late: 15, worked: 470),
        day('old', '2026-11-20'),
      ];
      await showRig(tester, rig);
      expect(find.byKey(const Key('recent-days')), findsOneWidget);
      expect(find.byKey(const Key('recent-2026-12-01')), findsOneWidget);
      expect(find.textContaining('Working now · 1 h 35 min'), findsOneWidget);
      expect(find.textContaining('late 15 min'), findsOneWidget);
      expect(find.byKey(const Key('recent-2026-11-20')), findsNothing);
      await endRig(tester);
    });

    testWidgets('a week with nothing in it says so', (tester) async {
      final rig = Rig();
      await showRig(tester, rig);
      expect(find.byKey(const Key('recent-days-empty')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('offline: a message and a way to try again', (tester) async {
      final rig = Rig();
      rig.api.daysUnreachable = true;
      await showRig(tester, rig);
      expect(find.byKey(const Key('recent-days-error')), findsOneWidget);
      expect(find.textContaining('Can\'t reach the server'), findsWidgets);

      rig.api.daysUnreachable = false;
      rig.api.days = [day('d1', '2026-12-01')];
      await tester.tap(find.byKey(const Key('recent-days-retry')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('recent-days-error')), findsNothing);
      expect(find.byKey(const Key('recent-2026-12-01')), findsOneWidget);
      await endRig(tester);
    });
  });

  group('tabs follow permissions', () {
    testWidgets('a supervisor with both permissions gets both tabs', (
      tester,
    ) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      await showRig(tester, rig);
      expect(find.text('Today'), findsOneWidget);
      expect(find.text('To check'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('without them, no tabs for them and no calls made', (
      tester,
    ) async {
      final rig = Rig(roles: ['supervisor']);
      await showRig(tester, rig);
      expect(find.text('Today'), findsNothing);
      expect(find.text('To check'), findsNothing);
      expect(rig.api.boardCalls, 0);
      await endRig(tester);
    });

    testWidgets('only the board when the person may not verify', (
      tester,
    ) async {
      final rig = Rig(
        roles: ['manager_l1'],
        permissions: ['sites.read', 'attendance.live'],
      );
      await showRig(tester, rig);
      expect(find.text('Today'), findsOneWidget);
      expect(find.text('To check'), findsNothing);
      await endRig(tester);
    });
  });

  group('the live board', () {
    LivePerson person(
      String id,
      String name,
      String state, {
      int worked = 0,
      int late = 0,
      DateTime? since,
    }) => LivePerson(
      employeeId: id,
      code: id.toUpperCase(),
      name: name,
      state: state,
      workedMinutes: worked,
      lateMinutes: late,
      since: since,
    );

    testWidgets('counts and the people under each heading', (tester) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.board = LiveBoard(
        day: '2026-12-01',
        counts: const {'working': 1, 'break': 1, 'expected': 1, 'done': 1},
        people: [
          person(
            'e1',
            'Ana',
            'working',
            worked: 75,
            late: 12,
            since: DateTime.utc(2026, 12, 1, 4, 5),
          ),
          person('e2', 'Bo', 'break', worked: 120),
          person('e3', 'Cy', 'expected'),
          person('e4', 'Di', 'done', worked: 480),
        ],
      );
      await showRig(tester, rig);
      await tester.tap(find.text('Today'));
      await tester.pumpAndSettle();

      expect(find.text('1 working'), findsOneWidget);
      expect(find.text('1 on break'), findsOneWidget);
      expect(find.text('0 absent'), findsOneWidget);
      expect(find.text('Expected, not in yet'), findsOneWidget);
      expect(find.text('Ana (E1)'), findsOneWidget);
      expect(find.textContaining('1 h 15 min'), findsOneWidget);
      expect(find.textContaining('late 12 min'), findsOneWidget);
      expect(find.byKey(const Key('live-person-e3')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('a quiet day', (tester) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      await showRig(tester, rig);
      await tester.tap(find.text('Today'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('live-empty')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('a refusal or a dead network is shown, and retry works', (
      tester,
    ) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.boardRefused = true;
      await showRig(tester, rig);
      await tester.tap(find.text('Today'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('live-error')), findsOneWidget);
      expect(find.textContaining('permission'), findsOneWidget);

      rig.api.boardRefused = false;
      await tester.tap(find.byKey(const Key('live-retry')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('live-error')), findsNothing);
      expect(find.byKey(const Key('live-empty')), findsOneWidget);
      await endRig(tester);
    });
  });

  group('the exception queue', () {
    Future<void> open(WidgetTester tester, Rig rig) async {
      await showRig(tester, rig);
      await tester.tap(find.text('To check'));
      await tester.pumpAndSettle();
    }

    testWidgets('lists days with the reasons in plain words', (tester) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.exceptions = [
        day(
          'd1',
          '2026-11-29',
          exceptions: ['missing_check_out', 'rooted_device'],
          version: 4,
        ),
        day(
          'd2',
          '2026-11-28',
          status: 'absent',
          punches: 0,
          worked: 0,
          exceptions: ['absent'],
          reopened: true,
        ),
      ];
      await open(tester, rig);
      expect(find.byKey(const Key('exception-d1')), findsOneWidget);
      expect(find.text('No check-out'), findsOneWidget);
      expect(find.text('The phone looked tampered with'), findsOneWidget);
      expect(find.text('Absent'), findsWidgets);
      expect(find.text('Changed after it was checked'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('marking a day checked sends the version and the note', (
      tester,
    ) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.exceptions = [
        day('d1', '2026-11-29', exceptions: ['missing_check_out'], version: 4),
        day('d2', '2026-11-28', exceptions: ['clock_suspect']),
      ];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('verify-d1')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const Key('verify-note')),
        '  Rang him  ',
      );
      await tester.tap(find.byKey(const Key('verify-confirm')));
      await tester.pumpAndSettle();

      expect(rig.api.verifications, ['d1:4:Rang him']);
      expect(find.byKey(const Key('exception-d1')), findsNothing);
      expect(find.byKey(const Key('exception-d2')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('cancelling sends nothing', (tester) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.exceptions = [
        day('d1', '2026-11-29', exceptions: ['absent']),
      ];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('verify-d1')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(rig.api.verifications, isEmpty);
      expect(find.byKey(const Key('exception-d1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('a day that changed meanwhile reloads the list', (
      tester,
    ) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.exceptions = [
        day('d1', '2026-11-29', exceptions: ['absent']),
      ];
      await open(tester, rig);
      rig.api.verifyRefusal = 'version_conflict';
      rig.api.exceptions = [
        day('d1', '2026-11-29', exceptions: ['absent'], version: 2),
      ];
      await tester.tap(find.byKey(const Key('verify-d1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('verify-confirm')));
      await tester.pumpAndSettle();
      expect(
        find.text('That day changed. The list has been refreshed.'),
        findsOneWidget,
      );
      // Still listed, now with the version the server holds.
      rig.api.verifyRefusal = null;
      await tester.pumpAndSettle(const Duration(seconds: 5));
      await tester.tap(find.byKey(const Key('verify-d1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('verify-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.verifications.last, 'd1:2:');
      await endRig(tester);
    });

    testWidgets('your own day is refused, with the server\'s words', (
      tester,
    ) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      rig.api.exceptions = [
        day('d1', '2026-11-29', exceptions: ['absent']),
      ];
      rig.api.verifyRefusal = 'self_verification';
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('verify-d1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('verify-confirm')));
      await tester.pumpAndSettle();
      expect(find.text('You can\'t verify your own day'), findsOneWidget);
      expect(find.byKey(const Key('exception-d1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('nothing to check', (tester) async {
      final rig = Rig(roles: ['supervisor'], permissions: watcher);
      await open(tester, rig);
      expect(find.byKey(const Key('exceptions-empty')), findsOneWidget);
      await endRig(tester);
    });
  });
}
