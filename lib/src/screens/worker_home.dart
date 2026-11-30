import 'package:flutter/material.dart';

import '../i18n/ui_text.dart';
import '../models/attendance.dart';
import '../services/face_recognizer.dart';
import '../services/speech_service.dart';
import '../services/supervisor_lock.dart';
import '../store/attendance_store.dart';
import 'approvals_screens.dart' show requestCorrectionFlow;
import 'calendar_screen.dart';
import 'leave_screen.dart';
import 'shared_widgets.dart';

/// One person's own phone: big buttons that already say what each will do
/// (the phone knows its owner's status), their own day, their own calendar
/// and their own leave. The choice is made before the scan, so the face
/// check never stops to ask.
///
/// The face check is 1:1 against the phone's owner, which the supervisor
/// sets in the supervisor screens.
class WorkerHome extends StatelessWidget {
  const WorkerHome({
    super.key,
    required this.store,
    required this.lock,
    required this.recognizer,
    required this.speech,
    required this.onSwitchRole,
  });

  final AttendanceStore store;
  final SupervisorLock lock;
  final FaceRecognizer recognizer;
  final SpeechService speech;
  final VoidCallback onSwitchRole;

  @override
  Widget build(BuildContext context) {
    final lang = store.languageCode;
    final me = store.activeWorker;

    return Scaffold(
      appBar: AppBar(
        title: Text(me?.name ?? t(lang, T.roleWorker)),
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
            const ClockCard(),
            const SizedBox(height: 20),
            if (me == null)
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(24),
                  child: Column(
                    children: [
                      const Icon(Icons.face_retouching_off, size: 56),
                      const SizedBox(height: 12),
                      Text(
                        t(lang, T.askSupervisor),
                        textAlign: TextAlign.center,
                        style: Theme.of(context).textTheme.titleMedium,
                      ),
                    ],
                  ),
                ),
              )
            else ...[
              _PunchButtons(
                status: store.statusOf(me.id),
                lang: lang,
                onPressed: (button) => runPunch(
                  context,
                  store: store,
                  recognizer: recognizer,
                  speech: speech,
                  button: button,
                  restrictTo: me,
                  // A personal phone: remind its owner at shift end.
                  remindAtShiftEnd: true,
                ),
              ),
              const SizedBox(height: 16),
              WorkerCard(store: store, worker: me),
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton.icon(
                      icon: const Icon(Icons.calendar_month),
                      label: Text(t(lang, T.myAttendance)),
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size.fromHeight(52),
                      ),
                      onPressed: () => Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => CalendarScreen(
                            store: store,
                            lock: lock,
                            onlyWorker: me,
                          ),
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: OutlinedButton.icon(
                      icon: const Icon(Icons.event_busy),
                      label: Text(t(lang, T.requestLeave)),
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size.fromHeight(52),
                      ),
                      onPressed: () => Navigator.of(context).push(
                        MaterialPageRoute(
                          builder: (_) => LeaveScreen(
                            store: store,
                            lock: lock,
                            onlyWorker: me,
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                icon: const Icon(Icons.edit_calendar),
                label: Text(t(lang, T.fixPunch)),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size.fromHeight(52),
                ),
                onPressed: () =>
                    requestCorrectionFlow(context, store, fixedWorker: me),
              ),
            ],
            const SizedBox(height: 16),
            VoiceBar(store: store, speech: speech),
          ],
        ),
      ),
    );
  }
}

/// What the owner can do next, each as its own big button: green to start,
/// red to finish, orange for a break. Off the clock there is only start.
class _PunchButtons extends StatelessWidget {
  const _PunchButtons({
    required this.status,
    required this.lang,
    required this.onPressed,
  });

  final WorkerStatus status;
  final String lang;
  final ValueChanged<PunchButton> onPressed;

  @override
  Widget build(BuildContext context) {
    Widget start() => BigActionButton(
          color: const Color(0xFF2E7D32),
          icon: Icons.login,
          label: t(lang, T.startWorkBig),
          onPressed: () => onPressed(PunchButton.inOut),
        );
    Widget finish() => BigActionButton(
          color: const Color(0xFFC62828),
          icon: Icons.logout,
          label: t(lang, T.finishWorkBig),
          onPressed: () => onPressed(PunchButton.inOut),
        );
    Widget breakButton(T label, IconData icon) => BigActionButton(
          color: const Color(0xFFEF6C00),
          icon: icon,
          label: t(lang, label),
          onPressed: () => onPressed(PunchButton.breakToggle),
        );
    return Column(
      children: switch (status) {
        WorkerStatus.off => [start()],
        WorkerStatus.working => [
            finish(),
            const SizedBox(height: 12),
            breakButton(T.takeBreak, Icons.free_breakfast),
          ],
        // Back from the break first: that is the usual next step.
        WorkerStatus.onBreak => [
            breakButton(T.endBreak, Icons.work_outline),
            const SizedBox(height: 12),
            finish(),
          ],
      },
    );
  }
}
