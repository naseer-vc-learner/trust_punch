import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:trust_punch/src/connected/app/connected_gate.dart';
import 'package:trust_punch/src/connected/core/session/auth_session.dart';
import 'package:trust_punch/src/connected/core/session/session_store.dart';
import 'package:trust_punch/src/connected/data/roster_database.dart';
import 'package:trust_punch/src/connected/sync/roster_sync.dart';

import 'fake_api.dart';

const rigPassword = 'correct horse battery';

/// Everything a screen needs, wired the way main_connected.dart wires it.
class Rig {
  Rig({
    List<String> roles = const ['staff'],
    String? mfaCode,
    bool mustChange = false,
    bool mfaSetupRequired = false,
    Map<String, dynamic>? roster,
    List<String>? permissions,
    String? employeeId = 'e1',
    this.enrollFace,
  }) {
    api.accounts['asha'] = FakeAccount(
      username: 'asha',
      password: rigPassword,
      displayName: 'Asha Nair',
      roles: roles,
      mfaCode: mfaCode,
      mustChange: mustChange,
      mfaSetupRequired: mfaSetupRequired,
      employeeId: employeeId,
      permissions: permissions ?? const ['sites.read', 'face.enroll'],
    );
    api.rosterBody = roster ?? sampleRoster();
    store = MemorySessionStore();
    database = RosterDatabase.inMemory();
    session = AuthSession(
      api: api,
      store: store,
      clock: () => api.now,
      onSignedOut: () async => sync.clear(),
    );
    sync = RosterSync(
      api: api,
      session: session,
      database: database,
      clock: () => api.now,
    );
  }

  final api = FakeApi();
  late final MemorySessionStore store;
  late final RosterDatabase database;
  late final AuthSession session;
  late final RosterSync sync;
  int punchingOpened = 0;

  /// What the capture screen returns (null: no camera, or they backed out).
  final Future<List<List<double>>?> Function(BuildContext)? enrollFace;

  Widget app({String today = '2026-12-01', String currentVersion = '1.0.0'}) =>
      MaterialApp(
        home: ConnectedGate(
          api: api,
          session: session,
          rosterSync: sync,
          openPunching: (_) => punchingOpened++,
          enrollFace: enrollFace,
          currentVersion: currentVersion,
          clock: () => DateTime.parse('${today}T09:30:00'),
        ),
      );

  Future<void> signIn() => session.signIn('asha', rigPassword);
}

Future<void> showRig(
  WidgetTester tester,
  Rig rig, {
  bool signedIn = true,
  String today = '2026-12-01',
  String version = '1.0.0',
  Size size = const Size(800, 1800),
}) async {
  // A tall screen, so a list shows all of its rows (it builds only what is on
  // screen); the small-phone test asks for its own size.
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  if (signedIn) await rig.signIn();
  await tester.pumpWidget(rig.app(today: today, currentVersion: version));
  await tester.pumpAndSettle();
}

Future<void> endRig(WidgetTester tester) async {
  // Remove the app so its timers stop before the test ends.
  await tester.pumpWidget(const SizedBox());
}
