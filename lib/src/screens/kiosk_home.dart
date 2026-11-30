import 'package:flutter/material.dart';

import 'dart:async';

import '../i18n/ui_text.dart';
import '../models/attendance.dart';
import '../services/face_capture_service.dart';
import '../services/face_recognizer.dart';
import '../services/speech_service.dart';
import '../store/attendance_store.dart';
import 'approvals_screens.dart' show requestCorrectionFlow;
import 'leave_screen.dart';
import 'punch_result_screen.dart' show GateResultBanner, PunchResult;
import 'shared_widgets.dart';

/// The shared tablet at a site gate. Two buttons, pressed as the worker
/// walks up: IN / OUT (whichever is next for them) or BREAK (start or end).
/// The phone cannot know who it is until it has looked (1:N), but it
/// already knows what they want, so the face check never stops to ask.
///
/// The camera and face model stay warm between people, so each scan starts
/// at once. Nothing here changes setup, and the leave list is not shown — a
/// gate screen anyone can read is no place for other people's sick-leave
/// reasons.
class KioskHome extends StatefulWidget {
  const KioskHome({
    super.key,
    required this.store,
    required this.recognizer,
    required this.speech,
    required this.onSwitchRole,
    this.debugRunPunch,
  });

  final AttendanceStore store;
  final FaceRecognizer recognizer;
  final SpeechService speech;
  final VoidCallback onSwitchRole;

  /// Tests only: stands in for the scan (there is no camera in tests).
  @visibleForTesting
  final Future<PunchResult?> Function(PunchButton button)? debugRunPunch;

  /// How long the last result stays above the buttons. Nobody waits for it:
  /// the next person presses their button whenever they are ready.
  static const resultShownFor = Duration(seconds: 6);

  @override
  State<KioskHome> createState() => _KioskHomeState();
}

class _KioskHomeState extends State<KioskHome> {
  FaceCaptureService? _camera;
  Future<void>? _warming;
  bool _punching = false;
  late final AppLifecycleListener _lifecycle;

  AttendanceStore get store => widget.store;
  FaceRecognizer get recognizer => widget.recognizer;
  SpeechService get speech => widget.speech;
  VoidCallback get onSwitchRole => widget.onSwitchRole;

  @override
  void initState() {
    super.initState();
    _lifecycle = AppLifecycleListener(
      // A hidden app should not hold the camera; it opens again on return.
      onHide: () {
        if (!_punching) unawaited(_release());
      },
      onShow: _warmUp,
    );
    WidgetsBinding.instance.addPostFrameCallback((_) => _warmUp());
  }

  @override
  void dispose() {
    _resultTimer?.cancel();
    _lifecycle.dispose();
    unawaited(_release());
    super.dispose();
  }

  void _warmUp() {
    if (_camera != null || _warming != null || !mounted) return;
    recognizer.load().catchError((Object e) {
      // The scan loads it again and reports the problem there.
      debugPrint('Face model warm-up failed: $e');
    });
    final camera = FaceCaptureService();
    _warming = camera.initialize().then((_) {
      if (mounted) {
        _camera = camera;
      } else {
        unawaited(camera.dispose());
      }
    }).catchError((Object e) {
      // No warm camera: each scan then opens its own, as before.
      debugPrint('Kiosk camera warm-up failed: $e');
      unawaited(camera.dispose());
    }).whenComplete(() => _warming = null);
  }

  Future<void> _release() async {
    final camera = _camera;
    _camera = null;
    await camera?.dispose();
  }

  Future<void> _punch(PunchButton button) async {
    if (_punching) return;
    _punching = true;
    // The previous person's result goes as soon as the next one starts.
    _showResult(null);
    try {
      final test = widget.debugRunPunch;
      final result = test != null
          ? await test(button)
          : await runPunch(
              context,
              store: store,
              recognizer: recognizer,
              speech: speech,
              button: button,
              // Only a camera that finished opening; otherwise the scan
              // opens one.
              camera: _camera,
              fullScreenResult: false,
            );
      if (result != null) _showResult(result);
    } finally {
      _punching = false;
    }
  }

  PunchResult? _result;
  Timer? _resultTimer;

  void _showResult(PunchResult? result) {
    _resultTimer?.cancel();
    if (!mounted) return;
    setState(() => _result = result);
    if (result != null) {
      _resultTimer =
          Timer(KioskHome.resultShownFor, () => _showResult(null));
    }
  }

  @override
  Widget build(BuildContext context) {
    final lang = store.languageCode;

    return Scaffold(
      appBar: AppBar(
        title: Text(t(lang, T.roleKiosk)),
        actions: [
          IconButton(
            tooltip: t(lang, T.switchRole),
            icon: const Icon(Icons.switch_account),
            onPressed: onSwitchRole,
          ),
        ],
      ),
      body: SecondTicker(
        builder: (context) => ListView(
          padding: const EdgeInsets.all(16),
          children: [
            // The last result takes the clock's place for a few seconds;
            // the buttons below stay where they are, and live.
            AnimatedSwitcher(
              duration: const Duration(milliseconds: 200),
              child: switch (_result) {
                final result? => GateResultBanner(
                    key: ValueKey(result),
                    result: result,
                    lang: lang,
                    onDismiss: () => _showResult(null),
                  ),
                null => const ClockCard(),
              },
            ),
            const SizedBox(height: 20),
            BigActionButton(
              color: const Color(0xFF00696D),
              icon: Icons.swap_vert,
              label: t(lang, T.gateInOut),
              onPressed: () => _punch(PunchButton.inOut),
            ),
            const SizedBox(height: 12),
            BigActionButton(
              color: const Color(0xFFEF6C00),
              icon: Icons.free_breakfast,
              label: t(lang, T.gateBreak),
              onPressed: () => _punch(PunchButton.breakToggle),
            ),
            const SizedBox(height: 12),
            OutlinedButton.icon(
              icon: const Icon(Icons.event_busy),
              label: Text(t(lang, T.requestLeave)),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(52),
              ),
              onPressed: () => requestLeaveFlow(context, store),
            ),
            const SizedBox(height: 8),
            OutlinedButton.icon(
              icon: const Icon(Icons.edit_calendar),
              label: Text(t(lang, T.fixPunch)),
              style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(52),
              ),
              onPressed: () => requestCorrectionFlow(context, store),
            ),
            const SizedBox(height: 12),
            VoiceBar(store: store, speech: speech),
            const SizedBox(height: 20),
            Text(t(lang, T.today),
                style: Theme.of(context).textTheme.titleMedium),
            const SizedBox(height: 8),
            if (store.workers.isEmpty)
              Padding(
                padding: const EdgeInsets.symmetric(vertical: 24),
                child: Center(child: Text(t(lang, T.noWorkers))),
              )
            else
              for (final worker in store.workers)
                WorkerCard(store: store, worker: worker),
          ],
        ),
      ),
    );
  }
}
