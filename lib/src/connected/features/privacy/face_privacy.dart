import 'package:flutter/foundation.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';

/// One person's privacy state on the server: the wording, what they have
/// agreed to, and whether their face is on file. Every change goes through the
/// server, which is the record; this only holds what it last said.
///
/// Rules the server enforces and this respects:
/// - a face agreement comes before any upload (nothing is sent without one);
/// - the version of the wording shown is sent back, so a changed text is
///   shown again before it counts (`notice_changed`);
/// - withdrawing the face agreement deletes the face data at the same moment.
class FacePrivacy extends ChangeNotifier {
  FacePrivacy({
    required this.api,
    required this.session,
    required this.employeeId,
  });

  final ServerApi api;
  final AuthSession session;
  final String employeeId;

  List<PrivacyNotice> notices = const [];
  List<Consent> consents = const [];
  FaceStatus? face;
  bool loading = false;
  bool busy = false;

  /// Why the last load failed, if it did.
  ServerException? problem;

  PrivacyNotice? notice(String kind) {
    for (final n in notices) {
      if (n.kind == kind) return n;
    }
    return null;
  }

  /// The agreement of this kind that is in force, if any.
  Consent? active(String kind) {
    for (final c in consents) {
      if (c.kind == kind && c.active) return c;
    }
    return null;
  }

  bool get enrolled => face?.enrolled ?? false;

  Future<void> load() async {
    loading = true;
    problem = null;
    notifyListeners();
    try {
      notices = await session.authorized(api.privacyNotices);
      consents = await session.authorized((t) => api.consents(t, employeeId));
      face = await session.authorized((t) => api.faceStatus(t, employeeId));
    } on ServerException catch (e) {
      problem = e;
    } finally {
      loading = false;
      notifyListeners();
    }
  }

  Future<T> _change<T>(Future<T> Function() action) async {
    busy = true;
    notifyListeners();
    try {
      return await action();
    } finally {
      busy = false;
      notifyListeners();
    }
  }

  /// Records agreement to the wording currently held for [kind]. If the server
  /// says the wording has changed, the new wording is fetched and the error
  /// rethrown so the screen can show it again.
  Future<void> agree(String kind) => _change(() async {
    final shown = notice(kind);
    if (shown == null) {
      throw const ServerException(ServerProblem.other, 'No notice to agree to');
    }
    try {
      await session.authorized(
        (t) => api.giveConsent(
          t,
          employeeId,
          kind: kind,
          textVersion: shown.version,
        ),
      );
    } on ServerException catch (e) {
      if (e.code == 'notice_changed') {
        notices = await session.authorized(api.privacyNotices);
      }
      rethrow;
    } finally {
      await _reloadConsents();
    }
  });

  /// Withdraws the agreement in force for [kind]. Returns how many face
  /// templates were deleted with it.
  Future<int> withdraw(String kind) => _change(() async {
    final c = active(kind);
    if (c == null) return 0;
    final result = await session.authorized(
      (t) => api.withdrawConsent(t, employeeId, c.id),
    );
    consents = await session.authorized((t) => api.consents(t, employeeId));
    face = await session.authorized((t) => api.faceStatus(t, employeeId));
    return result.templatesDeleted;
  });

  /// Sends the numbers from a fresh enrolment. Needs the face agreement; the
  /// server refuses without it, and so do we, before sending anything.
  Future<void> enrol(List<List<double>> embeddings) => _change(() async {
    final c = active('face');
    if (c == null) {
      throw const ServerException(
        ServerProblem.other,
        'Agree to the face notice first',
      );
    }
    face = await session.authorized(
      (t) => api.uploadFaceTemplates(
        t,
        employeeId,
        consentId: c.id,
        embeddings: embeddings,
      ),
    );
  });

  /// Reads the agreements again; keeps what is held if that fails.
  Future<void> _reloadConsents() async {
    try {
      consents = await session.authorized((t) => api.consents(t, employeeId));
    } on ServerException {
      // The change itself is already recorded (or refused); the next load shows it.
    }
  }
}
