/// The attendance maths: one person's day, judged by a rule set. Pure Dart.
///
/// The server has the same maths in `backend/app/modules/policy/engine.py`.
/// Both run the cases in `contracts/policy-cases/`, so they cannot drift apart
/// unnoticed: change one, change the other, and add a case.
///
/// Times are seconds after the day's midnight (a night shift goes past 86400).
/// Whole seconds are used for every comparison; whole minutes, rounded down,
/// come out.
library;

import 'dart:math' as math;

enum PunchKind { checkIn, breakStart, breakEnd, checkOut }

class DayPunch {
  const DayPunch(
    this.kind,
    this.at, {
    this.site = '',
    this.auto = false,
    this.corrected = false,
    this.clockSuspect = false,
  });

  final PunchKind kind;
  final int at;
  final String site;
  final bool auto;
  final bool corrected;
  final bool clockSuspect;
}

class Shift {
  const Shift(this.start, this.end, {this.graceMinutes});

  final int start;
  final int end;

  /// Null: the rule set's grace.
  final int? graceMinutes;
}

class AttendanceDay {
  const AttendanceDay({
    required this.punches,
    this.shift,
    this.weeklyOff = false,
    this.holiday = false,
    this.now,
    this.approvedOvertimeMinutes,
  });

  final List<DayPunch> punches;

  /// Null: nobody was expected, so nobody is late.
  final Shift? shift;
  final bool weeklyOff;
  final bool holiday;

  /// The time now, when the day is today (an open session keeps counting to
  /// it). Null: the day is over.
  final int? now;
  final int? approvedOvertimeMinutes;
}

class BreakRule {
  const BreakRule(
    this.afterWorkedMinutes,
    this.deductMinutes, {
    this.paid = false,
  });

  final int afterWorkedMinutes;
  final int deductMinutes;
  final bool paid;
}

enum RoundingMode { nearest, up, down }

class Rounding {
  const Rounding(this.unitMinutes, this.mode);

  final int unitMinutes;
  final RoundingMode mode;
}

class DayRules {
  const DayRules({
    this.graceMinutes = 10,
    this.earlyLeaveGraceMinutes = 0,
    this.dailyThresholdMinutes = 480,
    this.overtimeNeedsApproval = true,
    this.breaks = const [],
    this.rounding,
    this.absentAfterMinutes,
    this.halfDayBelowMinutes,
    this.offDayWorkIsOvertime = false,
  });

  final int graceMinutes;
  final int earlyLeaveGraceMinutes;
  final int dailyThresholdMinutes;
  final bool overtimeNeedsApproval;
  final List<BreakRule> breaks;
  final Rounding? rounding;
  final int? absentAfterMinutes;
  final int? halfDayBelowMinutes;
  final bool offDayWorkIsOvertime;

  /// From the server's JSON. A rule the server left out keeps its default.
  factory DayRules.fromJson(Map<String, dynamic> json) {
    const d = DayRules();
    final overtime = json['overtime'] as Map<String, dynamic>?;
    final rounding = json['rounding'] as Map<String, dynamic>?;
    final absence = json['auto_absence'] as Map<String, dynamic>?;
    return DayRules(
      graceMinutes: json['grace_minutes'] as int? ?? d.graceMinutes,
      earlyLeaveGraceMinutes:
          json['early_leave_grace_minutes'] as int? ?? d.earlyLeaveGraceMinutes,
      dailyThresholdMinutes:
          overtime?['daily_threshold_minutes'] as int? ??
          d.dailyThresholdMinutes,
      overtimeNeedsApproval:
          overtime?['requires_approval'] as bool? ?? d.overtimeNeedsApproval,
      breaks: [
        for (final b in json['breaks'] as List<dynamic>? ?? const [])
          BreakRule(
            (b as Map<String, dynamic>)['after_worked_minutes'] as int,
            b['deduct_minutes'] as int,
            paid: b['paid'] as bool? ?? false,
          ),
      ],
      rounding: rounding == null
          ? null
          : Rounding(
              rounding['unit_minutes'] as int,
              RoundingMode.values.byName(
                rounding['mode'] as String? ?? 'nearest',
              ),
            ),
      absentAfterMinutes: absence?['after_minutes'] as int?,
      halfDayBelowMinutes: json['half_day_below_minutes'] as int?,
      offDayWorkIsOvertime:
          json['off_day_work_is_overtime'] as bool? ?? d.offDayWorkIsOvertime,
    );
  }
}

class DayResult {
  const DayResult({
    required this.status,
    this.firstIn,
    this.lastOut,
    this.workedMinutes = 0,
    this.breakMinutes = 0,
    this.breakDeductedMinutes = 0,
    this.paidBreakMinutes = 0,
    this.travelMinutes = 0,
    this.lateMinutes = 0,
    this.earlyLeaveMinutes = 0,
    this.overtimeMinutes = 0,
    this.payableMinutes = 0,
    this.flags = const [],
  });

  /// present, half_day, in_progress, absent, pending, weekly_off, holiday or
  /// not_scheduled: the server's words.
  final String status;
  final int? firstIn;
  final int? lastOut;
  final int workedMinutes;
  final int breakMinutes;
  final int breakDeductedMinutes;
  final int paidBreakMinutes;
  final int travelMinutes;
  final int lateMinutes;
  final int earlyLeaveMinutes;
  final int overtimeMinutes;
  final int payableMinutes;
  final List<String> flags;
}

({int worked, int breaks}) _spans(List<DayPunch> punches, int? now) {
  var worked = 0;
  var breaks = 0;
  PunchKind? state;
  var since = 0;

  void close(int at) {
    final length = math.max(0, at - since);
    if (state == PunchKind.checkIn || state == PunchKind.breakEnd) {
      worked += length;
    } else if (state == PunchKind.breakStart) {
      breaks += length;
    }
  }

  for (final p in punches) {
    close(p.at);
    state = p.kind;
    since = p.at;
  }
  if (now != null) close(now);
  return (worked: worked, breaks: breaks);
}

int _travel(List<DayPunch> punches) {
  var total = 0;
  DayPunch? left;
  for (final p in punches) {
    if (p.kind == PunchKind.checkOut) {
      left = p;
    } else if (p.kind == PunchKind.checkIn) {
      if (left != null && left.site != p.site) total += p.at - left.at;
      left = null;
    }
  }
  return total;
}

/// A rule applies once more than its threshold is worked. An unpaid rule
/// deducts what is missing from the break it asks for, but never takes the day
/// below the threshold. Several rules don't add up: the biggest one wins.
({int deducted, int paid}) _breakRules(DayRules rules, int worked, int taken) {
  var deducted = 0;
  var paid = 0;
  for (final rule in rules.breaks) {
    final after = rule.afterWorkedMinutes * 60;
    if (worked <= after) continue;
    final length = rule.deductMinutes * 60;
    if (rule.paid) {
      paid = math.max(paid, math.min(taken, length));
    } else {
      deducted = math.max(
        deducted,
        math.min(math.max(0, length - taken), worked - after),
      );
    }
  }
  return (deducted: deducted, paid: paid);
}

int _round(int seconds, Rounding? rounding) {
  if (rounding == null) return seconds;
  final unit = rounding.unitMinutes * 60;
  final add = switch (rounding.mode) {
    RoundingMode.down => 0,
    RoundingMode.nearest => unit ~/ 2,
    RoundingMode.up => unit - 1,
  };
  return (seconds + add) ~/ unit * unit;
}

String _noPunchStatus(AttendanceDay day, DayRules rules) {
  if (day.holiday) return 'holiday';
  if (day.weeklyOff) return 'weekly_off';
  final shift = day.shift;
  if (shift == null) return 'not_scheduled';
  final now = day.now;
  if (now == null) return 'absent';
  final after = rules.absentAfterMinutes;
  if (after != null && now >= shift.start + after * 60) return 'absent';
  return 'pending';
}

DayResult evaluateDay(AttendanceDay day, DayRules rules) {
  // Dart's sort may reorder equal times, so ties keep their given order.
  final order = [for (var i = 0; i < day.punches.length; i++) i]
    ..sort((a, b) {
      final byTime = day.punches[a].at.compareTo(day.punches[b].at);
      return byTime != 0 ? byTime : a.compareTo(b);
    });
  final punches = [for (final i in order) day.punches[i]];
  if (punches.isEmpty) return DayResult(status: _noPunchStatus(day, rules));

  final firstIn = punches
      .firstWhere(
        (p) => p.kind == PunchKind.checkIn,
        orElse: () => punches.first,
      )
      .at;
  final last = punches.last;
  final lastOut = last.kind == PunchKind.checkOut ? last.at : null;
  final over = lastOut != null || day.now == null;
  final offDay = day.weeklyOff || day.holiday;
  final flags = <String>{};

  final clocked = _spans(punches, day.now);
  final breaks = _breakRules(rules, clocked.worked, clocked.breaks);
  final worked = _round(
    clocked.worked - breaks.deducted + breaks.paid,
    rules.rounding,
  );

  var late = 0;
  var early = 0;
  final shift = day.shift;
  if (shift != null) {
    final grace = shift.graceMinutes ?? rules.graceMinutes;
    if (firstIn > shift.start + grace * 60) {
      late = firstIn - shift.start;
      flags.add('late');
    }
    final allowed = rules.earlyLeaveGraceMinutes * 60;
    if (lastOut != null && lastOut < shift.end - allowed) {
      early = shift.end - lastOut;
      flags.add('early_leave');
    }
  }

  final threshold = rules.dailyThresholdMinutes * 60;
  final allOvertime = offDay && rules.offDayWorkIsOvertime;
  final base = allOvertime ? 0 : math.min(worked, threshold);
  final overtime = allOvertime ? worked : math.max(0, worked - threshold);
  if (overtime > 0) flags.add('overtime');
  if (over && !offDay && worked < threshold) flags.add('short');

  var payable = base;
  final approved = day.approvedOvertimeMinutes;
  if (!rules.overtimeNeedsApproval) {
    payable += overtime;
  } else if (approved != null) {
    payable += math.min(overtime, approved * 60);
  }

  if (punches.any((p) => p.auto)) flags.add('auto_checkout');
  if (punches.any((p) => p.corrected)) flags.add('corrected');
  if (punches.any((p) => p.clockSuspect)) flags.add('clock_suspect');
  if (day.now == null && lastOut == null) flags.add('missing_check_out');

  var status = 'present';
  final half = rules.halfDayBelowMinutes;
  if (!over) {
    status = 'in_progress';
  } else if (!offDay && half != null && worked < half * 60) {
    status = 'half_day';
  }

  return DayResult(
    status: status,
    firstIn: firstIn,
    lastOut: lastOut,
    workedMinutes: worked ~/ 60,
    breakMinutes: clocked.breaks ~/ 60,
    breakDeductedMinutes: breaks.deducted ~/ 60,
    paidBreakMinutes: breaks.paid ~/ 60,
    travelMinutes: _travel(punches) ~/ 60,
    lateMinutes: late ~/ 60,
    earlyLeaveMinutes: early ~/ 60,
    overtimeMinutes: overtime ~/ 60,
    payableMinutes: payable ~/ 60,
    flags: flags.toList()..sort(),
  );
}
