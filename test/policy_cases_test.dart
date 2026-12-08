// The attendance rule cases shared with the server (contracts/policy-cases/):
// the connected app's maths must give the server's answers, and the cases
// marked `demoStore` must also match what the demo app's store works out.

import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:trust_punch/src/connected/policy/day_rules.dart';
import 'package:trust_punch/src/models/attendance.dart';
import 'package:trust_punch/src/store/attendance_store.dart';

typedef Json = Map<String, dynamic>;

List<(String, Json)> _cases() => [
  for (final file
      in Directory('contracts/policy-cases')
          .listSync()
          .whereType<File>()
          .where((f) => f.path.endsWith('.json'))
          .toList()
        ..sort((a, b) => a.path.compareTo(b.path)))
    for (final c
        in (jsonDecode(file.readAsStringSync()) as Json)['cases']
            as List<dynamic>)
      (file.uri.pathSegments.last, c as Json),
];

int _seconds(String text) {
  final p = text.split(':').map(int.parse).toList();
  return p[0] * 3600 + p[1] * 60 + (p.length > 2 ? p[2] : 0);
}

int? _optional(Object? text) => text == null ? null : _seconds(text as String);

AttendanceDay _day(Json day) {
  final shift = day['shift'] as Json?;
  return AttendanceDay(
    punches: [
      for (final p in (day['punches'] as List<dynamic>).cast<Json>())
        DayPunch(
          PunchKind.values.byName(p['type'] as String),
          _seconds(p['at'] as String),
          site: p['site'] as String,
          auto: p['auto'] as bool? ?? false,
          corrected: p['corrected'] as bool? ?? false,
          clockSuspect: p['clockSuspect'] as bool? ?? false,
        ),
    ],
    shift: shift == null
        ? null
        : Shift(
            _seconds(shift['start'] as String),
            _seconds(shift['end'] as String),
            graceMinutes: shift['graceMinutes'] as int?,
          ),
    weeklyOff: day['weeklyOff'] as bool? ?? false,
    holiday: day['holiday'] as bool? ?? false,
    now: _optional(day['now']),
    approvedOvertimeMinutes: day['approvedOvertimeMinutes'] as int?,
  );
}

/// The result as one map, so a failure shows every difference at once.
Json _answer(DayResult r) => {
  'status': r.status,
  'firstIn': r.firstIn,
  'lastOut': r.lastOut,
  'workedMinutes': r.workedMinutes,
  'breakMinutes': r.breakMinutes,
  'breakDeductedMinutes': r.breakDeductedMinutes,
  'paidBreakMinutes': r.paidBreakMinutes,
  'travelMinutes': r.travelMinutes,
  'lateMinutes': r.lateMinutes,
  'earlyLeaveMinutes': r.earlyLeaveMinutes,
  'overtimeMinutes': r.overtimeMinutes,
  'payableMinutes': r.payableMinutes,
  'flags': r.flags,
};

/// What the case expects: a field it leaves out is zero, none or empty.
Json _expected(Json e) => {
  'status': e['status'],
  'firstIn': _optional(e['firstIn']),
  'lastOut': _optional(e['lastOut']),
  for (final key in const [
    'workedMinutes',
    'breakMinutes',
    'breakDeductedMinutes',
    'paidBreakMinutes',
    'travelMinutes',
    'lateMinutes',
    'earlyLeaveMinutes',
    'overtimeMinutes',
    'payableMinutes',
  ])
    key: e[key] ?? 0,
  'flags': e['flags'] ?? const <String>[],
};

void main() {
  final cases = _cases();

  test('there are cases', () {
    // An empty or moved folder must not pass quietly.
    expect(cases.length, greaterThanOrEqualTo(40));
    expect(
      cases.where((c) => c.$2['demoStore'] == true).length,
      greaterThanOrEqualTo(10),
    );
  });

  group('the connected app gives the server\'s answer:', () {
    for (final (file, c) in cases) {
      test('$file: ${c['name']}', () {
        final rules = DayRules.fromJson(c['rules'] as Json? ?? const {});
        expect(
          _answer(evaluateDay(_day(c['day'] as Json), rules)),
          _expected(c['expect'] as Json),
        );
      });
    }
  });

  group('the demo app agrees:', () {
    for (final (_, c) in cases.where((c) => c.$2['demoStore'] == true)) {
      test(c['name'] as String, () => _checkStore(c));
    }
  });
}

/// Plays the case's punches into the demo's store, on a day in the past (so
/// nothing keeps counting), and compares what the store works out.
Future<void> _checkStore(Json c) async {
  expect(c['rules'], isNull, reason: 'the demo has only the default rules');
  final day = c['day'] as Json;
  final shift = day['shift'] as Json;
  final expected = _expected(c['expect'] as Json);
  final now = DateTime.now();
  final date = DateTime(now.year, now.month, now.day - 3);
  DateTime at(int seconds) =>
      DateTime(date.year, date.month, date.day, 0, 0, seconds);

  SharedPreferences.setMockInitialValues({});
  final store = await AttendanceStore.load();
  final punches = (day['punches'] as List<dynamic>).cast<Json>();
  for (final siteId in {for (final p in punches) p['site'] as String}) {
    await store.addSite(
      Site(
        id: siteId,
        name: siteId,
        latitude: 0,
        longitude: 0,
        shiftStartMinutes: _seconds(shift['start'] as String) ~/ 60,
        shiftEndMinutes: _seconds(shift['end'] as String) ~/ 60,
      ),
    );
  }
  for (final p in punches) {
    await store.add(
      Punch(
        type: PunchType.values.byName(p['type'] as String),
        at: at(_seconds(p['at'] as String)),
        workerId: 'w1',
        employeeId: 'E1',
        workerName: 'Asha',
        siteId: p['site'] as String,
        siteName: p['site'] as String,
        latitude: 0,
        longitude: 0,
        distanceMeters: 0,
        auto: p['auto'] as bool? ?? false,
        corrected: p['corrected'] as bool? ?? false,
        clockSuspect: p['clockSuspect'] as bool? ?? false,
      ),
    );
  }
  if (day['approvedOvertimeMinutes'] != null) {
    // The demo approves a day's overtime in full or not at all.
    expect(day['approvedOvertimeMinutes'], expected['overtimeMinutes']);
    await store.decideOvertime('w1', date, approve: true);
  }

  final worked = store.workerDay('w1', date);
  final flags = store.flagsFor('w1', date);
  const shared = {
    'late',
    'overtime',
    'short',
    'auto_checkout',
    'corrected',
    'clock_suspect',
  };
  expect(
    {
      'workedMinutes': worked.worked.inMinutes,
      'breakMinutes': worked.breaks.inMinutes,
      'travelMinutes': worked.travel.inMinutes,
      'lateMinutes': worked.lateBy.inMinutes,
      'overtimeMinutes': worked.overtime.inMinutes,
      'payableMinutes': store.payableOn('w1', date).inMinutes,
      'flags': [
        if (flags.late) 'late',
        if (flags.overtime) 'overtime',
        if (flags.short) 'short',
        if (flags.autoCheckout) 'auto_checkout',
        if (flags.corrected) 'corrected',
        if (flags.clockSuspect) 'clock_suspect',
      ]..sort(),
    },
    {
      for (final key in const [
        'workedMinutes',
        'breakMinutes',
        'travelMinutes',
        'lateMinutes',
        'overtimeMinutes',
        'payableMinutes',
      ])
        key: expected[key],
      // Early leave and a missing check-out are new; the demo has neither.
      'flags': (expected['flags'] as List<dynamic>)
          .where(shared.contains)
          .toList(),
    },
  );
}
