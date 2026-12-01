import 'dart:io';

import 'package:path_provider/path_provider.dart';
import 'package:sqlite3/sqlite3.dart';

/// What was last downloaded for one person.
class CachedRoster {
  const CachedRoster({
    required this.userId,
    required this.etag,
    required this.json,
    required this.fetchedAt,
  });

  final String userId;
  final String? etag;

  /// The snapshot exactly as the server sent it.
  final String json;
  final DateTime fetchedAt;
}

/// The connected app's own database (`connected.db`), separate from the
/// attendance database the demo also uses: the downloaded roster lives here
/// and nowhere else. One row, replaced whole when a newer snapshot arrives,
/// so a half-written roster can never be read.
///
/// The row remembers whose it is. A different person signing in on the same
/// phone never sees it, and signing out deletes it (with `secure_delete`, so
/// the bytes are overwritten, not left in free pages).
class RosterDatabase {
  RosterDatabase._(this._db) {
    _db.execute('PRAGMA journal_mode = WAL');
    _db.execute('PRAGMA secure_delete = ON');
    _db.execute('''
      CREATE TABLE IF NOT EXISTS roster_snapshot (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        user_id TEXT NOT NULL,
        etag TEXT,
        json TEXT NOT NULL,
        fetched_at TEXT NOT NULL
      )''');
  }

  factory RosterDatabase.open(String path) =>
      RosterDatabase._(sqlite3.open(path));

  /// Gone when closed; for tests.
  factory RosterDatabase.inMemory() => RosterDatabase._(sqlite3.openInMemory());

  /// The app's roster database in its private support folder.
  static Future<RosterDatabase> openDefault() async {
    final dir = await getApplicationSupportDirectory();
    await dir.create(recursive: true);
    return RosterDatabase.open(
      '${dir.path}${Platform.pathSeparator}connected.db',
    );
  }

  final Database _db;

  /// What is kept for [userId], or null (nothing kept, or it is someone else's).
  CachedRoster? read(String userId) {
    final rows = _db.select(
      'SELECT user_id, etag, json, fetched_at FROM roster_snapshot WHERE id = 1',
    );
    if (rows.isEmpty) return null;
    final r = rows.first;
    if (r['user_id'] != userId) return null;
    return CachedRoster(
      userId: userId,
      etag: r['etag'] as String?,
      json: r['json'] as String,
      fetchedAt: DateTime.parse(r['fetched_at'] as String),
    );
  }

  /// Replaces the snapshot.
  void write(CachedRoster roster) {
    _db.execute(
      'INSERT INTO roster_snapshot (id, user_id, etag, json, fetched_at) '
      'VALUES (1, ?, ?, ?, ?) '
      'ON CONFLICT (id) DO UPDATE SET user_id = excluded.user_id, '
      'etag = excluded.etag, json = excluded.json, '
      'fetched_at = excluded.fetched_at',
      [
        roster.userId,
        roster.etag,
        roster.json,
        roster.fetchedAt.toUtc().toIso8601String(),
      ],
    );
  }

  /// Records that the snapshot was checked again and is still current.
  void touch(String userId, DateTime when) {
    _db.execute(
      'UPDATE roster_snapshot SET fetched_at = ? WHERE id = 1 AND user_id = ?',
      [when.toUtc().toIso8601String(), userId],
    );
  }

  /// Deletes everything kept.
  void clear() => _db.execute('DELETE FROM roster_snapshot');

  void close() => _db.close();
}
