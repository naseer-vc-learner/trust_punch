import 'package:trust_punch/src/connected/core/api/models.dart';
import 'package:trust_punch/src/connected/core/api/server_api.dart';

/// A person the fake server knows.
class FakeAccount {
  FakeAccount({
    required this.username,
    required this.password,
    this.displayName = 'Test Person',
    this.roles = const ['staff'],
    this.mfaCode,
    this.mustChange = false,
    this.mfaSetupRequired = false,
    this.employeeId,
    this.phone,
    this.permissions = const ['sites.read', 'face.enroll'],
  });

  final String username;
  String password;
  String displayName;
  List<String> roles;

  /// When set, signing in also needs this code.
  String? mfaCode;
  bool mustChange;
  bool mfaSetupRequired;
  String? employeeId;
  String? phone;
  List<String> permissions;

  Me toMe() => Me(
    id: 'user-$username',
    username: username,
    displayName: displayName,
    roles: [for (final r in roles) RoleHeld(r, 'tenant', 't')],
    permissions: permissions,
    mfaSetupRequired: mfaSetupRequired,
    passwordChangeRequired: mustChange,
    phone: phone,
    employeeId: employeeId,
  );
}

/// The server, in memory: the same answers the real one gives, no network.
/// Tokens expire by [now], which a test moves, and a refresh token works once
/// (a second use ends the session, as on the real server).
class FakeApi extends ServerApi {
  FakeApi() : super(baseUrl: Uri.parse('http://127.0.0.1:1'));

  DateTime now = DateTime.utc(2026, 12, 1, 8);
  Duration accessLife = const Duration(minutes: 15);
  final accounts = <String, FakeAccount>{};

  /// Makes every call fail as if the server were off.
  bool unreachable = false;
  String minAppVersion = '0.0.0';

  int logins = 0;
  int refreshes = 0;
  int logouts = 0;
  int rosterCalls = 0;
  final answers = <String>[];
  final loggedOut = <String>[];

  Map<String, dynamic> rosterBody = {};
  String rosterEtag = '"v1"';

  // ---- privacy
  String noticeVersion = '2026-12-01';
  final _agreements = <String, List<_Agreement>>{}; // employee -> agreements
  final _templates = <String, int>{}; // employee -> how many are stored
  final uploads = <List<int>>[]; // the length of each template sent, per call
  int templatesDeleted = 0;

  int _n = 0;
  final _access = <String, String>{}; // token -> username
  final _accessExpiry = <String, DateTime>{};
  final _refresh = <String, String>{}; // live refresh token -> username
  final _mfaChallenges = <String, String>{};
  bool failNextRoster = false;

  void _guard() {
    if (unreachable) {
      throw const ServerException(ServerProblem.unreachable, 'Not reachable');
    }
  }

  SessionTokens _issue(String username) {
    final id = ++_n;
    final access = 'access-$id';
    final refresh = 'refresh-$id';
    _access[access] = username;
    _accessExpiry[access] = now.add(accessLife);
    _refresh[refresh] = username;
    return SessionTokens(
      accessToken: access,
      accessExpiresAt: now.add(accessLife),
      refreshToken: refresh,
      refreshExpiresAt: now.add(const Duration(days: 30)),
    );
  }

  FakeAccount _who(String token) {
    final user = _access[token];
    final expiry = _accessExpiry[token];
    if (user == null || expiry == null || !expiry.isAfter(now)) {
      throw const ServerException(ServerProblem.signedOut, 'Sign in required');
    }
    return accounts[user]!;
  }

  /// Ends every session of [username] on the server (a revoke or disable).
  void endSessions(String username) {
    _access.removeWhere((_, u) => u == username);
    _refresh.removeWhere((_, u) => u == username);
  }

  @override
  Future<LoginResult> login(String username, String password) async {
    _guard();
    logins++;
    final a = accounts[username];
    if (a == null || a.password != password) {
      throw const ServerException(
        ServerProblem.badCredentials,
        'Wrong username or password',
      );
    }
    if (a.mfaCode != null) {
      final challenge = 'challenge-${++_n}';
      _mfaChallenges[challenge] = username;
      return LoginResult(mfaToken: challenge);
    }
    return LoginResult(tokens: _issue(username));
  }

  @override
  Future<LoginResult> verifyMfa(String mfaToken, String code) async {
    _guard();
    final username = _mfaChallenges[mfaToken];
    if (username == null || accounts[username]!.mfaCode != code) {
      throw const ServerException(
        ServerProblem.badCredentials,
        'That code is not right',
      );
    }
    _mfaChallenges.remove(mfaToken);
    return LoginResult(tokens: _issue(username));
  }

  @override
  Future<SessionTokens> refresh(String refreshToken) async {
    _guard();
    refreshes++;
    final user = _refresh.remove(refreshToken);
    if (user == null) {
      // Used before (or never real): the server ends the whole session.
      throw const ServerException(ServerProblem.signedOut, 'Sign in required');
    }
    return _issue(user);
  }

  @override
  Future<void> logout(String accessToken, {bool everywhere = false}) async {
    _guard();
    logouts++;
    final user = _access.remove(accessToken);
    if (user != null) {
      loggedOut.add(user);
      _refresh.removeWhere((_, u) => u == user);
    }
  }

  @override
  Future<Me> me(String accessToken) async {
    _guard();
    return _who(accessToken).toMe();
  }

  @override
  Future<Me> setPhone(String accessToken, String? phone) async {
    _guard();
    final a = _who(accessToken);
    if (phone != null && !RegExp(r'^\+?\d{7,15}$').hasMatch(phone)) {
      throw const ServerException(ServerProblem.invalid, 'Not a phone number');
    }
    a.phone = phone;
    return a.toMe();
  }

  @override
  Future<void> changePassword(
    String accessToken,
    String current,
    String next,
  ) async {
    _guard();
    final a = _who(accessToken);
    if (a.password != current) {
      throw const ServerException(
        ServerProblem.badCredentials,
        'The current password is not right',
      );
    }
    if (next.length < 12) {
      throw const ServerException(
        ServerProblem.invalid,
        'Use at least 12 characters',
      );
    }
    a.password = next;
    a.mustChange = false;
  }

  @override
  Future<RosterResponse> roster(String accessToken, {String? etag}) async {
    _guard();
    rosterCalls++;
    _who(accessToken);
    if (failNextRoster) {
      failNextRoster = false;
      throw const ServerException(ServerProblem.other, 'Server error');
    }
    if (etag == rosterEtag) return RosterResponse.unchanged(etag);
    return RosterResponse.fresh(rosterEtag, rosterBody);
  }

  @override
  Future<void> answerShift(
    String accessToken,
    String assignmentId, {
    required bool accept,
    String? reason,
  }) async {
    _guard();
    _who(accessToken);
    answers.add(
      '$assignmentId:${accept ? 'accept' : 'decline'}'
      '${reason == null ? '' : ':$reason'}',
    );
    // The roster changes, as it would on the server.
    final shifts = [...(rosterBody['myShifts'] as List? ?? [])];
    for (final s in shifts) {
      if ((s as Map)['id'] == assignmentId) {
        s['status'] = accept ? 'accepted' : 'declined';
      }
    }
    rosterBody = {...rosterBody, 'myShifts': shifts};
    rosterEtag = '"v${++_n}"';
  }

  // ---- computed days, the live board, the exception queue
  List<AttendanceDay> days = [];
  LiveBoard board = const LiveBoard(day: '2026-12-01', counts: {}, people: []);
  List<AttendanceDay> exceptions = [];
  final verifications = <String>[]; // "id:version:note"
  String? verifyRefusal; // the server's code to refuse a verification with
  bool boardRefused = false;
  bool daysUnreachable = false; // only the days call fails
  int dayCalls = 0;
  int boardCalls = 0;

  @override
  Future<List<AttendanceDay>> attendanceDays(
    String accessToken, {
    required String from,
    required String to,
    String? siteId,
  }) async {
    _guard();
    dayCalls++;
    _who(accessToken);
    if (daysUnreachable) {
      throw const ServerException(ServerProblem.unreachable, 'Not reachable');
    }
    return [
      for (final d in days)
        if (d.day.compareTo(from) >= 0 && d.day.compareTo(to) <= 0) d,
    ];
  }

  @override
  Future<LiveBoard> liveBoard(String accessToken, {String? siteId}) async {
    _guard();
    boardCalls++;
    _who(accessToken);
    if (boardRefused) {
      throw const ServerException(
        ServerProblem.refused,
        'You don\'t have permission for this',
      );
    }
    return board;
  }

  @override
  Future<List<AttendanceDay>> attendanceExceptions(String accessToken) async {
    _guard();
    _who(accessToken);
    return [...exceptions];
  }

  @override
  Future<AttendanceDay> verifyDay(
    String accessToken,
    String dayId, {
    required int version,
    String? note,
  }) async {
    _guard();
    _who(accessToken);
    verifications.add('$dayId:$version:${note ?? ''}');
    final code = verifyRefusal;
    if (code != null) {
      throw ServerException(
        code == 'self_verification'
            ? ServerProblem.refused
            : ServerProblem.other,
        code == 'self_verification'
            ? 'You can\'t verify your own day'
            : 'It was changed by someone else',
        code: code,
      );
    }
    final day = exceptions.firstWhere((d) => d.id == dayId);
    exceptions.removeWhere((d) => d.id == dayId);
    return day;
  }

  @override
  Future<ServerMeta> meta() async {
    _guard();
    return ServerMeta(version: '0.9.0', minAppVersion: minAppVersion);
  }

  FakeAccount _owner(String token, String employeeId) {
    final a = _who(token);
    if (a.employeeId != employeeId) {
      throw const ServerException(
        ServerProblem.other,
        'Not found',
        code: 'not_found',
      );
    }
    return a;
  }

  Consent _asConsent(_Agreement a) => Consent(
    id: a.id,
    kind: a.kind,
    textVersion: a.version,
    givenAt: a.givenAt,
    active: !a.withdrawn && !a.replaced,
    current: a.version == noticeVersion,
  );

  _Agreement? _inForce(String employeeId, String kind) {
    for (final a in _agreements[employeeId] ?? const <_Agreement>[]) {
      if (a.kind == kind && !a.withdrawn && !a.replaced) return a;
    }
    return null;
  }

  @override
  Future<List<PrivacyNotice>> privacyNotices(String accessToken) async {
    _guard();
    _who(accessToken);
    return [
      for (final kind in const ['face', 'location'])
        PrivacyNotice(
          kind: kind,
          version: noticeVersion,
          title: kind == 'face'
              ? 'Face recognition at work'
              : 'Location when you punch',
          text: 'The $kind notice, wording $noticeVersion.',
        ),
    ];
  }

  @override
  Future<List<Consent>> consents(String accessToken, String employeeId) async {
    _guard();
    _owner(accessToken, employeeId);
    return [for (final a in _agreements[employeeId] ?? []) _asConsent(a)];
  }

  @override
  Future<Consent> giveConsent(
    String accessToken,
    String employeeId, {
    required String kind,
    required String textVersion,
  }) async {
    _guard();
    _owner(accessToken, employeeId);
    if (textVersion != noticeVersion) {
      throw const ServerException(
        ServerProblem.other,
        'The wording has changed',
        code: 'notice_changed',
      );
    }
    final existing = _inForce(employeeId, kind);
    if (existing != null && existing.version == textVersion) {
      return _asConsent(existing);
    }
    final made = _Agreement('c-${++_n}', kind, textVersion, now);
    if (existing != null) existing.replaced = true;
    (_agreements[employeeId] ??= []).add(made);
    return _asConsent(made);
  }

  @override
  Future<({Consent consent, int templatesDeleted})> withdrawConsent(
    String accessToken,
    String employeeId,
    String consentId,
  ) async {
    _guard();
    _owner(accessToken, employeeId);
    final a = (_agreements[employeeId] ?? []).firstWhere(
      (x) => x.id == consentId,
      orElse: () => throw const ServerException(
        ServerProblem.other,
        'Not found',
        code: 'not_found',
      ),
    );
    var deleted = 0;
    if (!a.withdrawn) {
      a.withdrawn = true;
      if (a.kind == 'face') {
        deleted = _templates.remove(employeeId) ?? 0;
        templatesDeleted += deleted;
      }
    }
    return (consent: _asConsent(a), templatesDeleted: deleted);
  }

  @override
  Future<FaceStatus> faceStatus(String accessToken, String employeeId) async {
    _guard();
    _owner(accessToken, employeeId);
    final n = _templates[employeeId] ?? 0;
    return FaceStatus(enrolled: n > 0, count: n);
  }

  @override
  Future<FaceStatus> uploadFaceTemplates(
    String accessToken,
    String employeeId, {
    required String consentId,
    required List<List<double>> embeddings,
    String model = 'mobilefacenet-192',
  }) async {
    _guard();
    _owner(accessToken, employeeId);
    final inForce = _inForce(employeeId, 'face');
    if (inForce == null || inForce.id != consentId) {
      throw const ServerException(
        ServerProblem.other,
        'Record the face agreement first',
        code: 'consent_required',
      );
    }
    uploads.add([for (final e in embeddings) e.length]);
    _templates[employeeId] = embeddings.length;
    return FaceStatus(enrolled: true, count: embeddings.length);
  }
}

class _Agreement {
  _Agreement(this.id, this.kind, this.version, this.givenAt);

  final String id;
  final String kind;
  final String version;
  final DateTime givenAt;
  bool withdrawn = false;
  bool replaced = false;
}

/// A roster snapshot like the server's, for a staff member (Asha) with one
/// shift today and one tomorrow, at one site with one zone.
Map<String, dynamic> sampleRoster({
  String today = '2026-12-01',
  String tomorrow = '2026-12-02',
  String todayStatus = 'pending',
  List<Map<String, dynamic>> holidays = const [],
  List<Map<String, dynamic>> weeklyOffs = const [],
  List<Map<String, dynamic>> people = const [],
}) => {
  'schema': 1,
  'me': {
    'userId': 'user-asha',
    'username': 'asha',
    'displayName': 'Asha Nair',
    'employeeId': 'e1',
    'employeeName': 'Asha Nair',
    'homeSiteId': 's1',
    'teamId': null,
    'phone': null,
  },
  'sites': [
    {
      'id': 's1',
      'name': 'Gate A',
      'code': null,
      'regionId': null,
      'timezone': 'Asia/Dubai',
      'address': null,
      'geofences': [
        {
          'id': 'g1',
          'name': 'Main gate',
          'lat': 25.2,
          'lng': 55.27,
          'radiusM': 80.0,
          'maxAccuracyM': 30.0,
        },
      ],
    },
  ],
  'teams': [],
  'people': people,
  'shiftTemplates': [
    {
      'id': 't-day',
      'siteId': 's1',
      'name': 'Day',
      'startTime': '09:00',
      'durationMinutes': 480,
      'graceMinutes': 10,
      'breakMinutes': 30,
      'days': [1, 2, 3, 4, 5],
    },
    {
      'id': 't-night',
      'siteId': 's1',
      'name': 'Night',
      'startTime': '22:00',
      'durationMinutes': 480,
      'graceMinutes': 10,
      'breakMinutes': 0,
      'days': [1, 2, 3, 4, 5],
    },
  ],
  'weeklyOffs': weeklyOffs,
  'holidays': holidays,
  'projects': [],
  'myShifts': [
    {
      'id': 'a-today',
      'day': today,
      'templateId': 't-day',
      'siteId': 's1',
      'status': todayStatus,
      'declineReason': null,
    },
    {
      'id': 'a-tomorrow',
      'day': tomorrow,
      'templateId': 't-night',
      'siteId': 's1',
      'status': 'pending',
      'declineReason': null,
    },
  ],
  'myAssignments': [
    {
      'id': 'as1',
      'projectId': 'p1',
      'projectCode': 'P1',
      'projectName': 'Tower',
      'role': 'Mason',
      'jobId': 'j1',
      'jobCode': 'J1',
      'jobName': 'Villa',
      'jobQrValue': 'TPJ-ABCDEFGHJKLM',
    },
  ],
  'generatedAt': '2026-12-01T08:00:00Z',
};
