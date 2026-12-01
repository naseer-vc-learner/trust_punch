import 'package:flutter/material.dart';

import '../../core/api/server_api.dart';
import '../../core/session/auth_session.dart';
import 'messages.dart';

/// Username and password, then (for roles that need it) a code from the
/// authenticator app. A successful sign-in changes [AuthSession.state]; the
/// gate shows the right home, this screen does nothing else.
class SignInScreen extends StatefulWidget {
  const SignInScreen({super.key, required this.session, this.openPunching});

  final AuthSession session;

  /// The phone's existing punching screens (no account needed, as before).
  final VoidCallback? openPunching;

  @override
  State<SignInScreen> createState() => _SignInScreenState();
}

class _SignInScreenState extends State<SignInScreen> {
  final _user = TextEditingController();
  final _password = TextEditingController();
  final _code = TextEditingController();
  bool _needsCode = false;
  bool _busy = false;
  bool _hide = true;
  String? _error;

  @override
  void dispose() {
    _user.dispose();
    _password.dispose();
    _code.dispose();
    super.dispose();
  }

  Future<void> _submit() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      if (_needsCode) {
        await widget.session.verifyCode(_code.text);
      } else {
        final step = await widget.session.signIn(_user.text, _password.text);
        if (step == SignInStep.needsCode && mounted) {
          setState(() => _needsCode = true);
        }
      }
    } on ServerException catch (e) {
      if (mounted) setState(() => _error = messageFor(e));
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  void _back() => setState(() {
    _needsCode = false;
    _code.clear();
    _error = null;
  });

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      body: SafeArea(
        child: Center(
          child: SingleChildScrollView(
            padding: const EdgeInsets.all(24),
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 420),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Icon(
                    Icons.verified_user_outlined,
                    size: 56,
                    color: theme.colorScheme.primary,
                  ),
                  const SizedBox(height: 12),
                  Text(
                    'TrustPunch',
                    textAlign: TextAlign.center,
                    style: theme.textTheme.headlineMedium,
                  ),
                  const SizedBox(height: 4),
                  Text(
                    _needsCode ? 'Two-factor code' : 'Sign in',
                    textAlign: TextAlign.center,
                    style: theme.textTheme.titleMedium,
                  ),
                  const SizedBox(height: 24),
                  if (!_needsCode) ...[
                    TextField(
                      key: const Key('username'),
                      controller: _user,
                      enabled: !_busy,
                      autofillHints: const [AutofillHints.username],
                      textInputAction: TextInputAction.next,
                      autocorrect: false,
                      enableSuggestions: false,
                      decoration: const InputDecoration(labelText: 'Username'),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      key: const Key('password'),
                      controller: _password,
                      enabled: !_busy,
                      obscureText: _hide,
                      autofillHints: const [AutofillHints.password],
                      onSubmitted: (_) => _submit(),
                      decoration: InputDecoration(
                        labelText: 'Password',
                        suffixIcon: IconButton(
                          tooltip: _hide ? 'Show' : 'Hide',
                          icon: Icon(
                            _hide
                                ? Icons.visibility_outlined
                                : Icons.visibility_off_outlined,
                          ),
                          onPressed: () => setState(() => _hide = !_hide),
                        ),
                      ),
                    ),
                  ] else ...[
                    const Text(
                      'Enter the 6-digit code from your authenticator app '
                      '(or a recovery code).',
                      textAlign: TextAlign.center,
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      key: const Key('code'),
                      controller: _code,
                      enabled: !_busy,
                      autofocus: true,
                      keyboardType: TextInputType.visiblePassword,
                      autocorrect: false,
                      enableSuggestions: false,
                      onSubmitted: (_) => _submit(),
                      decoration: const InputDecoration(labelText: 'Code'),
                    ),
                  ],
                  if (_error != null) ...[
                    const SizedBox(height: 12),
                    Text(
                      _error!,
                      key: const Key('error'),
                      textAlign: TextAlign.center,
                      style: TextStyle(color: theme.colorScheme.error),
                    ),
                  ],
                  const SizedBox(height: 20),
                  FilledButton(
                    key: const Key('submit'),
                    onPressed: _busy ? null : _submit,
                    child: _busy
                        ? const SizedBox.square(
                            dimension: 20,
                            child: CircularProgressIndicator(strokeWidth: 2),
                          )
                        : Text(_needsCode ? 'Verify' : 'Sign in'),
                  ),
                  if (_needsCode)
                    TextButton(
                      onPressed: _busy ? null : _back,
                      child: const Text('Back'),
                    ),
                  if (widget.openPunching != null && !_needsCode) ...[
                    const SizedBox(height: 24),
                    OutlinedButton.icon(
                      key: const Key('open-punching'),
                      onPressed: _busy ? null : widget.openPunching,
                      icon: const Icon(Icons.fingerprint),
                      label: const Text('Punch on this phone'),
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
