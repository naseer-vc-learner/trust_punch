import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/core/api/server_api.dart';
import 'package:trust_punch/src/connected/core/session/auth_session.dart';
import 'package:trust_punch/src/connected/core/session/session_store.dart';

import 'support/fake_api.dart';

({FakeApi api, MemorySessionStore store, AuthSession session}) _setup({
  List<String> roles = const ['staff'],
  String? mfaCode,
  bool mustChange = false,
}) {
  final api = FakeApi();
  api.accounts['asha'] = FakeAccount(
    username: 'asha',
    password: 'correct horse battery',
    roles: roles,
    mfaCode: mfaCode,
    mustChange: mustChange,
  );
  final store = MemorySessionStore();
  final session = AuthSession(api: api, store: store, clock: () => api.now);
  return (api: api, store: store, session: session);
}

void main() {
  test('signing in keeps the tokens and who the person is', () async {
    final t = _setup();
    await t.session.restore();
    expect(t.session.state, SessionState.signedOut);

    final step = await t.session.signIn(' asha ', 'correct horse battery');
    expect(step, SignInStep.done);
    expect(t.session.state, SessionState.signedIn);
    expect(t.session.me!.username, 'asha');
    expect(t.store.session!.tokens.accessToken, startsWith('access-'));
    expect(t.store.session!.me!.displayName, 'Test Person');
  });

  test('a wrong password is "bad credentials" and keeps nothing', () async {
    final t = _setup();
    await expectLater(
      t.session.signIn('asha', 'nope'),
      throwsA(
        isA<ServerException>().having(
          (e) => e.problem,
          'problem',
          ServerProblem.badCredentials,
        ),
      ),
    );
    expect(t.session.state, isNot(SessionState.signedIn));
    expect(t.store.session, isNull);
  });

  test('a role that uses two-factor needs the code too', () async {
    final t = _setup(roles: ['admin_l1'], mfaCode: '123456');
    expect(
      await t.session.signIn('asha', 'correct horse battery'),
      SignInStep.needsCode,
    );
    expect(t.session.signedIn, isFalse);
    expect(t.store.session, isNull);

    await expectLater(
      t.session.verifyCode('000000'),
      throwsA(isA<ServerException>()),
    );
    expect(t.session.signedIn, isFalse);

    await t.session.verifyCode('123456');
    expect(t.session.signedIn, isTrue);
    expect(t.session.me!.roles.single.role, 'admin_l1');
  });

  test('a code with no password step first is refused', () async {
    final t = _setup(mfaCode: '123456');
    await expectLater(
      t.session.verifyCode('123456'),
      throwsA(isA<ServerException>()),
    );
  });

  test('the access token is renewed just before it runs out', () async {
    final t = _setup();
    await t.session.signIn('asha', 'correct horse battery');
    final first = await t.session.accessToken();
    expect(t.api.refreshes, 0);

    t.api.now = t.api.now.add(const Duration(minutes: 10)); // 5 minutes left
    expect(await t.session.accessToken(), first);
    expect(t.api.refreshes, 0);

    t.api.now = t.api.now.add(
      const Duration(minutes: 4, seconds: 30),
    ); // 30 s left
    final renewed = await t.session.accessToken();
    expect(renewed, isNot(first));
    expect(t.api.refreshes, 1);
    expect(t.store.session!.tokens.accessToken, renewed);
  });

  test(
    'callers who ask at once share one renewal (the old token dies on use)',
    () async {
      final t = _setup();
      await t.session.signIn('asha', 'correct horse battery');
      t.api.now = t.api.now.add(const Duration(minutes: 14, seconds: 30));

      final tokens = await Future.wait([
        for (var i = 0; i < 8; i++) t.session.accessToken(),
      ]);
      expect(t.api.refreshes, 1, reason: 'a second use would end the session');
      expect(tokens.toSet().length, 1);
      expect(t.session.signedIn, isTrue);
    },
  );

  test(
    'a renewal the server refuses signs the person out and wipes the phone',
    () async {
      var wiped = false;
      final api = FakeApi();
      api.accounts['asha'] = FakeAccount(
        username: 'asha',
        password: 'correct horse battery',
      );
      final store = MemorySessionStore();
      final session = AuthSession(
        api: api,
        store: store,
        clock: () => api.now,
        onSignedOut: () async => wiped = true,
      );
      await session.signIn('asha', 'correct horse battery');
      api.endSessions('asha'); // revoked on the server
      api.now = api.now.add(const Duration(minutes: 14, seconds: 30));

      expect(await session.accessToken(), isNull);
      expect(session.state, SessionState.signedOut);
      expect(store.session, isNull);
      expect(wiped, isTrue);
    },
  );

  test('not reaching the server for a renewal keeps the session', () async {
    final t = _setup();
    await t.session.signIn('asha', 'correct horse battery');
    final first = await t.session.accessToken();
    t.api.now = t.api.now.add(const Duration(minutes: 14, seconds: 30));
    t.api.unreachable = true;

    // Still valid for 30 more seconds: carry on with it.
    expect(await t.session.accessToken(), first);
    expect(t.session.signedIn, isTrue);

    // Run out while offline: no token, but still signed in.
    t.api.now = t.api.now.add(const Duration(minutes: 1));
    expect(await t.session.accessToken(), isNull);
    expect(t.session.signedIn, isTrue);

    t.api.unreachable = false;
    expect(await t.session.accessToken(), isNotNull);
  });

  test('a call that finds its token revoked renews once and retries', () async {
    final t = _setup();
    await t.session.signIn('asha', 'correct horse battery');
    var calls = 0;
    final answer = await t.session.authorized((token) async {
      calls++;
      if (calls == 1) {
        throw const ServerException(
          ServerProblem.signedOut,
          'Sign in required',
        );
      }
      return token;
    });
    expect(calls, 2);
    expect(t.api.refreshes, 1);
    expect(answer, isNot('access-1'));
  });

  test(
    'when the retry cannot renew either, the person is signed out',
    () async {
      final t = _setup();
      await t.session.signIn('asha', 'correct horse battery');
      t.api.endSessions('asha');
      await expectLater(
        t.session.authorized((token) => t.api.me(token)),
        throwsA(
          isA<ServerException>().having(
            (e) => e.problem,
            'problem',
            ServerProblem.signedOut,
          ),
        ),
      );
      expect(t.session.state, SessionState.signedOut);
      expect(t.store.session, isNull);
    },
  );

  test('a restart restores the session, from what the phone kept', () async {
    final t = _setup(roles: ['supervisor']);
    await t.session.signIn('asha', 'correct horse battery');

    final again = AuthSession(
      api: t.api,
      store: t.store,
      clock: () => t.api.now,
    );
    expect(again.state, SessionState.starting);
    await again.restore();
    expect(again.signedIn, isTrue);
    expect(again.me!.roles.single.role, 'supervisor'); // before any network
  });

  test('a session whose refresh token has run out is not restored', () async {
    final t = _setup();
    await t.session.signIn('asha', 'correct horse battery');
    t.api.now = t.api.now.add(const Duration(days: 31));
    final again = AuthSession(
      api: t.api,
      store: t.store,
      clock: () => t.api.now,
    );
    await again.restore();
    expect(again.state, SessionState.signedOut);
    expect(t.store.session, isNull);
  });

  test(
    'signing out ends the session on the server and wipes the phone',
    () async {
      var wiped = 0;
      final api = FakeApi();
      api.accounts['asha'] = FakeAccount(
        username: 'asha',
        password: 'correct horse battery',
      );
      final store = MemorySessionStore();
      final session = AuthSession(
        api: api,
        store: store,
        clock: () => api.now,
        onSignedOut: () async => wiped++,
      );
      await session.signIn('asha', 'correct horse battery');

      await session.signOut();
      expect(api.logouts, 1);
      expect(api.loggedOut, ['asha']);
      expect(store.session, isNull);
      expect(session.state, SessionState.signedOut);
      expect(session.me, isNull);
      expect(wiped, 1);
      expect(await session.accessToken(), isNull);
    },
  );

  test('signing out works with no network too', () async {
    final t = _setup();
    await t.session.signIn('asha', 'correct horse battery');
    t.api.unreachable = true;
    await t.session.signOut();
    expect(t.session.state, SessionState.signedOut);
    expect(t.store.session, isNull);
  });

  test('changing the password clears the "must change" flag', () async {
    final t = _setup(mustChange: true);
    await t.session.signIn('asha', 'correct horse battery');
    expect(t.session.me!.passwordChangeRequired, isTrue);

    await expectLater(
      t.session.changePassword('wrong', 'a brand new password'),
      throwsA(isA<ServerException>()),
    );
    expect(t.session.me!.passwordChangeRequired, isTrue);

    await t.session.changePassword(
      'correct horse battery',
      'a brand new password',
    );
    expect(t.session.me!.passwordChangeRequired, isFalse);
  });

  test('the phone number is the one thing a person edits', () async {
    final t = _setup();
    await t.session.signIn('asha', 'correct horse battery');
    await t.session.setPhone('+971501234567');
    expect(t.session.me!.phone, '+971501234567');
    expect(t.store.session!.me!.phone, '+971501234567');
    await expectLater(
      t.session.setPhone('call me'),
      throwsA(isA<ServerException>()),
    );
    await t.session.setPhone(null);
    expect(t.session.me!.phone, isNull);
  });
}
