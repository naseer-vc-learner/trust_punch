import 'package:flutter/material.dart';

import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';

/// Runs [call] with the person's session. Some actions (approving) ask for a
/// fresh two-factor code from someone who has two-factor: when the server says
/// so, this asks for the code, confirms the session with it and tries once
/// more. Returns null if the person backs out of the code box. A wrong code
/// comes back as the server's own refusal, for the caller to show.
Future<T?> withStepUp<T>(
  BuildContext context,
  AuthSession session,
  ServerApi api,
  Future<T> Function(String token) call,
) async {
  try {
    return await session.authorized(call);
  } on ServerException catch (e) {
    if (e.problem != ServerProblem.stepUpRequired) rethrow;
    if (!context.mounted) return null;
    final code = await showDialog<String>(
      context: context,
      builder: (context) => const _CodeDialog(),
    );
    if (code == null) return null;
    await session.authorized((t) => api.mfaStepUp(t, code));
    return session.authorized(call);
  }
}

class _CodeDialog extends StatefulWidget {
  const _CodeDialog();

  @override
  State<_CodeDialog> createState() => _CodeDialogState();
}

class _CodeDialogState extends State<_CodeDialog> {
  final _code = TextEditingController();

  @override
  void dispose() {
    _code.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
    title: const Text('Confirm it is you'),
    content: TextField(
      key: const Key('step-up-code'),
      controller: _code,
      autofocus: true,
      keyboardType: TextInputType.number,
      maxLength: 20,
      decoration: const InputDecoration(
        labelText: 'Code from your authenticator app',
      ),
    ),
    actions: [
      TextButton(
        onPressed: () => Navigator.pop(context),
        child: const Text('Cancel'),
      ),
      FilledButton(
        key: const Key('step-up-confirm'),
        onPressed: () {
          final code = _code.text.trim();
          if (code.length >= 6) Navigator.pop(context, code);
        },
        child: const Text('Confirm'),
      ),
    ],
  );
}
