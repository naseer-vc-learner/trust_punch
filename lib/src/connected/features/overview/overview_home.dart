import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../../rbac/permissions.dart';
import '../../sync/roster_sync.dart';
import '../approvals/approvals_view.dart';
import '../privacy/privacy_section.dart';
import '../profile/profile_tab.dart';
import '../timesheets/exception_queue.dart';
import '../timesheets/live_board.dart';

/// The home for everyone above staff, for now: what the roster says about the
/// places and people they look after, and the way into punching. The tools
/// each role will use (the crew board, approvals, dashboards, setup) arrive on
/// later days; until then this shows the roster so the sign-in and sync can be
/// checked end to end.
class OverviewHome extends StatefulWidget {
  const OverviewHome({
    super.key,
    required this.heading,
    required this.blurb,
    required this.api,
    required this.session,
    required this.rosterSync,
    required this.openPunching,
    this.enrollFace,
  });

  /// "Crew", "Team", "Company"...: what this role looks after.
  final String heading;

  /// What is still to come for this role.
  final String blurb;
  final ServerApi api;
  final AuthSession session;
  final RosterSync rosterSync;
  final VoidCallback openPunching;
  final EnrollFace? enrollFace;

  @override
  State<OverviewHome> createState() => _OverviewHomeState();
}

class _OverviewHomeState extends State<OverviewHome> {
  int _tab = 0;

  /// The tabs this person's permissions give them, in order. The server still
  /// decides every request; this only hides what would be refused.
  List<String> _tabs(List<String> permissions) => [
    'overview',
    if (permissions.contains('attendance.live')) 'live',
    if (permissions.contains('attendance.verify')) 'check',
    if (ApprovalsView.applies(permissions)) 'approvals',
    'profile',
  ];

  @override
  Widget build(BuildContext context) {
    final me = widget.session.me;
    final top = topRole(me?.roles ?? const []);
    final tabs = _tabs(me?.permissions ?? const []);
    final current = tabs[_tab.clamp(0, tabs.length - 1)];
    return Scaffold(
      appBar: AppBar(
        title: Text(switch (current) {
          'overview' => widget.heading,
          'live' => 'Today',
          'check' => 'To check',
          'approvals' => 'Approvals',
          _ => 'Profile',
        }),
      ),
      body: switch (current) {
        'overview' => ListenableBuilder(
          listenable: widget.rosterSync,
          builder: (context, _) => _overview(context, me?.displayName, top),
        ),
        'live' => LiveBoardView(api: widget.api, session: widget.session),
        'check' => ExceptionQueue(api: widget.api, session: widget.session),
        'approvals' => ApprovalsView(
          api: widget.api,
          session: widget.session,
          permissions: me?.permissions ?? const [],
        ),
        _ => ProfileTab(
          session: widget.session,
          rosterSync: widget.rosterSync,
          api: widget.api,
          enrollFace: widget.enrollFace,
        ),
      },
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab.clamp(0, tabs.length - 1),
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: [
          for (final t in tabs)
            switch (t) {
              'overview' => const NavigationDestination(
                icon: Icon(Icons.dashboard_outlined),
                selectedIcon: Icon(Icons.dashboard),
                label: 'Overview',
              ),
              'live' => const NavigationDestination(
                icon: Icon(Icons.groups_outlined),
                selectedIcon: Icon(Icons.groups),
                label: 'Today',
              ),
              'check' => const NavigationDestination(
                icon: Icon(Icons.fact_check_outlined),
                selectedIcon: Icon(Icons.fact_check),
                label: 'To check',
              ),
              'approvals' => const NavigationDestination(
                icon: Icon(Icons.approval_outlined),
                selectedIcon: Icon(Icons.approval),
                label: 'Approvals',
              ),
              _ => const NavigationDestination(
                icon: Icon(Icons.person_outline),
                selectedIcon: Icon(Icons.person),
                label: 'Profile',
              ),
            },
        ],
      ),
    );
  }

  Widget _overview(BuildContext context, String? name, String? role) {
    final roster = widget.rosterSync.roster;
    final updated = widget.rosterSync.fetchedAt;
    return RefreshIndicator(
      onRefresh: widget.rosterSync.refresh,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Text(
            'Hi ${(name ?? '').split(' ').first}',
            key: const Key('greeting'),
            style: Theme.of(context).textTheme.headlineSmall,
          ),
          if (role != null) Text(roleLabel(role), key: const Key('role-label')),
          const SizedBox(height: 12),
          if (widget.rosterSync.offline)
            Card(
              key: const Key('offline-banner'),
              child: ListTile(
                leading: const Icon(Icons.cloud_off_outlined),
                title: Text(
                  updated == null
                      ? 'You are offline.'
                      : 'You are offline. Showing what was saved '
                            '${DateFormat('d MMM, HH:mm').format(updated.toLocal())}.',
                ),
              ),
            ),
          if (roster == null)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Text(
                  widget.rosterSync.refreshing
                      ? 'Getting the roster…'
                      : 'The roster has not been downloaded yet. Pull down to '
                            'try again.',
                ),
              ),
            )
          else ...[
            Row(
              children: [
                Expanded(
                  child: _Count(
                    key: const Key('count-sites'),
                    icon: Icons.apartment_outlined,
                    count: roster.sites.length,
                    label: roster.sites.length == 1 ? 'place' : 'places',
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: _Count(
                    key: const Key('count-people'),
                    icon: Icons.groups_outlined,
                    count: roster.people.length,
                    label: roster.people.length == 1 ? 'person' : 'people',
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),
            Text('Places', style: Theme.of(context).textTheme.titleMedium),
            for (final s in roster.sites)
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: const Icon(Icons.place_outlined),
                title: Text(s.name),
                subtitle: Text(
                  '${roster.people.where((p) => p.homeSiteId == s.id).length} people'
                  '${s.geofences.isEmpty ? '' : ' · ${s.geofences.length} zone${s.geofences.length == 1 ? '' : 's'}'}',
                ),
              ),
            if (roster.sites.isEmpty) const Text('No places yet.'),
          ],
          const SizedBox(height: 16),
          FilledButton.icon(
            key: const Key('open-punching'),
            onPressed: widget.openPunching,
            icon: const Icon(Icons.fingerprint),
            label: const Text('Punch tools on this phone'),
          ),
          const SizedBox(height: 16),
          Text(
            widget.blurb,
            key: const Key('coming-soon'),
            style: Theme.of(context).textTheme.bodySmall,
          ),
        ],
      ),
    );
  }
}

class _Count extends StatelessWidget {
  const _Count({
    super.key,
    required this.icon,
    required this.count,
    required this.label,
  });

  final IconData icon;
  final int count;
  final String label;

  @override
  Widget build(BuildContext context) => Card(
    child: Padding(
      padding: const EdgeInsets.all(16),
      child: Row(
        children: [
          Icon(icon),
          const SizedBox(width: 12),
          Text('$count', style: Theme.of(context).textTheme.headlineSmall),
          const SizedBox(width: 6),
          Flexible(child: Text(label)),
        ],
      ),
    ),
  );
}

/// A supervisor's home.
class SupervisorHome extends StatelessWidget {
  const SupervisorHome({
    super.key,
    required this.api,
    required this.session,
    required this.rosterSync,
    required this.openPunching,
    this.enrollFace,
  });

  final ServerApi api;
  final AuthSession session;
  final RosterSync rosterSync;
  final VoidCallback openPunching;
  final EnrollFace? enrollFace;

  @override
  Widget build(BuildContext context) => OverviewHome(
    heading: 'My crew',
    blurb:
        'Coming: the live crew board, shift handover and the people '
        'you look after.',
    api: api,
    session: session,
    rosterSync: rosterSync,
    openPunching: openPunching,
    enrollFace: enrollFace,
  );
}

/// A manager's home.
class ManagerHome extends StatelessWidget {
  const ManagerHome({
    super.key,
    required this.api,
    required this.session,
    required this.rosterSync,
    required this.openPunching,
    this.enrollFace,
  });

  final ServerApi api;
  final AuthSession session;
  final RosterSync rosterSync;
  final VoidCallback openPunching;
  final EnrollFace? enrollFace;

  @override
  Widget build(BuildContext context) => OverviewHome(
    heading: 'My team',
    blurb:
        'Coming: approvals (leave, corrections, overtime), the '
        'timesheets and the dashboard.',
    api: api,
    session: session,
    rosterSync: rosterSync,
    openPunching: openPunching,
    enrollFace: enrollFace,
  );
}

/// An admin's home.
class AdminHome extends StatelessWidget {
  const AdminHome({
    super.key,
    required this.api,
    required this.session,
    required this.rosterSync,
    required this.openPunching,
    this.enrollFace,
  });

  final ServerApi api;
  final AuthSession session;
  final RosterSync rosterSync;
  final VoidCallback openPunching;
  final EnrollFace? enrollFace;

  @override
  Widget build(BuildContext context) => OverviewHome(
    heading: 'Company',
    blurb:
        'Coming: setup for places, people, shifts and policies, and '
        'reports.',
    api: api,
    session: session,
    rosterSync: rosterSync,
    openPunching: openPunching,
    enrollFace: enrollFace,
  );
}
