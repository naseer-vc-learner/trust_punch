import 'package:flutter/foundation.dart';

/// Where one punch's time goes, step by step.
///
/// Shown on the green and red result screens and printed to the console in
/// debug and profile builds, never in release. Compare the two: debug is
/// several times slower for Dart code (JPEG decoding, the face maths), so
/// only profile numbers say what a worker will feel.
class PunchTimings {
  PunchTimings() : _total = Stopwatch()..start();

  /// Whether timings are collected and shown at all.
  static bool get enabled => !kReleaseMode;

  static String get mode => kDebugMode
      ? 'debug'
      : kProfileMode
          ? 'profile'
          : 'release';

  final Stopwatch _total;
  final List<TimingStep> steps = [];
  bool _finished = false;

  /// Measures [body] as one step. [person]: time the worker spends doing
  /// something (blinking, choosing), not the app working.
  Future<T> time<T>(
    String label,
    Future<T> Function() body, {
    bool person = false,
  }) async {
    final watch = Stopwatch()..start();
    try {
      return await body();
    } finally {
      steps.add(TimingStep(label, watch.elapsed, person: person));
    }
  }

  T timeSync<T>(String label, T Function() body) {
    final watch = Stopwatch()..start();
    try {
      return body();
    } finally {
      steps.add(TimingStep(label, watch.elapsed));
    }
  }

  /// A step measured elsewhere. [detail]: part of the step before it, shown
  /// indented and not counted again in the totals.
  void add(
    String label,
    Duration duration, {
    bool person = false,
    bool detail = false,
  }) =>
      steps.add(
          TimingStep(label, duration, person: person, detail: detail));

  /// From the start until [finish] (or until now, while still running).
  Duration get total => _total.elapsed;

  /// The worker's own part: blinking, turning, choosing.
  Duration get personTime => _sum((s) => s.person);

  /// Everything the app measured itself doing.
  Duration get appTime => _sum((s) => !s.person);

  /// Not inside any measured step: screens changing, animations, waiting
  /// for the next camera frame.
  Duration get other {
    final rest = total - personTime - appTime;
    return rest.isNegative ? Duration.zero : rest;
  }

  Duration _sum(bool Function(TimingStep) which) => steps
      .where((s) => !s.detail && which(s))
      .fold(Duration.zero, (a, s) => a + s.duration);

  /// Stops the clock and prints one line to the console.
  void finish({String outcome = 'saved'}) {
    if (_finished) return;
    _finished = true;
    _total.stop();
    debugPrint(summary(outcome));
  }

  String summary([String outcome = 'saved']) {
    final parts = [
      for (final s in steps)
        if (!s.detail) '${s.label} ${formatTiming(s.duration)}',
    ];
    return 'TIMING [$mode] $outcome · total ${formatTiming(total)} '
        '(app ${formatTiming(appTime)}, person ${formatTiming(personTime)}, '
        'other ${formatTiming(other)}) | ${parts.join(' | ')}';
  }
}

class TimingStep {
  const TimingStep(
    this.label,
    this.duration, {
    this.person = false,
    this.detail = false,
  });

  final String label;
  final Duration duration;
  final bool person;
  final bool detail;
}

/// "0.82 s", or "45 ms" under a tenth of a second.
String formatTiming(Duration d) {
  final ms = d.inMicroseconds / 1000;
  return ms < 100 ? '${ms.toStringAsFixed(ms < 10 ? 1 : 0)} ms' : '${(ms / 1000).toStringAsFixed(2)} s';
}
