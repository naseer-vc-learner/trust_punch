import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../auth/messages.dart';
import 'day_text.dart';

/// Today at a glance for the people a supervisor or manager looks after: who
/// is on the clock, on break, finished, or expected and not in. Pull down to
/// refresh; the server works the board out from the punches a moment after
/// they arrive.
class LiveBoardView extends StatefulWidget {
  const LiveBoardView({super.key, required this.api, required this.session});

  final ServerApi api;
  final AuthSession session;

  @override
  State<LiveBoardView> createState() => _LiveBoardViewState();
}

class _LiveBoardViewState extends State<LiveBoardView> {
  LiveBoard? _board;
  String? _error;
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final board = await widget.session.authorized(
        (t) => widget.api.liveBoard(t),
      );
      if (!mounted) return;
      setState(() => _board = board);
    } on ServerException catch (e) {
      if (!mounted) return;
      setState(() => _error = messageFor(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  static const _order = ['working', 'break', 'expected', 'absent', 'done'];
  static const _titles = {
    'working': 'Working',
    'break': 'On break',
    'expected': 'Expected, not in yet',
    'absent': 'Absent',
    'done': 'Finished',
  };

  @override
  Widget build(BuildContext context) {
    final board = _board;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null)
            Card(
              key: const Key('live-error'),
              child: ListTile(
                leading: const Icon(Icons.error_outline),
                title: Text(_error!),
                trailing: TextButton(
                  key: const Key('live-retry'),
                  onPressed: _load,
                  child: const Text('Try again'),
                ),
              ),
            ),
          if (board == null && _loading)
            const Center(child: CircularProgressIndicator()),
          if (board != null) ...[
            Text(
              'Today, ${dayLabel(board.day)}',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                for (final s in _order)
                  Chip(
                    key: Key('live-count-$s'),
                    label: Text(
                      '${board.count(s)} ${_titles[s]!.toLowerCase()}',
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 12),
            if (board.people.isEmpty)
              const Text('Nobody is expected today.', key: Key('live-empty')),
            for (final s in _order)
              ..._section(context, s, [
                for (final p in board.people)
                  if (p.state == s) p,
              ]),
          ],
        ],
      ),
    );
  }

  List<Widget> _section(
    BuildContext context,
    String state,
    List<LivePerson> people,
  ) {
    if (people.isEmpty) return const [];
    return [
      const SizedBox(height: 12),
      Text(_titles[state]!, style: Theme.of(context).textTheme.titleSmall),
      for (final p in people)
        ListTile(
          key: Key('live-person-${p.employeeId}'),
          contentPadding: EdgeInsets.zero,
          leading: Icon(switch (state) {
            'working' => Icons.work_outline,
            'break' => Icons.free_breakfast_outlined,
            'expected' => Icons.schedule,
            'absent' => Icons.person_off_outlined,
            _ => Icons.check_circle_outline,
          }),
          title: Text(p.code.isEmpty ? p.name : '${p.name} (${p.code})'),
          subtitle: Text(_detail(p)),
        ),
    ];
  }

  String _detail(LivePerson p) {
    final parts = <String>[
      if (p.since != null)
        'in ${DateFormat('HH:mm').format(p.since!.toLocal())}',
      if (p.state == 'working' || p.state == 'break' || p.state == 'done')
        hoursText(p.workedMinutes),
      if (p.lateMinutes > 0) 'late ${p.lateMinutes} min',
    ];
    return parts.isEmpty ? '' : parts.join(' · ');
  }
}
