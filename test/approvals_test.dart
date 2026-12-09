import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/models.dart';
import 'package:trust_punch/src/connected/features/approvals/fix_punch.dart';

import 'support/rig.dart';

Correction fix(
  String id, {
  String status = 'pending',
  String type = 'checkOut',
  String day = '2026-11-29',
  String name = 'Asha Nair',
  int version = 1,
  int offset = 0,
  String? recommendNote,
  String? decideNote,
}) => Correction(
  id: id,
  version: version,
  employeeId: 'e1',
  code: 'E1',
  name: name,
  day: day,
  type: type,
  at: DateTime.parse('${day}T16:00:00Z'),
  offsetMinutes: offset,
  reason: 'Forgot to punch out',
  status: status,
  recommendNote: recommendNote,
  decideNote: decideNote,
);

AttendanceDay longDay(String id, {int overtime = 120, int version = 2}) =>
    AttendanceDay(
      id: id,
      version: version,
      employeeId: 'e1',
      code: 'E1',
      name: 'Asha Nair',
      day: '2026-11-29',
      status: 'present',
      workedMinutes: 480 + overtime,
      overtimeMinutes: overtime,
      lateMinutes: 0,
      punchCount: 2,
      state: 'off',
      flags: const ['overtime'],
      exceptions: const [],
      live: false,
      verified: false,
      reopened: false,
      payableMinutes: 480,
      overtimeState: 'pending',
    );

const supervisorPermissions = ['sites.read', 'corrections.recommend'];
const managerPermissions = [
  'sites.read',
  'corrections.approve',
  'overtime.approve',
];

void main() {
  group('reading what the server sends', () {
    test('a request, with the place\'s own clock time', () {
      final c = Correction.fromJson({
        'id': 'c1',
        'version': 3,
        'employeeId': 'e1',
        'code': 'E1',
        'name': 'Asha',
        'day': '2026-11-29',
        'type': 'checkOut',
        'at': '2026-11-29T12:05:00+00:00',
        'offsetMinutes': 240,
        'reason': 'Phone died',
        'status': 'recommended',
        'recommendNote': 'I saw him leave',
      });
      expect(c.localTime, '16:05');
      expect(c.at.isUtc, isTrue);
      expect(c.open, isTrue);
      expect(c.recommendNote, 'I saw him leave');
      expect(c.decideNote, isNull);
    });

    test('only waiting requests can be taken back', () {
      expect(fix('a').open, isTrue);
      expect(fix('a', status: 'recommended').open, isTrue);
      for (final s in ['approved', 'rejected', 'withdrawn']) {
        expect(fix('a', status: s).open, isFalse, reason: s);
      }
    });

    test('a day carries what is payable and the overtime decision', () {
      final d = AttendanceDay.fromJson({
        'id': 'd1',
        'employeeId': 'e1',
        'day': '2026-12-01',
        'status': 'present',
        'payableMinutes': 540,
        'overtimeMinutes': 120,
        'overtimeState': 'approved',
        'overtimeApprovedMinutes': 60,
      });
      expect(
        (d.payableMinutes, d.overtimeState, d.overtimeApprovedMinutes),
        (540, 'approved', 60),
      );
      final old = AttendanceDay.fromJson({
        'id': 'd2',
        'employeeId': 'e1',
        'day': '2026-12-01',
        'status': 'present',
      });
      expect(old.overtimeState, 'none');
      expect(old.overtimeApprovedMinutes, isNull);
    });

    test('words for a request\'s state', () {
      expect(correctionStatusLabel('pending'), 'Waiting for a decision');
      expect(correctionStatusLabel('approved'), contains('fixed'));
      expect(correctionStatusLabel('odd'), 'odd');
      expect(correctionKindLabel('checkIn'), 'Check-in');
      expect(correctionKindLabel('checkOut'), 'Check-out');
    });
  });

  group('asking for a fix', () {
    Future<void> openForm(WidgetTester tester, Rig rig) async {
      await showRig(tester, rig);
      await tester.tap(find.byKey(const Key('fix-punch')));
      await tester.pumpAndSettle();
    }

    Future<void> pickTime(WidgetTester tester) async {
      await tester.tap(find.byKey(const Key('fix-time')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
    }

    testWidgets('sends the day, the kind, the time and the reason', (
      tester,
    ) async {
      final rig = Rig();
      await openForm(tester, rig);
      await pickTime(tester);
      await tester.enterText(
        find.byKey(const Key('fix-reason')),
        '  My phone was off  ',
      );
      await tester.tap(find.byKey(const Key('fix-send')));
      await tester.pumpAndSettle();

      expect(rig.api.requests, ['2026-11-30|checkOut|17:00|My phone was off']);
      expect(find.byKey(const Key('fix-send')), findsNothing);
      expect(find.byKey(const Key('request-c1')), findsOneWidget);
      expect(find.text('Waiting for a decision'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('the day can go back 31 days and no further', (tester) async {
      final rig = Rig();
      await openForm(tester, rig);
      await tester.tap(find.byKey(const Key('fix-day')));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Previous month'));
      await tester.pumpAndSettle();
      // Today is 1 Dec: 31 Oct is the oldest day; 30 Oct is out of reach.
      await tester.tap(find.text('30'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
      expect(find.text('Mon 30 Nov'), findsOneWidget);

      await tester.tap(find.byKey(const Key('fix-day')));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('Previous month'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('31'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('OK'));
      await tester.pumpAndSettle();
      expect(find.text('Sat 31 Oct'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('a check-in can be asked for instead', (tester) async {
      final rig = Rig();
      await openForm(tester, rig);
      await tester.tap(find.text('Check-in'));
      await tester.pumpAndSettle();
      await pickTime(tester);
      await tester.enterText(find.byKey(const Key('fix-reason')), 'Forgot');
      await tester.tap(find.byKey(const Key('fix-send')));
      await tester.pumpAndSettle();
      expect(rig.api.requests.single, startsWith('2026-11-30|checkIn|'));
      await endRig(tester);
    });

    testWidgets('a missing time or reason is caught before sending', (
      tester,
    ) async {
      final rig = Rig();
      await openForm(tester, rig);
      await tester.enterText(find.byKey(const Key('fix-reason')), 'Forgot');
      await tester.tap(find.byKey(const Key('fix-send')));
      await tester.pumpAndSettle();
      expect(find.text('Say what time it happened.'), findsOneWidget);

      await pickTime(tester);
      await tester.enterText(find.byKey(const Key('fix-reason')), 'no');
      await tester.tap(find.byKey(const Key('fix-send')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('fix-error')), findsOneWidget);
      expect(rig.api.requests, isEmpty);
      await endRig(tester);
    });

    testWidgets('the server\'s refusal is shown and the form stays', (
      tester,
    ) async {
      final rig = Rig();
      rig.api.requestRefusal = 'There is already a request like that';
      await openForm(tester, rig);
      await pickTime(tester);
      await tester.enterText(find.byKey(const Key('fix-reason')), 'Forgot');
      await tester.tap(find.byKey(const Key('fix-send')));
      await tester.pumpAndSettle();
      expect(find.text('There is already a request like that'), findsOneWidget);
      expect(find.byKey(const Key('fix-send')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('own requests show their state, and a waiting one can be '
        'taken back', (tester) async {
      final rig = Rig();
      rig.api.correctionList = [
        fix('c1'),
        fix('c2', status: 'rejected', decideNote: 'Not on shift'),
        fix('c3', status: 'approved', day: '2026-11-27'),
      ];
      await showRig(tester, rig);
      expect(find.byKey(const Key('withdraw-c1')), findsOneWidget);
      expect(find.byKey(const Key('withdraw-c2')), findsNothing);
      expect(find.byKey(const Key('withdraw-c3')), findsNothing);
      expect(find.textContaining('Turned down · Not on shift'), findsOneWidget);

      await tester.tap(find.byKey(const Key('withdraw-c1')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['withdraw:c1']);
      expect(find.byKey(const Key('withdraw-c1')), findsNothing);
      expect(find.text('Taken back'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('offline: a message and a way to try again', (tester) async {
      final rig = Rig();
      rig.api.correctionsUnreachable = true;
      await showRig(tester, rig);
      expect(find.byKey(const Key('requests-error')), findsOneWidget);
      expect(find.textContaining('Can\'t reach the server'), findsWidgets);

      rig.api.correctionsUnreachable = false;
      rig.api.correctionList = [fix('c1')];
      await tester.tap(find.byKey(const Key('requests-retry')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('requests-error')), findsNothing);
      expect(find.byKey(const Key('request-c1')), findsOneWidget);
      await endRig(tester);
    });
  });

  group('the approvals tab follows permissions', () {
    testWidgets('a supervisor who may recommend has it', (tester) async {
      final rig = Rig(
        roles: ['supervisor'],
        permissions: supervisorPermissions,
      );
      await showRig(tester, rig);
      expect(find.text('Approvals'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('overtime alone is enough', (tester) async {
      final rig = Rig(
        roles: ['manager_l2'],
        permissions: const ['sites.read', 'overtime.approve'],
      );
      await showRig(tester, rig);
      expect(find.text('Approvals'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('without them there is no tab and no call', (tester) async {
      final rig = Rig(roles: ['supervisor']);
      await showRig(tester, rig);
      expect(find.text('Approvals'), findsNothing);
      expect(rig.api.correctionCalls, 0);
      await endRig(tester);
    });
  });

  group('a supervisor recommends', () {
    Future<void> open(WidgetTester tester, Rig rig) async {
      await showRig(tester, rig);
      await tester.tap(find.text('Approvals'));
      await tester.pumpAndSettle();
    }

    Rig rigFor() =>
        Rig(roles: ['supervisor'], permissions: supervisorPermissions);

    testWidgets('sees waiting requests, with only the first step', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.correctionList = [
        fix('c1', offset: 240),
        fix('c2', status: 'recommended'),
        fix('c3', status: 'approved'),
      ];
      await open(tester, rig);
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      expect(
        find.text('Forgot to check out: Check-out 20:00, Sun 29 Nov'),
        findsOneWidget,
      );
      expect(find.byKey(const Key('recommend-c1')), findsOneWidget);
      expect(find.byKey(const Key('approve-c1')), findsNothing);
      expect(find.byKey(const Key('reject-c1')), findsNothing);
      expect(find.byKey(const Key('correction-c2')), findsNothing);
      expect(find.byKey(const Key('correction-c3')), findsNothing);
      await endRig(tester);
    });

    testWidgets('recommending sends the version and the note', (tester) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1', version: 3)];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('recommend-c1')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const Key('decision-note')),
        '  I saw him leave  ',
      );
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['recommend:c1:3:I saw him leave']);
      expect(find.byKey(const Key('correction-c1')), findsNothing);
      expect(find.byKey(const Key('approvals-empty')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('cancelling sends nothing', (tester) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('recommend-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, isEmpty);
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('someone else got there first: told, and the list reloads', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      rig.api.decisionRefusal = 'conflict';
      final before = rig.api.correctionCalls;
      await tester.tap(find.byKey(const Key('recommend-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(find.textContaining('changed by someone else'), findsOneWidget);
      expect(rig.api.correctionCalls, greaterThan(before));
      await endRig(tester);
    });

    testWidgets('a request about oneself is refused in the server\'s words', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      rig.api.decisionRefusal = 'segregation_of_duties';
      await tester.tap(find.byKey(const Key('recommend-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(find.text('Someone else has to decide this'), findsOneWidget);
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      await endRig(tester);
    });
  });

  group('someone who may do both steps', () {
    testWidgets('can recommend a waiting request but not one already backed', (
      tester,
    ) async {
      final rig = Rig(
        roles: ['manager_l3'],
        permissions: const [
          'sites.read',
          'corrections.recommend',
          'corrections.approve',
        ],
      );
      rig.api.correctionList = [fix('c1'), fix('c2', status: 'recommended')];
      await showRig(tester, rig);
      await tester.tap(find.text('Approvals'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('recommend-c1')), findsOneWidget);
      expect(find.byKey(const Key('recommend-c2')), findsNothing);
      expect(find.byKey(const Key('approve-c2')), findsOneWidget);
      await endRig(tester);
    });
  });

  group('a manager decides', () {
    Future<void> open(WidgetTester tester, Rig rig) async {
      await showRig(tester, rig);
      await tester.tap(find.text('Approvals'));
      await tester.pumpAndSettle();
    }

    Rig rigFor() => Rig(roles: ['manager_l2'], permissions: managerPermissions);

    testWidgets('sees waiting and backed requests, and who backed them', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.correctionList = [
        fix('c1'),
        fix('c2', status: 'recommended', recommendNote: 'I saw him leave'),
      ];
      await open(tester, rig);
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      expect(find.byKey(const Key('correction-c2')), findsOneWidget);
      expect(
        find.text('Backed by a supervisor: I saw him leave'),
        findsOneWidget,
      );
      expect(find.byKey(const Key('recommend-c1')), findsNothing);
      expect(find.byKey(const Key('approve-c1')), findsOneWidget);
      expect(find.byKey(const Key('reject-c1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('approving sends the version and the note', (tester) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1', version: 2)];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-c1')));
      await tester.pumpAndSettle();
      await tester.enterText(
        find.byKey(const Key('decision-note')),
        'Checked with the gate',
      );
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['approve:c1:2:Checked with the gate']);
      expect(find.text('Asha Nair: timesheet fixed'), findsOneWidget);
      expect(find.byKey(const Key('correction-c1')), findsNothing);
      await endRig(tester);
    });

    testWidgets('turning down needs a reason', (tester) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('reject-c1')));
      await tester.pumpAndSettle();
      var confirm = tester.widget<FilledButton>(
        find.byKey(const Key('decision-confirm')),
      );
      expect(confirm.onPressed, isNull);
      await tester.enterText(find.byKey(const Key('decision-note')), '   ');
      await tester.pump();
      confirm = tester.widget<FilledButton>(
        find.byKey(const Key('decision-confirm')),
      );
      expect(confirm.onPressed, isNull);
      await tester.enterText(
        find.byKey(const Key('decision-note')),
        'Not on shift',
      );
      await tester.pump();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['reject:c1:1:Not on shift']);
      await endRig(tester);
    });

    testWidgets('an admin with two-factor is asked for a code, then it goes '
        'through', (tester) async {
      final rig = rigFor();
      rig.api.stepUpNeeded = true;
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('step-up-code')), findsOneWidget);
      await tester.enterText(find.byKey(const Key('step-up-code')), '123456');
      await tester.tap(find.byKey(const Key('step-up-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.stepUps, ['123456']);
      expect(rig.api.decisions, ['approve:c1:1:']);
      expect(find.byKey(const Key('correction-c1')), findsNothing);
      await endRig(tester);
    });

    testWidgets('a code too short to be one is not sent', (tester) async {
      final rig = rigFor();
      rig.api.stepUpNeeded = true;
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('step-up-code')), '123');
      await tester.tap(find.byKey(const Key('step-up-confirm')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('step-up-code')), findsOneWidget);
      expect(rig.api.stepUps, isEmpty);
      expect(rig.api.decisions, isEmpty);
      await endRig(tester);
    });

    testWidgets('a wrong code approves nothing and says so', (tester) async {
      final rig = rigFor();
      rig.api.stepUpNeeded = true;
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const Key('step-up-code')), '000000');
      await tester.tap(find.byKey(const Key('step-up-confirm')));
      await tester.pumpAndSettle();
      expect(find.text('That code is not right'), findsOneWidget);
      expect(rig.api.decisions, isEmpty);
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('backing out of the code box leaves it waiting, quietly', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.stepUpNeeded = true;
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, isEmpty);
      expect(rig.api.stepUps, isEmpty);
      expect(find.byType(SnackBar), findsNothing);
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('one\'s own request is refused in the server\'s words', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.correctionList = [fix('c1')];
      await open(tester, rig);
      rig.api.decisionRefusal = 'self_approval';
      await tester.tap(find.byKey(const Key('approve-c1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(find.text('You can\'t decide your own request'), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('overtime: approve it all', (tester) async {
      final rig = rigFor();
      rig.api.overtime = [longDay('o1')];
      await open(tester, rig);
      expect(find.byKey(const Key('overtime-o1')), findsOneWidget);
      expect(find.text('Paid now: 8 h 00 min'), findsOneWidget);
      await tester.tap(find.byKey(const Key('approve-overtime-o1')));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<TextField>(find.byKey(const Key('overtime-minutes')))
            .controller!
            .text,
        '120',
      );
      await tester.tap(find.byKey(const Key('overtime-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['approve-overtime:o1:2:all']);
      expect(find.byKey(const Key('overtime-o1')), findsNothing);
      await endRig(tester);
    });

    testWidgets('overtime: approve only part, never more than was worked', (
      tester,
    ) async {
      final rig = rigFor();
      rig.api.overtime = [longDay('o1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-overtime-o1')));
      await tester.pumpAndSettle();
      for (final bad in ['0', '121', 'abc', '']) {
        await tester.enterText(find.byKey(const Key('overtime-minutes')), bad);
        await tester.pump();
        expect(
          tester
              .widget<FilledButton>(find.byKey(const Key('overtime-confirm')))
              .onPressed,
          isNull,
          reason: 'minutes "$bad"',
        );
      }
      await tester.enterText(find.byKey(const Key('overtime-minutes')), '60');
      await tester.pump();
      await tester.tap(find.byKey(const Key('overtime-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['approve-overtime:o1:2:60']);
      await endRig(tester);
    });

    testWidgets('overtime: turn it down', (tester) async {
      final rig = rigFor();
      rig.api.overtime = [longDay('o1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('reject-overtime-o1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('decision-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['reject-overtime:o1:2:']);
      await endRig(tester);
    });

    testWidgets('overtime needs the code too', (tester) async {
      final rig = rigFor();
      rig.api.stepUpNeeded = true;
      rig.api.overtime = [longDay('o1')];
      await open(tester, rig);
      await tester.tap(find.byKey(const Key('approve-overtime-o1')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('overtime-confirm')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('step-up-code')), findsOneWidget);
      await tester.enterText(find.byKey(const Key('step-up-code')), '123456');
      await tester.tap(find.byKey(const Key('step-up-confirm')));
      await tester.pumpAndSettle();
      expect(rig.api.decisions, ['approve-overtime:o1:2:all']);
      await endRig(tester);
    });

    testWidgets('nothing waiting', (tester) async {
      final rig = rigFor();
      await open(tester, rig);
      expect(find.byKey(const Key('approvals-empty')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('a dead network is shown, and retry works', (tester) async {
      final rig = rigFor();
      await showRig(tester, rig);
      rig.api.correctionsUnreachable = true;
      await tester.tap(find.text('Approvals'));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('approvals-error')), findsOneWidget);
      rig.api.correctionsUnreachable = false;
      rig.api.correctionList = [fix('c1')];
      await tester.tap(find.byKey(const Key('approvals-retry')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('correction-c1')), findsOneWidget);
      await endRig(tester);
    });

    testWidgets('a manager without the overtime permission makes no overtime '
        'call', (tester) async {
      final rig = Rig(
        roles: ['manager_l2'],
        permissions: const ['sites.read', 'corrections.approve'],
      );
      rig.api.overtime = [longDay('o1')];
      await open(tester, rig);
      expect(find.byKey(const Key('overtime-o1')), findsNothing);
      await endRig(tester);
    });
  });
}
