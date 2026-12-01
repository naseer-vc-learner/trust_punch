import 'dart:convert';

import 'package:flutter_secure_storage/flutter_secure_storage.dart';

import '../api/models.dart';

/// What the phone keeps between runs for a signed-in person: the tokens, and
/// the last "who am I" answer so the right home shows before (or without)
/// the network.
class StoredSession {
  const StoredSession({required this.tokens, this.me});

  factory StoredSession.fromJson(Map<String, dynamic> j) => StoredSession(
    tokens: SessionTokens.fromJson(j['tokens'] as Map<String, dynamic>),
    me: j['me'] == null ? null : Me.fromJson(j['me'] as Map<String, dynamic>),
  );

  final SessionTokens tokens;
  final Me? me;

  StoredSession copyWith({SessionTokens? tokens, Me? me}) =>
      StoredSession(tokens: tokens ?? this.tokens, me: me ?? this.me);

  Map<String, Object?> toJson() => {
    'tokens': tokens.toJson(),
    'me': me?.toJson(),
  };
}

/// Where the phone keeps a person's session.
abstract interface class SessionStore {
  Future<StoredSession?> read();
  Future<void> write(StoredSession session);
  Future<void> delete();
}

/// The iOS Keychain / Android Keystore, next to the phone's own token: not in
/// the app's files, so not in a backup or a copied database, and on iOS only
/// on this device. Signing out deletes it.
class SecureSessionStore implements SessionStore {
  static const _key = 'trustpunch.session';
  static const _storage = FlutterSecureStorage(
    iOptions: IOSOptions(
      accessibility: KeychainAccessibility.first_unlock_this_device,
    ),
  );

  @override
  Future<StoredSession?> read() async {
    final text = await _storage.read(key: _key);
    if (text == null) return null;
    try {
      return StoredSession.fromJson(jsonDecode(text) as Map<String, dynamic>);
    } on Object {
      // Unreadable (an older format, a damaged entry): as good as signed out.
      await _storage.delete(key: _key);
      return null;
    }
  }

  @override
  Future<void> write(StoredSession session) =>
      _storage.write(key: _key, value: jsonEncode(session.toJson()));

  @override
  Future<void> delete() => _storage.delete(key: _key);
}

/// For tests.
class MemorySessionStore implements SessionStore {
  MemorySessionStore([this.session]);

  StoredSession? session;

  @override
  Future<StoredSession?> read() async => session;

  @override
  Future<void> write(StoredSession value) async => session = value;

  @override
  Future<void> delete() async => session = null;
}
