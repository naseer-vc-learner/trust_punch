import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:intl/intl.dart';

import '../i18n/phrases.dart';
import '../i18n/ui_text.dart';
import '../models/attendance.dart';
import '../services/face_capture_service.dart';
import '../services/face_recognizer.dart';
import '../services/punch_photo_store.dart';
import '../services/punch_timings.dart';
import '../services/shift_reminders.dart';
import '../services/speech_service.dart';
import '../store/attendance_store.dart';
import 'punch_result_screen.dart';
import 'verify_screen.dart';

// Pieces the worker, kiosk and supervisor home screens share.

String formatHours(Duration d) =>
    '${d.inHours}h ${d.inMinutes.remainder(60).toString().padLeft(2, '0')}m';

/// "Warehouse 3h 10m · Head office 4h 05m", largest first.
String formatBySite(Map<String, Duration> bySite) {
  final entries = bySite.entries.toList()
    ..sort((a, b) => b.value.compareTo(a.value));
  return entries.map((e) => '${e.key} ${formatHours(e.value)}').join(' · ');
}

void showSnack(BuildContext context, String message) {
  ScaffoldMessenger.of(context)
    ..hideCurrentSnackBar()
    ..showSnackBar(SnackBar(content: Text(message)));
}

/// Proves who and where, then records the punch.
///
/// [restrictTo] set: personal phone, confirm that one face (1:1).
/// [restrictTo] null: gate phone, find the face among everyone (1:N).
/// [button]: what the worker asked for before the scan.
/// [camera]: a camera kept open between people (gate phone), if any.
/// [fullScreenResult]: show the green screen (own phone); the gate shows
/// the returned result itself, over buttons the next person can press.
/// Returns what was recorded, or null when nothing was.
Future<PunchResult?> runPunch(
  BuildContext context, {
  required AttendanceStore store,
  required FaceRecognizer recognizer,
  required SpeechService speech,
  required PunchButton button,
  Worker? restrictTo,
  FaceCaptureService? camera,
  bool remindAtShiftEnd = false,
  bool fullScreenResult = true,
}) async {
  final lang = store.languageCode;
  if (store.workers.isEmpty) {
    speech.say(Phrase.registerFaceFirst);
    showSnack(context, t(lang, T.noWorkers));
    return null;
  }
  if (store.sites.isEmpty) {
    speech.say(Phrase.addSiteFirst);
    showSnack(context, t(lang, T.noSitesYet));
    return null;
  }

  final intent = await Navigator.of(context).push<PunchIntent>(
    MaterialPageRoute(
      builder: (_) => VerifyScreen(
        store: store,
        recognizer: recognizer,
        speech: speech,
        button: button,
        restrictTo: restrictTo,
        camera: camera,
      ),
    ),
  );
  if (intent == null || !context.mounted) return null;

  // Planned again after the camera round trip: the worker's state could have
  // moved on while the verify screen was open, and the travel estimate for
  // an automatic check-out must use the moment the punch is saved.
  final now = DateTime.now();
  if (store.clockLooksWrong(now)) {
    showSnack(context, t(lang, T.clockWrong));
    return null;
  }
  final via = restrictTo != null ? PunchVia.ownPhone : PunchVia.gate;
  // Checked again at saving: the other phone could have been used meanwhile.
  if (!store.viaAllowed(intent.worker.id, via, now: now)) {
    showSnack(context,
        t(lang, via == PunchVia.gate ? T.inUseOnOwnPhone : T.inUseOnGate));
    return null;
  }
  final plan = store.planAt(intent.worker.id, intent.site, now: now);
  if (!plan.allows(intent.type)) {
    showSnack(context, t(lang, T.tryAgain));
    return null;
  }

  // Phone clock against GPS time: flagged for the supervisor, not refused,
  // since a slow GPS fix can be a little old by the time the face is matched.
  final gps = intent.gpsTime;
  final clockSuspect =
      gps != null && now.difference(gps).abs() > gpsClockTolerance;

  // The selfie is evidence, not a gate, and nothing waits for it: the punch
  // is saved with the file name now, and the file is written when the
  // selfie is ready (made in the background). If it can't be made or saved,
  // the punch stands without a photo; screens show a missing file as none.
  final photo = intent.photo;
  final timings = intent.timings;
  final photoName = photo == null
      ? null
      : PunchPhotoStore.nameFor(workerId: intent.worker.id, at: now);
  if (photo != null && photoName != null) {
    unawaited(_saveSelfieWhenReady(photo, photoName));
  }

  final saving = Stopwatch()..start();
  await store.recordPunch(
    plan,
    Punch(
      type: intent.type,
      at: now,
      workerId: intent.worker.id,
      employeeId: intent.worker.employeeId,
      workerName: intent.worker.name,
      siteId: intent.site.id,
      siteName: intent.site.name,
      latitude: intent.latitude,
      longitude: intent.longitude,
      distanceMeters: intent.distanceMeters,
      photo: photoName,
      clockSuspect: clockSuspect,
      via: via,
    ),
  );
  timings?.add('Save punch', saving.elapsed);
  timings?.finish();
  if (!context.mounted) return null;

  if (remindAtShiftEnd) {
    unawaited(
      _updateShiftReminder(lang, intent.worker, intent.site, intent.type, now),
    );
  }

  speech.say(switch (intent.type) {
    PunchType.checkIn || PunchType.breakEnd => Phrase.workStarted,
    PunchType.checkOut || PunchType.breakStart => Phrase.workFinished,
  });
  final auto = plan.autoClose;
  final result = PunchResult(
    workerName: intent.worker.name,
    type: intent.type,
    siteName: intent.site.name,
    at: now,
    photo: photo,
    timings: timings,
    autoCheckout: auto == null
        ? null
        : '${t(lang, T.autoCheckedOut).replaceAll('{site}', auto.siteName)} '
              '${DateFormat('HH:mm').format(auto.at)}',
  );
  if (fullScreenResult) {
    await Navigator.of(context).push(
      MaterialPageRoute(
        fullscreenDialog: true,
        builder: (_) => PunchSuccessScreen.of(result, lang: lang),
      ),
    );
  }
  return result;
}

Future<void> _saveSelfieWhenReady(
    Future<Uint8List?> photo, String name) async {
  final watch = Stopwatch()..start();
  try {
    final jpeg = await photo;
    if (jpeg == null) return;
    await (await PunchPhotoStore.shared()).write(name, jpeg);
    if (PunchTimings.enabled) {
      debugPrint('TIMING [${PunchTimings.mode}] selfie made + saved after the '
          'punch: ${formatTiming(watch.elapsed)}');
    }
  } catch (e) {
    debugPrint('Punch photo not saved: $e');
  }
}

/// Starting or resuming work sets a reminder for the location's shift end;
/// finishing cancels it. A break keeps it: the worker is still checked in.
Future<void> _updateShiftReminder(
  String lang,
  Worker worker,
  Site site,
  PunchType type,
  DateTime now,
) async {
  final reminders = ShiftReminders.instance;
  switch (type) {
    case PunchType.checkOut:
      await reminders.cancel(worker.id);
    case PunchType.checkIn || PunchType.breakEnd:
      final at = reminderTimeFor(site, now);
      if (at == null) {
        await reminders.cancel(worker.id);
        return;
      }
      await reminders.remind(
        workerId: worker.id,
        at: at,
        title: t(lang, T.reminderTitle).replaceAll('{site}', site.name),
        body: t(
          lang,
          T.reminderBody,
        ).replaceAll('{time}', formatShiftTime(site.shiftEndMinutes)),
      );
    case PunchType.breakStart:
      break;
  }
}

/// Rebuilds its child every second: drives the wall clock and the live
/// hours of anyone currently on the clock.
class SecondTicker extends StatefulWidget {
  const SecondTicker({super.key, required this.builder});

  final WidgetBuilder builder;

  @override
  State<SecondTicker> createState() => _SecondTickerState();
}

class _SecondTickerState extends State<SecondTicker> {
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _timer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context);
}

/// The one large button a home screen is built around.
class BigActionButton extends StatelessWidget {
  const BigActionButton({
    super.key,
    required this.color,
    required this.icon,
    required this.label,
    required this.onPressed,
  });

  final Color color;
  final IconData icon;
  final String label;
  final VoidCallback? onPressed;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: onPressed == null ? Colors.grey : color,
      borderRadius: BorderRadius.circular(24),
      elevation: 3,
      child: InkWell(
        onTap: onPressed,
        borderRadius: BorderRadius.circular(24),
        child: SizedBox(
          height: 180,
          width: double.infinity,
          child: Column(
            mainAxisAlignment: MainAxisAlignment.center,
            children: [
              Icon(icon, size: 72, color: Colors.white),
              const SizedBox(height: 12),
              Text(
                label,
                textAlign: TextAlign.center,
                style: const TextStyle(
                  color: Colors.white,
                  fontSize: 24,
                  fontWeight: FontWeight.bold,
                  letterSpacing: 1.2,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Live wall clock. Rebuilt by a surrounding [SecondTicker].
class ClockCard extends StatelessWidget {
  const ClockCard({super.key});

  static final _time = DateFormat('HH:mm:ss');
  static final _date = DateFormat('EEEE, d MMMM yyyy');

  @override
  Widget build(BuildContext context) {
    final now = DateTime.now();
    return Column(
      children: [
        Text(
          _time.format(now),
          style: Theme.of(context).textTheme.displayMedium?.copyWith(
            fontFeatures: const [FontFeature.tabularFigures()],
            fontWeight: FontWeight.w300,
          ),
        ),
        Text(_date.format(now), style: Theme.of(context).textTheme.bodyMedium),
      ],
    );
  }
}

/// Today's status, hours and flags for one worker.
class WorkerCard extends StatelessWidget {
  const WorkerCard({super.key, required this.store, required this.worker});

  final AttendanceStore store;
  final Worker worker;

  @override
  Widget build(BuildContext context) {
    final today = DateTime.now();
    final lang = store.languageCode;
    final status = store.statusOf(worker.id);
    final worked = store.workedOn(worker.id, today);
    final onBreakFor = store.breakOn(worker.id, today);
    final bySite = store.workedBySiteOn(worker.id, today);
    final onLeave = store.leaveOn(worker.id, today) != null;
    final flags = store.flagsFor(worker.id, today);
    final travel = store.travelOn(worker.id, today);
    // Role · job · project, one line per project the worker is on.
    final assignment = [
      for (final a in worker.assignments)
        [
          a.role,
          a.job,
          store.projectById(a.projectId)?.name ?? '',
        ].where((s) => s.isNotEmpty).join(' · '),
    ].where((s) => s.isNotEmpty).join('\n');

    final scheme = Theme.of(context).colorScheme;
    final (color, icon, label) = switch (status) {
      WorkerStatus.working => (
        scheme.primaryContainer,
        Icons.check_circle,
        t(lang, T.checkedIn),
      ),
      WorkerStatus.onBreak => (
        const Color(0xFFFFE0B2),
        Icons.free_breakfast,
        t(lang, T.onBreak),
      ),
      WorkerStatus.off => (
        scheme.surfaceContainerHighest,
        Icons.pause_circle_outline,
        t(lang, T.notCheckedIn),
      ),
    };

    return Card(
      color: color,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(icon),
                const SizedBox(width: 8),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        worker.name,
                        style: Theme.of(context).textTheme.titleMedium,
                      ),
                      if (worker.employeeId.isNotEmpty)
                        Text(
                          worker.employeeId,
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                      if (assignment.isNotEmpty)
                        Text(
                          assignment,
                          style: Theme.of(context).textTheme.bodySmall,
                        ),
                    ],
                  ),
                ),
              ],
            ),
            const Divider(height: 24),
            // Work and break are shown apart on purpose: one total invites the
            // question of whether the break is inside it or not.
            Row(
              children: [
                Expanded(
                  child: _Stat(
                    icon: Icons.work_outline,
                    label: t(lang, T.workedToday),
                    value: formatHours(worked),
                    emphasised: true,
                  ),
                ),
                Expanded(
                  child: _Stat(
                    icon: Icons.free_breakfast,
                    label: t(lang, T.breakTime),
                    value: formatHours(onBreakFor),
                  ),
                ),
              ],
            ),
            if (bySite.isNotEmpty) ...[
              const SizedBox(height: 8),
              Text(
                '${t(lang, T.hoursBySite)}: ${formatBySite(bySite)}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
            // Time between leaving one location and arriving at the next:
            // shown, but not counted in the hours above.
            if (travel > Duration.zero) ...[
              const SizedBox(height: 4),
              Text(
                '${t(lang, T.travel)}: ${formatHours(travel)}',
                style: Theme.of(context).textTheme.bodySmall,
              ),
            ],
            const SizedBox(height: 12),
            Wrap(
              spacing: 6,
              children: [
                if (flags.autoCheckout)
                  Chip(
                    avatar: const Icon(Icons.swap_horiz, size: 18),
                    label: Text(t(lang, T.autoCheckoutFlag)),
                    backgroundColor: scheme.secondaryContainer,
                    visualDensity: VisualDensity.compact,
                  ),
                if (flags.clockSuspect)
                  Chip(
                    avatar: const Icon(Icons.schedule, size: 18),
                    label: Text(t(lang, T.clockFlag)),
                    backgroundColor: scheme.errorContainer,
                    visualDensity: VisualDensity.compact,
                  ),
                if (flags.corrected)
                  Chip(
                    avatar: const Icon(Icons.edit_calendar, size: 18),
                    label: Text(t(lang, T.correctedFlag)),
                    visualDensity: VisualDensity.compact,
                  ),
                // "Not working" says nothing new beside "On leave"; but a
                // worker on leave who clocked in anyway keeps both chips.
                if (!(onLeave && status == WorkerStatus.off))
                  Chip(
                    label: Text(label),
                    visualDensity: VisualDensity.compact,
                  ),
                if (onLeave)
                  Chip(
                    avatar: const Icon(Icons.event_busy, size: 18),
                    label: Text(t(lang, T.onLeave)),
                    visualDensity: VisualDensity.compact,
                  ),
                if (flags.late)
                  Chip(
                    label: Text(t(lang, T.lateFlag)),
                    backgroundColor: scheme.errorContainer,
                    visualDensity: VisualDensity.compact,
                  ),
                if (flags.overtime)
                  Chip(
                    label: Text(t(lang, T.overtimeFlag)),
                    backgroundColor: scheme.tertiaryContainer,
                    visualDensity: VisualDensity.compact,
                  ),
                if (flags.short)
                  Chip(
                    label: Text(t(lang, T.shortFlag)),
                    backgroundColor: scheme.secondaryContainer,
                    visualDensity: VisualDensity.compact,
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

class _Stat extends StatelessWidget {
  const _Stat({
    required this.icon,
    required this.label,
    required this.value,
    this.emphasised = false,
  });

  final IconData icon;
  final String label;
  final String value;
  final bool emphasised;

  @override
  Widget build(BuildContext context) {
    final text = Theme.of(context).textTheme;
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Icon(icon, size: 16),
            const SizedBox(width: 4),
            Flexible(
              child: Text(
                label,
                style: text.labelMedium,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          ],
        ),
        const SizedBox(height: 2),
        Text(
          value,
          style: emphasised
              ? text.headlineSmall?.copyWith(fontWeight: FontWeight.bold)
              : text.titleLarge,
        ),
      ],
    );
  }
}

/// "Listen again" plus the language chips. Picking a language changes the
/// whole app and speaks the first instruction in it.
class VoiceBar extends StatelessWidget {
  const VoiceBar({super.key, required this.store, required this.speech});

  final AttendanceStore store;
  final SpeechService speech;

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        OutlinedButton.icon(
          onPressed: () => speech.say(Phrase.startWork),
          icon: const Icon(Icons.volume_up, size: 28),
          label: Text(t(store.languageCode, T.listenAgain)),
          style: OutlinedButton.styleFrom(
            minimumSize: const Size.fromHeight(52),
          ),
        ),
        const SizedBox(height: 8),
        LanguageChips(store: store, speech: speech),
      ],
    );
  }
}

class LanguageChips extends StatelessWidget {
  const LanguageChips({super.key, required this.store, required this.speech});

  final AttendanceStore store;
  final SpeechService speech;

  @override
  Widget build(BuildContext context) {
    return SingleChildScrollView(
      scrollDirection: Axis.horizontal,
      child: Row(
        children: supportedLanguages.map((language) {
          return Padding(
            padding: const EdgeInsetsDirectional.only(end: 8),
            child: ChoiceChip(
              selected: language.code == store.languageCode,
              avatar: speech.canSpeak(language.code)
                  ? null
                  : const Icon(Icons.volume_off, size: 18),
              label: Text(language.nativeName),
              onSelected: (_) async {
                await store.setLanguage(language.code);
                await speech.setLanguage(language.code);
                await speech.say(Phrase.startWork);
              },
            ),
          );
        }).toList(),
      ),
    );
  }
}
