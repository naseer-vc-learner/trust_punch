import 'package:flutter/material.dart';

/// A full-screen message with one or two actions.
class _Notice extends StatelessWidget {
  const _Notice({
    required this.icon,
    required this.title,
    required this.text,
    this.actions = const [],
  });

  final IconData icon;
  final String title;
  final String text;
  final List<Widget> actions;

  @override
  Widget build(BuildContext context) => Scaffold(
    body: SafeArea(
      child: Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Icon(
                  icon,
                  size: 56,
                  color: Theme.of(context).colorScheme.primary,
                ),
                const SizedBox(height: 16),
                Text(
                  title,
                  textAlign: TextAlign.center,
                  style: Theme.of(context).textTheme.headlineSmall,
                ),
                const SizedBox(height: 12),
                Text(text, textAlign: TextAlign.center),
                const SizedBox(height: 24),
                ...actions,
              ],
            ),
          ),
        ),
      ),
    ),
  );
}

/// The server no longer accepts this version of the app.
class UpdateRequiredScreen extends StatelessWidget {
  const UpdateRequiredScreen({
    super.key,
    required this.minimum,
    required this.current,
  });

  final String minimum;
  final String current;

  @override
  Widget build(BuildContext context) => _Notice(
    icon: Icons.system_update_outlined,
    title: 'Update needed',
    text:
        'This app (version $current) is too old to talk to the server, '
        'which needs version $minimum or newer. Install the latest '
        'version, then open the app again.',
  );
}

/// This role must use two-factor sign-in, which isn't set up yet. Until it is,
/// the server lets the account do nothing else.
class MfaSetupNeededScreen extends StatelessWidget {
  const MfaSetupNeededScreen({super.key, required this.onSignOut});

  final VoidCallback onSignOut;

  @override
  Widget build(BuildContext context) => _Notice(
    icon: Icons.security_outlined,
    title: 'Two-factor sign-in needed',
    text:
        'Your role has to use two-factor sign-in (an authenticator app) '
        'and it isn\'t set up yet. Ask the person who runs the server '
        'to set it up for you, then sign in again.',
    actions: [
      OutlinedButton(onPressed: onSignOut, child: const Text('Sign out')),
    ],
  );
}

/// Signed in, but no role has been given yet.
class NoAccessScreen extends StatelessWidget {
  const NoAccessScreen({super.key, required this.onSignOut, this.onRefresh});

  final VoidCallback onSignOut;
  final VoidCallback? onRefresh;

  @override
  Widget build(BuildContext context) => _Notice(
    icon: Icons.lock_outline,
    title: 'No access yet',
    text:
        'You are signed in, but no role has been given to your '
        'account. Ask your manager, then check again.',
    actions: [
      if (onRefresh != null)
        FilledButton(onPressed: onRefresh, child: const Text('Check again')),
      const SizedBox(height: 8),
      OutlinedButton(onPressed: onSignOut, child: const Text('Sign out')),
    ],
  );
}
