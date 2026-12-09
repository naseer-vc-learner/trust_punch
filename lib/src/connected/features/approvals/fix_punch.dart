import 'package:flutter/material.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../auth/messages.dart';
import '../timesheets/day_text.dart';

/// "Fix a missed punch": the form to ask for a forgotten check-in or
/// check-out to be put right, and the person's own requests with their
/// state. Nothing changes on the timesheet until a manager approves.
class MyCorrectionsCard extends StatefulWidget {
  const MyCorrectionsCard({
    super.key,
    required this.api,
    required this.session,
    required this.today,
  });

  final ServerApi api;
  final AuthSession session;

  /// `YYYY-MM-DD`.
  final String today;

  @override
  State<MyCorrectionsCard> createState() => _MyCorrectionsCardState();
}

class _MyCorrectionsCardState extends State<MyCorrectionsCard> {
  List<Correction>? _items;
  String? _error;
  bool _loading = true;
  final _busy = <String>{};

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
      final items = await widget.session.authorized(
        (t) => widget.api.corrections(t),
      );
      if (!mounted) return;
      setState(() => _items = items);
    } on ServerException catch (e) {
      if (!mounted) return;
      setState(() => _error = messageFor(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _open() async {
    final sent = await Navigator.of(context).push<bool>(
      MaterialPageRoute(
        builder: (_) => FixPunchScreen(
          api: widget.api,
          session: widget.session,
          today: widget.today,
        ),
      ),
    );
    if (sent == true) await _load();
  }

  Future<void> _withdraw(Correction c) async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _busy.add(c.id));
    try {
      await widget.session.authorized(
        (t) => widget.api.withdrawCorrection(t, c.id),
      );
      await _load();
    } on ServerException catch (e) {
      messenger.showSnackBar(SnackBar(content: Text(messageFor(e))));
      if (e.code == 'conflict') await _load();
    } finally {
      if (mounted) setState(() => _busy.remove(c.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    final items = _items;
    return Column(
      key: const Key('my-corrections'),
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: Text(
                'Missed a punch?',
                style: Theme.of(context).textTheme.titleMedium,
              ),
            ),
            OutlinedButton.icon(
              key: const Key('fix-punch'),
              onPressed: _open,
              icon: const Icon(Icons.edit_calendar_outlined),
              label: const Text('Fix a missed punch'),
            ),
          ],
        ),
        if (_error != null)
          Row(
            children: [
              Expanded(child: Text(_error!, key: const Key('requests-error'))),
              TextButton(
                key: const Key('requests-retry'),
                onPressed: _load,
                child: const Text('Try again'),
              ),
            ],
          ),
        if (items == null && _loading) const LinearProgressIndicator(),
        for (final c in (items ?? const <Correction>[]).take(5))
          ListTile(
            key: Key('request-${c.id}'),
            contentPadding: EdgeInsets.zero,
            dense: true,
            title: Text(
              '${correctionKindLabel(c.type)} ${c.localTime}, ${dayLabel(c.day)}',
            ),
            subtitle: Text(
              [
                correctionStatusLabel(c.status),
                if (c.decideNote != null) c.decideNote!,
              ].join(' · '),
            ),
            trailing: c.open
                ? TextButton(
                    key: Key('withdraw-${c.id}'),
                    onPressed: _busy.contains(c.id) ? null : () => _withdraw(c),
                    child: const Text('Take back'),
                  )
                : null,
          ),
      ],
    );
  }
}

String correctionKindLabel(String type) =>
    type == 'checkIn' ? 'Check-in' : 'Check-out';

String correctionStatusLabel(String status) => switch (status) {
  'pending' => 'Waiting for a decision',
  'recommended' => 'Backed by a supervisor, waiting for a manager',
  'approved' => 'Approved: your timesheet is fixed',
  'rejected' => 'Turned down',
  'withdrawn' => 'Taken back',
  _ => status,
};

/// The form. Pops `true` once the request is sent.
class FixPunchScreen extends StatefulWidget {
  const FixPunchScreen({
    super.key,
    required this.api,
    required this.session,
    required this.today,
  });

  final ServerApi api;
  final AuthSession session;
  final String today;

  @override
  State<FixPunchScreen> createState() => _FixPunchScreenState();
}

class _FixPunchScreenState extends State<FixPunchScreen> {
  late DateTime _day;
  String _type = 'checkOut';
  TimeOfDay? _time;
  final _reason = TextEditingController();
  bool _sending = false;
  String? _error;

  @override
  void initState() {
    super.initState();
    _day = DateTime.parse(widget.today).subtract(const Duration(days: 1));
  }

  @override
  void dispose() {
    _reason.dispose();
    super.dispose();
  }

  String _key(DateTime d) =>
      '${d.year.toString().padLeft(4, '0')}-${d.month.toString().padLeft(2, '0')}-'
      '${d.day.toString().padLeft(2, '0')}';

  Future<void> _pickDay() async {
    final today = DateTime.parse(widget.today);
    final picked = await showDatePicker(
      context: context,
      initialDate: _day,
      firstDate: today.subtract(const Duration(days: 31)),
      lastDate: today,
    );
    if (picked != null) setState(() => _day = picked);
  }

  Future<void> _pickTime() async {
    final picked = await showTimePicker(
      context: context,
      initialTime: _time ?? const TimeOfDay(hour: 17, minute: 0),
    );
    if (picked != null) setState(() => _time = picked);
  }

  Future<void> _send() async {
    final time = _time;
    final reason = _reason.text.trim();
    if (time == null) {
      setState(() => _error = 'Say what time it happened.');
      return;
    }
    if (reason.length < 3) {
      setState(() => _error = 'Say what happened, in a few words.');
      return;
    }
    setState(() {
      _sending = true;
      _error = null;
    });
    try {
      await widget.session.authorized(
        (t) => widget.api.requestCorrection(
          t,
          day: _key(_day),
          type: _type,
          time:
              '${time.hour.toString().padLeft(2, '0')}:'
              '${time.minute.toString().padLeft(2, '0')}',
          reason: reason,
        ),
      );
      if (!mounted) return;
      Navigator.of(context).pop(true);
    } on ServerException catch (e) {
      if (!mounted) return;
      setState(() {
        _error = messageFor(e);
        _sending = false;
      });
    }
  }

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: const Text('Fix a missed punch')),
    body: ListView(
      padding: const EdgeInsets.all(16),
      children: [
        const Text(
          'Tell your manager what you forgot. Your timesheet changes only '
          'once they approve it.',
        ),
        const SizedBox(height: 16),
        SegmentedButton<String>(
          key: const Key('fix-type'),
          segments: const [
            ButtonSegment(value: 'checkIn', label: Text('Check-in')),
            ButtonSegment(value: 'checkOut', label: Text('Check-out')),
          ],
          selected: {_type},
          onSelectionChanged: (s) => setState(() => _type = s.first),
        ),
        const SizedBox(height: 12),
        ListTile(
          key: const Key('fix-day'),
          contentPadding: EdgeInsets.zero,
          leading: const Icon(Icons.event_outlined),
          title: Text(dayLabel(_key(_day))),
          subtitle: const Text('Which day'),
          onTap: _pickDay,
        ),
        ListTile(
          key: const Key('fix-time'),
          contentPadding: EdgeInsets.zero,
          leading: const Icon(Icons.schedule_outlined),
          title: Text(_time == null ? 'Choose a time' : _time!.format(context)),
          subtitle: const Text('When it happened'),
          onTap: _pickTime,
        ),
        TextField(
          key: const Key('fix-reason'),
          controller: _reason,
          maxLength: 500,
          maxLines: 3,
          decoration: const InputDecoration(
            labelText: 'What happened',
            hintText: 'For example: my phone was off',
          ),
        ),
        if (_error != null)
          Padding(
            padding: const EdgeInsets.only(bottom: 8),
            child: Text(
              _error!,
              key: const Key('fix-error'),
              style: TextStyle(color: Theme.of(context).colorScheme.error),
            ),
          ),
        FilledButton(
          key: const Key('fix-send'),
          onPressed: _sending ? null : _send,
          child: const Text('Send to my manager'),
        ),
      ],
    ),
  );
}
