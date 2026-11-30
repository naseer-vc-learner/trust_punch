import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart'
    show Face;

import 'face_capture_service.dart';

/// Keeps the most frontal, open-eyed view of the live face during the
/// liveness challenge, so the face that proved it is alive is the face that
/// gets matched (no separate photo).
class FramePicker {
  LiveFrame? _frame;
  Face? _face;
  double _angle = double.infinity;
  int? _lockedTo;

  LiveFrame? get frame => _frame;
  Face? get face => _face;
  bool get hasFrame => _frame != null;

  void reset() {
    _frame = null;
    _face = null;
    _angle = double.infinity;
    _lockedTo = null;
  }

  /// Keeps [face] in [frame] if it is the most frontal open-eyed view yet
  /// (and, once [lockTo] was called, of the face that passed).
  void consider(Face face, LiveFrame frame) {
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
    if (angle >= _angle) return;
    _angle = angle;
    _face = face;
    _frame = frame.copy();
  }

  /// Liveness passed on the face ML Kit tracks as [trackingId]. A pick of a
  /// different face (one swapped in mid-challenge) is dropped, and only that
  /// face counts from now on. Null (no single face in the passing frame):
  /// the face already picked, if any, is the one that counts.
  void lockTo(int? trackingId) {
    final picked = _face?.trackingId;
    if (trackingId != null && picked != null && picked != trackingId) {
      _frame = null;
      _face = null;
      _angle = double.infinity;
    }
    _lockedTo = trackingId ?? picked;
  }
}
