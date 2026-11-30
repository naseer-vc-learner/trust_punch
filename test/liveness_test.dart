import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart';
import 'package:trust_punch/src/i18n/ui_text.dart';
import 'package:trust_punch/src/services/face_capture_service.dart';
import 'package:trust_punch/src/services/liveness_detector.dart';

Face _face(double yaw) => Face(
      boundingBox: const Rect.fromLTWH(0, 0, 10, 10),
      landmarks: const {},
      contours: const {},
      headEulerAngleY: yaw,
      trackingId: 1,
    );

/// Feeds [yaws] as one-face frames.
LivenessDetector _run(LivenessPrompt prompt, List<double> yaws) {
  final d = LivenessDetector(prompt: prompt);
  for (final y in yaws) {
    d.addFrame([_face(y)]);
  }
  return d;
}

void main() {
  test('only head turns are asked for', () {
    expect(LivenessPrompt.values,
        [LivenessPrompt.turnLeft, LivenessPrompt.turnRight]);
  });

  test('a left turn passes left, not right, and only at the full angle', () {
    final steady = List.filled(LivenessDetector.requiredFrames, 0.0);
    expect(_run(LivenessPrompt.turnLeft, [...steady, -21]).isSatisfied, isTrue);
    expect(_run(LivenessPrompt.turnLeft, [...steady, 25]).isSatisfied, isFalse);
    expect(_run(LivenessPrompt.turnLeft, [...steady, -19]).isSatisfied, isFalse);
    expect(_run(LivenessPrompt.turnRight, [...steady, 21]).isSatisfied, isTrue);
    expect(_run(LivenessPrompt.turnRight, [...steady, -25]).isSatisfied, isFalse);
  });

  test('progress follows the asked-for turn only', () {
    expect(_run(LivenessPrompt.turnLeft, [-10]).progress, closeTo(0.5, 1e-9));
    expect(_run(LivenessPrompt.turnLeft, [10]).progress, 0);
    expect(_run(LivenessPrompt.turnRight, [40]).progress, 1);
  });

  test('a fast turn waits for the frame minimum, and says so', () {
    final d = _run(LivenessPrompt.turnRight, [0, 30]);
    expect(d.turnReached, isTrue);
    expect(d.isSatisfied, isFalse);
    for (var i = d.frames; i < LivenessDetector.requiredFrames; i++) {
      d.addFrame([_face(30)]);
    }
    expect(d.isSatisfied, isTrue);
  });

  test('two faces in view count as no face', () {
    final d = LivenessDetector(prompt: LivenessPrompt.turnLeft)
      ..addFrame([_face(0)]);
    expect(d.sawFace, isTrue);
    d.addFrame([_face(-30), _face(-30)]);
    expect(d.sawFace, isFalse);
    expect(d.progress, 0, reason: 'a turn by one of two faces is not used');
  });

  test('the short turn words exist in every language', () {
    for (final lang in ['en', 'hi', 'ml', 'ta', 'ur', 'bn']) {
      for (final key in [T.turnLeftNow, T.turnRightNow, T.keepFaceInView]) {
        final text = t(lang, key);
        expect(text, isNotEmpty);
        if (lang != 'en') {
          expect(text, isNot(t('en', key)), reason: '$lang $key');
        }
      }
    }
  });

  test('stream stats describe the detection rate', () {
    final s = StreamStats()
      ..arrived = 30
      ..checked = 20
      ..detecting = const Duration(milliseconds: 800);
    expect(s.describe(), matches(RegExp(r'^Frames 20 of 30 checked \(\d+/s\), detect 40 ms each$')));
    expect(StreamStats().describe(), contains('detect 0 ms each'));
  });
}
