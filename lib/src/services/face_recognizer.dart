import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart';
import 'package:image/image.dart' as img;
import 'package:tflite_flutter/tflite_flutter.dart';

import '../models/attendance.dart';
import 'face_capture_service.dart' show LiveFrame;

/// Cosine similarity a live face must reach against an enrolled angle.
///
/// MobileFaceNet embeddings put the same person well above this and different
/// people well below it; the gap is wide enough that the exact number only
/// matters at the margins. Raise it to make matching stricter.
const double faceMatchThreshold = 0.65;

/// How far ahead of the runner-up the winner must be, when several people are
/// enrolled on one phone.
///
/// Identifying against N faces is far riskier than confirming one: every extra
/// worker is another chance to be the closest match by accident. A clear
/// winner is required, and a near-tie is refused rather than guessed at.
const double faceMatchMargin = 0.06;

/// Similarity at which a new enrollment is treated as someone already on the
/// roster.
///
/// Deliberately looser than [faceMatchThreshold]: the cost of wrongly refusing
/// a registration is a retry, while the cost of letting one face hold two
/// identities is a worker who can be in two places — the exact fraud this app
/// exists to stop.
const double faceDuplicateThreshold = 0.58;

class Identification {
  const Identification({required this.worker, required this.score, this.runnerUp});

  final Worker worker;
  final double score;
  final double? runnerUp;
}

/// Turns a photo of a face into an embedding, so two faces can be compared
/// without any of the images ever leaving the device.
class FaceRecognizer {
  Interpreter? _interpreter;
  FaceDetector? _detector;

  late int _inputSize;
  late int _embeddingSize;

  bool get isReady => _interpreter != null;

  Future<void>? _loading;

  /// Loads the model once. Safe to call early (to warm up) and again later:
  /// every caller waits for the same load.
  Future<void> load() {
    if (_interpreter != null) return Future.value();
    return _loading ??= _load().whenComplete(() {
      if (_interpreter == null) _loading = null; // failed: allow a retry
    });
  }

  Future<void> _load() async {

    final interpreter =
        await Interpreter.fromAsset('assets/models/mobilefacenet.tflite');

    // Read the geometry off the model rather than hardcoding it, so swapping
    // in a different embedding model doesn't silently produce garbage.
    final inputShape = interpreter.getInputTensor(0).shape;
    final outputShape = interpreter.getOutputTensor(0).shape;
    _inputSize = inputShape[1];
    _embeddingSize = outputShape.last;

    debugPrint('FaceRecognizer: input $inputShape output $outputShape');

    _interpreter = interpreter;
    _detector = FaceDetector(
      options: FaceDetectorOptions(
        performanceMode: FaceDetectorMode.accurate,
        minFaceSize: 0.15,
      ),
    );
  }

  /// Picks which enrolled worker this embedding belongs to, or null when no
  /// one is a clear enough match.
  Identification? identify(List<double> embedding, List<Worker> workers) {
    if (workers.isEmpty) return null;

    final scored = workers
        .map((w) => (w, w.bestSimilarity(embedding)))
        .toList()
      ..sort((a, b) => b.$2.compareTo(a.$2));

    final best = scored.first;
    if (best.$2 < faceMatchThreshold) return null;

    final runnerUp = scored.length > 1 ? scored[1].$2 : null;
    if (runnerUp != null && best.$2 - runnerUp < faceMatchMargin) return null;

    return Identification(
      worker: best.$1,
      score: best.$2,
      runnerUp: runnerUp,
    );
  }

  /// The highest similarity to anyone in [workers] (for diagnostics: how
  /// close a face came when it did not match).
  double bestScore(List<double> embedding, List<Worker> workers) {
    var best = -1.0;
    for (final w in workers) {
      final s = w.bestSimilarity(embedding);
      if (s > best) best = s;
    }
    return best;
  }

  /// The already-enrolled worker these new angles belong to, if any.
  Worker? findDuplicate(List<List<double>> embeddings, List<Worker> existing) {
    for (final worker in existing) {
      for (final embedding in embeddings) {
        if (worker.bestSimilarity(embedding) >= faceDuplicateThreshold) {
          return worker;
        }
      }
    }
    return null;
  }

  Future<void> dispose() async {
    _interpreter?.close();
    await _detector?.close();
    _interpreter = null;
    _detector = null;
  }

  /// Embeds the largest face in [photoPath], or null if no face is found.
  /// [onStep], when given, hears how long each part took (for the timings
  /// shown in debug and profile builds).
  Future<List<double>?> embedFromPhoto(
    String photoPath, {
    void Function(String step, Duration took)? onStep,
  }) async {
    final interpreter = _interpreter;
    final detector = _detector;
    if (interpreter == null || detector == null) {
      throw StateError('FaceRecognizer.load() was not awaited');
    }
    Future<T> step<T>(String label, FutureOr<T> Function() body) async {
      final watch = Stopwatch()..start();
      try {
        return await body();
      } finally {
        onStep?.call(label, watch.elapsed);
      }
    }

    final bytes = await step('Read photo', () => File(photoPath).readAsBytes());
    final raw = await step('Decode JPEG', () => img.decodeImage(bytes));
    if (raw == null) return null;

    // ML Kit applies EXIF orientation but the decoder above does not, so the
    // bounding box would land on a rotated copy. Bake the rotation in and
    // detect against that same baked file to keep one coordinate space.
    final upright = await step('Rotate upright', () => img.bakeOrientation(raw));
    final bakedPath = await step('Write temp file', () => _writeTemp(upright));
    final List<Face> faces;
    try {
      faces = await step('Find face (accurate)',
          () => detector.processImage(InputImage.fromFilePath(bakedPath)));
    } finally {
      // A full-size face photo must not be left behind on disk.
      await _deleteQuietly(bakedPath);
    }
    if (faces.isEmpty) return null;

    final face = faces.reduce((a, b) =>
        a.boundingBox.width * a.boundingBox.height >
                b.boundingBox.width * b.boundingBox.height
            ? a
            : b);

    final resized = await step('Crop + resize', () {
      final crop = _cropFace(upright, face);
      return img.copyResize(crop, width: _inputSize, height: _inputSize);
    });

    return step('Run face model', () => _runModel(interpreter, resized));
  }

  /// Embeds [face] straight from the liveness [frame] it was seen in: no
  /// still photo, no JPEG, no second face search. Pixel work runs off the UI
  /// thread. Null when the box does not fit the frame (the caller then
  /// falls back to a photo).
  Future<FrameFace?> embedFromFrame(
    LiveFrame frame,
    Face face, {
    void Function(String step, Duration took)? onStep,
  }) async {
    final interpreter = _interpreter;
    if (interpreter == null) {
      throw StateError('FaceRecognizer.load() was not awaited');
    }
    final box = face.boundingBox;
    var watch = Stopwatch()..start();
    final prepared = await compute(
      prepareFrameFace,
      FrameJob(
        frame: frame,
        left: box.left,
        top: box.top,
        right: box.right,
        bottom: box.bottom,
        size: _inputSize,
        selfieWidth: 360,
        selfieQuality: 70,
      ),
    );
    onStep?.call('Frame → face crop + selfie (background)', watch.elapsed);
    if (prepared == null) return null;

    watch = Stopwatch()..start();
    final embedding = _runModelRgb(interpreter, prepared.faceRgb);
    onStep?.call('Run face model', watch.elapsed);
    return FrameFace(
      embedding: embedding,
      mirroredRgb: prepared.mirroredRgb,
      selfie: prepared.selfie,
    );
  }

  /// The same face, mirrored: tried only when the frame does not match, in
  /// case the camera mirrors its stream but not its photos.
  List<double> embedMirrored(FrameFace face) {
    final interpreter = _interpreter;
    if (interpreter == null) {
      throw StateError('FaceRecognizer.load() was not awaited');
    }
    return _runModelRgb(interpreter, face.mirroredRgb);
  }

  List<double> _runModelRgb(Interpreter interpreter, Uint8List rgb) {
    final n = _inputSize;
    final input = List.generate(
      1,
      (_) => List.generate(
        n,
        (y) => List.generate(n, (x) {
          final i = (y * n + x) * 3;
          return [
            (rgb[i] - 127.5) / 128.0,
            (rgb[i + 1] - 127.5) / 128.0,
            (rgb[i + 2] - 127.5) / 128.0,
          ];
        }),
      ),
    );
    final output = [List<double>.filled(_embeddingSize, 0)];
    interpreter.run(input, output);
    return _l2Normalize(output.first);
  }

  List<double> _runModel(Interpreter interpreter, img.Image face) {
    final input = List.generate(
      1,
      (_) => List.generate(
        _inputSize,
        (y) => List.generate(_inputSize, (x) {
          final pixel = face.getPixel(x, y);
          // MobileFaceNet expects pixels centred on zero.
          return [
            (pixel.r - 127.5) / 128.0,
            (pixel.g - 127.5) / 128.0,
            (pixel.b - 127.5) / 128.0,
          ];
        }),
      ),
    );

    final output = [List<double>.filled(_embeddingSize, 0)];
    interpreter.run(input, output);

    return _l2Normalize(output.first);
  }

  /// Crops to the face with a margin, since a tight ML Kit box clips the chin
  /// and hairline the model was trained to see.
  img.Image _cropFace(img.Image source, Face face) {
    final box = face.boundingBox;
    final margin = box.width * 0.2;

    final left = (box.left - margin).clamp(0, source.width - 1).toInt();
    final top = (box.top - margin).clamp(0, source.height - 1).toInt();
    final right = (box.right + margin).clamp(0, source.width).toInt();
    final bottom = (box.bottom + margin).clamp(0, source.height).toInt();

    return img.copyCrop(
      source,
      x: left,
      y: top,
      width: math.max(1, right - left),
      height: math.max(1, bottom - top),
    );
  }

  static Future<void> _deleteQuietly(String path) async {
    try {
      await File(path).delete();
    } on FileSystemException {
      // Already gone.
    }
  }

  /// Deletes a camera photo once it has been used, so full-size face photos
  /// never pile up in the app's cache (MASVS-STORAGE / PRIVACY).
  static Future<void> discardPhoto(String path) => _deleteQuietly(path);

  Future<String> _writeTemp(img.Image image) async {
    final file = File('${Directory.systemTemp.path}/face_upright.jpg');
    await file.writeAsBytes(img.encodeJpg(image, quality: 92));
    return file.path;
  }

  static List<double> _l2Normalize(List<double> vector) {
    var sum = 0.0;
    for (final v in vector) {
      sum += v * v;
    }
    final norm = math.sqrt(sum);
    if (norm == 0) return vector;
    return vector.map((v) => v / norm).toList();
  }
}

/// A face embedded from a liveness frame, with what the punch keeps.
class FrameFace {
  const FrameFace({
    required this.embedding,
    required this.mirroredRgb,
    required this.selfie,
  });

  final List<double> embedding;
  final Uint8List mirroredRgb;

  /// Small upright JPEG of the frame, kept as evidence on the punch.
  final Uint8List selfie;
}

/// Work for [prepareFrameFace], sent to a background isolate.
class FrameJob {
  const FrameJob({
    required this.frame,
    required this.left,
    required this.top,
    required this.right,
    required this.bottom,
    required this.size,
    required this.selfieWidth,
    required this.selfieQuality,
  });

  final LiveFrame frame;

  /// The face box in the upright frame, as ML Kit reported it.
  final double left, top, right, bottom;
  final int size;
  final int selfieWidth;
  final int selfieQuality;
}

class PreparedFace {
  const PreparedFace(this.faceRgb, this.mirroredRgb, this.selfie);

  /// [FrameJob.size]² RGB pixels of the face, and the same mirrored.
  final Uint8List faceRgb;
  final Uint8List mirroredRgb;
  final Uint8List selfie;
}

/// Turns a raw frame upright, crops the face with the same margin as the
/// photo path, and makes the selfie. Top-level so it can run in an isolate.
PreparedFace? prepareFrameFace(FrameJob job) {
  final upright = img.copyRotate(frameToImage(job.frame), angle: job.frame.rotation);

  // The same 20% margin as photos: a tight box clips chin and hairline.
  final margin = (job.right - job.left) * 0.2;
  final left = (job.left - margin).clamp(0, upright.width - 1).toInt();
  final top = (job.top - margin).clamp(0, upright.height - 1).toInt();
  final right = (job.right + margin).clamp(0, upright.width).toInt();
  final bottom = (job.bottom + margin).clamp(0, upright.height).toInt();
  if (right - left < 24 || bottom - top < 24) return null;

  final crop = img.copyResize(
    img.copyCrop(upright,
        x: left, y: top, width: right - left, height: bottom - top),
    width: job.size,
    height: job.size,
  );
  Uint8List rgb(img.Image image) {
    final out = Uint8List(job.size * job.size * 3);
    var i = 0;
    for (var y = 0; y < job.size; y++) {
      for (var x = 0; x < job.size; x++) {
        final p = image.getPixel(x, y);
        out[i++] = p.r.toInt();
        out[i++] = p.g.toInt();
        out[i++] = p.b.toInt();
      }
    }
    return out;
  }

  final small = upright.width > job.selfieWidth
      ? img.copyResize(upright, width: job.selfieWidth)
      : upright;
  return PreparedFace(
    rgb(crop),
    rgb(img.flipHorizontal(img.Image.from(crop))),
    img.encodeJpg(small, quality: job.selfieQuality),
  );
}

/// Raw camera pixels as an image: bgra8888 (iOS) or nv21 (Android).
img.Image frameToImage(LiveFrame f) {
  if (!f.isNv21) {
    return img.Image.fromBytes(
      width: f.width,
      height: f.height,
      bytes: f.bytes.buffer,
      bytesOffset: f.bytes.offsetInBytes,
      rowStride: f.bytesPerRow,
      numChannels: 4,
      order: img.ChannelOrder.bgra,
    );
  }
  // NV21: a full-size Y plane, then interleaved V/U at half resolution.
  final out = img.Image(width: f.width, height: f.height);
  final stride = f.bytesPerRow;
  final uvStart = stride * f.height;
  final b = f.bytes;
  for (var y = 0; y < f.height; y++) {
    final uvRow = uvStart + (y >> 1) * stride;
    for (var x = 0; x < f.width; x++) {
      final luma = b[y * stride + x];
      final uv = uvRow + (x & ~1);
      final v = b[uv] - 128;
      final u = b[uv + 1] - 128;
      out.setPixelRgb(
        x,
        y,
        (luma + 1.370705 * v).clamp(0, 255).toInt(),
        (luma - 0.698001 * v - 0.337633 * u).clamp(0, 255).toInt(),
        (luma + 1.732446 * u).clamp(0, 255).toInt(),
      );
    }
  }
  return out;
}
