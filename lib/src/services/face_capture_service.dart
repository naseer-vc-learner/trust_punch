import 'dart:io';

import 'package:camera/camera.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/painting.dart' show Size;
import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart';

/// One camera frame as the stream delivered it: raw pixels plus what is
/// needed to read them (iOS bgra8888, Android nv21) and turn them upright.
class LiveFrame {
  const LiveFrame({
    required this.bytes,
    required this.width,
    required this.height,
    required this.bytesPerRow,
    required this.isNv21,
    required this.rotation,
  });

  final Uint8List bytes;
  final int width;
  final int height;
  final int bytesPerRow;
  final bool isNv21;

  /// Degrees to turn the frame clockwise to make it upright; the same value
  /// ML Kit is given, so its face boxes are in that upright frame.
  final int rotation;

  /// A copy that stays valid after the stream moves on.
  LiveFrame copy() => LiveFrame(
        bytes: Uint8List.fromList(bytes),
        width: width,
        height: height,
        bytesPerRow: bytesPerRow,
        isNv21: isNv21,
        rotation: rotation,
      );
}

/// How the current face stream is keeping up: frames the camera delivered,
/// frames ML Kit actually checked (the rest arrived while it was busy and
/// were dropped), and the time those checks took.
class StreamStats {
  final _since = Stopwatch()..start();
  int arrived = 0;
  int checked = 0;
  Duration detecting = Duration.zero;

  Duration get elapsed => _since.elapsed;

  /// One line for the timings, e.g. "Frames 18 of 31 checked (14/s),
  /// detect 41 ms each".
  String describe() {
    final seconds = elapsed.inMicroseconds / 1e6;
    final perSecond = seconds > 0 ? (checked / seconds).round() : 0;
    final each = checked > 0
        ? (detecting.inMicroseconds / checked / 1000).round()
        : 0;
    return 'Frames $checked of $arrived checked ($perSecond/s), '
        'detect $each ms each';
  }
}

/// Owns the front camera and the ML Kit face detector.
///
/// There is deliberately no gallery picker anywhere in this app: every frame
/// that is analysed comes from a live camera stream started here.
class FaceCaptureService {
  CameraController? _controller;
  FaceDetector? _detector;
  bool _streaming = false;

  /// Counts for the stream started last; replaced by each new stream.
  StreamStats? streamStats;

  CameraController? get controller => _controller;
  bool get isReady => _controller?.value.isInitialized ?? false;

  Future<void>? _opening;

  /// Opens the camera and the detector. Safe to call again: a scan starts
  /// it during the GPS fix and waits on the same opening later. A failed
  /// opening can be retried.
  Future<void> initialize() {
    if (isReady) return Future.value();
    return _opening ??= _open().whenComplete(() {
      if (!isReady) _opening = null;
    });
  }

  Future<void> _open() async {
    final cameras = await availableCameras();
    if (cameras.isEmpty) throw StateError('No camera available on this device.');

    final front = cameras.firstWhere(
      (c) => c.lensDirection == CameraLensDirection.front,
      orElse: () => cameras.first,
    );

    // ML Kit reads bgra8888 on iOS and nv21 on Android; anything else arrives
    // as a buffer it cannot decode.
    final controller = CameraController(
      front,
      ResolutionPreset.medium,
      enableAudio: false,
      imageFormatGroup:
          Platform.isAndroid ? ImageFormatGroup.nv21 : ImageFormatGroup.bgra8888,
    );
    await controller.initialize();
    _controller = controller;

    _detector = FaceDetector(
      options: FaceDetectorOptions(
        // Eye-open probabilities: the frame picker skips shut-eyed frames.
        enableClassification: true,
        enableTracking: true,
        performanceMode: FaceDetectorMode.fast,
        minFaceSize: 0.2,
      ),
    );
  }

  Future<void> streamFaces(void Function(List<Face>) onFaces) =>
      streamFrames((faces, _) => onFaces(faces));

  /// Like [streamFaces], with the frame the faces were found in, so a face
  /// that passed liveness can be matched from that very frame.
  Future<void> streamFrames(
      void Function(List<Face> faces, LiveFrame frame) onFrame) async {
    final controller = _controller;
    final detector = _detector;
    if (controller == null || detector == null || _streaming) return;
    _streaming = true;
    final stats = streamStats = StreamStats();

    var busy = false;
    await controller.startImageStream((image) async {
      stats.arrived++;
      // Drop frames rather than queue them: a backlog would report a turn
      // seconds after it happened.
      if (busy || !_streaming) return;
      busy = true;
      try {
        final input = _toInputImage(image, controller.description);
        if (input != null) {
          final detecting = Stopwatch()..start();
          final faces = await detector.processImage(input);
          stats.checked++;
          stats.detecting += detecting.elapsed;
          final plane = image.planes.first;
          onFrame(
            faces,
            LiveFrame(
              bytes: plane.bytes,
              width: image.width,
              height: image.height,
              bytesPerRow: plane.bytesPerRow,
              isNv21: Platform.isAndroid,
              // iOS: the camera plugin already turns stream frames upright
              // (it sets the connection's video orientation) and mirrors the
              // front camera, and ML Kit's boxes are in that frame as is.
              // Android frames arrive in sensor orientation.
              rotation: Platform.isIOS
                  ? 0
                  : controller.description.sensorOrientation,
            ),
          );
        }
      } catch (e) {
        debugPrint('Face detection frame failed: $e');
      } finally {
        busy = false;
      }
    });
  }

  Future<void> stopStream() async {
    if (!_streaming) return;
    _streaming = false;
    try {
      await _controller?.stopImageStream();
    } catch (_) {
      // Already stopped — nothing to unwind.
    }
  }

  /// Takes the still that gets matched against the enrolled face. Called only
  /// after liveness passed, so the photo belongs to a session already proven
  /// to be a live person rather than a held-up picture.
  Future<String> capturePhoto() async {
    await stopStream();
    final controller = _controller;
    if (controller == null) throw StateError('Camera not initialised');
    final file = await controller.takePicture();
    return file.path;
  }

  Future<void> dispose() async {
    // Still opening (the screen closed during the GPS fix): let it finish,
    // or the controller it creates would never be closed.
    try {
      await _opening;
    } catch (_) {}
    _opening = null;
    await stopStream();
    await _controller?.dispose();
    await _detector?.close();
    _controller = null;
    _detector = null;
  }

  InputImage? _toInputImage(CameraImage image, CameraDescription camera) {
    final rotation =
        InputImageRotationValue.fromRawValue(camera.sensorOrientation);
    final format = InputImageFormatValue.fromRawValue(image.format.raw as int);
    if (rotation == null || format == null) return null;

    // Both supported formats are single-plane as configured above. A
    // multi-plane buffer means the format negotiation silently changed, and
    // concatenating those planes would hand ML Kit garbage.
    if (image.planes.length != 1) return null;
    if (Platform.isIOS && format != InputImageFormat.bgra8888) return null;
    if (Platform.isAndroid && format != InputImageFormat.nv21) return null;

    final plane = image.planes.first;
    return InputImage.fromBytes(
      bytes: plane.bytes,
      metadata: InputImageMetadata(
        size: Size(image.width.toDouble(), image.height.toDouble()),
        rotation: rotation,
        format: format,
        bytesPerRow: plane.bytesPerRow,
      ),
    );
  }
}
