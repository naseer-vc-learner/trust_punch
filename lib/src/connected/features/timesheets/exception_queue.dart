import 'package:flutter/material.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../auth/messages.dart';
import 'day_text.dart';

/// Finished days with something worth a look (no check-out, a phone that
/// looked tampered with, an absence...) that nobody has marked as checked.
/// Marking one checked takes it off the list; if the day changes afterwards
/// the server puts it back.
class ExceptionQueue extends StatefulWidget {
  const ExceptionQueue({super.key, required this.api, required this.session});

  final ServerApi api;
  final AuthSession session;

  @override
  State<ExceptionQueue> createState() => _ExceptionQueueState();
}

class _ExceptionQueueState extends State<ExceptionQueue> {
  List<AttendanceDay>? _days;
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
      final days = await widget.session.authorized(
        (t) => widget.api.attendanceExceptions(t),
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

  Future<void> _verify(AttendanceDay day) async {
    final messenger = ScaffoldMessenger.of(context);
    final note = await showDialog<String>(
      context: context,
      builder: (context) => const _NoteDialog(),
    );
    if (note == null) return;
    setState(() => _busy.add(day.id));
    try {
      await widget.session.authorized(
        (t) => widget.api.verifyDay(
          t,
          day.id,
          version: day.version,
          note: note.trim().isEmpty ? null : note.trim(),
        ),
      );
      if (!mounted) return;
      setState(
        () => _days = [
          for (final d in _days ?? const <AttendanceDay>[])
            if (d.id != day.id) d,
        ],
      );
      messenger.showSnackBar(
        SnackBar(content: Text('${day.name}, ${dayLabel(day.day)}: checked')),
      );
    } on ServerException catch (e) {
      final changed = e.code == 'version_conflict';
      messenger.showSnackBar(
        SnackBar(
          content: Text(
            changed
                ? 'That day changed. The list has been refreshed.'
                : messageFor(e),
          ),
        ),
      );
      if (changed) await _load();
    } finally {
      if (mounted) setState(() => _busy.remove(day.id));
    }
  }

  @override
  Widget build(BuildContext context) {
    final days = _days;
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null)
            Card(
              key: const Key('exceptions-error'),
              child: ListTile(
                leading: const Icon(Icons.error_outline),
                title: Text(_error!),
                trailing: TextButton(
                  key: const Key('exceptions-retry'),
                  onPressed: _load,
                  child: const Text('Try again'),
                ),
              ),
            ),
          if (days == null && _loading)
            const Center(child: CircularProgressIndicator()),
          if (days != null && days.isEmpty)
            const Text(
              'Nothing needs a look. Days with a missing check-out or '
              'something odd show up here once they are over.',
              key: Key('exceptions-empty'),
            ),
          for (final d in days ?? const <AttendanceDay>[])
            Card(
              key: Key('exception-${d.id}'),
              child: Padding(
                padding: const EdgeInsets.all(12),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      '${d.name}${d.code.isEmpty ? '' : ' (${d.code})'}',
                      style: Theme.of(context).textTheme.titleSmall,
                    ),
                    Text(
                      '${dayLabel(d.day)} · ${statusLabel(d.status)}'
                      '${d.punchCount == 0 ? '' : ' · ${hoursText(d.workedMinutes)}'}',
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 6,
                      runSpacing: 6,
                      children: [
                        for (final e in d.exceptions)
                          Chip(label: Text(exceptionLabel(e))),
                        if (d.reopened)
                          const Chip(
                            label: Text('Changed after it was checked'),
                          ),
                      ],
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: FilledButton.tonal(
                        key: Key('verify-${d.id}'),
                        onPressed: _busy.contains(d.id)
                            ? null
                            : () => _verify(d),
                        child: const Text('Mark as checked'),
                      ),
                    ),
                  ],
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _NoteDialog extends StatefulWidget {
  const _NoteDialog();

  @override
  State<_NoteDialog> createState() => _NoteDialogState();
}

class _NoteDialogState extends State<_NoteDialog> {
  final _note = TextEditingController();

  @override
  void dispose() {
    _note.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Mark as checked'),
    content: TextField(
      key: const Key('verify-note'),
      controller: _note,
      maxLength: 500,
      decoration: const InputDecoration(
        labelText: 'Note (optional)',
        hintText: 'What you found out',
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        key: const Key('verify-confirm'),
        onPressed: () => Navigator.pop(context, _note.text),
        child: const Text('Mark as checked'),
      ),
    ],
  );
}
