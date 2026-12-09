/// What the server returns for a signed-in person, as Dart values.
///
/// Only the connected app reads these. The server decides what any person may
/// do; the phone uses them to choose a home screen and to hide what would be
/// refused anyway.
library;

DateTime _time(Object? v) =>
    DateTime.tryParse('$v')?.toUtc() ??
    DateTime.fromMillisecondsSinceEpoch(0, isUtc: true);

/// One sign-in's pair of tokens.
class SessionTokens {
  const SessionTokens({
    required this.accessToken,
    required this.accessExpiresAt,
    required this.refreshToken,
    required this.refreshExpiresAt,
  });

  factory SessionTokens.fromJson(Map<String, dynamic> j) => SessionTokens(
    accessToken: '${j['accessToken']}',
    accessExpiresAt: _time(j['accessExpiresAt']),
    refreshToken: '${j['refreshToken']}',
    refreshExpiresAt: _time(j['refreshExpiresAt']),
  );

  final String accessToken;
  final DateTime accessExpiresAt;
  final String refreshToken;
  final DateTime refreshExpiresAt;

  Map<String, String> toJson() => {
    'accessToken': accessToken,
    'accessExpiresAt': accessExpiresAt.toIso8601String(),
    'refreshToken': refreshToken,
    'refreshExpiresAt': refreshExpiresAt.toIso8601String(),
  };
}

/// The answer to a sign-in: tokens, or a two-factor challenge to answer.
class LoginResult {
  const LoginResult({this.tokens, this.mfaToken});

  factory LoginResult.fromJson(Map<String, dynamic> j) {
    if (j['mfaRequired'] == true) {
      return LoginResult(mfaToken: '${j['mfaToken']}');
    }
    return LoginResult(tokens: SessionTokens.fromJson(j));
  }

  final SessionTokens? tokens;

  /// Set when a code from the person's authenticator app is still needed.
  final String? mfaToken;
}

/// A role someone holds, and where.
class RoleHeld {
  const RoleHeld(this.role, this.scopeType, this.scopeId);

  factory RoleHeld.fromJson(Map<String, dynamic> j) =>
      RoleHeld('${j['role']}', '${j['scopeType']}', '${j['scopeId']}');

  final String role;
  final String scopeType;
  final String scopeId;

  Map<String, String> toJson() => {
    'role': role,
    'scopeType': scopeType,
    'scopeId': scopeId,
  };
}

/// `GET /v1/me`: who is signed in.
class Me {
  const Me({
    required this.id,
    required this.username,
    required this.displayName,
    required this.roles,
    required this.permissions,
    required this.mfaSetupRequired,
    required this.passwordChangeRequired,
    this.phone,
    this.employeeId,
  });

  factory Me.fromJson(Map<String, dynamic> j) => Me(
    id: '${j['id']}',
    username: '${j['username']}',
    displayName: '${j['displayName']}',
    roles: [
      for (final r in j['roles'] as List? ?? [])
        RoleHeld.fromJson(r as Map<String, dynamic>),
    ],
    permissions: [for (final p in j['permissions'] as List? ?? []) '$p'],
    mfaSetupRequired: j['mfaSetupRequired'] == true,
    passwordChangeRequired: j['passwordChangeRequired'] == true,
    phone: j['phone'] as String?,
    employeeId: j['employeeId'] as String?,
  );

  final String id;
  final String username;
  final String displayName;
  final List<RoleHeld> roles;
  final List<String> permissions;

  /// This role must set up two-factor before it can do anything else.
  final bool mfaSetupRequired;

  /// Someone else chose the password; it must be changed first.
  final bool passwordChangeRequired;
  final String? phone;
  final String? employeeId;

  Map<String, Object?> toJson() => {
    'id': id,
    'username': username,
    'displayName': displayName,
    'roles': [for (final r in roles) r.toJson()],
    'permissions': permissions,
    'mfaSetupRequired': mfaSetupRequired,
    'passwordChangeRequired': passwordChangeRequired,
    'phone': phone,
    'employeeId': employeeId,
  };
}

/// `GET /v1/meta/version`.
class ServerMeta {
  const ServerMeta({required this.version, required this.minAppVersion});

  factory ServerMeta.fromJson(Map<String, dynamic> j) => ServerMeta(
    version: '${j['version']}',
    minAppVersion: '${j['minAppVersion']}',
  );

  final String version;

  /// The oldest app version the server still accepts.
  final String minAppVersion;
}

/// The roster call: a new snapshot, or "nothing changed".
class RosterResponse {
  const RosterResponse.fresh(this.etag, this.body) : notModified = false;
  const RosterResponse.unchanged(this.etag) : notModified = true, body = null;

  final bool notModified;
  final String? etag;
  final Map<String, dynamic>? body;
}

/// The wording a person agrees to (`GET /v1/privacy/notices`). The server owns
/// the text and its version: the app shows exactly this and sends the version
/// back.
class PrivacyNotice {
  const PrivacyNotice({
    required this.kind,
    required this.version,
    required this.title,
    required this.text,
  });

  factory PrivacyNotice.fromJson(Map<String, dynamic> j) => PrivacyNotice(
    kind: '${j['kind']}',
    version: '${j['version']}',
    title: '${j['title']}',
    text: '${j['text']}',
  );

  final String kind; // face | location
  final String version;
  final String title;
  final String text;
}

/// One agreement a person has given.
class Consent {
  const Consent({
    required this.id,
    required this.kind,
    required this.textVersion,
    required this.givenAt,
    required this.active,
    required this.current,
  });

  factory Consent.fromJson(Map<String, dynamic> j) => Consent(
    id: '${j['id']}',
    kind: '${j['kind']}',
    textVersion: '${j['textVersion']}',
    givenAt: _time(j['givenAt']),
    active: j['active'] == true,
    current: j['current'] == true,
  );

  final String id;
  final String kind;
  final String textVersion;
  final DateTime givenAt;

  /// In force: not withdrawn and not replaced by a newer agreement.
  final bool active;

  /// Given for the wording that is in force now.
  final bool current;
}

/// Whether, and how much of, a person's face is on the server. Never the
/// numbers themselves: the server doesn't send them.
class FaceStatus {
  const FaceStatus({required this.enrolled, required this.count});

  factory FaceStatus.fromJson(Map<String, dynamic> j) => FaceStatus(
    enrolled: j['enrolled'] == true,
    count: (j['count'] as num?)?.toInt() ?? 0,
  );

  final bool enrolled;
  final int count;
}

/// One person's computed day (`GET /v1/attendance/days`): what the server
/// worked out from their punches, the roster and the rules in force that day.
class AttendanceDay {
  const AttendanceDay({
    required this.id,
    required this.version,
    required this.employeeId,
    required this.code,
    required this.name,
    required this.day,
    required this.status,
    required this.workedMinutes,
    required this.overtimeMinutes,
    required this.lateMinutes,
    required this.punchCount,
    required this.state,
    required this.flags,
    required this.exceptions,
    required this.live,
    required this.verified,
    required this.reopened,
    this.verifyNote,
    this.payableMinutes = 0,
    this.overtimeState = 'none',
    this.overtimeApprovedMinutes,
  });

  factory AttendanceDay.fromJson(Map<String, dynamic> j) => AttendanceDay(
    id: '${j['id']}',
    version: (j['version'] as num?)?.toInt() ?? 1,
    employeeId: '${j['employeeId']}',
    code: '${j['code'] ?? ''}',
    name: '${j['name'] ?? ''}',
    day: '${j['day']}',
    status: '${j['status']}',
    workedMinutes: (j['workedMinutes'] as num?)?.toInt() ?? 0,
    overtimeMinutes: (j['overtimeMinutes'] as num?)?.toInt() ?? 0,
    lateMinutes: (j['lateMinutes'] as num?)?.toInt() ?? 0,
    punchCount: (j['punchCount'] as num?)?.toInt() ?? 0,
    state: '${j['state'] ?? 'off'}',
    flags: [for (final f in j['flags'] as List? ?? []) '$f'],
    exceptions: [for (final f in j['exceptions'] as List? ?? []) '$f'],
    live: j['live'] == true,
    verified: j['verified'] == true,
    reopened: j['reopenedAt'] != null,
    verifyNote: j['verifyNote'] as String?,
    payableMinutes: (j['payableMinutes'] as num?)?.toInt() ?? 0,
    overtimeState: '${j['overtimeState'] ?? 'none'}',
    overtimeApprovedMinutes: (j['overtimeApprovedMinutes'] as num?)?.toInt(),
  );

  final String id;

  /// Send it back when verifying: a day that changed meanwhile is refused.
  final int version;
  final String employeeId;
  final String code;
  final String name;

  /// `YYYY-MM-DD`, the day the shift began (a night shift is one day).
  final String day;

  /// present | half_day | in_progress | absent | pending | weekly_off |
  /// holiday | not_scheduled
  final String status;
  final int workedMinutes;
  final int overtimeMinutes;
  final int lateMinutes;
  final int punchCount;

  /// working | break | off, after the last punch.
  final String state;
  final List<String> flags;

  /// The findings that need someone's look (a subset of what [flags] and the
  /// punches carried).
  final List<String> exceptions;
  final bool live;
  final bool verified;

  /// It was verified, then changed, so the verification was withdrawn.
  final bool reopened;
  final String? verifyNote;

  /// What is paid: up to the ordinary day, plus any overtime approved.
  final int payableMinutes;

  /// none | pending (waiting for a decision) | approved | rejected.
  final String overtimeState;

  /// How many of [overtimeMinutes] were approved, once decided.
  final int? overtimeApprovedMinutes;
}

/// A request to fix a missed check-in or check-out.
class Correction {
  const Correction({
    required this.id,
    required this.version,
    required this.employeeId,
    required this.code,
    required this.name,
    required this.day,
    required this.type,
    required this.at,
    required this.offsetMinutes,
    required this.reason,
    required this.status,
    this.recommendNote,
    this.decideNote,
  });

  factory Correction.fromJson(Map<String, dynamic> j) => Correction(
    id: '${j['id']}',
    version: (j['version'] as num?)?.toInt() ?? 1,
    employeeId: '${j['employeeId']}',
    code: '${j['code'] ?? ''}',
    name: '${j['name'] ?? ''}',
    day: '${j['day']}',
    type: '${j['type']}',
    at: DateTime.parse('${j['at']}').toUtc(),
    offsetMinutes: (j['offsetMinutes'] as num?)?.toInt() ?? 0,
    reason: '${j['reason'] ?? ''}',
    status: '${j['status']}',
    recommendNote: j['recommendNote'] as String?,
    decideNote: j['decideNote'] as String?,
  );

  final String id;

  /// Send it back when deciding: a request that changed meanwhile is refused.
  final int version;
  final String employeeId;
  final String code;
  final String name;

  /// `YYYY-MM-DD`, the day it is about.
  final String day;

  /// checkIn | checkOut.
  final String type;

  /// When it really happened (UTC).
  final DateTime at;

  /// Minutes the place is ahead of UTC.
  final int offsetMinutes;
  final String reason;

  /// pending | recommended | approved | rejected | withdrawn.
  final String status;
  final String? recommendNote;
  final String? decideNote;

  /// `HH:MM` on the clock at the place.
  String get localTime {
    final t = at.add(Duration(minutes: offsetMinutes));
    return '${t.hour.toString().padLeft(2, '0')}:'
        '${t.minute.toString().padLeft(2, '0')}';
  }

  /// Still waiting for someone, so it can be taken back.
  bool get open => status == 'pending' || status == 'recommended';
}

/// Someone on the live board.
class LivePerson {
  const LivePerson({
    required this.employeeId,
    required this.code,
    required this.name,
    required this.state,
    required this.workedMinutes,
    required this.lateMinutes,
    this.siteId,
    this.since,
  });

  factory LivePerson.fromJson(Map<String, dynamic> j) => LivePerson(
    employeeId: '${j['employeeId']}',
    code: '${j['code'] ?? ''}',
    name: '${j['name'] ?? ''}',
    state: '${j['state']}',
    workedMinutes: (j['workedMinutes'] as num?)?.toInt() ?? 0,
    lateMinutes: (j['lateMinutes'] as num?)?.toInt() ?? 0,
    siteId: j['siteId'] as String?,
    since: j['since'] == null ? null : _time(j['since']),
  );

  final String employeeId;
  final String code;
  final String name;

  /// working | break | done | expected | absent
  final String state;
  final int workedMinutes;
  final int lateMinutes;
  final String? siteId;

  /// The first check-in of the day.
  final DateTime? since;
}

/// Today's board (`GET /v1/attendance/live`).
class LiveBoard {
  const LiveBoard({
    required this.day,
    required this.counts,
    required this.people,
  });

  factory LiveBoard.fromJson(Map<String, dynamic> j) => LiveBoard(
    day: '${j['day']}',
    counts: {
      for (final e in (j['counts'] as Map? ?? {}).entries)
        '${e.key}': (e.value as num).toInt(),
    },
    people: [
      for (final p in j['people'] as List? ?? [])
        LivePerson.fromJson(p as Map<String, dynamic>),
    ],
  );

  final String day;
  final Map<String, int> counts;
  final List<LivePerson> people;

  int count(String state) => counts[state] ?? 0;
}
