import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../../core/api/models.dart';
import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import '../auth/messages.dart';
import 'face_privacy.dart';

/// Lets the app ask the person to capture their face (the phone's existing
/// capture screen); returns the numbers made from it, or null if they backed out.
typedef EnrollFace = Future<List<List<double>>?> Function(BuildContext context);

/// "Face and location" in the profile: what the person has agreed to, whether
/// their face is on file, and the controls: read the wording and agree, enrol,
/// withdraw (which deletes the face data). Nothing is sent before agreeing.
class PrivacySection extends StatefulWidget {
  const PrivacySection({
    super.key,
    required this.api,
    required this.session,
    required this.employeeId,
    this.enrollFace,
  });

  final ServerApi api;
  final AuthSession session;
  final String employeeId;

  /// Null where the camera isn't available: the enrol buttons are then hidden.
  final EnrollFace? enrollFace;

  @override
  State<PrivacySection> createState() => _PrivacySectionState();
}

class _PrivacySectionState extends State<PrivacySection> {
  late final FacePrivacy _privacy = FacePrivacy(
    api: widget.api,
    session: widget.session,
    employeeId: widget.employeeId,
  );

  @override
  void initState() {
    super.initState();
    _privacy.load();
  }

  @override
  void dispose() {
    _privacy.dispose();
    super.dispose();
  }

  void _say(String text) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));
  }

  /// Shows the wording; records agreement only if the person taps "I agree".
  Future<void> _agree(String kind) async {
    final shown = _privacy.notice(kind);
    if (shown == null) return;
    // An earlier message would float over the "I agree" button of this screen.
    ScaffoldMessenger.of(context).clearSnackBars();
    final yes = await Navigator.of(context).push<bool>(
      MaterialPageRoute(builder: (_) => NoticeScreen(notice: shown)),
    );
    if (yes != true || !mounted) return;
    try {
      await _privacy.agree(kind);
      _say('Thank you. Your choice is recorded.');
    } on ServerException catch (e) {
      _say(
        e.code == 'notice_changed'
            ? 'The wording has just changed. Please read it again.'
            : messageFor(e),
      );
    }
  }

  Future<void> _enrol() async {
    final capture = widget.enrollFace;
    if (capture == null) return;
    final embeddings = await capture(context);
    if (embeddings == null || embeddings.isEmpty || !mounted) return;
    try {
      await _privacy.enrol(embeddings);
      _say('Your face is enrolled.');
    } on ServerException catch (e) {
      _say(
        e.code == 'consent_required'
            ? 'Your agreement is no longer in force. Agree again to enrol.'
            : messageFor(e),
      );
      await _privacy.load();
    }
  }

  Future<void> _withdraw(String kind) async {
    final face = kind == 'face';
    final yes = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        title: Text(face ? 'Withdraw and delete?' : 'Withdraw?'),
        content: Text(
          face
              ? 'This deletes your face data from the server. You will not be '
                    'able to punch with your face until you agree and enrol again.'
              : 'The app will no longer be able to confirm where you punched. '
                    'Your manager will arrange another way.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            key: const Key('confirm-withdraw'),
            onPressed: () => Navigator.pop(context, true),
            child: const Text('Withdraw'),
          ),
        ],
      ),
    );
    if (yes != true) return;
    try {
      final deleted = await _privacy.withdraw(kind);
      _say(
        face && deleted > 0
            ? 'Withdrawn. Your face data was deleted.'
            : 'Withdrawn.',
      );
    } on ServerException catch (e) {
      _say(messageFor(e));
    }
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: _privacy,
    builder: (context, _) {
      if (_privacy.loading && _privacy.notices.isEmpty) {
        return const Padding(
          padding: EdgeInsets.all(16),
          child: Center(child: CircularProgressIndicator()),
        );
      }
      final problem = _privacy.problem;
      if (problem != null) {
        return ListTile(
          key: const Key('privacy-problem'),
          leading: const Icon(Icons.privacy_tip_outlined),
          title: const Text('Face and location'),
          subtitle: Text(messageFor(problem)),
          trailing: TextButton(
            onPressed: _privacy.load,
            child: const Text('Try again'),
          ),
        );
      }
      return Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(16, 8, 16, 4),
            child: Text(
              'Privacy',
              style: Theme.of(context).textTheme.titleMedium,
            ),
          ),
          _faceCard(context),
          _locationCard(context),
        ],
      );
    },
  );

  String _when(Consent c) =>
      DateFormat('d MMM yyyy').format(c.givenAt.toLocal());

  Widget _faceCard(BuildContext context) {
    final consent = _privacy.active('face');
    final enrolled = _privacy.enrolled;
    final busy = _privacy.busy;
    return Card(
      key: const Key('face-card'),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.face_outlined),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    'Face recognition',
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                ),
                if (enrolled)
                  const Chip(
                    key: Key('face-enrolled'),
                    label: Text('Enrolled'),
                    visualDensity: VisualDensity.compact,
                  ),
              ],
            ),
            const SizedBox(height: 8),
            Text(
              key: const Key('face-status'),
              consent == null
                  ? 'Not set up. Read the notice and agree to begin.'
                  : enrolled
                  ? 'Agreed on ${_when(consent)}. ${_privacy.face!.count} '
                        'face templates are stored, encrypted. No photos are kept on the server.'
                  : 'Agreed on ${_when(consent)}. Your face is not enrolled yet.',
            ),
            if (consent != null && !consent.current)
              const Padding(
                padding: EdgeInsets.only(top: 8),
                child: Text(
                  'The notice has changed since you agreed.',
                  key: Key('face-old-wording'),
                ),
              ),
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 8,
              children: [
                if (consent == null)
                  FilledButton(
                    key: const Key('agree-face'),
                    onPressed: busy ? null : () => _agree('face'),
                    child: const Text('Read and agree'),
                  ),
                if (consent != null && !consent.current)
                  OutlinedButton(
                    key: const Key('reagree-face'),
                    onPressed: busy ? null : () => _agree('face'),
                    child: const Text('Read the new notice'),
                  ),
                if (consent != null && widget.enrollFace != null)
                  FilledButton.tonal(
                    key: const Key('enrol-face'),
                    onPressed: busy ? null : _enrol,
                    child: Text(enrolled ? 'Enrol again' : 'Enrol my face'),
                  ),
                if (consent != null)
                  OutlinedButton(
                    key: const Key('withdraw-face'),
                    onPressed: busy ? null : () => _withdraw('face'),
                    child: const Text('Withdraw and delete'),
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _locationCard(BuildContext context) {
    final consent = _privacy.active('location');
    final busy = _privacy.busy;
    return Card(
      key: const Key('location-card'),
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.place_outlined),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    'Location when you punch',
                    style: Theme.of(context).textTheme.titleSmall,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            Text(
              key: const Key('location-status'),
              consent == null ? 'Not agreed.' : 'Agreed on ${_when(consent)}.',
            ),
            const SizedBox(height: 8),
            if (consent == null)
              FilledButton(
                key: const Key('agree-location'),
                onPressed: busy ? null : () => _agree('location'),
                child: const Text('Read and agree'),
              )
            else
              OutlinedButton(
                key: const Key('withdraw-location'),
                onPressed: busy ? null : () => _withdraw('location'),
                child: const Text('Withdraw'),
              ),
          ],
        ),
      ),
    );
  }
}

/// The wording, in full, with the choice to agree or not now. Pops true only
/// when the person taps "I agree".
class NoticeScreen extends StatelessWidget {
  const NoticeScreen({super.key, required this.notice});

  final PrivacyNotice notice;

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(title: Text(notice.title)),
    body: SafeArea(
      child: Column(
        children: [
          Expanded(
            child: SingleChildScrollView(
              padding: const EdgeInsets.all(20),
              child: Text(notice.text, key: const Key('notice-text')),
            ),
          ),
          Padding(
            padding: const EdgeInsets.all(16),
            child: Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    key: const Key('notice-decline'),
                    onPressed: () => Navigator.pop(context, false),
                    child: const Text('Not now'),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: FilledButton(
                    key: const Key('notice-agree'),
                    onPressed: () => Navigator.pop(context, true),
                    child: const Text('I agree'),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    ),
  );
}
