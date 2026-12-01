import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/server_api.dart';
import 'package:trust_punch/src/connected/core/session/auth_session.dart';
import 'package:trust_punch/src/connected/core/session/session_store.dart';
import 'package:trust_punch/src/connected/features/privacy/face_privacy.dart';

import 'support/fake_api.dart';

List<double> _face(int seed) => [
  for (var i = 0; i < 192; i++) ((i * 7 + seed) % 13 - 6) / 10,
];

Future<({FakeApi api, AuthSession session, FacePrivacy privacy})> _setup({
  String employeeId = 'e1',
}) async {
  final api = FakeApi();
  api.accounts['asha'] = FakeAccount(
    username: 'asha',
    password: 'correct horse battery',
    employeeId: 'e1',
  );
  final session = AuthSession(
    api: api,
    store: MemorySessionStore(),
    clock: () => api.now,
  );
  await session.signIn('asha', 'correct horse battery');
  final privacy = FacePrivacy(
    api: api,
    session: session,
    employeeId: employeeId,
  );
  return (api: api, session: session, privacy: privacy);
}

Matcher _code(String code) =>
    throwsA(isA<ServerException>().having((e) => e.code, 'code', code));

void main() {
  test(
    'load reads the wording, the agreements and whether a face is on file',
    () async {
      final t = await _setup();
      await t.privacy.load();
      expect(t.privacy.problem, isNull);
      expect(t.privacy.notices.map((n) => n.kind), ['face', 'location']);
      expect(t.privacy.consents, isEmpty);
      expect(t.privacy.enrolled, isFalse);
      expect(t.privacy.active('face'), isNull);
    },
  );

  test('agreeing sends the version it showed, and is recorded', () async {
    final t = await _setup();
    await t.privacy.load();
    await t.privacy.agree('face');
    final c = t.privacy.active('face')!;
    expect((c.kind, c.textVersion, c.current), ('face', '2026-12-01', true));
    expect(
      t.privacy.active('location'),
      isNull,
      reason: 'the kinds are separate',
    );
    await t.privacy.agree('face'); // again: the same agreement, not another
    expect(t.privacy.consents, hasLength(1));
  });

  test('a changed wording is shown again before it counts', () async {
    final t = await _setup();
    await t.privacy.load();
    t.api.noticeVersion = '2027-06-01'; // the text changed on the server
    await expectLater(t.privacy.agree('face'), _code('notice_changed'));
    expect(t.privacy.active('face'), isNull, reason: 'nothing was recorded');
    expect(
      t.privacy.notice('face')!.version,
      '2027-06-01',
      reason: 'the new wording was fetched to show',
    );
    await t.privacy.agree('face');
    expect(t.privacy.active('face')!.textVersion, '2027-06-01');
  });

  test('nothing is sent before the person has agreed', () async {
    final t = await _setup();
    await t.privacy.load();
    await expectLater(
      t.privacy.enrol([_face(1)]),
      throwsA(isA<ServerException>()),
    );
    expect(
      t.api.uploads,
      isEmpty,
      reason: 'not even an attempt reached the server',
    );
  });

  test(
    'after agreeing, the numbers are uploaded and the status follows',
    () async {
      final t = await _setup();
      await t.privacy.load();
      await t.privacy.agree('face');
      await t.privacy.enrol([for (var i = 0; i < 6; i++) _face(i)]);
      expect(t.privacy.enrolled, isTrue);
      expect(t.privacy.face!.count, 6);
      expect(t.api.uploads, [List.filled(6, 192)]);
    },
  );

  test('withdrawing the face agreement deletes the face data', () async {
    final t = await _setup();
    await t.privacy.load();
    await t.privacy.agree('face');
    await t.privacy.enrol([_face(1), _face(2), _face(3)]);

    expect(await t.privacy.withdraw('face'), 3);
    expect(t.privacy.active('face'), isNull);
    expect(t.privacy.enrolled, isFalse);
    expect(t.api.templatesDeleted, 3);
    // Uploading again needs a fresh agreement.
    await expectLater(
      t.privacy.enrol([_face(1)]),
      throwsA(isA<ServerException>()),
    );
    await t.privacy.agree('face');
    await t.privacy.enrol([_face(1)]);
    expect(t.privacy.enrolled, isTrue);
  });

  test('withdrawing location deletes nothing', () async {
    final t = await _setup();
    await t.privacy.load();
    await t.privacy.agree('face');
    await t.privacy.enrol([_face(1)]);
    await t.privacy.agree('location');
    expect(await t.privacy.withdraw('location'), 0);
    expect(t.privacy.active('location'), isNull);
    expect(t.privacy.enrolled, isTrue);
  });

  test('withdrawing what was never agreed does nothing', () async {
    final t = await _setup();
    await t.privacy.load();
    expect(await t.privacy.withdraw('face'), 0);
  });

  test('someone else\'s record is out of reach', () async {
    final t = await _setup(employeeId: 'someone-else');
    await t.privacy.load();
    expect(t.privacy.problem, isNotNull);
    expect(t.privacy.consents, isEmpty);
  });

  test('a server that is off is a problem to show, not a crash', () async {
    final t = await _setup();
    t.api.unreachable = true;
    await t.privacy.load();
    expect(t.privacy.problem!.problem, ServerProblem.unreachable);
    t.api.unreachable = false;
    await t.privacy.load();
    expect(t.privacy.problem, isNull);
    expect(t.privacy.notices, isNotEmpty);
  });

  test(
    'it tells listeners when something changes, and when it is busy',
    () async {
      final t = await _setup();
      var tells = 0;
      var sawBusy = false;
      t.privacy.addListener(() {
        tells++;
        if (t.privacy.busy) sawBusy = true;
      });
      await t.privacy.load();
      await t.privacy.agree('location');
      expect(tells, greaterThan(2));
      expect(sawBusy, isTrue);
      expect(t.privacy.busy, isFalse);
    },
  );
}
