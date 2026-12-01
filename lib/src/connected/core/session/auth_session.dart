import 'dart:async';

import 'package:flutter/foundation.dart';

import '../api/models.dart';
import '../api/server_api.dart';
import 'session_store.dart';

enum SessionState {
  /// Reading what the phone kept.
  starting,
  signedOut,
  signedIn,
}

/// What [AuthSession.signIn] needs next.
enum SignInStep { done, needsCode }

/// A person's sign-in on this phone: the tokens, refreshing them, and ending
/// the session.
///
/// Rules this class keeps:
/// - Only one refresh runs at a time. The server spends a refresh token the
///   moment it is used and treats a second use as theft (it ends the whole
///   session), so two callers must share one refresh.
/// - A refresh the server refuses signs the person out. A refresh that can't
///   reach the server doesn't: being offline is normal, and the session stays.
/// - Signing out deletes everything kept for the person (the tokens, the last
///   answer from /me) and tells the server, best effort.
class AuthSession extends ChangeNotifier {
  AuthSession({
    required this.api,
    required this.store,
    DateTime Function()? clock,
    this.onSignedOut,
  }) : _clock = clock ?? DateTime.now;

  final ServerApi api;
  final SessionStore store;
  final DateTime Function() _clock;

  /// Called after the session has been deleted (the roster cache is wiped here).
  final Future<void> Function()? onSignedOut;

  /// Refresh when the access token has less than this left.
  static const refreshBefore = Duration(seconds: 60);

  SessionState state = SessionState.starting;
  Me? me;
  SessionTokens? _tokens;
  String? _mfaToken;
  Future<bool>? _refreshing;

  bool get signedIn => state == SessionState.signedIn;

  /// Loads what the phone kept. Safe to call once at start.
  Future<void> restore() async {
    final kept = await store.read();
    if (kept == null || !_refreshStillUsable(kept.tokens)) {
      if (kept != null) await store.delete();
      _setSignedOut();
      return;
    }
    _tokens = kept.tokens;
    me = kept.me;
    state = SessionState.signedIn;
    notifyListeners();
  }

  bool _refreshStillUsable(SessionTokens t) =>
      t.refreshExpiresAt.isAfter(_clock().toUtc());

  /// Checks the username and password. The result says whether a code from
  /// the authenticator app is needed too ([verifyCode]).
  Future<SignInStep> signIn(String username, String password) async {
    final result = await api.login(username.trim(), password);
    if (result.mfaToken != null) {
      _mfaToken = result.mfaToken;
      return SignInStep.needsCode;
    }
    await _begin(result.tokens!);
    return SignInStep.done;
  }

  /// Answers the two-factor challenge from [signIn].
  Future<void> verifyCode(String code) async {
    final challenge = _mfaToken;
    if (challenge == null) {
      throw const ServerException(
        ServerProblem.badCredentials,
        'Sign in again first',
      );
    }
    final result = await api.verifyMfa(challenge, code.trim());
    _mfaToken = null;
    await _begin(result.tokens!);
  }

  Future<void> _begin(SessionTokens tokens) async {
    _tokens = tokens;
    // /me is allowed for a limited session, so this works for everyone.
    final who = await api.me(tokens.accessToken);
    me = who;
    await store.write(StoredSession(tokens: tokens, me: who));
    state = SessionState.signedIn;
    notifyListeners();
  }

  /// A valid access token, refreshing it first when it is about to expire.
  /// Null when there is no session, or it ran out while the server could not
  /// be reached (the caller carries on offline).
  Future<String?> accessToken() async {
    final t = _tokens;
    if (t == null) return null;
    final soon = _clock().toUtc().add(refreshBefore);
    if (t.accessExpiresAt.isAfter(soon)) return t.accessToken;
    await _refresh();
    final now = _tokens;
    if (now == null) return null;
    return now.accessExpiresAt.isAfter(_clock().toUtc())
        ? now.accessToken
        : null;
  }

  /// Runs [call] with a valid token. A "signed out" answer (the server ended
  /// the session, or the token had just been rotated) gets one refresh and
  /// one retry; if that fails too the person is signed out.
  Future<T> authorized<T>(Future<T> Function(String token) call) async {
    final token = await accessToken();
    if (token == null) {
      throw const ServerException(ServerProblem.unreachable, 'Not reachable');
    }
    try {
      return await call(token);
    } on ServerException catch (e) {
      if (e.problem != ServerProblem.signedOut) rethrow;
      await _refresh(force: true);
      final again = _tokens;
      if (again == null) rethrow; // signed out by the refresh
      return call(again.accessToken);
    }
  }

  /// One refresh at a time; everyone who asks meanwhile shares its outcome.
  Future<bool> _refresh({bool force = false}) {
    final running = _refreshing;
    if (running != null) return running;
    final next = _doRefresh(force).whenComplete(() => _refreshing = null);
    _refreshing = next;
    return next;
  }

  Future<bool> _doRefresh(bool force) async {
    final t = _tokens;
    if (t == null) return false;
    if (!_refreshStillUsable(t)) {
      await signOut(tellServer: false);
      return false;
    }
    try {
      final fresh = await api.refresh(t.refreshToken);
      _tokens = fresh;
      await store.write(StoredSession(tokens: fresh, me: me));
      return true;
    } on ServerException catch (e) {
      if (e.problem == ServerProblem.unreachable) return false;
      // The server said no: the session is over.
      await signOut(tellServer: false);
      return false;
    }
  }

  /// Asks who is signed in again (roles can change) and keeps the answer.
  Future<void> reloadMe() async {
    final who = await authorized(api.me);
    me = who;
    final t = _tokens;
    if (t != null) await store.write(StoredSession(tokens: t, me: who));
    notifyListeners();
  }

  /// Changes the person's own phone number, and keeps the new answer.
  Future<void> setPhone(String? phone) async {
    final who = await authorized((t) => api.setPhone(t, phone));
    me = who;
    final t = _tokens;
    if (t != null) await store.write(StoredSession(tokens: t, me: who));
    notifyListeners();
  }

  /// Changes the password, then asks who is signed in again (the "must
  /// change" flag clears).
  Future<void> changePassword(String current, String next) async {
    await authorized((t) => api.changePassword(t, current, next));
    await reloadMe();
  }

  /// Ends the session: deletes the tokens and everything cached for this
  /// person, and (best effort) tells the server.
  Future<void> signOut({bool tellServer = true}) async {
    final t = _tokens;
    _tokens = null;
    me = null;
    _mfaToken = null;
    if (tellServer && t != null) {
      try {
        await api.logout(t.accessToken);
      } on ServerException {
        // Offline or already ended: the phone's copy is gone either way.
      }
    }
    await store.delete();
    await onSignedOut?.call();
    _setSignedOut();
  }

  void _setSignedOut() {
    state = SessionState.signedOut;
    notifyListeners();
  }
}
