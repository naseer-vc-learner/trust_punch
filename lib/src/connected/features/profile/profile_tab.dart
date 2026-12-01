import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../../rbac/permissions.dart';
import '../../sync/roster_sync.dart';
import '../auth/messages.dart';
import '../privacy/privacy_section.dart';

/// Who is signed in, their phone number (the one thing a person may change
/// about themselves), when the roster was last updated, and sign out.
class ProfileTab extends StatelessWidget {
  const ProfileTab({
    super.key,
    required this.session,
    required this.rosterSync,
    this.api,
    this.enrollFace,
  });

  final AuthSession session;
  final RosterSync rosterSync;

  /// With these, a person who has an employee record and may enrol sees their
  /// privacy choices (face and location) here.
  final ServerApi? api;
  final EnrollFace? enrollFace;

  Future<void> _editPhone(BuildContext context) async {
    final me = session.me;
    final messenger = ScaffoldMessenger.of(context);
    final value = await showDialog<String?>(
      context: context,
      builder: (context) => _PhoneDialog(current: me?.phone ?? ''),
    );
    if (value == null) return;
    try {
      await session.setPhone(value.isEmpty ? null : value);
    } on ServerException catch (e) {
      messenger.showSnackBar(
        SnackBar(
          content: Text(
            e.problem == ServerProblem.invalid
                ? 'That doesn\'t look like a phone number.'
                : messageFor(e),
          ),
        ),
      );
    }
  }

  Future<void> _signOut(BuildContext context) async {
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: const Text('Sign out?'),
        content: const Text(
          'This removes your sign-in and the saved roster from this phone.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            key: const Key('confirm-sign-out'),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Sign out'),
          ),
        ],
      ),
    );
    if (yes == true) await session.signOut();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: Listenable.merge([session, rosterSync]),
      builder: (context, _) {
        final me = session.me;
        final top = topRole(me?.roles ?? const []);
        final person = rosterSync.roster?.me;
        final updated = rosterSync.fetchedAt;
        return ListView(
          padding: const EdgeInsets.all(16),
          children: [
            ListTile(
              leading: const CircleAvatar(child: Icon(Icons.person_outline)),
              title: Text(
                me?.displayName ?? '',
                style: Theme.of(context).textTheme.titleLarge,
              ),
              subtitle: Text(
                [
                  '@${me?.username ?? ''}',
                  if (top != null) roleLabel(top),
                ].join(' · '),
              ),
            ),
            if (person?.employeeName != null)
              ListTile(
                leading: const Icon(Icons.badge_outlined),
                title: const Text('Employee record'),
                subtitle: Text(person!.employeeName!),
              ),
            ListTile(
              leading: const Icon(Icons.phone_outlined),
              title: const Text('Phone number'),
              subtitle: Text(
                (me?.phone ?? '').isEmpty ? 'Not set' : me!.phone!,
              ),
              trailing: IconButton(
                key: const Key('edit-phone'),
                tooltip: 'Change phone number',
                icon: const Icon(Icons.edit_outlined),
                onPressed: () => _editPhone(context),
              ),
            ),
            ListTile(
              leading: Icon(
                rosterSync.offline
                    ? Icons.cloud_off_outlined
                    : Icons.cloud_done_outlined,
              ),
              title: const Text('Roster'),
              subtitle: Text(
                updated == null
                    ? 'Not downloaded yet'
                    : 'Updated ${DateFormat('d MMM, HH:mm').format(updated.toLocal())}'
                          '${rosterSync.offline ? ' (server not reachable)' : ''}',
              ),
              trailing: IconButton(
                key: const Key('refresh-roster'),
                tooltip: 'Refresh now',
                icon: rosterSync.refreshing
                    ? const SizedBox.square(
                        dimension: 20,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.refresh),
                onPressed: rosterSync.refreshing ? null : rosterSync.refresh,
              ),
            ),
            if (api != null &&
                me?.employeeId != null &&
                Permissions.of(me).has('face.enroll'))
              PrivacySection(
                key: ValueKey(me!.employeeId),
                api: api!,
                session: session,
                employeeId: me.employeeId!,
                enrollFace: enrollFace,
              ),
            const SizedBox(height: 24),
            OutlinedButton.icon(
              key: const Key('sign-out'),
              onPressed: () => _signOut(context),
              icon: const Icon(Icons.logout),
              label: const Text('Sign out'),
            ),
          ],
        );
      },
    );
  }
}

/// Edits the phone number. Pops the new number, "" to remove it, or nothing
/// when cancelled. Owns its text controller (see the decline dialog).
class _PhoneDialog extends StatefulWidget {
  const _PhoneDialog({required this.current});

  final String current;

  @override
  State<_PhoneDialog> createState() => _PhoneDialogState();
}

class _PhoneDialogState extends State<_PhoneDialog> {
  late final _controller = TextEditingController(text: widget.current);

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Phone number'),
    content: TextField(
      key: const Key('phone-field'),
      controller: _controller,
      keyboardType: TextInputType.phone,
      autofocus: true,
      decoration: const InputDecoration(hintText: '+971 50 123 4567'),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      if (widget.current.isNotEmpty)
        TextButton(
          onPressed: () => Navigator.pop(context, ''),
          child: const Text('Remove'),
        ),
      FilledButton(
        key: const Key('phone-save'),
        onPressed: () => Navigator.pop(context, _controller.text.trim()),
        child: const Text('Save'),
      ),
    ],
  );
}
