/// The connected app's own version. Must equal the `version:` in pubspec.yaml
/// (a test checks this); the server's `minAppVersion` is compared against it.
const appVersion = '1.0.0';

/// Whether [version] is older than [minimum]. Both are dotted numbers like
/// `1.2.3` (a build suffix after `+`, or a `-pre` tag, is ignored). Anything
/// that isn't a version is treated as "not older": the server asking for
/// something we can't read must not lock everyone out.
bool isOlder(String version, String minimum) {
  final a = _parts(version);
  final b = _parts(minimum);
  if (a == null || b == null) return false;
  for (var i = 0; i < 3; i++) {
    if (a[i] != b[i]) return a[i] < b[i];
  }
  return false;
}

List<int>? _parts(String v) {
  final core = v.split('+').first.split('-').first.trim();
  final pieces = core.split('.');
  if (pieces.isEmpty || pieces.length > 3) return null;
  final out = <int>[];
  for (final p in pieces) {
    final n = int.tryParse(p);
    if (n == null || n < 0) return null;
    out.add(n);
  }
  while (out.length < 3) {
    out.add(0);
  }
  return out;
}
