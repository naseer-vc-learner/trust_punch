import 'dart:async';
import 'dart:convert';

import 'package:flutter/foundation.dart';

import '../core/api/server_api.dart';
import '../core/session/auth_session.dart';
import '../data/roster.dart';
import '../data/roster_database.dart';

/// Keeps the phone's copy of the roster current.
///
/// The roster lives in the connected app's own database, not in the demo's
/// setup screens. [refresh] asks the server with the ETag of the copy it has,
/// so "nothing changed" costs a few bytes. When the server can't be reached
/// the saved copy stays and [offline] says so: the app works from what it has.
class RosterSync extends ChangeNotifier {
  RosterSync({
    required this.api,
    required this.session,
    required this.database,
    DateTime Function()? clock,
  }) : _clock = clock ?? DateTime.now;

  final ServerApi api;
  final AuthSession session;
  final RosterDatabase database;
  final DateTime Function() _clock;

  Roster? roster;
  DateTime? fetchedAt;
  String? _etag;
  bool refreshing = false;

  /// The last attempt could not reach the server (or it refused us).
  ServerProblem? lastProblem;
  Timer? _timer;

  bool get offline => lastProblem == ServerProblem.unreachable;

  /// Shows what was saved last time, before any network.
  void loadSaved() {
    final me = session.me;
    if (me == null) return;
    final saved = database.read(me.id);
    if (saved == null) return;
    try {
      roster = Roster.fromJson(jsonDecode(saved.json) as Map<String, dynamic>);
      _etag = saved.etag;
      fetchedAt = saved.fetchedAt;
    } on Object {
      // A snapshot this version can't read: start empty, fetch a fresh one.
      database.clear();
      roster = null;
      _etag = null;
    }
    notifyListeners();
  }

  /// Asks the server for changes. Never throws: a failed refresh leaves the
  /// saved roster as it was and records why in [lastProblem].
  Future<void> refresh() async {
    final me = session.me;
    if (me == null || refreshing) return;
    refreshing = true;
    notifyListeners();
    try {
      final answer = await session.authorized(
        (token) => api.roster(token, etag: _etag),
      );
      final now = _clock();
      if (answer.notModified) {
        database.touch(me.id, now);
      } else {
        final body = answer.body!;
        database.write(
          CachedRoster(
            userId: me.id,
            etag: answer.etag,
            json: jsonEncode(body),
            fetchedAt: now,
          ),
        );
        roster = Roster.fromJson(body);
        _etag = answer.etag;
      }
      fetchedAt = now;
      lastProblem = null;
    } on ServerException catch (e) {
      lastProblem = e.problem;
    } finally {
      refreshing = false;
      notifyListeners();
    }
  }

  /// Refreshes now and then while the app is in use.
  void start({Duration every = const Duration(minutes: 5)}) {
    _timer?.cancel();
    _timer = Timer.periodic(every, (_) => unawaited(refresh()));
  }

  void stop() {
    _timer?.cancel();
    _timer = null;
  }

  /// Forgets everything (signing out).
  void clear() {
    stop();
    database.clear();
    roster = null;
    fetchedAt = null;
    _etag = null;
    lastProblem = null;
    notifyListeners();
  }

  @override
  void dispose() {
    stop();
    super.dispose();
  }
}
