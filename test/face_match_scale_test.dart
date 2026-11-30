import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/models/attendance.dart';
import 'package:trust_punch/src/services/face_recognizer.dart';

/// A unit-length random vector, like a face embedding.
List<double> _vector(Random random, [int dim = 192]) {
  final v = [for (var i = 0; i < dim; i++) random.nextDouble() * 2 - 1];
  final norm = sqrt(v.fold(0.0, (s, x) => s + x * x));
  return [for (final x in v) x / norm];
}

/// [base] nudged a little: the same person seen again.
List<double> _near(Random random, List<double> base, double noise) {
  final v = [for (final x in base) x + (random.nextDouble() * 2 - 1) * noise];
  final norm = sqrt(v.fold(0.0, (s, x) => s + x * x));
  return [for (final x in v) x / norm];
}

Worker _worker(int i, List<List<double>> embeddings) => Worker(
      id: 'w$i',
      employeeId: 'E$i',
      name: 'Worker $i',
      embeddings: embeddings,
    );

/// How matching worked before the index: every template through
/// cosineSimilarity, workers sorted by their best score.
Identification? _reference(List<double> e, List<Worker> workers) {
  final scored = workers.map((w) => (w, w.bestSimilarity(e))).toList()
    ..sort((a, b) => b.$2.compareTo(a.$2));
  final best = scored.first;
  if (best.$2 < faceMatchThreshold) return null;
  final runnerUp = scored.length > 1 ? scored[1].$2 : null;
  if (runnerUp != null && best.$2 - runnerUp < faceMatchMargin) return null;
  return Identification(worker: best.$1, score: best.$2, runnerUp: runnerUp);
}

void main() {
  test('same answers as before, for matches, strangers and near-ties', () {
    final random = Random(7);
    final workers = [
      for (var i = 0; i < 60; i++)
        _worker(i, [for (var t = 0; t < 6; t++) _vector(random)]),
    ];
    final recognizer = FaceRecognizer();
    final probes = [
      for (var i = 0; i < 60; i += 7)
        _near(random, workers[i].embeddings[i % 6], 0.02), // enrolled people
      for (var i = 0; i < 5; i++) _vector(random), // strangers
    ];
    for (final probe in probes) {
      final now = recognizer.identify(probe, workers);
      final before = _reference(probe, workers);
      expect(now?.worker.id, before?.worker.id);
      if (now != null) {
        expect(now.score, closeTo(before!.score, 1e-5));
        expect(now.runnerUp, closeTo(before.runnerUp!, 1e-5));
      }
      expect(recognizer.bestScore(probe, workers),
          closeTo(workers.map((w) => w.bestSimilarity(probe)).reduce(max), 1e-5));
    }
  });

  test('two people with the same face: refused, not guessed', () {
    final random = Random(1);
    final face = _vector(random);
    final workers = [
      _worker(1, [face]),
      _worker(2, [_near(random, face, 0.001)]),
    ];
    expect(FaceRecognizer().identify(face, workers), isNull);
  });

  test('a worker with no face data, or a damaged template, never matches', () {
    final random = Random(2);
    final face = _vector(random);
    final workers = [
      _worker(1, const []),
      _worker(2, [face.sublist(0, 100)]), // wrong length
      _worker(3, [List.filled(192, 0.0)]), // all zero
      _worker(4, [face]),
    ];
    final match = FaceRecognizer().identify(face, workers)!;
    expect(match.worker.id, 'w4');
    expect(match.runnerUp, -1);
  });

  test('re-enrolling a worker is seen at once (the index is rebuilt)', () {
    final random = Random(3);
    final old = _vector(random), fresh = _vector(random);
    final recognizer = FaceRecognizer();
    final before = [_worker(1, [old]), _worker(2, [_vector(random)])];
    expect(recognizer.identify(fresh, before), isNull);
    final after = [_worker(1, [old, fresh]), before[1]];
    expect(recognizer.identify(fresh, after)?.worker.id, 'w1');
  });

  test('3,000 workers × 6 templates: timings', () {
    final random = Random(42);
    final workers = [
      for (var i = 0; i < 3000; i++)
        _worker(i, [for (var t = 0; t < 6; t++) _vector(random)]),
    ];
    final probes = [
      for (var i = 0; i < 20; i++)
        _near(random, workers[i * 149].embeddings[i % 6], 0.02),
    ];
    final recognizer = FaceRecognizer();

    var watch = Stopwatch()..start();
    recognizer.identify(probes.first, workers); // packs the templates
    final first = watch.elapsed;

    // Same answers as the old way, first; then each timed on its own.
    for (final p in probes) {
      expect(recognizer.identify(p, workers)?.worker.id,
          _reference(p, workers)?.worker.id);
    }
    watch = Stopwatch()..start();
    for (final p in probes) {
      recognizer.identify(p, workers);
    }
    final each = watch.elapsed ~/ probes.length;

    watch = Stopwatch()..start();
    for (final p in probes) {
      _reference(p, workers);
    }
    final old = watch.elapsed ~/ probes.length;

    // ignore: avoid_print
    print('1:N over 3000 workers: index built in ${first.inMilliseconds} ms, '
        'then ${each.inMicroseconds / 1000} ms per punch '
        '(before: ${old.inMicroseconds / 1000} ms). '
        'Test runs are JIT; on the phone (AOT) both are faster.');
    expect(each, lessThan(old));
  });
}
