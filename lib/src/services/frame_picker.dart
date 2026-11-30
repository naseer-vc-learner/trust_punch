import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart'
    show Face;

import 'face_capture_service.dart';

/// A frame worth matching: frontal, eyes open, of the live face.
class FrameCandidate {
  const FrameCandidate(this.frame, this.face, this.angle, this.at);

  final LiveFrame frame;
  final Face face;

  /// Smaller is more frontal (yaw + roll + half the pitch, in degrees).
  final double angle;

  /// When it was seen, since the picker started.
  final Duration at;
}

/// Keeps the most frontal, open-eyed views of the live face during the
/// liveness challenge, so the face that proved it is alive is the face that
/// gets matched (no separate photo).
///
/// Up to [keep] are kept, each from a different moment ([apart]): the most
/// frontal frame is not always the sharpest (a head moving, a blink
/// starting), and frames from the same instant share the same blur. Trying
/// a second or third frame takes about 15 ms; the photo fallback about 0.5 s.
class FramePicker {
  FramePicker();

  static const keep = 3;
  static const apart = Duration(milliseconds: 200);

  final _clock = Stopwatch()..start();
  final List<FrameCandidate> _candidates = [];
  int? _lockedTo;

  /// Most frontal first.
  List<FrameCandidate> get candidates => List.unmodifiable(_candidates);
  LiveFrame? get frame => _candidates.firstOrNull?.frame;
  Face? get face => _candidates.firstOrNull?.face;
  bool get hasFrame => _candidates.isNotEmpty;

  void reset() {
    _candidates.clear();
    _lockedTo = null;
    _clock.reset();
  }

  /// Keeps [face] in [frame] if it is among the most frontal open-eyed views
  /// (and, once [lockTo] was called, of the face that passed). [at] is for
  /// tests; normally the picker's own clock.
  void consider(Face face, LiveFrame frame, {Duration? at}) {
    final locked = _lockedTo;
    if (locked != null && face.trackingId != locked) return;
    final left = face.leftEyeOpenProbability;
    final right = face.rightEyeOpenProbability;
    if ((left != null && left < 0.5) || (right != null && right < 0.5)) return;
    final yaw = (face.headEulerAngleY ?? 90).abs();
    final roll = (face.headEulerAngleZ ?? 90).abs();
    // Pitch depends on how the phone is held (often below the face) and
    // matters least to the embedding, so it counts half and has more room.
    final pitch = (face.headEulerAngleX ?? 0).abs();
    if (yaw > 15 || roll > 15 || pitch > 25) return;
    final angle = yaw + roll + pitch / 2;
    final now = at ?? _clock.elapsed;

    bool sameMoment(FrameCandidate c) => (c.at - now).abs() < apart;
    // One frame per moment: the better one.
    if (_candidates.any((c) => sameMoment(c) && c.angle <= angle)) return;
    _candidates.removeWhere(sameMoment);
    if (_candidates.length >= keep) {
      if (angle >= _candidates.last.angle) return;
      _candidates.removeLast();
    }
    final i = _candidates.indexWhere((c) => c.angle > angle);
    _candidates.insert(i < 0 ? _candidates.length : i,
        FrameCandidate(frame.copy(), face, angle, now));
  }

  /// Liveness passed on the face ML Kit tracks as [trackingId]. Frames of a
  /// different face (one swapped in mid-challenge) are dropped, and only
  /// that face counts from now on. Null (no single face in the passing
  /// frame): the most frontal face already kept is the one that counts.
  void lockTo(int? trackingId) {
    final id = trackingId ?? face?.trackingId;
    if (id != null) {
      _candidates.removeWhere(
          (c) => c.face.trackingId != null && c.face.trackingId != id);
    }
    _lockedTo = id;
  }
}
