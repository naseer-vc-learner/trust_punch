import 'dart:async';

import 'package:flutter/material.dart';

import '../core/api/server_api.dart';
import '../core/session/auth_session.dart';
import '../core/version.dart';
import '../features/auth/change_password_screen.dart';
import '../features/auth/notices.dart';
import '../features/auth/sign_in_screen.dart';
import '../features/overview/overview_home.dart';
import '../features/privacy/privacy_section.dart';
import '../features/staff_home/staff_home.dart';
import '../rbac/permissions.dart';
import '../sync/roster_sync.dart';

/// Decides what the connected app shows:
///
/// 1. the app is too old for the server → "update needed", nothing else;
/// 2. nobody is signed in → the sign-in screen;
/// 3. signed in with a password someone else chose → choose your own first;
/// 4. a role that must use two-factor but hasn't set it up → say so;
/// 5. otherwise the home for the person's highest role.
///
/// It also starts the roster sync when someone signs in and stops it when they
/// sign out. The phone's existing punching screens stay one tap away
/// ([openPunching]) from every home and from the sign-in screen.
class ConnectedGate extends StatefulWidget {
  const ConnectedGate({
    super.key,
    required this.api,
    required this.session,
    required this.rosterSync,
    required this.openPunching,
    this.enrollFace,
    this.currentVersion = appVersion,
    this.checkVersion = true,
    this.clock,
  });

  final ServerApi api;
  final AuthSession session;
  final RosterSync rosterSync;

  /// Opens the existing punching screens (the demo's role picker and homes).
  final void Function(BuildContext context) openPunching;

  /// Opens the phone's face-capture screen; null where there is no camera.
  final EnrollFace? enrollFace;
  final String currentVersion;

  /// Ask the server for its oldest accepted version (tests turn this off).
  final bool checkVersion;
  final DateTime Function()? clock;

  @override
  State<ConnectedGate> createState() => _ConnectedGateState();
}

class _ConnectedGateState extends State<ConnectedGate> {
  String? _minimumVersion;
  bool _syncing = false;

  @override
  void initState() {
    super.initState();
    widget.session.addListener(_onSession);
    unawaited(_start());
  }

  @override
  void dispose() {
    widget.session.removeListener(_onSession);
    widget.rosterSync.stop();
    super.dispose();
  }

  Future<void> _start() async {
    if (widget.checkVersion) unawaited(_checkVersion());
    await widget.session.restore();
    _onSession();
  }

  Future<void> _checkVersion() async {
    try {
      final meta = await widget.api.meta();
      if (isOlder(widget.currentVersion, meta.minAppVersion) && mounted) {
        setState(() => _minimumVersion = meta.minAppVersion);
      }
    } on ServerException {
      // Can't tell (offline): carry on; the server refuses an old app itself.
    }
  }

  void _onSession() {
    final session = widget.session;
    if (session.signedIn && !_syncing) {
      _syncing = true;
      widget.rosterSync.loadSaved();
      unawaited(widget.rosterSync.refresh());
      widget.rosterSync.start();
      // Roles can change on the server; ask again, quietly.
      unawaited(session.reloadMe().catchError((Object _) {}));
    } else if (!session.signedIn && _syncing) {
      _syncing = false;
      widget.rosterSync.stop();
    }
  }

  void _open() => widget.openPunching(context);

  @override
  Widget build(BuildContext context) {
    final minimum = _minimumVersion;
    if (minimum != null) {
      return UpdateRequiredScreen(
        minimum: minimum,
        current: widget.currentVersion,
      );
    }
    return ListenableBuilder(
      listenable: widget.session,
      builder: (context, _) {
        final session = widget.session;
        switch (session.state) {
          case SessionState.starting:
            return const Scaffold(
              body: Center(child: CircularProgressIndicator()),
            );
          case SessionState.signedOut:
            return SignInScreen(session: session, openPunching: _open);
          case SessionState.signedIn:
            break;
        }
        final me = session.me;
        if (me == null) {
          return const Scaffold(
            body: Center(child: CircularProgressIndicator()),
          );
        }
        if (me.passwordChangeRequired) {
          return ChangePasswordScreen(session: session);
        }
        if (me.mfaSetupRequired) {
          return MfaSetupNeededScreen(onSignOut: session.signOut);
        }
        final sync = widget.rosterSync;
        return switch (homeFor(me.roles)) {
          HomeKind.staff => StaffHome(
            api: widget.api,
            session: session,
            rosterSync: sync,
            openPunching: _open,
            enrollFace: widget.enrollFace,
            clock: widget.clock,
          ),
          HomeKind.supervisor => SupervisorHome(
            api: widget.api,
            enrollFace: widget.enrollFace,
            session: session,
            rosterSync: sync,
            openPunching: _open,
          ),
          HomeKind.manager => ManagerHome(
            api: widget.api,
            enrollFace: widget.enrollFace,
            session: session,
            rosterSync: sync,
            openPunching: _open,
          ),
          HomeKind.admin => AdminHome(
            api: widget.api,
            enrollFace: widget.enrollFace,
            session: session,
            rosterSync: sync,
            openPunching: _open,
          ),
          HomeKind.none => NoAccessScreen(
            onSignOut: session.signOut,
            onRefresh: () =>
                unawaited(session.reloadMe().catchError((Object _) {})),
          ),
        };
      },
    );
  }
}
