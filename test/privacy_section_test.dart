import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'support/rig.dart';

List<double> _face(int seed) => [
  for (var i = 0; i < 192; i++) ((i * 7 + seed) % 13 - 6) / 10,
];

/// Opens the profile tab (where the privacy choices are).
Future<void> _openProfile(WidgetTester tester) async {
  await tester.tap(find.text('Profile').last);
  await tester.pumpAndSettle();
}

Future<void> _scrollTo(WidgetTester tester, Key key) async {
  await tester.ensureVisible(find.byKey(key));
  await tester.pumpAndSettle();
}

Future<void> _agreeFace(WidgetTester tester) async {
  await _scrollTo(tester, const Key('agree-face'));
  await tester.tap(find.byKey(const Key('agree-face')));
  await tester.pumpAndSettle();
  await tester.tap(find.byKey(const Key('notice-agree')));
  await tester.pumpAndSettle();
}

void main() {
  testWidgets(
    'a person with a record sees where they stand, and nothing is agreed yet',
    (tester) async {
      final rig = Rig(enrollFace: (_) async => null);
      await showRig(tester, rig);
      await _openProfile(tester);
      expect(find.text('Privacy'), findsOneWidget);
      expect(find.byKey(const Key('face-status')), findsOneWidget);
      expect(
        tester.widget<Text>(find.byKey(const Key('face-status'))).data,
        contains('Not set up'),
      );
      expect(
        tester.widget<Text>(find.byKey(const Key('location-status'))).data,
        'Not agreed.',
      );
      expect(
        find.byKey(const Key('enrol-face')),
        findsNothing,
        reason: 'no enrolling before agreeing',
      );
      expect(rig.api.uploads, isEmpty);
      await endRig(tester);
    },
  );

  testWidgets('the wording is shown in full, and "not now" records nothing', (
    tester,
  ) async {
    final rig = Rig(enrollFace: (_) async => null);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _scrollTo(tester, const Key('agree-face'));
    await tester.tap(find.byKey(const Key('agree-face')));
    await tester.pumpAndSettle();
    expect(find.text('Face recognition at work'), findsOneWidget);
    expect(
      tester.widget<Text>(find.byKey(const Key('notice-text'))).data,
      contains('face notice'),
    );
    await tester.tap(find.byKey(const Key('notice-decline')));
    await tester.pumpAndSettle();
    expect(
      tester.widget<Text>(find.byKey(const Key('face-status'))).data,
      contains('Not set up'),
    );
    expect(rig.api.uploads, isEmpty);
    await endRig(tester);
  });

  testWidgets('agree, enrol, and the face is on file', (tester) async {
    final rig = Rig(
      enrollFace: (_) async => [for (var i = 0; i < 6; i++) _face(i)],
    );
    await showRig(tester, rig);
    await _openProfile(tester);
    await _agreeFace(tester);

    expect(
      tester.widget<Text>(find.byKey(const Key('face-status'))).data,
      contains('not enrolled yet'),
    );
    await _scrollTo(tester, const Key('enrol-face'));
    expect(find.text('Enrol my face'), findsOneWidget);
    await tester.tap(find.byKey(const Key('enrol-face')));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('face-enrolled')), findsOneWidget);
    expect(
      tester.widget<Text>(find.byKey(const Key('face-status'))).data,
      contains('6 face templates'),
    );
    expect(rig.api.uploads, [List.filled(6, 192)]);
    expect(find.text('Enrol again'), findsOneWidget);
    await endRig(tester);
  });

  testWidgets('backing out of the capture screen uploads nothing', (
    tester,
  ) async {
    final rig = Rig(enrollFace: (_) async => null);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _agreeFace(tester);
    await _scrollTo(tester, const Key('enrol-face'));
    await tester.tap(find.byKey(const Key('enrol-face')));
    await tester.pumpAndSettle();
    expect(rig.api.uploads, isEmpty);
    expect(find.byKey(const Key('face-enrolled')), findsNothing);
    await endRig(tester);
  });

  testWidgets('withdrawing asks first, then deletes the face data', (
    tester,
  ) async {
    final rig = Rig(enrollFace: (_) async => [_face(1), _face(2)]);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _agreeFace(tester);
    await _scrollTo(tester, const Key('enrol-face'));
    await tester.tap(find.byKey(const Key('enrol-face')));
    await tester.pumpAndSettle();

    await _scrollTo(tester, const Key('withdraw-face'));
    await tester.tap(find.byKey(const Key('withdraw-face')));
    await tester.pumpAndSettle();
    expect(find.textContaining('deletes your face data'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    expect(rig.api.templatesDeleted, 0, reason: 'cancelling changes nothing');

    await tester.tap(find.byKey(const Key('withdraw-face')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('confirm-withdraw')));
    await tester.pumpAndSettle();
    expect(rig.api.templatesDeleted, 2);
    expect(find.byKey(const Key('face-enrolled')), findsNothing);
    expect(
      tester.widget<Text>(find.byKey(const Key('face-status'))).data,
      contains('Not set up'),
    );
    await endRig(tester);
  });

  testWidgets('wording that changed while it was open is shown again', (
    tester,
  ) async {
    final rig = Rig(enrollFace: (_) async => null);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _scrollTo(tester, const Key('agree-face'));
    await tester.tap(find.byKey(const Key('agree-face')));
    await tester.pumpAndSettle();
    rig.api.noticeVersion =
        '2027-06-01'; // changed on the server while they read
    await tester.tap(find.byKey(const Key('notice-agree')));
    await tester.pumpAndSettle();
    expect(find.textContaining('wording has just changed'), findsOneWidget);
    expect(
      tester.widget<Text>(find.byKey(const Key('face-status'))).data,
      contains('Not set up'),
    );

    await _scrollTo(tester, const Key('agree-face'));
    await tester.tap(find.byKey(const Key('agree-face')));
    await tester.pumpAndSettle();
    expect(
      tester.widget<Text>(find.byKey(const Key('notice-text'))).data,
      contains('2027-06-01'),
    );
    await tester.tap(find.byKey(const Key('notice-agree')));
    await tester.pumpAndSettle();
    expect(
      tester.widget<Text>(find.byKey(const Key('face-status'))).data,
      contains('Agreed on'),
    );
    await endRig(tester);
  });

  testWidgets('an agreement to older wording asks to read the new notice', (
    tester,
  ) async {
    final rig = Rig(enrollFace: (_) async => null);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _agreeFace(tester);
    rig.api.noticeVersion = '2027-06-01';
    await tester.drag(find.byType(ListView).first, const Offset(0, 300));
    await tester.pumpAndSettle();
    // Re-open the profile so it reloads against the new wording.
    await tester.tap(find.text('Home').last);
    await tester.pumpAndSettle();
    await _openProfile(tester);
    await _scrollTo(tester, const Key('face-old-wording'));
    expect(find.byKey(const Key('reagree-face')), findsOneWidget);
    await endRig(tester);
  });

  testWidgets('location: agree, then withdraw', (tester) async {
    final rig = Rig(enrollFace: (_) async => null);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _scrollTo(tester, const Key('agree-location'));
    await tester.tap(find.byKey(const Key('agree-location')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('notice-agree')));
    await tester.pumpAndSettle();
    expect(
      tester.widget<Text>(find.byKey(const Key('location-status'))).data,
      contains('Agreed on'),
    );
    await _scrollTo(tester, const Key('withdraw-location'));
    await tester.tap(find.byKey(const Key('withdraw-location')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('confirm-withdraw')));
    await tester.pumpAndSettle();
    expect(
      tester.widget<Text>(find.byKey(const Key('location-status'))).data,
      'Not agreed.',
    );
    await endRig(tester);
  });

  testWidgets('without a camera the enrol button is not offered', (
    tester,
  ) async {
    final rig = Rig(); // no capture screen
    await showRig(tester, rig);
    await _openProfile(tester);
    await _agreeFace(tester);
    expect(find.byKey(const Key('enrol-face')), findsNothing);
    expect(find.byKey(const Key('withdraw-face')), findsOneWidget);
    await endRig(tester);
  });

  testWidgets(
    'people who may not enrol, or have no record, see no privacy section',
    (tester) async {
      final noRight = Rig(permissions: ['sites.read']);
      await showRig(tester, noRight);
      await _openProfile(tester);
      expect(find.text('Privacy'), findsNothing);
      await endRig(tester);

      final noRecord = Rig(employeeId: null);
      await showRig(tester, noRecord);
      await _openProfile(tester);
      expect(find.text('Privacy'), findsNothing);
      await endRig(tester);
    },
  );

  testWidgets('a server that is off shows a message and recovers', (
    tester,
  ) async {
    final rig = Rig(enrollFace: (_) async => null);
    await rig.signIn();
    rig.api.unreachable = true;
    await showRig(tester, rig, signedIn: false);
    await _openProfile(tester);
    expect(find.byKey(const Key('privacy-problem')), findsOneWidget);
    rig.api.unreachable = false;
    await tester.tap(find.text('Try again'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('face-card')), findsOneWidget);
    await endRig(tester);
  });

  testWidgets('it fits a small phone', (tester) async {
    final rig = Rig(enrollFace: (_) async => null);
    await showRig(tester, rig, size: const Size(360, 640));
    await _openProfile(tester);
    await tester.drag(find.byType(ListView).first, const Offset(0, -500));
    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
    await endRig(tester);
  });

  testWidgets('no number from a face ever appears on screen', (tester) async {
    final rig = Rig(enrollFace: (_) async => [_face(3), _face(4)]);
    await showRig(tester, rig);
    await _openProfile(tester);
    await _agreeFace(tester);
    await _scrollTo(tester, const Key('enrol-face'));
    await tester.tap(find.byKey(const Key('enrol-face')));
    await tester.pumpAndSettle();
    final shown = tester
        .widgetList<Text>(find.byType(Text))
        .map((t) => t.data ?? '')
        .join(' ');
    for (final n in _face(3).take(8)) {
      expect(shown.contains('$n'), isFalse, reason: '$n');
    }
    await endRig(tester);
  });
}
