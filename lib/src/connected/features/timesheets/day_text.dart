import 'package:intl/intl.dart';

/// Plain words for what the server says about a day.

String statusLabel(String status) => switch (status) {
  'present' => 'Present',
  'half_day' => 'Half day',
  'in_progress' => 'Working now',
  'absent' => 'Absent',
  'pending' => 'Not in yet',
  'weekly_off' => 'Day off',
  'holiday' => 'Holiday',
  'not_scheduled' => 'Not rostered',
  _ => status,
};

/// "8 h 05 min", "45 min", "0 min".
String hoursText(int minutes) {
  final h = minutes ~/ 60;
  final m = minutes % 60;
  if (h == 0) return '$m min';
  return '$h h ${m.toString().padLeft(2, '0')} min';
}

/// "Tue 8 Dec" for a `YYYY-MM-DD` day.
String dayLabel(String day) {
  final d = DateTime.tryParse(day);
  return d == null ? day : DateFormat('EEE d MMM').format(d);
}

/// What a finding means to the person looking at it.
String exceptionLabel(String code) => switch (code) {
  'missing_check_out' => 'No check-out',
  'auto_checkout' => 'Checked out automatically',
  'clock_suspect' => 'The phone\'s clock looked wrong',
  'absent' => 'Absent',
  'far_from_site' => 'Punched away from the place',
  'distance_mismatch' => 'The distance did not add up',
  'site_moved' => 'Punched at a different place',
  'out_of_order' => 'Punches out of order',
  'other_phone' => 'Used a different phone',
  'unknown_employee' => 'Not on the roster',
  'inactive_employee' => 'Person has left',
  'unknown_site' => 'Not at any of the company\'s places',
  'rooted_device' => 'The phone looked tampered with',
  'mock_location' => 'The location looked faked',
  'low_match_margin' => 'The face match was close',
  'clock_skew' => 'The phone\'s clock was off',
  'future_time' => 'A punch dated in the future',
  _ => code.replaceAll('_', ' '),
};
