import 'package:flutter/foundation.dart';
import 'package:safe_device/safe_device.dart';

/// Checks that the phone itself can be believed.
///
/// Both of these defeat the geofence completely if ignored: a fake-GPS app
/// puts you at the site from home, and a jailbroken phone can run one without
/// any of the usual restrictions. An attendance record is only worth as much
/// as the device that produced it.
class IntegrityService {
  // Shared by every punch: the answer does not change while the app runs,
  // and asking takes a noticeable moment the first time.
  static Future<bool>? _result;

  /// Starts the check early (when a home screen opens) so the first punch
  /// does not wait for it.
  static void warmUp() => IntegrityService().isCompromised();

  Future<bool> isCompromised() => _result ??= _check();

  static Future<bool> _check() async {
    try {
      final jailbroken = await SafeDevice.isJailBroken;
      final realDevice = await SafeDevice.isRealDevice;
      return jailbroken || !realDevice;
    } catch (e) {
      // A detection library that fails should not lock everyone out.
      debugPrint('Integrity check failed: $e');
      return false;
    }
  }
}
