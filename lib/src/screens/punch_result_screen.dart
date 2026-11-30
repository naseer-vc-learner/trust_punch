import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';

import '../i18n/ui_text.dart';
import '../models/attendance.dart';
import '../services/punch_photo_store.dart';
import '../services/punch_timings.dart';

const _green = Color(0xFF2E7D32);
const _red = Color(0xFFC62828);

/// The whole screen turns green after a punch: who, what, where, when, and
/// the photo just taken. Readable from a distance and without reading — the
/// colour and the tick say it worked.
///
/// What a punch recorded, for the green screen (own phone) or the gate's
/// result banner.
class PunchResult {
  const PunchResult({
    required this.workerName,
    required this.type,
    required this.siteName,
    required this.at,
    this.photo,
    this.timings,
    this.autoCheckout,
  });

  final String workerName;
  final PunchType type;
  final String siteName;
  final DateTime at;
  final Future<Uint8List?>? photo;
  final PunchTimings? timings;

  /// "Gate A: automatic check-out at 11:50", when moving location closed
  /// another one.
  final String? autoCheckout;
}

/// "Started work", "Finished work", "On break", "Back at work".
String punchActionLabel(String lang, PunchType type) => t(lang, switch (type) {
      PunchType.checkIn => T.checkInLabel,
      PunchType.checkOut => T.checkOutLabel,
      PunchType.breakStart => T.onBreak,
      PunchType.breakEnd => T.checkedIn,
    });

/// The gate phone's result: green, big enough to read from a step away,
/// shown above the IN / OUT and BREAK buttons, which stay live, so the next
/// person can press theirs at once instead of waiting for a full screen to
/// close.
class GateResultBanner extends StatelessWidget {
  const GateResultBanner({
    super.key,
    required this.result,
    required this.lang,
    this.onDismiss,
  });

  final PunchResult result;
  final String lang;
  final VoidCallback? onDismiss;

  @override
  Widget build(BuildContext context) {
    const white = Colors.white;
    final timings = result.timings;
    return Material(
      color: _green,
      borderRadius: BorderRadius.circular(16),
      child: InkWell(
        borderRadius: BorderRadius.circular(16),
        onTap: onDismiss,
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  Stack(
                    alignment: Alignment.bottomRight,
                    children: [
                      FutureBuilder<Uint8List?>(
                        future: result.photo,
                        builder: (context, snapshot) {
                          final photo = snapshot.data;
                          return CircleAvatar(
                            radius: 36,
                            backgroundColor: Colors.white24,
                            backgroundImage:
                                photo == null ? null : MemoryImage(photo),
                            child: photo == null
                                ? const Icon(Icons.person,
                                    size: 40, color: white)
                                : null,
                          );
                        },
                      ),
                      const CircleAvatar(
                        radius: 13,
                        backgroundColor: white,
                        child: Icon(Icons.check, size: 18, color: _green),
                      ),
                    ],
                  ),
                  const SizedBox(width: 16),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          result.workerName,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            color: white,
                            fontSize: 26,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        Text(
                          punchActionLabel(lang, result.type),
                          style: const TextStyle(color: white, fontSize: 20),
                        ),
                        Text(
                          '${result.siteName} · '
                          '${DateFormat('HH:mm').format(result.at)}',
                          style: const TextStyle(
                              color: Colors.white70, fontSize: 16),
                        ),
                      ],
                    ),
                  ),
                  if (timings != null)
                    IconButton(
                      tooltip: 'Timings',
                      color: white,
                      icon: const Icon(Icons.timer_outlined),
                      onPressed: () => showModalBottomSheet<void>(
                        context: context,
                        backgroundColor: _green,
                        builder: (context) => Padding(
                          padding: const EdgeInsets.all(16),
                          child: PunchTimingsPanel(timings: timings),
                        ),
                      ),
                    ),
                ],
              ),
              if (result.autoCheckout case final note?) ...[
                const SizedBox(height: 8),
                Row(
                  children: [
                    const Icon(Icons.swap_horiz, color: white),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(note,
                          style: const TextStyle(color: white, fontSize: 15)),
                    ),
                  ],
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

/// Closes itself after [showFor] (or on any tap).
class PunchSuccessScreen extends StatefulWidget {
  const PunchSuccessScreen({
    super.key,
    required this.lang,
    required this.workerName,
    required this.type,
    required this.siteName,
    required this.at,
    this.photo,
    this.autoCheckout,
    this.timings,
    this.showFor = const Duration(seconds: 5),
  });

  PunchSuccessScreen.of(PunchResult result, {Key? key, required String lang})
      : this(
          key: key,
          lang: lang,
          workerName: result.workerName,
          type: result.type,
          siteName: result.siteName,
          at: result.at,
          photo: result.photo,
          timings: result.timings,
          autoCheckout: result.autoCheckout,
        );

  /// Where the time went (debug and profile builds only).
  final PunchTimings? timings;

  final String lang;
  final String workerName;
  final PunchType type;
  final String siteName;
  final DateTime at;

  /// The selfie, shown as soon as it is made (usually within a fraction of
  /// a second of the screen appearing).
  final Future<Uint8List?>? photo;

  /// "Gate A: automatic check-out at 11:50", when moving location closed
  /// another one.
  final String? autoCheckout;
  final Duration showFor;

  @override
  State<PunchSuccessScreen> createState() => _PunchSuccessScreenState();
}

class _PunchSuccessScreenState extends State<PunchSuccessScreen> {
  Timer? _timer;

  /// Tapping the timings keeps the screen up to read them.
  bool _held = false;

  void _hold() {
    _timer?.cancel();
    setState(() => _held = true);
  }

  @override
  void initState() {
    super.initState();
    _timer = Timer(widget.showFor, _close);
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  void _close() {
    if (mounted && Navigator.of(context).canPop()) Navigator.of(context).pop();
  }

  @override
  Widget build(BuildContext context) {
    final lang = widget.lang;
    final action = punchActionLabel(lang, widget.type);
    const white = Colors.white;

    return Scaffold(
      backgroundColor: _green,
      body: GestureDetector(
        behavior: HitTestBehavior.opaque,
        onTap: _close,
        child: SafeArea(
          child: Padding(
            padding: const EdgeInsets.all(24),
            child: Column(
              children: [
                const Spacer(),
                Stack(
                  alignment: Alignment.bottomRight,
                  children: [
                    FutureBuilder<Uint8List?>(
                      future: widget.photo,
                      builder: (context, snapshot) {
                        final photo = snapshot.data;
                        return CircleAvatar(
                          radius: 72,
                          backgroundColor: Colors.white24,
                          backgroundImage:
                              photo == null ? null : MemoryImage(photo),
                          child: photo == null
                              ? const Icon(Icons.person, size: 72, color: white)
                              : null,
                        );
                      },
                    ),
                    const CircleAvatar(
                      radius: 26,
                      backgroundColor: white,
                      child: Icon(Icons.check, size: 36, color: _green),
                    ),
                  ],
                ),
                const SizedBox(height: 24),
                Text(
                  widget.workerName,
                  textAlign: TextAlign.center,
                  style: const TextStyle(
                    color: white,
                    fontSize: 30,
                    fontWeight: FontWeight.bold,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  action,
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: white, fontSize: 24),
                ),
                const SizedBox(height: 16),
                Text(
                  '${widget.siteName} · ${DateFormat('HH:mm').format(widget.at)}',
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: Colors.white70, fontSize: 20),
                ),
                if (widget.autoCheckout != null) ...[
                  const SizedBox(height: 16),
                  Container(
                    padding: const EdgeInsets.all(12),
                    decoration: BoxDecoration(
                      color: Colors.white24,
                      borderRadius: BorderRadius.circular(12),
                    ),
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        const Icon(Icons.swap_horiz, color: white),
                        const SizedBox(width: 8),
                        Flexible(
                          child: Text(
                            widget.autoCheckout!,
                            style: const TextStyle(color: white, fontSize: 16),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
                if (widget.timings case final timings?)
                  Expanded(
                    flex: 3,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(vertical: 16),
                      child: PunchTimingsPanel(
                        timings: timings,
                        held: _held,
                        onTap: _hold,
                      ),
                    ),
                  )
                else
                  const Spacer(),
                // Shows how long until the screen closes by itself.
                if (_held)
                  const Text('Held: tap Close when done',
                      style: TextStyle(color: Colors.white70))
                else
                  TweenAnimationBuilder<double>(
                    tween: Tween(begin: 1, end: 0),
                    duration: widget.showFor,
                    builder: (context, value, _) => LinearProgressIndicator(
                      value: value,
                      color: white,
                      backgroundColor: Colors.white24,
                    ),
                  ),
                const SizedBox(height: 16),
                SizedBox(
                  width: double.infinity,
                  height: 56,
                  child: OutlinedButton(
                    onPressed: _close,
                    style: OutlinedButton.styleFrom(
                      foregroundColor: white,
                      side: const BorderSide(color: white),
                    ),
                    child: Text(
                      t(lang, T.close),
                      style: const TextStyle(fontSize: 18),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

/// The selfie kept with [punch], as a small round thumbnail. Tap to see it
/// larger with who, where and when. Draws an icon if the file is missing.
class PunchPhotoThumb extends StatefulWidget {
  const PunchPhotoThumb({super.key, required this.punch, this.size = 40});

  final Punch punch;
  final double size;

  @override
  State<PunchPhotoThumb> createState() => _PunchPhotoThumbState();
}

class _PunchPhotoThumbState extends State<PunchPhotoThumb> {
  // Looked up once per photo, not on every rebuild of the list around it.
  late Future<File?> _file = _find();

  @override
  void didUpdateWidget(PunchPhotoThumb old) {
    super.didUpdateWidget(old);
    if (old.punch.photo != widget.punch.photo) _file = _find();
  }

  Future<File?> _find() async {
    final name = widget.punch.photo;
    if (name == null) return null;
    final file = (await PunchPhotoStore.shared()).fileFor(name);
    return await file.exists() ? file : null;
  }

  @override
  Widget build(BuildContext context) {
    final punch = widget.punch;
    final size = widget.size;
    return FutureBuilder<File?>(
      future: _file,
      builder: (context, snapshot) {
        final file = snapshot.data;
        if (file == null) {
          return SizedBox.square(
            dimension: size,
            child: const Icon(Icons.image_not_supported_outlined),
          );
        }
        return InkWell(
          customBorder: const CircleBorder(),
          onTap: () => showDialog<void>(
            context: context,
            builder: (context) => Dialog(
              clipBehavior: Clip.antiAlias,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Image.file(file, fit: BoxFit.contain),
                  Padding(
                    padding: const EdgeInsets.all(12),
                    child: Text(
                      '${punch.workerName} · ${punch.siteName} · '
                      '${DateFormat('d MMM HH:mm').format(punch.at)}',
                      textAlign: TextAlign.center,
                    ),
                  ),
                ],
              ),
            ),
          ),
          child: CircleAvatar(
            radius: size / 2,
            backgroundImage: ResizeImage(
              FileImage(file),
              width: (size * 2).round(),
            ),
          ),
        );
      },
    );
  }
}

/// The whole screen turns red when a punch is refused, with the reason and
/// a way to try again. Nothing was recorded.
class PunchFailureView extends StatelessWidget {
  const PunchFailureView({
    super.key,
    required this.message,
    required this.lang,
    required this.onRetry,
    required this.onClose,
    this.timings,
  });

  final String message;
  final String lang;

  /// Where the time went until the refusal (debug and profile builds).
  final PunchTimings? timings;
  final VoidCallback onRetry;
  final VoidCallback onClose;

  @override
  Widget build(BuildContext context) {
    const white = Colors.white;
    return Scaffold(
      backgroundColor: _red,
      body: SafeArea(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            children: [
              const Spacer(),
              const CircleAvatar(
                radius: 72,
                backgroundColor: Colors.white24,
                child: Icon(Icons.close, size: 96, color: white),
              ),
              const SizedBox(height: 24),
              Text(
                t(lang, T.couldNotVerify),
                textAlign: TextAlign.center,
                style: const TextStyle(
                  color: white,
                  fontSize: 30,
                  fontWeight: FontWeight.bold,
                ),
              ),
              if (message.isNotEmpty) ...[
                const SizedBox(height: 12),
                Text(
                  message,
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: white, fontSize: 18),
                ),
              ],
              if (timings case final timings?)
                Expanded(
                  flex: 3,
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 16),
                    child: PunchTimingsPanel(timings: timings, held: true),
                  ),
                )
              else
                const Spacer(),
              SizedBox(
                width: double.infinity,
                height: 56,
                child: FilledButton(
                  onPressed: onRetry,
                  style: FilledButton.styleFrom(
                    backgroundColor: white,
                    foregroundColor: _red,
                  ),
                  child: Text(
                    t(lang, T.tryAgain),
                    style: const TextStyle(fontSize: 18),
                  ),
                ),
              ),
              const SizedBox(height: 12),
              SizedBox(
                width: double.infinity,
                height: 56,
                child: OutlinedButton(
                  onPressed: onClose,
                  style: OutlinedButton.styleFrom(
                    foregroundColor: white,
                    side: const BorderSide(color: white),
                  ),
                  child: Text(
                    t(lang, T.close),
                    style: const TextStyle(fontSize: 18),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Each step of a punch with how long it took, for finding what is slow.
/// Developer-facing, so English only; never built into a release app.
class PunchTimingsPanel extends StatelessWidget {
  const PunchTimingsPanel({
    super.key,
    required this.timings,
    this.held = false,
    this.onTap,
  });

  final PunchTimings timings;
  final bool held;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    const white = Colors.white;
    const dim = Colors.white70;
    const mono = TextStyle(
      color: white,
      fontSize: 13,
      fontFeatures: [FontFeature.tabularFigures()],
    );

    Widget row(String label, Duration d,
            {bool person = false, bool detail = false, bool bold = false}) =>
        Padding(
          padding: EdgeInsets.only(left: detail ? 16 : 0, top: 1, bottom: 1),
          child: Row(
            children: [
              if (person)
                const Padding(
                  padding: EdgeInsets.only(right: 4),
                  child: Icon(Icons.person_outline, size: 14, color: dim),
                ),
              Expanded(
                child: Text(
                  label,
                  style: mono.copyWith(
                    color: detail ? dim : white,
                    fontWeight: bold ? FontWeight.bold : null,
                  ),
                ),
              ),
              Text(
                formatTiming(d),
                style: mono.copyWith(
                  color: detail ? dim : white,
                  fontWeight: bold ? FontWeight.bold : null,
                ),
              ),
            ],
          ),
        );

    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Container(
        padding: const EdgeInsets.fromLTRB(12, 8, 4, 8),
        decoration: BoxDecoration(
          color: Colors.black26,
          borderRadius: BorderRadius.circular(12),
        ),
        child: Column(
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    'Timings · ${PunchTimings.mode}'
                    '${held || onTap == null ? '' : ' · tap to keep'}',
                    style: mono.copyWith(fontWeight: FontWeight.bold),
                  ),
                ),
                IconButton(
                  tooltip: 'Copy',
                  visualDensity: VisualDensity.compact,
                  icon: const Icon(Icons.copy, size: 18, color: white),
                  onPressed: () {
                    Clipboard.setData(
                        ClipboardData(text: timings.summary()));
                    ScaffoldMessenger.maybeOf(context)?.showSnackBar(
                      const SnackBar(content: Text('Timings copied')),
                    );
                  },
                ),
              ],
            ),
            Expanded(
              child: ListView(
                padding: EdgeInsets.zero,
                children: [
                  for (final s in timings.steps)
                    row(s.label, s.duration,
                        person: s.person, detail: s.detail),
                  const Divider(color: Colors.white38, height: 12),
                  row('App working', timings.appTime, bold: true),
                  row('Worker (blink, turn, choose)', timings.personTime,
                      person: true),
                  row('Screens, animations, frames', timings.other),
                  row('Total', timings.total, bold: true),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}
