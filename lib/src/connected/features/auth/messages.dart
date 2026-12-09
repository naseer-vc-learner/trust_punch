import '../../core/api/server_api.dart';

/// What to tell a person when a call to the server failed. Plain words; the
/// server's own detail is used where it is meant for people.
String messageFor(ServerException e) => switch (e.problem) {
  ServerProblem.unreachable =>
    'Can\'t reach the server. Check the Wi-Fi and try again.',
  ServerProblem.badCredentials =>
    'Wrong username or password, or the account is locked for a while.',
  ServerProblem.tooManyAttempts =>
    'Too many tries. Wait a few minutes and try again.',
  ServerProblem.signedOut => 'You were signed out. Please sign in again.',
  ServerProblem.passwordChangeRequired => 'Choose your own password first.',
  ServerProblem.mfaSetupRequired =>
    'Two-factor sign-in has to be set up first.',
  ServerProblem.stepUpRequired =>
    'Please confirm with a code from your authenticator app.',
  ServerProblem.invalid || ServerProblem.refused => e.message,
  _ => 'Something went wrong. Try again.',
};
