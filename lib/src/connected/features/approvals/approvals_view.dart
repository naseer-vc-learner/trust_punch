import 'package:flutter/material.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../auth/messages.dart';
import '../timesheets/day_text.dart';
import 'fix_punch.dart';
import 'step_up.dart';

/// What waits for this person's decision: missed-punch fixes and overtime.
/// Which buttons show follows the permissions the server reports (a
/// supervisor can only recommend; a manager approves or turns down); the
/// server still refuses anything not allowed, and people never decide their
/// own.
class ApprovalsView extends StatefulWidget {
  const ApprovalsView({
    super.key,
    required this.api,
    required this.session,
    required this.permissions,
  });

  final ServerApi api;
  final AuthSession session;
  final List<String> permissions;

  /// Whether these permissions give anything to decide here.
  static bool applies(List<String> permissions) =>
      permissions.contains('corrections.recommend') ||
      permissions.contains('corrections.approve') ||
      permissions.contains('overtime.approve');

  @override
  State<ApprovalsView> createState() => _ApprovalsViewState();
}

class _ApprovalsViewState extends State<ApprovalsView> {
  List<Correction>? _corrections;
  List<AttendanceDay>? _overtime;
  String? _error;
  bool _loading = true;
  final _busy = <String>{};

  bool get _canRecommend =>
      widget.permissions.contains('corrections.recommend');
  bool get _canApprove => widget.permissions.contains('corrections.approve');
  bool get _canOvertime => widget.permissions.contains('overtime.approve');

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
      final all = await widget.session.authorized(
        (t) => widget.api.corrections(t),
      );
      final overtime = _canOvertime
          ? await widget.session.authorized((t) => widget.api.overtimeDays(t))
          : <AttendanceDay>[];
      if (!mounted) return;
      setState(() {
        _corrections = [
          for (final c in all)
            // A supervisor's job is the first step; a manager sees both.
            if (c.status == 'pending' ||
                (c.status == 'recommended' && _canApprove))
              c,
        ];
        _overtime = overtime;
      });
    } on ServerException catch (e) {
      if (!mounted) return;
      setState(() => _error = messageFor(e));
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  /// Runs one decision: marks it busy, shows what went wrong, and reloads when
  /// the thing changed under the person.
  Future<void> _decide(
    String id,
    String done,
    Future<Object?> Function() act,
  ) async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _busy.add(id));
    try {
      final result = await act();
      if (result == null) return; // backed out of the code box
      messenger.showSnackBar(SnackBar(content: Text(done)));
      await _load();
    } on ServerException catch (e) {
      final changed = e.code == 'version_conflict' || e.code == 'conflict';
      messenger.showSnackBar(
        SnackBar(
          content: Text(
            changed
                ? 'That was changed by someone else. The list has been refreshed.'
                : messageFor(e),
          ),
        ),
      );
      if (changed) await _load();
    } finally {
      if (mounted) setState(() => _busy.remove(id));
    }
  }

  Future<String?> _ask(
    String title, {
    required bool required,
    String label = 'Note',
  }) => showDialog<String>(
    context: context,
    builder: (_) => _NoteDialog(title: title, required: required, label: label),
  );

  Future<void> _recommend(Correction c) async {
    final note = await _ask('Back this request', required: false);
    if (note == null) return;
    await _decide(
      c.id,
      'Recommended to the manager',
      () => widget.session.authorized(
        (t) => widget.api.recommendCorrection(
          t,
          c.id,
          version: c.version,
          note: note.isEmpty ? null : note,
        ),
      ),
    );
  }

  Future<void> _approve(Correction c) async {
    final note = await _ask('Approve this fix', required: false);
    if (note == null || !mounted) return;
    await _decide(
      c.id,
      '${c.name}: timesheet fixed',
      () => withStepUp(
        context,
        widget.session,
        widget.api,
        (t) => widget.api.approveCorrection(
          t,
          c.id,
          version: c.version,
          note: note.isEmpty ? null : note,
        ),
      ),
    );
  }

  Future<void> _reject(Correction c) async {
    final note = await _ask(
      'Turn this request down',
      required: true,
      label: 'Why',
    );
    if (note == null) return;
    await _decide(
      c.id,
      'Turned down',
      () => widget.session.authorized(
        (t) => widget.api.rejectCorrection(
          t,
          c.id,
          version: c.version,
          note: note,
        ),
      ),
    );
  }

  Future<void> _approveOvertime(AttendanceDay d) async {
    final minutes = await showDialog<int>(
      context: context,
      builder: (_) => _MinutesDialog(max: d.overtimeMinutes),
    );
    if (minutes == null || !mounted) return;
    await _decide(
      d.id,
      '${d.name}: ${hoursText(minutes)} of overtime approved',
      () => withStepUp(
        context,
        widget.session,
        widget.api,
        (t) => widget.api.approveOvertime(
          t,
          d.id,
          version: d.version,
          minutes: minutes == d.overtimeMinutes ? null : minutes,
        ),
      ),
    );
  }

  Future<void> _rejectOvertime(AttendanceDay d) async {
    final note = await _ask(
      'Turn the overtime down',
      required: false,
      label: 'Why (optional)',
    );
    if (note == null) return;
    await _decide(
      d.id,
      'Overtime turned down',
      () => widget.session.authorized(
        (t) => widget.api.rejectOvertime(
          t,
          d.id,
          version: d.version,
          note: note.isEmpty ? null : note,
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final corrections = _corrections;
    final overtime = _overtime;
    final nothing =
        corrections != null &&
        corrections.isEmpty &&
        (overtime?.isEmpty ?? true);
    return RefreshIndicator(
      onRefresh: _load,
      child: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_error != null)
            Card(
              key: const Key('approvals-error'),
              child: ListTile(
                leading: const Icon(Icons.error_outline),
                title: Text(_error!),
                trailing: TextButton(
                  key: const Key('approvals-retry'),
                  onPressed: _load,
                  child: const Text('Try again'),
                ),
              ),
            ),
          if (corrections == null && _loading)
            const Center(child: CircularProgressIndicator()),
          if (nothing)
            const Text(
              'Nothing is waiting for you.',
              key: Key('approvals-empty'),
            ),
          if (corrections != null && corrections.isNotEmpty) ...[
            Text(
              'Missed punches',
              style: Theme.of(context).textTheme.titleMedium,
            ),
            for (final c in corrections) _correctionCard(c),
          ],
          if (overtime != null && overtime.isNotEmpty) ...[
            const SizedBox(height: 12),
            Text('Overtime', style: Theme.of(context).textTheme.titleMedium),
            for (final d in overtime) _overtimeCard(d),
          ],
        ],
      ),
    );
  }

  Widget _correctionCard(Correction c) {
    final busy = _busy.contains(c.id);
    return Card(
      key: Key('correction-${c.id}'),
      child: Padding(
        padding: const EdgeInsets.all(12),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              '${c.name}${c.code.isEmpty ? '' : ' (${c.code})'}',
              style: Theme.of(context).textTheme.titleSmall,
            ),
            Text(
              'Forgot to ${c.type == 'checkIn' ? 'check in' : 'check out'}: '
              '${correctionKindLabel(c.type)} ${c.localTime}, ${dayLabel(c.day)}',
            ),
            Text('"${c.reason}"'),
            if (c.status == 'recommended')
              Padding(
                padding: const EdgeInsets.only(top: 4),
                child: Chip(
                  key: Key('recommended-${c.id}'),
                  label: Text(
                    c.recommendNote == null
                        ? 'Backed by a supervisor'
                        : 'Backed by a supervisor: ${c.recommendNote}',
                  ),
                ),
              ),
            Wrap(
              alignment: WrapAlignment.end,
              spacing: 8,
              children: [
                if (_canRecommend && c.status == 'pending')
                  FilledButton.tonal(
                    key: Key('recommend-${c.id}'),
                    onPressed: busy ? null : () => _recommend(c),
                    child: const Text('Recommend'),
                  ),
                if (_canApprove)
                  TextButton(
                    key: Key('reject-${c.id}'),
                    onPressed: busy ? null : () => _reject(c),
                    child: const Text('Turn down'),
                  ),
                if (_canApprove)
                  FilledButton(
                    key: Key('approve-${c.id}'),
                    onPressed: busy ? null : () => _approve(c),
                    child: const Text('Approve'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _overtimeCard(AttendanceDay d) {
    final busy = _busy.contains(d.id);
    return Card(
      key: Key('overtime-${d.id}'),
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
              '${dayLabel(d.day)}: worked ${hoursText(d.workedMinutes)}, '
              '${hoursText(d.overtimeMinutes)} over the ordinary day',
            ),
            Text('Paid now: ${hoursText(d.payableMinutes)}'),
            Wrap(
              alignment: WrapAlignment.end,
              spacing: 8,
              children: [
                TextButton(
                  key: Key('reject-overtime-${d.id}'),
                  onPressed: busy ? null : () => _rejectOvertime(d),
                  child: const Text('Turn down'),
                ),
                FilledButton(
                  key: Key('approve-overtime-${d.id}'),
                  onPressed: busy ? null : () => _approveOvertime(d),
                  child: const Text('Approve'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _NoteDialog extends StatefulWidget {
  const _NoteDialog({
    required this.title,
    required this.required,
    required this.label,
  });

  final String title;
  final bool required;
  final String label;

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
    title: Text(widget.title),
    content: TextField(
      key: const Key('decision-note'),
      controller: _note,
      maxLength: 500,
      decoration: InputDecoration(labelText: widget.label),
      onChanged: (_) => setState(() {}),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        key: const Key('decision-confirm'),
        onPressed: widget.required && _note.text.trim().isEmpty
            ? null
            : () => Navigator.pop(context, _note.text.trim()),
        child: const Text('Confirm'),
      ),
    ],
  );
}

/// Asks how much of the overtime to approve; starts at all of it.
class _MinutesDialog extends StatefulWidget {
  const _MinutesDialog({required this.max});

  final int max;

  @override
  State<_MinutesDialog> createState() => _MinutesDialogState();
}

class _MinutesDialogState extends State<_MinutesDialog> {
  late final _minutes = TextEditingController(text: '${widget.max}');

  @override
  void dispose() {
    _minutes.dispose();
    super.dispose();
  }

  int? get _value {
    final v = int.tryParse(_minutes.text.trim());
    return v != null && v >= 1 && v <= widget.max ? v : null;
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Approve overtime'),
    content: TextField(
      key: const Key('overtime-minutes'),
      controller: _minutes,
      keyboardType: TextInputType.number,
      decoration: InputDecoration(
        labelText: 'Minutes to approve (1 to ${widget.max})',
      ),
      onChanged: (_) => setState(() {}),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        key: const Key('overtime-confirm'),
        onPressed: _value == null ? null : () => Navigator.pop(context, _value),
        child: const Text('Approve'),
      ),
    ],
  );
}
