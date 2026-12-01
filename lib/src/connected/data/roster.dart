/// The roster a phone keeps: what the server says this person may see of the
/// company's places, people, shifts and projects (`GET /v1/sync/roster`).
///
/// Read-only on the phone. Parsing is forgiving about missing parts (an older
/// or smaller snapshot) and exact about nothing else: the server decided what
/// to send, and the phone just shows it.
library;

List<T> _list<T>(Object? v, T Function(Map<String, dynamic>) make) => [
  for (final e in v as List? ?? []) make(e as Map<String, dynamic>),
];

List<int> _ints(Object? v) => [
  for (final e in v as List? ?? []) (e as num).toInt(),
];

class RosterMe {
  const RosterMe({
    required this.userId,
    this.username,
    this.displayName,
    this.employeeId,
    this.employeeName,
    this.homeSiteId,
    this.teamId,
    this.phone,
  });

  factory RosterMe.fromJson(Map<String, dynamic> j) => RosterMe(
    userId: '${j['userId']}',
    username: j['username'] as String?,
    displayName: j['displayName'] as String?,
    employeeId: j['employeeId'] as String?,
    employeeName: j['employeeName'] as String?,
    homeSiteId: j['homeSiteId'] as String?,
    teamId: j['teamId'] as String?,
    phone: j['phone'] as String?,
  );

  final String userId;
  final String? username;
  final String? displayName;
  final String? employeeId;
  final String? employeeName;
  final String? homeSiteId;
  final String? teamId;
  final String? phone;
}

class Geofence {
  const Geofence({
    required this.id,
    required this.name,
    required this.lat,
    required this.lng,
    required this.radiusM,
    required this.maxAccuracyM,
  });

  factory Geofence.fromJson(Map<String, dynamic> j) => Geofence(
    id: '${j['id']}',
    name: '${j['name']}',
    lat: (j['lat'] as num).toDouble(),
    lng: (j['lng'] as num).toDouble(),
    radiusM: (j['radiusM'] as num).toDouble(),
    maxAccuracyM: (j['maxAccuracyM'] as num).toDouble(),
  );

  final String id;
  final String name;
  final double lat;
  final double lng;
  final double radiusM;
  final double maxAccuracyM;
}

class RosterSite {
  const RosterSite({
    required this.id,
    required this.name,
    required this.timezone,
    this.code,
    this.address,
    this.geofences = const [],
  });

  factory RosterSite.fromJson(Map<String, dynamic> j) => RosterSite(
    id: '${j['id']}',
    name: '${j['name']}',
    code: j['code'] as String?,
    timezone: '${j['timezone']}',
    address: j['address'] as String?,
    geofences: _list(j['geofences'], Geofence.fromJson),
  );

  final String id;
  final String name;
  final String? code;
  final String timezone;
  final String? address;
  final List<Geofence> geofences;
}

class RosterTeam {
  const RosterTeam({
    required this.id,
    required this.siteId,
    required this.name,
  });

  factory RosterTeam.fromJson(Map<String, dynamic> j) => RosterTeam(
    id: '${j['id']}',
    siteId: '${j['siteId']}',
    name: '${j['name']}',
  );

  final String id;
  final String siteId;
  final String name;
}

class RosterPerson {
  const RosterPerson({
    required this.id,
    required this.code,
    required this.name,
    required this.type,
    this.homeSiteId,
    this.teamId,
  });

  factory RosterPerson.fromJson(Map<String, dynamic> j) => RosterPerson(
    id: '${j['id']}',
    code: '${j['code']}',
    name: '${j['name']}',
    type: '${j['type']}',
    homeSiteId: j['homeSiteId'] as String?,
    teamId: j['teamId'] as String?,
  );

  final String id;
  final String code;
  final String name;
  final String type;
  final String? homeSiteId;
  final String? teamId;
}

class ShiftTemplate {
  const ShiftTemplate({
    required this.id,
    required this.name,
    required this.startTime,
    required this.durationMinutes,
    this.siteId,
    this.graceMinutes = 0,
    this.breakMinutes = 0,
    this.days = const [],
  });

  factory ShiftTemplate.fromJson(Map<String, dynamic> j) => ShiftTemplate(
    id: '${j['id']}',
    siteId: j['siteId'] as String?,
    name: '${j['name']}',
    startTime: '${j['startTime']}',
    durationMinutes: (j['durationMinutes'] as num).toInt(),
    graceMinutes: (j['graceMinutes'] as num?)?.toInt() ?? 0,
    breakMinutes: (j['breakMinutes'] as num?)?.toInt() ?? 0,
    days: _ints(j['days']),
  );

  final String id;
  final String? siteId;
  final String name;
  final String startTime; // HH:MM
  final int durationMinutes;
  final int graceMinutes;
  final int breakMinutes;
  final List<int> days;

  int get _startMinutes =>
      int.parse(startTime.substring(0, 2)) * 60 +
      int.parse(startTime.substring(3, 5));

  /// The time of day it ends, HH:MM.
  String get endTime {
    final m = (_startMinutes + durationMinutes) % (24 * 60);
    return '${(m ~/ 60).toString().padLeft(2, '0')}:'
        '${(m % 60).toString().padLeft(2, '0')}';
  }

  /// Ends the next morning (a night shift).
  bool get overnight => _startMinutes + durationMinutes >= 24 * 60;

  /// "09:00–17:00", or "22:00–06:00 (next day)".
  String get timeRange =>
      '$startTime–$endTime${overnight ? ' (next day)' : ''}';
}

class WeeklyOff {
  const WeeklyOff({
    required this.id,
    required this.days,
    required this.startsOn,
    this.siteId,
    this.teamId,
    this.endsOn,
  });

  factory WeeklyOff.fromJson(Map<String, dynamic> j) => WeeklyOff(
    id: '${j['id']}',
    siteId: j['siteId'] as String?,
    teamId: j['teamId'] as String?,
    days: _ints(j['days']),
    startsOn: '${j['startsOn']}',
    endsOn: j['endsOn'] as String?,
  );

  final String id;
  final String? siteId;
  final String? teamId;
  final List<int> days;
  final String startsOn;
  final String? endsOn;

  bool appliesOn(String day, int isoWeekday) =>
      days.contains(isoWeekday) &&
      startsOn.compareTo(day) <= 0 &&
      (endsOn == null || endsOn!.compareTo(day) >= 0);
}

class Holiday {
  const Holiday({
    required this.id,
    required this.day,
    required this.name,
    this.siteId,
  });

  factory Holiday.fromJson(Map<String, dynamic> j) => Holiday(
    id: '${j['id']}',
    siteId: j['siteId'] as String?,
    day: '${j['day']}',
    name: '${j['name']}',
  );

  final String id;
  final String? siteId;
  final String day;
  final String name;
}

class Job {
  const Job({
    required this.id,
    required this.code,
    required this.name,
    this.costCode,
    this.qrValue,
  });

  factory Job.fromJson(Map<String, dynamic> j) => Job(
    id: '${j['id']}',
    code: '${j['code']}',
    name: '${j['name']}',
    costCode: j['costCode'] as String?,
    qrValue: j['qrValue'] as String?,
  );

  final String id;
  final String code;
  final String name;
  final String? costCode;
  final String? qrValue;
}

class RosterProject {
  const RosterProject({
    required this.id,
    required this.code,
    required this.name,
    this.siteIds = const [],
    this.jobs = const [],
  });

  factory RosterProject.fromJson(Map<String, dynamic> j) => RosterProject(
    id: '${j['id']}',
    code: '${j['code']}',
    name: '${j['name']}',
    siteIds: [for (final s in j['siteIds'] as List? ?? []) '$s'],
    jobs: _list(j['jobs'], Job.fromJson),
  );

  final String id;
  final String code;
  final String name;
  final List<String> siteIds;
  final List<Job> jobs;
}

/// One of the person's own shifts.
class MyShift {
  const MyShift({
    required this.id,
    required this.day,
    required this.templateId,
    required this.siteId,
    required this.status,
    this.declineReason,
  });

  factory MyShift.fromJson(Map<String, dynamic> j) => MyShift(
    id: '${j['id']}',
    day: '${j['day']}',
    templateId: '${j['templateId']}',
    siteId: '${j['siteId']}',
    status: '${j['status']}',
    declineReason: j['declineReason'] as String?,
  );

  final String id;
  final String day; // YYYY-MM-DD
  final String templateId;
  final String siteId;
  final String status; // pending | accepted | declined
  final String? declineReason;
}

/// A project (and maybe a job) the person is assigned to, and their role on it.
class MyAssignment {
  const MyAssignment({
    required this.id,
    required this.projectName,
    required this.role,
    this.projectCode,
    this.jobName,
    this.jobCode,
  });

  factory MyAssignment.fromJson(Map<String, dynamic> j) => MyAssignment(
    id: '${j['id']}',
    projectCode: j['projectCode'] as String?,
    projectName: '${j['projectName']}',
    role: '${j['role']}',
    jobCode: j['jobCode'] as String?,
    jobName: j['jobName'] as String?,
  );

  final String id;
  final String? projectCode;
  final String projectName;
  final String role;
  final String? jobCode;
  final String? jobName;
}

String dayKey(DateTime d) =>
    '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-'
    '${d.day.toString().padLeft(2, '0')}';

class Roster {
  const Roster({
    required this.me,
    this.sites = const [],
    this.teams = const [],
    this.people = const [],
    this.shiftTemplates = const [],
    this.weeklyOffs = const [],
    this.holidays = const [],
    this.projects = const [],
    this.myShifts = const [],
    this.myAssignments = const [],
  });

  factory Roster.fromJson(Map<String, dynamic> j) => Roster(
    me: RosterMe.fromJson(j['me'] as Map<String, dynamic>),
    sites: _list(j['sites'], RosterSite.fromJson),
    teams: _list(j['teams'], RosterTeam.fromJson),
    people: _list(j['people'], RosterPerson.fromJson),
    shiftTemplates: _list(j['shiftTemplates'], ShiftTemplate.fromJson),
    weeklyOffs: _list(j['weeklyOffs'], WeeklyOff.fromJson),
    holidays: _list(j['holidays'], Holiday.fromJson),
    projects: _list(j['projects'], RosterProject.fromJson),
    myShifts: _list(j['myShifts'], MyShift.fromJson),
    myAssignments: _list(j['myAssignments'], MyAssignment.fromJson),
  );

  final RosterMe me;
  final List<RosterSite> sites;
  final List<RosterTeam> teams;
  final List<RosterPerson> people;
  final List<ShiftTemplate> shiftTemplates;
  final List<WeeklyOff> weeklyOffs;
  final List<Holiday> holidays;
  final List<RosterProject> projects;
  final List<MyShift> myShifts;
  final List<MyAssignment> myAssignments;

  RosterSite? site(String? id) {
    for (final s in sites) {
      if (s.id == id) return s;
    }
    return null;
  }

  ShiftTemplate? template(String id) {
    for (final t in shiftTemplates) {
      if (t.id == id) return t;
    }
    return null;
  }

  /// The person's own shifts on [day] (YYYY-MM-DD), earliest first.
  List<MyShift> shiftsOn(String day) {
    final list = [
      for (final s in myShifts)
        if (s.day == day) s,
    ];
    list.sort(
      (a, b) => (template(a.templateId)?.startTime ?? '').compareTo(
        template(b.templateId)?.startTime ?? '',
      ),
    );
    return list;
  }

  /// The person's shifts after [day], soonest first, at most [limit].
  List<MyShift> shiftsAfter(String day, {int limit = 7}) {
    final list = [
      for (final s in myShifts)
        if (s.day.compareTo(day) > 0) s,
    ]..sort((a, b) => a.day.compareTo(b.day));
    return list.take(limit).toList();
  }

  /// The holiday on [day] that applies to this person, if any.
  Holiday? holidayOn(String day) {
    for (final h in holidays) {
      if (h.day == day && (h.siteId == null || h.siteId == me.homeSiteId)) {
        return h;
      }
    }
    return null;
  }

  /// Whether [day] is one of this person's weekly offs.
  bool weeklyOffOn(DateTime day) {
    final key = dayKey(day);
    for (final w in weeklyOffs) {
      final applies = w.teamId != null
          ? w.teamId == me.teamId
          : (w.siteId == null || w.siteId == me.homeSiteId);
      if (applies && w.appliesOn(key, day.weekday)) return true;
    }
    return false;
  }
}
