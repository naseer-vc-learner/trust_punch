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

    // CPU only: a GPU delegate may compute in half precision, which would
    // shift scores against templates enrolled before it.
    final interpreter = await Interpreter.fromAsset(
      'assets/models/mobilefacenet.tflite',
      options: InterpreterOptions()..threads = modelThreads,
    );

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
    final scores = _indexFor(workers).scores(embedding);

    // The best worker and the runner-up, in one pass.
    var best = 0;
    double? runnerUp;
    for (var i = 1; i < scores.length; i++) {
      if (scores[i] > scores[best]) {
        runnerUp = scores[best];
        best = i;
      } else if (runnerUp == null || scores[i] > runnerUp) {
        runnerUp = scores[i];
      }
    }
    final score = scores[best];
    if (score < faceMatchThreshold) return null;
    if (runnerUp != null && score - runnerUp < faceMatchMargin) return null;

    return Identification(
      worker: workers[best],
      score: score,
      runnerUp: runnerUp,
    );
  }

  /// The highest similarity to anyone in [workers] (for diagnostics: how
  /// close a face came when it did not match).
  double bestScore(List<double> embedding, List<Worker> workers) {
    var best = -1.0;
    for (final s in _indexFor(workers).scores(embedding)) {
      if (s > best) best = s;
    }
    return best;
  }

  FaceIndex? _index;

  /// The gate phone asks about the same roster punch after punch: its
  /// templates are packed once, and again only when a worker changes.
  FaceIndex _indexFor(List<Worker> workers) {
    final index = _index;
    if (index != null && index.isFor(workers)) return index;
    return _index = FaceIndex(workers);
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
  /// still photo, no JPEG, no second face search. Only the face's pixels are
  /// read (about 12,500 of the frame's 300,000), so it runs in a millisecond
  /// or two on the UI thread. Null when the box does not fit the frame (the
  /// caller then falls back to a photo). The selfie is made later, off the
  /// punch's path ([FrameFace.makeSelfie]).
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
    final rgb = cropFrameFace(
      frame,
      left: box.left,
      top: box.top,
      right: box.right,
      bottom: box.bottom,
      size: _inputSize,
    );
    onStep?.call('Face crop (from frame)', watch.elapsed);
    if (rgb == null) return null;

    watch = Stopwatch()..start();
    final embedding = _runModelRgb(interpreter, rgb);
    onStep?.call('Run face model ($modelThreads threads)', watch.elapsed);
    return FrameFace(embedding: embedding, faceRgb: rgb, frame: frame);
  }

  /// The same face, mirrored: tried only when the frame does not match, in
  /// case the camera mirrors its stream but not its photos.
  List<double> embedMirrored(FrameFace face) {
    final interpreter = _interpreter;
    if (interpreter == null) {
      throw StateError('FaceRecognizer.load() was not awaited');
    }
    return _runModelRgb(interpreter, mirrorRgb(face.faceRgb, _inputSize));
  }

  /// [rgb] is [_inputSize]² RGB pixels. The model gets them as one flat
  /// float buffer, centred on zero as MobileFaceNet expects (no nested
  /// lists to build and convert).
  List<double> _runModelRgb(Interpreter interpreter, Uint8List rgb) {
    final input = Float32List(rgb.length);
    for (var i = 0; i < rgb.length; i++) {
      input[i] = (rgb[i] - 127.5) / 128.0;
    }
    final output = Float32List(_embeddingSize);
    interpreter.run(input.buffer, output.buffer);
    return _l2Normalize(output);
  }

  List<double> _runModel(Interpreter interpreter, img.Image face) {
    final n = _inputSize;
    final rgb = Uint8List(n * n * 3);
    var i = 0;
    for (var y = 0; y < n; y++) {
      for (var x = 0; x < n; x++) {
        final p = face.getPixel(x, y);
        rgb[i++] = p.r.toInt();
        rgb[i++] = p.g.toInt();
        rgb[i++] = p.b.toInt();
      }
    }
    return _runModelRgb(interpreter, rgb);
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
    if (norm == 0) return List.of(vector);
    return [for (final v in vector) v / norm];
  }
}

/// Every enrolled template of a roster in one flat float array, each scaled
/// to length 1 once, so comparing a face with all of them is one tight loop
/// of multiply-adds (cosine similarity of unit vectors is their dot
/// product). For 3,000 workers × 6 templates that is about 14 MB.
class FaceIndex {
  FaceIndex(List<Worker> workers) : _workers = List.of(workers) {
    // Templates have the model's length, the most common one; one that
    // doesn't (a damaged record) is left out, as cosineSimilarity would
    // score it -1.
    final lengths = <int, int>{};
    for (final e in workers.expand((w) => w.embeddings)) {
      lengths[e.length] = (lengths[e.length] ?? 0) + 1;
    }
    final dim = lengths.entries
        .fold<MapEntry<int, int>?>(
            null, (best, e) => best == null || e.value > best.value ? e : best)
        ?.key ??
        0;
    final kept = <(int, List<double>)>[];
    for (var w = 0; w < workers.length; w++) {
      for (final e in workers[w].embeddings) {
        if (e.length == dim && _norm(e) > 0) kept.add((w, e));
      }
    }
    _dim = dim;
    _owner = Int32List(kept.length);
    _vectors = Float32List(kept.length * dim);
    for (var t = 0; t < kept.length; t++) {
      final (w, e) = kept[t];
      _owner[t] = w;
      final norm = _norm(e);
      for (var i = 0; i < dim; i++) {
        _vectors[t * dim + i] = e[i] / norm;
      }
    }
  }

  final List<Worker> _workers;
  late final int _dim;
  late final Int32List _owner;
  late final Float32List _vectors;

  /// Built from exactly these workers (records are replaced, never changed
  /// in place, when a worker is edited or enrolled again).
  bool isFor(List<Worker> workers) {
    if (workers.length != _workers.length) return false;
    for (var i = 0; i < workers.length; i++) {
      if (!identical(workers[i], _workers[i])) return false;
    }
    return true;
  }

  /// Each worker's best similarity to [embedding], in roster order; -1 for
  /// a worker with no usable template.
  Float64List scores(List<double> embedding) {
    final best = Float64List(_workers.length)..fillRange(0, _workers.length, -1);
    final norm = _norm(embedding);
    if (embedding.length != _dim || norm == 0) return best;
    final q = Float32List(_dim);
    for (var i = 0; i < _dim; i++) {
      q[i] = embedding[i] / norm;
    }
    final v = _vectors;
    final dim = _dim;
    for (var t = 0; t < _owner.length; t++) {
      var dot = 0.0;
      final base = t * dim;
      for (var i = 0; i < dim; i++) {
        dot += v[base + i] * q[i];
      }
      final w = _owner[t];
      if (dot > best[w]) best[w] = dot;
    }
    return best;
  }

  static double _norm(List<double> e) {
    var sum = 0.0;
    for (final x in e) {
      sum += x * x;
    }
    return math.sqrt(sum);
  }
}

/// CPU threads the face model may use. One by default; two keeps it off
/// the efficiency cores' slow path on phones without crowding the camera.
const modelThreads = 2;

/// A face embedded from a liveness frame, with what the punch keeps.
class FrameFace {
  const FrameFace({
    required this.embedding,
    required this.faceRgb,
    required this.frame,
  });

  final List<double> embedding;

  /// The model's input: the face, cropped and resized, as RGB bytes.
  final Uint8List faceRgb;

  /// The frame it came from, for the selfie.
  final LiveFrame frame;

  /// Small upright JPEG of the frame, kept as evidence on the punch. Made in
  /// a background isolate after the punch is decided: a match doesn't need
  /// it, and encoding a JPEG in Dart is the slowest part of the frame work.
  Future<Uint8List> makeSelfie() => compute(frameSelfie, frame);
}

/// The selfie kept on a punch: the whole frame upright, at most this wide.
const selfieWidth = 360;
const selfieQuality = 70;

/// Top-level so it can run in an isolate ([FrameFace.makeSelfie]).
Uint8List frameSelfie(LiveFrame frame) {
  final upright = img.copyRotate(frameToImage(frame), angle: frame.rotation);
  final small = upright.width > selfieWidth
      ? img.copyResize(upright, width: selfieWidth)
      : upright;
  return img.encodeJpg(small, quality: selfieQuality);
}

/// The face in [frame], as the model's [size]² RGB input: the box (in the
/// upright frame, as ML Kit reports it) with the same 20% margin as photos,
/// since a tight box clips chin and hairline. Null when it is too small to
/// be a face.
///
/// Reads only the pixels it keeps, straight from the camera bytes, rather
/// than converting and turning the whole frame first. The result is exactly
/// what turning the frame upright, cropping and resizing (nearest pixel)
/// with `package:image` gives, so templates enrolled either way still match.
Uint8List? cropFrameFace(
  LiveFrame frame, {
  required double left,
  required double top,
  required double right,
  required double bottom,
  required int size,
}) {
  final turned = frame.rotation == 90 || frame.rotation == 270;
  final uprightW = turned ? frame.height : frame.width;
  final uprightH = turned ? frame.width : frame.height;

  final margin = (right - left) * 0.2;
  final x0 = (left - margin).clamp(0, uprightW - 1).toInt();
  final y0 = (top - margin).clamp(0, uprightH - 1).toInt();
  final x1 = (right + margin).clamp(0, uprightW).toInt();
  final y1 = (bottom + margin).clamp(0, uprightH).toInt();
  final cropW = x1 - x0;
  final cropH = y1 - y0;
  if (cropW < 24 || cropH < 24) return null;

  final wm1 = frame.width - 1;
  final hm1 = frame.height - 1;
  final b = frame.bytes;
  final stride = frame.bytesPerRow;
  final uvStart = stride * frame.height;
  final out = Uint8List(size * size * 3);
  var o = 0;
  for (var oy = 0; oy < size; oy++) {
    final uy = y0 + (oy * cropH) ~/ size;
    for (var ox = 0; ox < size; ox++) {
      final ux = x0 + (ox * cropW) ~/ size;
      // Upright pixel → where it sits in the frame as the camera sent it.
      final int rx, ry;
      switch (frame.rotation) {
        case 90:
          rx = uy;
          ry = hm1 - ux;
        case 180:
          rx = wm1 - ux;
          ry = hm1 - uy;
        case 270:
          rx = wm1 - uy;
          ry = ux;
        default:
          rx = ux;
          ry = uy;
      }
      if (!frame.isNv21) {
        final i = ry * stride + rx * 4; // b, g, r, a
        out[o++] = b[i + 2];
        out[o++] = b[i + 1];
        out[o++] = b[i];
      } else {
        final luma = b[ry * stride + rx];
        final uv = uvStart + (ry >> 1) * stride + (rx & ~1);
        final v = b[uv] - 128;
        final u = b[uv + 1] - 128;
        out[o++] = (luma + 1.370705 * v).clamp(0, 255).toInt();
        out[o++] = (luma - 0.698001 * v - 0.337633 * u).clamp(0, 255).toInt();
        out[o++] = (luma + 1.732446 * u).clamp(0, 255).toInt();
      }
    }
  }
  return out;
}

/// [rgb] ([size]² pixels) flipped left to right.
Uint8List mirrorRgb(Uint8List rgb, int size) {
  final out = Uint8List(rgb.length);
  for (var y = 0; y < size; y++) {
    final row = y * size * 3;
    for (var x = 0; x < size; x++) {
      final from = row + x * 3;
      final to = row + (size - 1 - x) * 3;
      out[to] = rgb[from];
      out[to + 1] = rgb[from + 1];
      out[to + 2] = rgb[from + 2];
    }
  }
  return out;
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
