import 'dart:math';

import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart';

/// The challenge a worker is given, picked at random each time.
///
/// Head turns only. "Blink twice" was dropped: it was the slowest and least
/// predictable challenge measured (0.4–3.9 s against about 0.8–2 s for a
/// turn), and the weaker one, since a photo with the eyes cut out can blink.
enum LivenessPrompt { turnLeft, turnRight }

/// Turns a stream of ML Kit observations into a pass/fail liveness verdict.
///
/// A still photo held to the camera cannot satisfy any of these: each prompt
/// needs a change across frames, not a single flattering reading.
class LivenessDetector {
  LivenessDetector({LivenessPrompt? prompt})
      : prompt = prompt ??
            LivenessPrompt.values[Random().nextInt(LivenessPrompt.values.length)];

  final LivenessPrompt prompt;

  /// How far the head must turn, in ML Kit's yaw degrees. Not lowered: at
  /// 15° a turn would pass inside the range the face match still treats as
  /// straight-on, and a tilted photo gets closer to passing.
  static const turnDegrees = 20.0;

  /// Frames seen before a pass is allowed, so one noisy reading can't pass.
  static const requiredFrames = 8;

  int _frames = 0;
  bool _sawFace = false;
  double _maxYaw = 0;
  double _minYaw = 0;

  bool get sawFace => _sawFace;
  int get frames => _frames;

  /// Multiple faces means we cannot tell whose face is being measured, so
  /// those frames are dropped rather than averaged together.
  void addFrame(List<Face> faces) {
    _frames++;
    if (faces.length != 1) {
      _sawFace = false;
      return;
    }
    _sawFace = true;

    final yaw = faces.first.headEulerAngleY;
    if (yaw != null) {
      if (yaw > _maxYaw) _maxYaw = yaw;
      if (yaw < _minYaw) _minYaw = yaw;
    }
  }

  /// How far the asked-for turn has got, 0 to 1. Drives the bar on screen.
  double get progress {
    final turned = switch (prompt) {
      LivenessPrompt.turnLeft => -_minYaw,
      LivenessPrompt.turnRight => _maxYaw,
    };
    return (turned / turnDegrees).clamp(0.0, 1.0);
  }

  /// The head has turned far enough, whether or not enough frames are in.
  bool get turnReached => progress >= 1;

  bool get isSatisfied => _frames >= requiredFrames && turnReached;
}
