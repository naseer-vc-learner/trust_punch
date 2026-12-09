import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../../data/roster.dart';
import '../../sync/roster_sync.dart';
import '../approvals/fix_punch.dart';
import '../auth/messages.dart';
import '../privacy/privacy_section.dart';
import '../profile/profile_tab.dart';
import '../timesheets/recent_days.dart';

/// A staff member's home: today's shift and what is coming up (with accept and
/// decline), the projects they work on, and the way into punching. Reads only
/// the roster the phone already holds, so it works offline.
class StaffHome extends StatefulWidget {
  const StaffHome({
    super.key,
    required this.api,
    required this.session,
    required this.rosterSync,
    required this.openPunching,
    this.enrollFace,
    this.clock,
  });

  final ServerApi api;
  final AuthSession session;
  final RosterSync rosterSync;
  final VoidCallback openPunching;

  /// Opens the phone's face-capture screen (null where there is no camera).
  final EnrollFace? enrollFace;

  /// The current time; tests set it.
  final DateTime Function()? clock;

  @override
  State<StaffHome> createState() => _StaffHomeState();
}

class _StaffHomeState extends State<StaffHome> {
  int _tab = 0;
  final _answering = <String>{};

  DateTime get _now => (widget.clock ?? DateTime.now)();

  Future<void> _answer(MyShift shift, {required bool accept}) async {
    final messenger = ScaffoldMessenger.of(context);
    String? reason;
    if (!accept) {
      // null: cancelled; otherwise the reason (maybe empty).
      final typed = await showDialog<String>(
        context: context,
        builder: (context) => const _DeclineDialog(),
      );
      if (typed == null) return;
      reason = typed.trim();
    }
    setState(() => _answering.add(shift.id));
    try {
      await widget.session.authorized(
        (t) => widget.api.answerShift(
          t,
          shift.id,
          accept: accept,
          reason: reason?.isEmpty ?? true ? null : reason,
        ),
      );
      await widget.rosterSync.refresh();
    } on ServerException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(messageFor(e))));
    } finally {
      if (mounted) setState(() => _answering.remove(shift.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      appBar: AppBar(title: Text(_tab == 0 ? 'Home' : 'Profile')),
      body: _tab == 0
          ? ListenableBuilder(
              listenable: widget.rosterSync,
              builder: (context, _) => _home(context),
            )
          : ProfileTab(
              session: widget.session,
              rosterSync: widget.rosterSync,
              api: widget.api,
              enrollFace: widget.enrollFace,
            ),
      bottomNavigationBar: NavigationBar(
        selectedIndex: _tab,
        onDestinationSelected: (i) => setState(() => _tab = i),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.home_outlined),
            selectedIcon: Icon(Icons.home),
            label: 'Home',
          ),
          NavigationDestination(
            icon: Icon(Icons.person_outline),
            selectedIcon: Icon(Icons.person),
            label: 'Profile',
          ),
        ],
      ),
    );
  }

  Widget _home(BuildContext context) {
    final roster = widget.rosterSync.roster;
    final me = widget.session.me;
    final now = _now;
    final today = dayKey(now);
    final first = (me?.displayName ?? '').split(' ').first;
    final updated = widget.rosterSync.fetchedAt;

    return RefreshIndicator(
      onRefresh: widget.rosterSync.refresh,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          Text(
            'Hi $first',
            key: const Key('greeting'),
            style: Theme.of(context).textTheme.headlineSmall,
          ),
          if (roster?.site(roster.me.homeSiteId) != null)
            Text(roster!.site(roster.me.homeSiteId)!.name),
          const SizedBox(height: 12),
          if (widget.rosterSync.offline)
            _Banner(
              icon: Icons.cloud_off_outlined,
              text: updated == null
                  ? 'You are offline.'
                  : 'You are offline. Showing what was saved '
                        '${DateFormat('d MMM, HH:mm').format(updated.toLocal())}.',
            ),
          if (roster == null)
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Text(
                  widget.rosterSync.refreshing
                      ? 'Getting your roster…'
                      : 'Your roster has not been downloaded yet. Pull down to '
                            'try again.',
                ),
              ),
            )
          else ...[
            _TodayCard(
              roster: roster,
              now: now,
              today: today,
              answering: _answering,
              onAnswer: _answer,
            ),
            const SizedBox(height: 12),
            FilledButton.icon(
              key: const Key('open-punching'),
              onPressed: widget.openPunching,
              icon: const Icon(Icons.fingerprint),
              label: const Text('Punch on this phone'),
            ),
            const SizedBox(height: 20),
            RecentDaysCard(
              api: widget.api,
              session: widget.session,
              today: today,
            ),
            const SizedBox(height: 20),
            MyCorrectionsCard(
              api: widget.api,
              session: widget.session,
              today: today,
            ),
            const SizedBox(height: 20),
            Text('Coming up', style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            ..._upcoming(roster, today),
            const SizedBox(height: 20),
            Text('My work', style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            if (roster.myAssignments.isEmpty)
              const Text('No project yet.', key: Key('no-work'))
            else
              for (final a in roster.myAssignments)
                ListTile(
                  contentPadding: EdgeInsets.zero,
                  leading: const Icon(Icons.construction_outlined),
                  title: Text(a.projectName),
                  subtitle: Text(
                    [a.role, if (a.jobName != null) a.jobName!].join(' · '),
                  ),
                ),
          ],
        ],
      ),
    );
  }

  List<Widget> _upcoming(Roster roster, String today) {
    final next = roster.shiftsAfter(today);
    if (next.isEmpty) {
      return [const Text('Nothing rostered yet.', key: Key('no-upcoming'))];
    }
    return [
      for (final s in next)
        _ShiftTile(
          roster: roster,
          shift: s,
          showDay: true,
          busy: _answering.contains(s.id),
          onAnswer: _answer,
        ),
    ];
  }
}

class _Banner extends StatelessWidget {
  const _Banner({required this.icon, required this.text});

  final IconData icon;
  final String text;

  @override
  Widget build(BuildContext context) => Container(
    margin: const EdgeInsets.only(bottom: 12),
    padding: const EdgeInsets.all(12),
    decoration: BoxDecoration(
      color: Theme.of(context).colorScheme.secondaryContainer,
      borderRadius: BorderRadius.circular(12),
    ),
    child: Row(
      children: [
        Icon(icon),
        const SizedBox(width: 12),
        Expanded(child: Text(text, key: const Key('offline-banner'))),
      ],
    ),
  );
}

class _TodayCard extends StatelessWidget {
  const _TodayCard({
    required this.roster,
    required this.now,
    required this.today,
    required this.answering,
    required this.onAnswer,
  });

  final Roster roster;
  final DateTime now;
  final String today;
  final Set<String> answering;
  final Future<void> Function(MyShift, {required bool accept}) onAnswer;

  @override
  Widget build(BuildContext context) {
    final shifts = roster.shiftsOn(today);
    final holiday = roster.holidayOn(today);
    final off = roster.weeklyOffOn(now);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    DateFormat('EEEE, d MMMM').format(now),
                    style: Theme.of(context).textTheme.titleMedium,
                  ),
                ),
                if (holiday != null)
                  Chip(
                    key: const Key('holiday-chip'),
                    label: Text(holiday.name),
                  ),
                if (holiday == null && off)
                  const Chip(key: Key('off-chip'), label: Text('Weekly off')),
              ],
            ),
            const SizedBox(height: 8),
            if (shifts.isEmpty)
              Text(
                holiday != null || off
                    ? 'No shift today.'
                    : 'You have no shift today.',
                key: const Key('no-shift-today'),
              )
            else
              for (final s in shifts)
                _ShiftTile(
                  roster: roster,
                  shift: s,
                  busy: answering.contains(s.id),
                  onAnswer: onAnswer,
                ),
          ],
        ),
      ),
    );
  }
}

class _ShiftTile extends StatelessWidget {
  const _ShiftTile({
    required this.roster,
    required this.shift,
    required this.busy,
    required this.onAnswer,
    this.showDay = false,
  });

  final Roster roster;
  final MyShift shift;
  final bool busy;
  final bool showDay;
  final Future<void> Function(MyShift, {required bool accept}) onAnswer;

  @override
  Widget build(BuildContext context) {
    final template = roster.template(shift.templateId);
    final site = roster.site(shift.siteId);
    final day = DateTime.tryParse(shift.day);
    final pending = shift.status == 'pending';
    final (label, color) = switch (shift.status) {
      'accepted' => ('Accepted', Colors.green),
      'declined' => ('Declined', Colors.red),
      _ => ('Waiting for you', Colors.orange),
    };
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      [
                        if (showDay && day != null)
                          DateFormat('EEE d MMM').format(day),
                        template?.name ?? 'Shift',
                      ].join(' · '),
                      style: Theme.of(context).textTheme.titleSmall,
                    ),
                    Text(
                      [
                        if (template != null) template.timeRange,
                        if (site != null) site.name,
                      ].join(' · '),
                    ),
                  ],
                ),
              ),
              Chip(
                key: Key('status-${shift.id}'),
                label: Text(label),
                side: BorderSide(color: color),
                visualDensity: VisualDensity.compact,
              ),
            ],
          ),
          if (pending ||
              shift.status == 'declined' ||
              shift.status == 'accepted')
            Padding(
              padding: const EdgeInsets.only(top: 4),
              child: Wrap(
                spacing: 8,
                children: [
                  if (shift.status != 'accepted')
                    FilledButton.tonal(
                      key: Key('accept-${shift.id}'),
                      onPressed: busy
                          ? null
                          : () => onAnswer(shift, accept: true),
                      child: const Text('Accept'),
                    ),
                  if (shift.status != 'declined')
                    OutlinedButton(
                      key: Key('decline-${shift.id}'),
                      onPressed: busy
                          ? null
                          : () => onAnswer(shift, accept: false),
                      child: const Text('Decline'),
                    ),
                ],
              ),
            ),
        ],
      ),
    );
  }
}

/// Asks why, optionally. Owns its text controller so the field can finish its
/// closing animation before the controller goes.
class _DeclineDialog extends StatefulWidget {
  const _DeclineDialog();

  @override
  State<_DeclineDialog> createState() => _DeclineDialogState();
}

class _DeclineDialogState extends State<_DeclineDialog> {
  final _reason = TextEditingController();

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Decline this shift?'),
    content: TextField(
      key: const Key('decline-reason'),
      controller: _reason,
      maxLength: 200,
      decoration: const InputDecoration(labelText: 'Reason (optional)'),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        key: const Key('decline-confirm'),
        onPressed: () => Navigator.pop(context, _reason.text),
        child: const Text('Decline'),
      ),
    ],
  );
}
