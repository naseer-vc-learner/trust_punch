import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/models/attendance.dart';
import 'package:trust_punch/src/screens/punch_result_screen.dart';
import 'package:trust_punch/src/services/punch_timings.dart';

PunchTimings _sample() => PunchTimings()
  ..add('GPS fix', const Duration(milliseconds: 2400))
  ..add('Open camera', const Duration(milliseconds: 800))
  ..add('Liveness (blinkTwice)', const Duration(milliseconds: 2100),
      person: true)
  ..add('Photo → face numbers', const Duration(milliseconds: 1500))
  ..add('Decode JPEG', const Duration(milliseconds: 900), detail: true)
  ..add('Run face model', const Duration(milliseconds: 40), detail: true)
  ..add('Save punch', const Duration(microseconds: 400));

void main() {
  test('app and worker time are kept apart; details are not counted twice',
      () {
    final t = _sample();
    expect(t.appTime, const Duration(milliseconds: 4700, microseconds: 400));
    expect(t.personTime, const Duration(milliseconds: 2100));
  });

  test('a timed step is measured even when it fails', () async {
    final t = PunchTimings();
    await expectLater(
      t.time('GPS fix', () async => throw StateError('no fix')),
      throwsStateError,
    );
    expect(t.steps.single.label, 'GPS fix');
  });

  test('the console line names the build mode and every step', () {
    final line = _sample().summary();
    expect(line, startsWith('TIMING [debug] saved · total'));
    expect(line, contains('GPS fix 2.40 s'));
    expect(line, contains('Save punch 0.4 ms'));
    expect(line, isNot(contains('Decode JPEG')), reason: 'details stay on screen');
  });

  test('short steps in ms, long ones in seconds', () {
    expect(formatTiming(const Duration(microseconds: 1500)), '1.5 ms');
    expect(formatTiming(const Duration(milliseconds: 45)), '45 ms');
    expect(formatTiming(const Duration(milliseconds: 820)), '0.82 s');
  });

  testWidgets('green screen lists the steps; a tap on them holds it',
      (tester) async {
    // An iPhone 12-sized screen (390 × 844 points).
    tester.view.physicalSize = const Size(1170, 2532);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.reset);
    final t = _sample()..finish();
    await tester.pumpWidget(MaterialApp(
      home: Builder(
        builder: (context) => Scaffold(
          body: TextButton(
            onPressed: () => Navigator.of(context).push(MaterialPageRoute(
              builder: (_) => PunchSuccessScreen(
                lang: 'en',
                workerName: 'Asha',
                type: PunchType.checkIn,
                siteName: 'Gate A',
                at: DateTime(2027, 3, 2, 7),
                timings: t,
              ),
            )),
            child: const Text('go'),
          ),
        ),
      ),
    ));
    await tester.tap(find.text('go'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 400));

    expect(find.text('Timings · debug · tap to keep'), findsOneWidget);
    expect(find.text('GPS fix'), findsOneWidget);
    expect(find.text('Decode JPEG'), findsOneWidget);
    expect(find.text('App working'), findsOneWidget);

    await tester.tap(find.text('GPS fix'));
    await tester.pump(const Duration(seconds: 10));
    expect(find.text('Asha'), findsOneWidget, reason: 'held open past 5 s');
    expect(find.text('Held: tap Close when done'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('the copy button copies the console line', (tester) async {
    String? copied;
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      SystemChannels.platform,
      (call) async {
        if (call.method == 'Clipboard.setData') {
          copied = (call.arguments as Map)['text'] as String;
        }
        return null;
      },
    );
    final t = _sample();
    await tester.pumpWidget(MaterialApp(
      home: Scaffold(
        body: SizedBox(height: 500, child: PunchTimingsPanel(timings: t)),
      ),
    ));
    await tester.tap(find.byTooltip('Copy'));
    expect(copied, startsWith('TIMING [debug]'));
  });

  testWidgets('red screen shows where the time went before the refusal',
      (tester) async {
    await tester.pumpWidget(MaterialApp(
      home: PunchFailureView(
        message: 'Too far',
        lang: 'en',
        onRetry: () {},
        onClose: () {},
        timings: _sample(),
      ),
    ));
    expect(find.text('Timings · debug'), findsOneWidget);
    expect(find.text('GPS fix'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
