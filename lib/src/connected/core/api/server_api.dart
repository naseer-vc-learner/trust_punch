import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'models.dart';

/// Where the TrustPunch server is, if anywhere.
///
/// Empty by default: the connected app then makes no network call at all.
/// A development run turns it on with
/// `--dart-define=API_BASE_URL=https://192.168.x.x:8443`.
const apiBaseUrl = String.fromEnvironment('API_BASE_URL');

/// The development CA certificate (PEM, base64-encoded), passed only on
/// development runs with `--dart-define=API_DEV_CA=$(base64 -i dev-ca.pem)`.
///
/// When present, the app trusts this CA and nothing else (the phone's normal
/// trusted CAs are switched off), which pins it to the Mac's own server.
/// It is never compiled into a build unless someone passes it.
const _devCaBase64 = String.fromEnvironment('API_DEV_CA');

bool get serverConfigured => apiBaseUrl.isNotEmpty;

class ServerHealth {
  const ServerHealth._({
    required this.ok,
    this.version,
    this.roundTrip,
    this.clockDifference,
    this.error,
  });

  factory ServerHealth.failed(String error) =>
      ServerHealth._(ok: false, error: error);

  final bool ok;
  final String? version;
  final Duration? roundTrip;

  /// The phone's clock minus the server's.
  final Duration? clockDifference;
  final String? error;
}

/// Why a request did not succeed.
enum ServerProblem {
  /// No answer: off, not on this Wi-Fi, or the certificate is not trusted.
  unreachable,

  /// The phone is not (or no longer) paired: pair again.
  notPaired,

  /// Wrong username or password, or the account is locked for a while.
  badCredentials,

  /// The person's session ended (or never was): sign in again.
  signedOut,

  /// Someone else chose the password; it must be changed before anything else.
  passwordChangeRequired,

  /// This role must set up two-factor authentication first.
  mfaSetupRequired,

  /// The server's operator blocked this phone, or the pairing code was wrong.
  refused,

  /// This action needs a fresh two-factor code first (see [ServerApi.mfaStepUp]).
  stepUpRequired,

  /// Too many wrong pairing codes: wait, and ask for a new one.
  tooManyAttempts,

  /// The server could not read what was sent (a bug, never retried as is).
  invalid,

  /// Anything else the server said.
  other,
}

class ServerException implements Exception {
  const ServerException(this.problem, this.message, {this.code});

  final ServerProblem problem;
  final String message;

  /// The server's machine-readable reason, when it gave one.
  final String? code;

  @override
  String toString() => message;
}

/// What the server did with an upload.
class UploadResult {
  const UploadResult({
    required this.accepted,
    required this.duplicates,
    required this.rejected,
    required this.flags,
  });

  /// Stored now.
  final List<String> accepted;

  /// Already stored before (a resend): done too.
  final List<String> duplicates;

  /// Never stored: id → reason. Not sent again.
  final Map<String, String> rejected;

  /// The server's own findings for accepted punches: id → flags.
  final Map<String, List<String>> flags;
}

class ServerApi {
  ServerApi({required this.baseUrl, this.trustedCaPem}) {
    _checkTransport(baseUrl);
  }

  /// Built from the run's `--dart-define`s; null when no server is set.
  static ServerApi? fromEnvironment() {
    if (!serverConfigured) return null;
    return ServerApi(
      baseUrl: Uri.parse(apiBaseUrl),
      trustedCaPem: _devCaBase64.isEmpty ? null : base64Decode(_devCaBase64),
    );
  }

  final Uri baseUrl;

  /// The only CA trusted when set; the phone's usual CAs when null.
  final List<int>? trustedCaPem;

  static const _timeout = Duration(seconds: 10);

  /// HTTPS only. Plain HTTP is allowed to this phone itself (loopback), which
  /// tests use, and nowhere else — attendance data never crosses a network
  /// unencrypted.
  static void _checkTransport(Uri url) {
    if (url.scheme == 'https') return;
    final loopback =
        url.host == 'localhost' ||
        (InternetAddress.tryParse(url.host)?.isLoopback ?? false);
    if (url.scheme == 'http' && loopback) return;
    throw ArgumentError('Server address must use https: $url');
  }

  HttpClient _client() {
    final ca = trustedCaPem;
    final context = ca == null
        ? SecurityContext(withTrustedRoots: true)
        : (SecurityContext(withTrustedRoots: false)
            ..setTrustedCertificatesBytes(ca));
    return HttpClient(context: context)..connectionTimeout = _timeout;
  }

  /// One JSON request. Throws [ServerException], never anything else.
  Future<(int, Map<String, dynamic>)> _request(
    String method,
    String path, {
    String? token,
    Object? body,
    Map<String, String>? query,
    Duration timeout = _timeout,
  }) async {
    final (status, json, _) = await _send(
      method,
      path,
      token: token,
      body: body,
      query: query,
      timeout: timeout,
    );
    return (status, json);
  }

  /// Like [_request], and also the response headers (lower-case names).
  Future<(int, Map<String, dynamic>, Map<String, String>)> _send(
    String method,
    String path, {
    String? token,
    Object? body,
    Map<String, String>? query,
    Map<String, String>? headers,
    Duration timeout = _timeout,
  }) async {
    final client = _client()..connectionTimeout = timeout;
    try {
      var url = baseUrl.resolve(path);
      if (query != null) url = url.replace(queryParameters: query);
      final request = await client.openUrl(method, url).timeout(timeout);
      request.headers.set(HttpHeaders.acceptHeader, 'application/json');
      if (token != null) {
        request.headers.set(HttpHeaders.authorizationHeader, 'Bearer $token');
      }
      headers?.forEach(request.headers.set);
      if (body != null) {
        final bytes = utf8.encode(jsonEncode(body));
        request.headers.contentType = ContentType.json;
        request.contentLength = bytes.length;
        request.add(bytes);
      }
      final response = await request.close().timeout(timeout);
      final text = await response.transform(utf8.decoder).join();
      final decoded = text.isEmpty ? null : jsonDecode(text);
      // A list comes back as {'items': [...]}, so callers read one shape.
      final json = decoded is Map<String, dynamic>
          ? decoded
          : decoded == null
          ? const <String, dynamic>{}
          : <String, dynamic>{'items': decoded};
      final seen = <String, String>{};
      response.headers.forEach((name, values) => seen[name] = values.join(','));
      return (response.statusCode, json, seen);
    } on HandshakeException {
      throw const ServerException(
        ServerProblem.unreachable,
        'Certificate not trusted',
      );
    } on TimeoutException {
      throw const ServerException(ServerProblem.unreachable, 'No answer');
    } on IOException {
      // Socket and HTTP errors when the server or the Wi-Fi goes away.
      throw const ServerException(ServerProblem.unreachable, 'Not reachable');
    } on OSError {
      // "Connection reset by peer" arrives as a bare OSError, which is not
      // an IOException: a server restarting mid-request.
      throw const ServerException(ServerProblem.unreachable, 'Not reachable');
    } on FormatException {
      throw const ServerException(ServerProblem.other, 'Unexpected answer');
    } finally {
      client.close(force: true);
    }
  }

  static Never _fail(int status, Map<String, dynamic> body) {
    final detail = '${body['detail'] ?? 'HTTP $status'}';
    throw ServerException(switch (status) {
      401 => ServerProblem.notPaired,
      403 => ServerProblem.refused,
      429 => ServerProblem.tooManyAttempts,
      422 => ServerProblem.invalid,
      _ => ServerProblem.other,
    }, detail);
  }

  /// Asks the server whether it is up. Never throws: a server that cannot be
  /// reached is a normal state for an offline-first app.
  Future<ServerHealth> health() async {
    final stopwatch = Stopwatch()..start();
    try {
      final (status, json) = await _request('GET', '/health');
      stopwatch.stop();
      if (status != 200) return ServerHealth.failed('HTTP $status');
      if (json['status'] != 'ok') return ServerHealth.failed('Not ready');
      final serverTime = DateTime.tryParse('${json['serverTime']}');
      return ServerHealth._(
        ok: true,
        version: json['version'] as String?,
        roundTrip: stopwatch.elapsed,
        clockDifference: serverTime == null
            ? null
            : DateTime.now().toUtc().difference(serverTime.toUtc()),
      );
    } on ServerException catch (e) {
      return ServerHealth.failed(e.message);
    }
  }

  /// Trades a one-time code from the server's operator for this phone's
  /// token. Returns (deviceId, token).
  Future<(String, String)> pair({
    required String code,
    required String deviceName,
    required String platform,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/devices/pair',
      body: {'code': code, 'deviceName': deviceName, 'platform': platform},
    );
    if (status != 200) _fail(status, json);
    return (json['deviceId'] as String, json['token'] as String);
  }

  /// Whether [workerId] is checked in right now according to the server,
  /// and whether on this phone. [day] is the phone's local date. Short
  /// timeout: a worker is standing at the phone waiting.
  Future<({bool open, bool onThisPhone})> openSession(
    String token,
    String workerId,
    DateTime day,
  ) async {
    final date =
        '${day.year.toString().padLeft(4, '0')}-'
        '${day.month.toString().padLeft(2, '0')}-'
        '${day.day.toString().padLeft(2, '0')}';
    final (status, json) = await _request(
      'GET',
      '/v1/devices/me/open-session',
      token: token,
      query: {'workerId': workerId, 'day': date},
      timeout: const Duration(seconds: 3),
    );
    if (status != 200) _fail(status, json);
    return (
      open: json['open'] == true,
      onThisPhone: json['onThisPhone'] == true,
    );
  }

  /// Sends punches (already in the server's JSON shape). [sentAt] is the
  /// phone's clock now, which the server compares with its own.
  Future<UploadResult> uploadPunches(
    String token,
    List<Map<String, dynamic>> punches, {
    DateTime? sentAt,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/punches:batch',
      token: token,
      body: {
        'sentAt': (sentAt ?? DateTime.now()).toUtc().toIso8601String(),
        'punches': punches,
      },
    );
    if (status != 200) _fail(status, json);
    List<String> ids(Object? v) => [for (final e in v as List? ?? []) '$e'];
    return UploadResult(
      accepted: ids(json['accepted']),
      duplicates: ids(json['duplicates']),
      rejected: {
        for (final r in json['rejected'] as List? ?? [])
          '${(r as Map)['id']}': '${r['reason']}',
      },
      flags: {
        for (final e in (json['flags'] as Map? ?? {}).entries)
          '${e.key}': ids(e.value),
      },
    );
  }

  // ------------------------------------------------ a person's session

  /// Why a person-facing call failed. Unlike the phone's own token (where a
  /// 401 means "pair again"), here 401 means "sign in again".
  static Never _failSession(int status, Map<String, dynamic> body) {
    final detail = '${body['detail'] ?? 'HTTP $status'}';
    final code = body['code'] as String?;
    final problem = switch ((status, code)) {
      (_, 'password_change_required') => ServerProblem.passwordChangeRequired,
      (_, 'mfa_setup_required') => ServerProblem.mfaSetupRequired,
      (403, 'mfa_step_up_required') => ServerProblem.stepUpRequired,
      (401, _) => ServerProblem.signedOut,
      (403, _) => ServerProblem.refused,
      (429, _) => ServerProblem.tooManyAttempts,
      (422, _) => ServerProblem.invalid,
      _ => ServerProblem.other,
    };
    throw ServerException(problem, detail, code: code);
  }

  /// Signs in. Returns tokens, or a two-factor challenge to answer with
  /// [verifyMfa]. A wrong password or a locked account is
  /// [ServerProblem.badCredentials], and the server doesn't say which.
  Future<LoginResult> login(String username, String password) async {
    final (status, json) = await _request(
      'POST',
      '/v1/auth/login',
      body: {'username': username, 'password': password},
    );
    if (status == 401) {
      throw ServerException(
        ServerProblem.badCredentials,
        '${json['detail'] ?? 'Wrong username or password'}',
      );
    }
    if (status != 200) _failSession(status, json);
    return LoginResult.fromJson(json);
  }

  /// Trades the challenge from [login] and a code from the authenticator app
  /// (or a recovery code) for tokens.
  Future<LoginResult> verifyMfa(String mfaToken, String code) async {
    final (status, json) = await _request(
      'POST',
      '/v1/auth/mfa/verify',
      body: {'mfaToken': mfaToken, 'code': code},
    );
    if (status == 401) {
      throw ServerException(
        ServerProblem.badCredentials,
        '${json['detail'] ?? 'That code is not right'}',
      );
    }
    if (status != 200) _failSession(status, json);
    return LoginResult.fromJson(json);
  }

  /// Spends the refresh token for a new pair. The old refresh token is dead
  /// the moment this succeeds, so only one caller may do this at a time.
  Future<SessionTokens> refresh(String refreshToken) async {
    final (status, json) = await _request(
      'POST',
      '/v1/auth/refresh',
      body: {'refreshToken': refreshToken},
    );
    if (status != 200) _failSession(status, json);
    return SessionTokens.fromJson(json);
  }

  /// Ends this session (or every one of the person's, with [everywhere]).
  Future<void> logout(String accessToken, {bool everywhere = false}) async {
    final (status, json) = await _request(
      'POST',
      '/v1/auth/logout',
      token: accessToken,
      query: {'everywhere': '$everywhere'},
    );
    if (status != 204 && status != 200) _failSession(status, json);
  }

  Future<Me> me(String accessToken) async {
    final (status, json) = await _request('GET', '/v1/me', token: accessToken);
    if (status != 200) _failSession(status, json);
    return Me.fromJson(json);
  }

  /// Changes the person's own phone number (null removes it).
  Future<Me> setPhone(String accessToken, String? phone) async {
    final (status, json) = await _request(
      'PATCH',
      '/v1/me',
      token: accessToken,
      body: {'phone': phone},
    );
    if (status != 200) _failSession(status, json);
    return Me.fromJson(json);
  }

  Future<void> changePassword(
    String accessToken,
    String current,
    String next,
  ) async {
    final (status, json) = await _request(
      'POST',
      '/v1/me/password',
      token: accessToken,
      body: {'currentPassword': current, 'newPassword': next},
    );
    if (status == 403) {
      throw ServerException(
        ServerProblem.badCredentials,
        '${json['detail'] ?? 'The current password is not right'}',
      );
    }
    if (status != 204 && status != 200) _failSession(status, json);
  }

  /// The roster snapshot. With the [etag] of the copy the phone already has,
  /// an unchanged roster comes back as [RosterResponse.unchanged].
  Future<RosterResponse> roster(String accessToken, {String? etag}) async {
    final (status, json, headers) = await _send(
      'GET',
      '/v1/sync/roster',
      token: accessToken,
      headers: {'if-none-match': ?etag},
      timeout: const Duration(seconds: 20),
    );
    if (status == 304) return RosterResponse.unchanged(etag ?? headers['etag']);
    if (status != 200) _failSession(status, json);
    return RosterResponse.fresh(headers['etag'], json);
  }

  /// The person's answer to a rostered shift.
  Future<void> answerShift(
    String accessToken,
    String assignmentId, {
    required bool accept,
    String? reason,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/shift-assignments/${Uri.encodeComponent(assignmentId)}/'
          '${accept ? 'accept' : 'decline'}',
      token: accessToken,
      body: accept || reason == null ? null : {'reason': reason},
    );
    if (status != 200) _failSession(status, json);
  }

  /// The server's version and the oldest app version it still accepts.
  Future<ServerMeta> meta() async {
    final (status, json) = await _request('GET', '/v1/meta/version');
    if (status != 200) _failSession(status, json);
    return ServerMeta.fromJson(json);
  }

  // -------------------------------------------- privacy: consent and face

  static List<Map<String, dynamic>> _items(Map<String, dynamic> json) => [
    for (final e in json['items'] as List? ?? [])
      if (e is Map<String, dynamic>) e,
  ];

  /// The wording people agree to, with its version.
  Future<List<PrivacyNotice>> privacyNotices(String accessToken) async {
    final (status, json) = await _request(
      'GET',
      '/v1/privacy/notices',
      token: accessToken,
    );
    if (status != 200) _failSession(status, json);
    return [for (final j in _items(json)) PrivacyNotice.fromJson(j)];
  }

  /// A person's agreements, oldest first.
  Future<List<Consent>> consents(String accessToken, String employeeId) async {
    final (status, json) = await _request(
      'GET',
      '/v1/employees/${Uri.encodeComponent(employeeId)}/consents',
      token: accessToken,
    );
    if (status != 200) _failSession(status, json);
    return [for (final j in _items(json)) Consent.fromJson(j)];
  }

  /// Records that the person agreed to the [kind] notice at [textVersion].
  /// A changed wording is refused with the code `notice_changed`.
  Future<Consent> giveConsent(
    String accessToken,
    String employeeId, {
    required String kind,
    required String textVersion,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/employees/${Uri.encodeComponent(employeeId)}/consents',
      token: accessToken,
      body: {'kind': kind, 'textVersion': textVersion},
    );
    if (status != 200 && status != 201) _failSession(status, json);
    return Consent.fromJson(json);
  }

  /// Withdraws an agreement. For `face` the server deletes the person's face
  /// data at the same moment; the result says how many templates went.
  Future<({Consent consent, int templatesDeleted})> withdrawConsent(
    String accessToken,
    String employeeId,
    String consentId,
  ) async {
    final (status, json) = await _request(
      'POST',
      '/v1/employees/${Uri.encodeComponent(employeeId)}/consents/'
          '${Uri.encodeComponent(consentId)}/withdraw',
      token: accessToken,
    );
    if (status != 200) _failSession(status, json);
    return (
      consent: Consent.fromJson(json['consent'] as Map<String, dynamic>),
      templatesDeleted: (json['templatesDeleted'] as num?)?.toInt() ?? 0,
    );
  }

  Future<FaceStatus> faceStatus(String accessToken, String employeeId) async {
    final (status, json) = await _request(
      'GET',
      '/v1/employees/${Uri.encodeComponent(employeeId)}/face-templates',
      token: accessToken,
    );
    if (status != 200) _failSession(status, json);
    return FaceStatus.fromJson(json);
  }

  /// Sends the numbers made from the person's face (never a photo), replacing
  /// any they had. Needs a face agreement in force, named by [consentId].
  Future<FaceStatus> uploadFaceTemplates(
    String accessToken,
    String employeeId, {
    required String consentId,
    required List<List<double>> embeddings,
    String model = 'mobilefacenet-192',
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/employees/${Uri.encodeComponent(employeeId)}/face-templates',
      token: accessToken,
      body: {
        'consentId': consentId,
        'model': model,
        'templates': [
          for (final e in embeddings) {'embedding': e},
        ],
      },
      timeout: const Duration(seconds: 30),
    );
    if (status != 200 && status != 201) _failSession(status, json);
    return FaceStatus.fromJson(json);
  }

  // ----------------------------------------------- computed days and boards

  /// A person's days between two days (`YYYY-MM-DD`, both included, at most
  /// 93), newest first. Only what the signed-in person's role reaches: a
  /// worker gets their own.
  Future<List<AttendanceDay>> attendanceDays(
    String accessToken, {
    required String from,
    required String to,
    String? siteId,
  }) async {
    final (status, json) = await _request(
      'GET',
      '/v1/attendance/days',
      token: accessToken,
      query: {'from': from, 'to': to, 'limit': '200', 'siteId': ?siteId},
    );
    if (status != 200) _failSession(status, json);
    return [for (final j in _items(json)) AttendanceDay.fromJson(j)];
  }

  /// Today: who is on the clock, on break, finished, or expected and not in.
  Future<LiveBoard> liveBoard(String accessToken, {String? siteId}) async {
    final (status, json) = await _request(
      'GET',
      '/v1/attendance/live',
      token: accessToken,
      query: {'siteId': ?siteId},
    );
    if (status != 200) _failSession(status, json);
    return LiveBoard.fromJson(json);
  }

  /// Finished days with something to look at that nobody has verified.
  Future<List<AttendanceDay>> attendanceExceptions(String accessToken) async {
    final (status, json) = await _request(
      'GET',
      '/v1/attendance/exceptions',
      token: accessToken,
      query: {'limit': '100'},
    );
    if (status != 200) _failSession(status, json);
    return [for (final j in _items(json)) AttendanceDay.fromJson(j)];
  }

  /// Says "I looked at this day". [version] is the one read with the day; if
  /// the day changed since, the server answers `version_conflict`.
  Future<AttendanceDay> verifyDay(
    String accessToken,
    String dayId, {
    required int version,
    String? note,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/attendance/days/${Uri.encodeComponent(dayId)}/verify',
      token: accessToken,
      body: {'version': version, 'note': ?note},
    );
    if (status != 200) _failSession(status, json);
    return AttendanceDay.fromJson(json);
  }

  // ---------------------------------------------- corrections and overtime

  /// Confirms this session with a code from the authenticator app (or a
  /// recovery code), so the sensitive action that asked for it can be tried
  /// again. A wrong code is [ServerProblem.refused] with the code
  /// `mfa_code_invalid`.
  Future<void> mfaStepUp(String accessToken, String code) async {
    final (status, json) = await _request(
      'POST',
      '/v1/auth/mfa/step-up',
      token: accessToken,
      body: {'code': code},
    );
    if (status != 204 && status != 200) _failSession(status, json);
  }

  /// Requests in the signed-in person's reach, newest first. A worker gets
  /// their own.
  Future<List<Correction>> corrections(
    String accessToken, {
    String? status,
  }) async {
    final (code, json) = await _request(
      'GET',
      '/v1/corrections',
      token: accessToken,
      query: {'limit': '100', 'status': ?status},
    );
    if (code != 200) _failSession(code, json);
    return [for (final j in _items(json)) Correction.fromJson(j)];
  }

  /// Asks for a missed check-in or check-out to be put right. [time] is the
  /// local time (`HH:MM`) at the place on [day]. With no [employeeId] it is for
  /// the signed-in person; with no [placeId], their home site.
  Future<Correction> requestCorrection(
    String accessToken, {
    required String day,
    required String type,
    required String time,
    required String reason,
    String? employeeId,
    String? placeId,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/corrections',
      token: accessToken,
      body: {
        'day': day,
        'type': type,
        'time': time,
        'reason': reason,
        'employeeId': ?employeeId,
        'placeId': ?placeId,
      },
    );
    if (status != 201 && status != 200) _failSession(status, json);
    return Correction.fromJson(json);
  }

  Future<Correction> _decideCorrection(
    String accessToken,
    String id,
    String verb,
    Map<String, dynamic> body,
  ) async {
    final (status, json) = await _request(
      'POST',
      '/v1/corrections/${Uri.encodeComponent(id)}/$verb',
      token: accessToken,
      body: body,
    );
    if (status != 200) _failSession(status, json);
    return Correction.fromJson(json);
  }

  /// A supervisor backs a request. [version] is the one read with it.
  Future<Correction> recommendCorrection(
    String accessToken,
    String id, {
    required int version,
    String? note,
  }) => _decideCorrection(accessToken, id, 'recommend', {
    'version': version,
    'note': ?note,
  });

  /// A manager or admin makes it so. Needs a fresh two-factor code from
  /// someone who has two-factor ([ServerProblem.stepUpRequired]).
  Future<Correction> approveCorrection(
    String accessToken,
    String id, {
    required int version,
    String? note,
  }) => _decideCorrection(accessToken, id, 'approve', {
    'version': version,
    'note': ?note,
  });

  /// Turns it down; the person is told why, so [note] is required.
  Future<Correction> rejectCorrection(
    String accessToken,
    String id, {
    required int version,
    required String note,
  }) => _decideCorrection(accessToken, id, 'reject', {
    'version': version,
    'note': note,
  });

  /// Takes back a request that is still undecided.
  Future<Correction> withdrawCorrection(String accessToken, String id) async {
    final (status, json) = await _request(
      'POST',
      '/v1/corrections/${Uri.encodeComponent(id)}/withdraw',
      token: accessToken,
    );
    if (status != 200) _failSession(status, json);
    return Correction.fromJson(json);
  }

  /// Finished days with overtime in [state] (`pending` by default), newest
  /// first.
  Future<List<AttendanceDay>> overtimeDays(
    String accessToken, {
    String state = 'pending',
  }) async {
    final (status, json) = await _request(
      'GET',
      '/v1/overtime',
      token: accessToken,
      query: {'state': state, 'limit': '100'},
    );
    if (status != 200) _failSession(status, json);
    return [for (final j in _items(json)) AttendanceDay.fromJson(j)];
  }

  /// Approves [minutes] of a day's overtime (all of it when null). Final.
  /// Needs a fresh two-factor code from someone who has two-factor.
  Future<AttendanceDay> approveOvertime(
    String accessToken,
    String dayId, {
    required int version,
    int? minutes,
    String? note,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/overtime/${Uri.encodeComponent(dayId)}/approve',
      token: accessToken,
      body: {'version': version, 'minutes': ?minutes, 'note': ?note},
    );
    if (status != 200) _failSession(status, json);
    return AttendanceDay.fromJson(json);
  }

  /// Turns the overtime down: the day pays its ordinary hours only. Final.
  Future<AttendanceDay> rejectOvertime(
    String accessToken,
    String dayId, {
    required int version,
    String? note,
  }) async {
    final (status, json) = await _request(
      'POST',
      '/v1/overtime/${Uri.encodeComponent(dayId)}/reject',
      token: accessToken,
      body: {'version': version, 'note': ?note},
    );
    if (status != 200) _failSession(status, json);
    return AttendanceDay.fromJson(json);
  }
}
