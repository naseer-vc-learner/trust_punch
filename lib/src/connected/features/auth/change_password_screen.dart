import 'package:flutter/material.dart';

import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import 'messages.dart';

/// Someone else chose this password (whoever made the account), so the person
/// has to choose their own before anything else works. The server refuses
/// every other call until they do.
class ChangePasswordScreen extends StatefulWidget {
  const ChangePasswordScreen({super.key, required this.session});

  final AuthSession session;

  @override
  State<ChangePasswordScreen> createState() => _ChangePasswordScreenState();
}

class _ChangePasswordScreenState extends State<ChangePasswordScreen> {
  final _current = TextEditingController();
  final _next = TextEditingController();
  final _again = TextEditingController();
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _current.dispose();
    _next.dispose();
    _again.dispose();
    super.dispose();
  }

  Future<void> _save() async {
    if (_next.text != _again.text) {
      setState(() => _error = 'The two new passwords are different.');
      return;
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await widget.session.changePassword(_current.text, _next.text);
    } on ServerException catch (e) {
      if (mounted) {
        setState(
          () => _error = e.problem == ServerProblem.invalid
              ? e.message
              : messageFor(e),
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _field(String key, String label, TextEditingController c) => Padding(
    padding: const EdgeInsets.only(bottom: 12),
    child: TextField(
      key: Key(key),
      controller: c,
      enabled: !_busy,
      obscureText: true,
      decoration: InputDecoration(labelText: label),
    ),
  );

  @override
  Widget build(BuildContext context) => Scaffold(
    appBar: AppBar(
      title: const Text('Choose your password'),
      actions: [
        TextButton(
          onPressed: _busy ? null : widget.session.signOut,
          child: const Text('Sign out'),
        ),
      ],
    ),
    body: SafeArea(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(24),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            const Text(
              'Your password was set by someone else. Choose your own '
              'now: at least 12 characters, not a common one.',
            ),
            const SizedBox(height: 16),
            _field('current', 'Password you were given', _current),
            _field('new', 'New password', _next),
            _field('again', 'New password again', _again),
            if (_error != null)
              Padding(
                padding: const EdgeInsets.only(bottom: 12),
                child: Text(
                  _error!,
                  key: const Key('error'),
                  style: TextStyle(color: Theme.of(context).colorScheme.error),
                ),
              ),
            FilledButton(
              key: const Key('save'),
              onPressed: _busy ? null : _save,
              child: const Text('Save password'),
            ),
          ],
        ),
      ),
    ),
  );
}
