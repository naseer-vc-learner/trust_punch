import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/server_api.dart';

/// One request the fake server saw.
class _Seen {
  _Seen(this.method, this.path, this.query, this.headers, this.body);

  final String method;
  final String path;
  final Map<String, String> query;
  final Map<String, String> headers;
  final Map<String, dynamic>? body;
}

/// A server on this machine's loopback that answers what a test tells it to.
class _Server {
  late final HttpServer http;
  final seen = <_Seen>[];
  int status = 200;
  Map<String, Object?> json = {};
  String? raw;
  final replyHeaders = <String, String>{};

  Future<ServerApi> start() async {
    http = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    http.listen((request) async {
      final text = await utf8.decoder.bind(request).join();
      seen.add(
        _Seen(
          request.method,
          request.uri.path,
          request.uri.queryParameters,
          {
            for (final h in ['authorization', 'if-none-match'])
              if (request.headers.value(h) != null)
                h: request.headers.value(h)!,
          },
          text.isEmpty ? null : jsonDecode(text) as Map<String, dynamic>,
        ),
      );
      request.response.statusCode = status;
      replyHeaders.forEach(request.response.headers.set);
      if (status != 304 && status != 204) {
        request.response.headers.contentType = ContentType.json;
        request.response.write(raw ?? jsonEncode(json));
      }
      await request.response.close();
    });
    return ServerApi(baseUrl: Uri.parse('http://127.0.0.1:${http.port}'));
  }

  Future<void> stop() => http.close(force: true);
}

const _tokens = {
  'tokenType': 'Bearer',
  'accessToken': 'tp_at_abc',
  'accessExpiresAt': '2026-12-01T08:15:00+00:00',
  'refreshToken': 'tp_rt_xyz',
  'refreshExpiresAt': '2026-12-31T08:00:00+00:00',
};

Future<void> _expectProblem(
  Future<Object?> call,
  ServerProblem problem, {
  String? code,
  Object? message,
}) async {
  await expectLater(
    call,
    throwsA(
      isA<ServerException>()
          .having((e) => e.problem, 'problem', problem)
          .having((e) => e.code, 'code', code)
          .having((e) => e.message, 'message', message ?? isA<String>()),
    ),
  );
}

void main() {
  late _Server server;
  late ServerApi api;

  setUp(() async {
    server = _Server();
    api = await server.start();
  });
  tearDown(() => server.stop());

  group('signing in', () {
    test('sends the username and password, and reads the tokens', () async {
      server.json = {'mfaRequired': false, ..._tokens};
      final result = await api.login('asha', 'a password');
      expect(result.mfaToken, isNull);
      expect(result.tokens!.accessToken, 'tp_at_abc');
      expect(result.tokens!.refreshToken, 'tp_rt_xyz');
      expect(result.tokens!.accessExpiresAt, DateTime.utc(2026, 12, 1, 8, 15));
      final request = server.seen.single;
      expect(request.method, 'POST');
      expect(request.path, '/v1/auth/login');
      expect(request.body, {'username': 'asha', 'password': 'a password'});
      expect(request.headers.containsKey('authorization'), isFalse);
    });

    test('a two-factor challenge is returned, then answered', () async {
      server.json = {'mfaRequired': true, 'mfaToken': 'tp_mt_1'};
      final first = await api.login('admin', 'pw');
      expect(first.tokens, isNull);
      expect(first.mfaToken, 'tp_mt_1');

      server.json = {'mfaRequired': false, ..._tokens};
      final second = await api.verifyMfa('tp_mt_1', '123456');
      expect(second.tokens!.accessToken, 'tp_at_abc');
      expect(server.seen.last.path, '/v1/auth/mfa/verify');
      expect(server.seen.last.body, {'mfaToken': 'tp_mt_1', 'code': '123456'});
    });

    test(
      'a refusal is "bad credentials", too many tries is its own thing',
      () async {
        server.status = 401;
        server.json = {
          'detail': 'Wrong username or password, or the account is locked',
        };
        await _expectProblem(
          api.login('a', 'b'),
          ServerProblem.badCredentials,
          message: contains('Wrong username'),
        );
        await _expectProblem(
          api.verifyMfa('t', 'c'),
          ServerProblem.badCredentials,
        );
        server.status = 429;
        await _expectProblem(
          api.login('a', 'b'),
          ServerProblem.tooManyAttempts,
        );
        server.status = 422;
        server.json = {'detail': 'bad input'};
        await _expectProblem(
          api.login('a', 'b'),
          ServerProblem.invalid,
          message: 'bad input',
        );
      },
    );
  });

  group('a person\'s calls', () {
    test('carry the access token and read who is signed in', () async {
      server.json = {
        'id': 'u1',
        'tenantId': 't',
        'username': 'asha',
        'displayName': 'Asha Nair',
        'roles': [
          {'role': 'staff', 'scopeType': 'tenant', 'scopeId': 't'},
        ],
        'permissions': ['sites.read', 'shifts.respond'],
        'mfaEnabled': false,
        'mfaSetupRequired': false,
        'passwordChangeRequired': true,
        'phone': '+971501234567',
        'employeeId': 'e1',
      };
      final me = await api.me('tp_at_abc');
      expect(me.displayName, 'Asha Nair');
      expect(me.roles.single.role, 'staff');
      expect(me.permissions, contains('shifts.respond'));
      expect(me.passwordChangeRequired, isTrue);
      expect(me.phone, '+971501234567');
      expect(me.employeeId, 'e1');
      expect(server.seen.single.headers['authorization'], 'Bearer tp_at_abc');
    });

    test(
      '401 means signed out (not "pair again", as for the phone\'s token)',
      () async {
        server.status = 401;
        server.json = {'detail': 'Sign in required'};
        await _expectProblem(api.me('x'), ServerProblem.signedOut);
        await _expectProblem(api.roster('x'), ServerProblem.signedOut);
      },
    );

    test('the server\'s own reasons are told apart', () async {
      server.status = 403;
      server.json = {
        'detail': 'Choose your own password first',
        'code': 'password_change_required',
      };
      await _expectProblem(
        api.roster('x'),
        ServerProblem.passwordChangeRequired,
        code: 'password_change_required',
      );
      server.json = {
        'detail': 'Set up two-factor',
        'code': 'mfa_setup_required',
      };
      await _expectProblem(
        api.roster('x'),
        ServerProblem.mfaSetupRequired,
        code: 'mfa_setup_required',
      );
      server.json = {'detail': 'You don\'t have permission'};
      await _expectProblem(api.roster('x'), ServerProblem.refused);
    });

    test('refresh sends the refresh token and reads the new pair', () async {
      server.json = _tokens;
      final fresh = await api.refresh('tp_rt_old');
      expect(fresh.refreshToken, 'tp_rt_xyz');
      expect(server.seen.single.path, '/v1/auth/refresh');
      expect(server.seen.single.body, {'refreshToken': 'tp_rt_old'});
      server.status = 401;
      await _expectProblem(api.refresh('spent'), ServerProblem.signedOut);
    });

    test('logout and the phone number and the password', () async {
      server.status = 204;
      await api.logout('tp_at_abc');
      expect(server.seen.last.path, '/v1/auth/logout');
      expect(server.seen.last.query, {'everywhere': 'false'});

      await api.changePassword('tp_at_abc', 'old one', 'new one is longer');
      expect(server.seen.last.path, '/v1/me/password');
      expect(server.seen.last.body, {
        'currentPassword': 'old one',
        'newPassword': 'new one is longer',
      });

      server.status = 403;
      server.json = {'detail': 'The current password is not right'};
      await _expectProblem(
        api.changePassword('t', 'bad', 'new one is longer'),
        ServerProblem.badCredentials,
      );

      server.status = 200;
      server.json = {
        'id': 'u',
        'username': 'a',
        'displayName': 'A',
        'roles': [],
        'permissions': [],
        'mfaSetupRequired': false,
        'passwordChangeRequired': false,
        'phone': null,
      };
      await api.setPhone('tp_at_abc', null);
      expect(server.seen.last.method, 'PATCH');
      expect(server.seen.last.body, {'phone': null});
    });

    test('answering a shift', () async {
      server.json = {'id': 'a1'};
      await api.answerShift('tp_at_abc', 'a1', accept: true);
      expect(server.seen.last.path, '/v1/shift-assignments/a1/accept');
      expect(server.seen.last.body, isNull);
      await api.answerShift('tp_at_abc', 'a1', accept: false, reason: 'family');
      expect(server.seen.last.path, '/v1/shift-assignments/a1/decline');
      expect(server.seen.last.body, {'reason': 'family'});
      await api.answerShift('tp_at_abc', 'a/1', accept: false);
      expect(server.seen.last.path, '/v1/shift-assignments/a%2F1/decline');
      server.status = 409;
      server.json = {'detail': 'That shift has started'};
      await _expectProblem(
        api.answerShift('t', 'a1', accept: true),
        ServerProblem.other,
        message: 'That shift has started',
      );
    });

    test('the version check needs no sign-in', () async {
      server.json = {
        'service': 'trustpunch',
        'version': '0.9.0',
        'apiVersions': ['v1'],
        'minAppVersion': '1.2.0',
      };
      final meta = await api.meta();
      expect(meta.minAppVersion, '1.2.0');
      expect(meta.version, '0.9.0');
      expect(server.seen.single.path, '/v1/meta/version');
      expect(server.seen.single.headers.containsKey('authorization'), isFalse);
    });
  });

  group('the roster', () {
    test('a new roster comes with its ETag', () async {
      server.json = {'schema': 1, 'sites': []};
      server.replyHeaders['ETag'] = '"abc123"';
      final r = await api.roster('tp_at_abc');
      expect(r.notModified, isFalse);
      expect(r.etag, '"abc123"');
      expect(r.body!['schema'], 1);
      expect(server.seen.single.path, '/v1/sync/roster');
      expect(server.seen.single.headers.containsKey('if-none-match'), isFalse);
    });

    test('with the ETag sent back, "not modified" has no body', () async {
      server.status = 304;
      server.replyHeaders['ETag'] = '"abc123"';
      final r = await api.roster('tp_at_abc', etag: '"abc123"');
      expect(r.notModified, isTrue);
      expect(r.etag, '"abc123"');
      expect(r.body, isNull);
      expect(server.seen.single.headers['if-none-match'], '"abc123"');
    });
  });

  group('when things go wrong', () {
    test(
      'a server that is off is "unreachable", never another error',
      () async {
        await server.stop();
        await _expectProblem(api.login('a', 'b'), ServerProblem.unreachable);
        await _expectProblem(api.roster('x'), ServerProblem.unreachable);
        await _expectProblem(api.meta(), ServerProblem.unreachable);
        await _expectProblem(api.refresh('x'), ServerProblem.unreachable);
        // (tearDown closes it again; closing twice is harmless.)
      },
    );

    test('an answer that is not JSON is "other", not a crash', () async {
      server.raw = '<html>Bad gateway</html>';
      server.status = 502;
      await _expectProblem(api.me('x'), ServerProblem.other);
      server.status = 200;
      await _expectProblem(api.login('a', 'b'), ServerProblem.other);
    });

    test('https is required except to this phone itself', () {
      expect(
        () => ServerApi(baseUrl: Uri.parse('http://192.168.1.5:8443')),
        throwsArgumentError,
      );
      expect(
        () => ServerApi(baseUrl: Uri.parse('http://127.0.0.1:8765')),
        returnsNormally,
      );
      expect(
        () => ServerApi(baseUrl: Uri.parse('https://example.com')),
        returnsNormally,
      );
    });
  });

  group('computed days, the board and the queue', () {
    const dayJson = {
      'id': 'd1',
      'version': 3,
      'employeeId': 'e1',
      'code': 'E1',
      'name': 'Asha',
      'day': '2026-12-01',
      'status': 'present',
      'workedMinutes': 480,
      'exceptions': ['missing_check_out'],
    };

    test(
      'days: the dates, the filter and the token go out; items come back',
      () async {
        server.json = {
          'items': [dayJson],
          'nextCursor': null,
        };
        final days = await api.attendanceDays(
          'tok',
          from: '2026-11-25',
          to: '2026-12-01',
          siteId: 's1',
        );
        final r = server.seen.single;
        expect((r.method, r.path), ('GET', '/v1/attendance/days'));
        expect(r.query['from'], '2026-11-25');
        expect(r.query['to'], '2026-12-01');
        expect(r.query['siteId'], 's1');
        expect(r.headers['authorization'], 'Bearer tok');
        expect(days.single.workedMinutes, 480);
        expect(days.single.exceptions, ['missing_check_out']);
      },
    );

    test('days without a site filter send none', () async {
      server.json = {'items': []};
      await api.attendanceDays('tok', from: '2026-11-25', to: '2026-12-01');
      expect(server.seen.single.query.containsKey('siteId'), isFalse);
    });

    test('the board and the queue', () async {
      server.json = {
        'day': '2026-12-01',
        'counts': {'working': 1},
        'people': [],
      };
      final board = await api.liveBoard('tok', siteId: 's1');
      expect(server.seen.last.path, '/v1/attendance/live');
      expect(server.seen.last.query['siteId'], 's1');
      expect(board.count('working'), 1);

      server.json = {
        'items': [dayJson],
      };
      final queue = await api.attendanceExceptions('tok');
      expect(server.seen.last.path, '/v1/attendance/exceptions');
      expect(queue.single.id, 'd1');
    });

    test(
      'verifying sends the version and the note, and names the day in the path',
      () async {
        server.json = dayJson;
        await api.verifyDay('tok', 'd/1', version: 3, note: 'Rang him');
        final r = server.seen.single;
        expect(
          (r.method, r.path),
          ('POST', '/v1/attendance/days/d%2F1/verify'),
        );
        expect(r.body, {'version': 3, 'note': 'Rang him'});
        server.seen.clear();
        await api.verifyDay('tok', 'd1', version: 3);
        expect(server.seen.single.body, {'version': 3});
      },
    );

    test('refusals keep the server\'s code', () async {
      server.status = 409;
      server.json = {'detail': 'It was changed', 'code': 'version_conflict'};
      await _expectProblem(
        api.verifyDay('tok', 'd1', version: 1),
        ServerProblem.other,
        code: 'version_conflict',
      );
      server.status = 403;
      server.json = {
        'detail': 'You can\'t verify your own day',
        'code': 'self_verification',
      };
      await _expectProblem(
        api.verifyDay('tok', 'd1', version: 1),
        ServerProblem.refused,
        code: 'self_verification',
      );
      server.json = {'detail': 'You don\'t have permission for this'};
      await _expectProblem(api.liveBoard('tok'), ServerProblem.refused);
      server.status = 401;
      await _expectProblem(
        api.attendanceDays('tok', from: 'a', to: 'b'),
        ServerProblem.signedOut,
      );
    });
  });

  group('corrections and overtime', () {
    const correctionJson = {
      'id': 'c1',
      'version': 2,
      'employeeId': 'e1',
      'code': 'E1',
      'name': 'Asha',
      'day': '2026-12-01',
      'type': 'checkOut',
      'at': '2026-12-01T12:00:00+00:00',
      'offsetMinutes': 240,
      'reason': 'Phone died',
      'status': 'pending',
    };

    test('asking names the day, kind, local time and reason', () async {
      server.status = 201;
      server.json = correctionJson;
      final c = await api.requestCorrection(
        'tok',
        day: '2026-12-01',
        type: 'checkOut',
        time: '16:00',
        reason: 'Phone died',
      );
      final r = server.seen.single;
      expect((r.method, r.path), ('POST', '/v1/corrections'));
      expect(r.headers['authorization'], 'Bearer tok');
      expect(r.body, {
        'day': '2026-12-01',
        'type': 'checkOut',
        'time': '16:00',
        'reason': 'Phone died',
      });
      expect(c.localTime, '16:00');
    });

    test('on behalf of someone, at a named place', () async {
      server.status = 201;
      server.json = correctionJson;
      await api.requestCorrection(
        'tok',
        day: '2026-12-01',
        type: 'checkIn',
        time: '08:00',
        reason: 'Forgot',
        employeeId: 'e2',
        placeId: 's9',
      );
      expect(server.seen.single.body!['employeeId'], 'e2');
      expect(server.seen.single.body!['placeId'], 's9');
    });

    test('the list can be filtered by state', () async {
      server.json = {
        'items': [correctionJson],
      };
      final list = await api.corrections('tok', status: 'pending');
      final r = server.seen.single;
      expect((r.method, r.path), ('GET', '/v1/corrections'));
      expect(r.query['status'], 'pending');
      expect(list.single.id, 'c1');
      server.seen.clear();
      await api.corrections('tok');
      expect(server.seen.single.query.containsKey('status'), isFalse);
    });

    test('each decision goes to its own path with the version', () async {
      server.json = correctionJson;
      await api.recommendCorrection('tok', 'c/1', version: 2, note: 'Saw him');
      expect(server.seen.last.path, '/v1/corrections/c%2F1/recommend');
      expect(server.seen.last.body, {'version': 2, 'note': 'Saw him'});

      await api.approveCorrection('tok', 'c1', version: 2);
      expect(server.seen.last.path, '/v1/corrections/c1/approve');
      expect(server.seen.last.body, {'version': 2});

      await api.rejectCorrection('tok', 'c1', version: 2, note: 'Not on shift');
      expect(server.seen.last.path, '/v1/corrections/c1/reject');
      expect(server.seen.last.body, {'version': 2, 'note': 'Not on shift'});

      await api.withdrawCorrection('tok', 'c1');
      expect(server.seen.last.path, '/v1/corrections/c1/withdraw');
      expect(server.seen.last.method, 'POST');
    });

    test('overtime: the list, then a decision', () async {
      server.json = {
        'items': [
          {
            'id': 'd1',
            'version': 3,
            'employeeId': 'e1',
            'day': '2026-12-01',
            'status': 'present',
            'overtimeState': 'pending',
          },
        ],
      };
      final days = await api.overtimeDays('tok');
      expect(server.seen.last.path, '/v1/overtime');
      expect(server.seen.last.query['state'], 'pending');
      expect(days.single.overtimeState, 'pending');
      await api.overtimeDays('tok', state: 'approved');
      expect(server.seen.last.query['state'], 'approved');

      server.json = {
        'id': 'd1',
        'employeeId': 'e1',
        'day': '2026-12-01',
        'status': 'present',
        'overtimeState': 'approved',
        'overtimeApprovedMinutes': 60,
      };
      final done = await api.approveOvertime(
        'tok',
        'd1',
        version: 3,
        minutes: 60,
        note: 'Rush',
      );
      expect(server.seen.last.path, '/v1/overtime/d1/approve');
      expect(server.seen.last.body, {
        'version': 3,
        'minutes': 60,
        'note': 'Rush',
      });
      expect(done.overtimeApprovedMinutes, 60);

      await api.approveOvertime('tok', 'd1', version: 3);
      expect(server.seen.last.body, {'version': 3});

      await api.rejectOvertime('tok', 'd1', version: 3);
      expect(server.seen.last.path, '/v1/overtime/d1/reject');
      expect(server.seen.last.body, {'version': 3});
    });

    test('the step-up sends the code with the session\'s token', () async {
      server.status = 204;
      await api.mfaStepUp('tok', '123456');
      final r = server.seen.single;
      expect((r.method, r.path), ('POST', '/v1/auth/mfa/step-up'));
      expect(r.headers['authorization'], 'Bearer tok');
      expect(r.body, {'code': '123456'});
    });

    test('a wrong step-up code is a refusal with its code', () async {
      server.status = 403;
      server.json = {
        'detail': 'That code is not right',
        'code': 'mfa_code_invalid',
      };
      await _expectProblem(
        api.mfaStepUp('tok', '000000'),
        ServerProblem.refused,
        code: 'mfa_code_invalid',
      );
    });

    test(
      'a decision that needs a fresh code is told apart from a refusal',
      () async {
        server.status = 403;
        server.json = {
          'detail': 'Confirm with a fresh code',
          'code': 'mfa_step_up_required',
        };
        await _expectProblem(
          api.approveCorrection('tok', 'c1', version: 1),
          ServerProblem.stepUpRequired,
          code: 'mfa_step_up_required',
        );
        await _expectProblem(
          api.approveOvertime('tok', 'd1', version: 1),
          ServerProblem.stepUpRequired,
          code: 'mfa_step_up_required',
        );
        server.json = {'detail': 'No', 'code': 'self_approval'};
        await _expectProblem(
          api.approveCorrection('tok', 'c1', version: 1),
          ServerProblem.refused,
          code: 'self_approval',
        );
      },
    );
  });
}
