import 'package:flutter/material.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../auth/messages.dart';
import 'day_text.dart';

/// A worker's last week as the server worked it out: status and hours for
/// each day, today's first. Not shown offline (it is the server's reckoning,
/// so there is nothing to show without it), with a way to try again.
class RecentDaysCard extends StatefulWidget {
  const RecentDaysCard({
    super.key,
    required this.api,
    required this.session,
    required this.today,
  });

  final ServerApi api;
  final AuthSession session;

  /// `YYYY-MM-DD`: the last day of the week shown.
  final String today;

  @override
  State<RecentDaysCard> createState() => _RecentDaysCardState();
}

class _RecentDaysCardState extends State<RecentDaysCard> {
  List<AttendanceDay>? _days;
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
    final last = DateTime.parse(widget.today);
    final first = last.subtract(const Duration(days: 6));
    String key(DateTime d) =>
        '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-'
        '${d.day.toString().padLeft(2, '0')}';
    try {
      final days = await widget.session.authorized(
        (t) => widget.api.attendanceDays(t, from: key(first), to: key(last)),
      );
      if (!mounted) return;
      setState(() => _days = days);
    } on ServerException catch (e) {
      if (!mounted) return;
      setState(() => _error = messageFor(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final days = _days;
    return Column(
      key: const Key('recent-days'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('My last 7 days', style: Theme.of(context).textTheme.titleMedium),
        const SizedBox(height: 8),
        if (_error != null)
          Row(
            children: [
              Expanded(
                child: Text(_error!, key: const Key('recent-days-error')),
              ),
              TextButton(
                key: const Key('recent-days-retry'),
                onPressed: _load,
                child: const Text('Try again'),
              ),
            ],
          ),
        if (days == null && _loading) const LinearProgressIndicator(),
        if (days != null && days.isEmpty)
          const Text('Nothing recorded yet.', key: Key('recent-days-empty')),
        for (final d in days ?? const <AttendanceDay>[])
          ListTile(
            key: Key('recent-${d.day}'),
            contentPadding: EdgeInsets.zero,
            dense: true,
            leading: Icon(
              d.live ? Icons.timelapse : Icons.event_available_outlined,
            ),
            title: Text(dayLabel(d.day)),
            subtitle: Text(
              [
                statusLabel(d.status),
                if (d.punchCount > 0) hoursText(d.workedMinutes),
                if (d.lateMinutes > 0) 'late ${d.lateMinutes} min',
              ].join(' · '),
            ),
          ),
      ],
    );
  }
}
