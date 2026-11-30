import 'dart:async';
import 'dart:typed_data';

import 'package:camera/camera.dart';
import 'package:flutter/material.dart';

import '../i18n/phrases.dart';
import '../i18n/ui_text.dart';
import '../models/attendance.dart';
import '../services/face_capture_service.dart';
import '../services/face_recognizer.dart';
import '../services/frame_picker.dart';
import '../services/integrity_service.dart';
import '../services/liveness_detector.dart';
import '../services/location_service.dart';
import '../services/punch_guards.dart';
import '../services/punch_photo_store.dart';
import '../services/punch_timings.dart';
import '../services/speech_service.dart';
import '../store/attendance_store.dart';
import 'punch_result_screen.dart';

/// What the caller should record, once everything has been proven.
class PunchIntent {
  const PunchIntent({
    required this.worker,
    required this.site,
    required this.type,
    required this.latitude,
    required this.longitude,
    required this.distanceMeters,
    this.photo,
    this.gpsTime,
    this.timings,
  });

  /// Where this punch's time went so far; saving adds the rest.
  final PunchTimings? timings;

  /// The GPS fix's own time, compared with the phone's clock when saving.
  final DateTime? gpsTime;

  final Worker worker;
  final Site site;
  final PunchType type;
  final double latitude;
  final double longitude;
  final double distanceMeters;

  /// Small JPEG of the face, kept as evidence on the punch. From a liveness
  /// frame it is still being made when the punch is saved (a match doesn't
  /// need it); null inside means there is none.
  final Future<Uint8List?>? photo;
}

enum _Stage { checking, blocked, liveness, matching, choosingProject }

/// Proves four things in order: the phone is trustworthy, you are at a site,
/// you are a live person, and you are someone this phone knows.
class VerifyScreen extends StatefulWidget {
  const VerifyScreen({
    super.key,
    required this.store,
    required this.recognizer,
    required this.speech,
    required this.button,
    this.restrictTo,
    this.camera,
  });

  final AttendanceStore store;
  final FaceRecognizer recognizer;
  final SpeechService speech;

  /// What the worker asked for before the scan (in/out, or break), so the
  /// face check never stops to ask.
  final PunchButton button;

  /// A camera already open (the gate phone keeps one warm between people).
  /// Borrowed, not closed, by this screen. Null: open one and close it.
  final FaceCaptureService? camera;

  /// Individual mode: confirm this one person rather than search the roster.
  /// Matching against one face is far safer than picking from many.
  final Worker? restrictTo;

  @override
  State<VerifyScreen> createState() => _VerifyScreenState();
}

class _VerifyScreenState extends State<VerifyScreen> {
  final _location = LocationService();
  final _integrity = IntegrityService();
  late final FaceCaptureService _camera = widget.camera ?? FaceCaptureService();
  bool get _ownsCamera => widget.camera == null;

  /// How long to keep watching, after the challenge passed without one, for
  /// a frontal open-eyed frame of the same face. A turn started before the
  /// face was steady can end without one; the photo fallback costs more and
  /// matches worse.
  static const frontalWait = Duration(milliseconds: 500);

  /// The most frontal frame of the live face during the challenge: matched
  /// instead of a separate photo.
  final _picker = FramePicker();
  LivenessDetector _detector = LivenessDetector();

  /// Set once matching has started, so a frame and the wait's timer can't
  /// both start it.
  bool _identifying = false;
  Timer? _frontalTimer;
  Stopwatch? _frontalWaiting;

  _Stage _stage = _Stage.checking;
  String _message = '';
  String _hint = '';

  /// How far the asked-for head turn has got, 0 to 1.
  double _progress = 0;
  Site? _site;
  double _distance = 0;

  /// Every location in range, nearest first; which one the punch belongs
  /// to is decided once we know who it is (see [AttendanceStore.siteFor]).
  List<SiteDistance> _inRange = const [];

  /// Only when two projects' shifts overlap here: the worker picks.
  List<Site> _projectOptions = const [];
  LocationFix? _fix;
  Worker? _worker;
  bool _passed = false;
  Future<Uint8List?>? _photo;

  /// This attempt's stopwatch (debug and profile builds only); a retry
  /// starts a fresh one.
  PunchTimings? _timings;
  Stopwatch? _waiting;

  Future<T> _time<T>(String label, Future<T> Function() body,
          {bool person = false}) =>
      _timings?.time(label, body, person: person) ?? body();

  T _timeSync<T>(String label, T Function() body) =>
      _timings?.timeSync(label, body) ?? body();

  String get _lang => widget.store.languageCode;

  /// Their own phone confirms one face; a gate phone finds it among all.
  PunchVia get _via =>
      widget.restrictTo != null ? PunchVia.ownPhone : PunchVia.gate;

  @override
  void initState() {
    super.initState();
    _run();
  }

  @override
  void dispose() {
    _frontalTimer?.cancel();
    if (_ownsCamera) {
      _camera.dispose();
    } else {
      _camera.stopStream();
    }
    super.dispose();
  }

  void _block(String message, [Phrase? spoken]) {
    _timings?.finish(outcome: 'refused');
    if (spoken != null) widget.speech.say(spoken);
    if (mounted) {
      setState(() {
        _stage = _Stage.blocked;
        _message = message;
      });
    }
  }

  Future<void> _run() async {
    _timings = PunchTimings.enabled ? PunchTimings() : null;
    setState(() {
      _stage = _Stage.checking;
      _message = '';
      _photo = null;
    });
    widget.speech.say(Phrase.findingLocation);

    // The camera opens while the GPS fix is found, which takes about as
    // long; the model too, if the warm-up hasn't loaded it. Waited for (and
    // their errors reported) when the challenge starts.
    if (!_camera.isReady) {
      final opening = Stopwatch()..start();
      final timings = _timings;
      _camera.initialize().then(
        (_) => timings?.add('Camera opened in', opening.elapsed, detail: true),
        onError: (Object _) {},
      );
    }
    widget.recognizer.load().ignore();

    try {
      if (await _time('Device check', _integrity.isCompromised)) {
        _block(t(_lang, T.deviceNotSafe));
        return;
      }

      // A clock set back would let a punch claim a time the worker was not
      // there. Refused before the camera even opens.
      if (widget.store.clockLooksWrong(DateTime.now())) {
        _block(t(_lang, T.clockWrong));
        return;
      }

      final fix = await _time('GPS fix', _location.currentFix);
      if (!mounted) return;
      _fix = fix;

      // A spoofed fix would put someone at the gate from home, which defeats
      // the geofence entirely — so it is refused outright rather than flagged.
      if (fix.isMocked) {
        _block(t(_lang, T.fakeLocation));
        return;
      }

      if (!fix.isPrecise) {
        _block(
          '${t(_lang, T.weakLocation)} (±${fix.accuracyMeters.round()} m)',
          Phrase.weakLocation,
        );
        return;
      }

      final ranked = rankSites(fix, widget.store.sites);
      if (ranked.isEmpty) {
        _block(t(_lang, T.noSitesYet));
        return;
      }

      final nearest = ranked.first;
      _site = nearest.site;
      _distance = nearest.meters;
      _inRange = [for (final r in ranked) if (r.inRange) r];

      if (!nearest.inRange) {
        _block(
          '${nearest.site.name} — ${nearest.meters.round()} m',
          Phrase.tooFar,
        );
        return;
      }

      await _startLiveness();
    } catch (e) {
      _block('$e');
    }
  }

  Future<void> _startLiveness() async {
    _detector = LivenessDetector();
    _passed = false;
    setState(() {
      _stage = _Stage.liveness;
      _hint = '';
    });

    _picker.reset();
    _identifying = false;
    _frontalTimer?.cancel();
    _frontalWaiting = null;
    await _time('Load face model', widget.recognizer.load);
    if (_camera.isReady) {
      _timings?.add('Open camera (already open)', Duration.zero);
    } else {
      // Started with the GPS fix: only what is left of it is waited for.
      await _time('Open camera (rest after GPS)', _camera.initialize);
    }
    if (!mounted) return;
    setState(() {
      _hint = _livenessHint;
      _progress = 0;
    });
    widget.speech.say(switch (_detector.prompt) {
      LivenessPrompt.turnLeft => Phrase.turnLeft,
      LivenessPrompt.turnRight => Phrase.turnRight,
    });

    // First a face has to appear, then the worker does the challenge.
    final untilFace = Stopwatch()..start();
    Stopwatch? challenge;
    // When the head first turned far enough; a pass can come later, once
    // the minimum number of frames is in.
    Duration? turnReached;
    await _camera.streamFrames((faces, frame) {
      if (_identifying || !mounted) return;
      if (_passed) {
        // Passed without a frontal frame: watching briefly for one.
        if (faces.length == 1) _picker.consider(faces.single, frame);
        if (_picker.hasFrame) _endFrontalWait();
        return;
      }
      if (challenge == null && faces.isNotEmpty) {
        _timings?.add('Face in view', untilFace.elapsed);
        challenge = Stopwatch()..start();
      }
      _detector.addFrame(faces);
      if (faces.length == 1) _picker.consider(faces.single, frame);
      if (turnReached == null && _detector.turnReached) {
        turnReached = challenge?.elapsed;
      }

      if (_detector.isSatisfied) {
        _passed = true;
        final took = challenge?.elapsed ?? Duration.zero;
        _timings?.add(
          'Liveness (${_detector.prompt.name})',
          took,
          person: true,
        );
        // Whether the camera and ML Kit kept up, and whether the frame
        // minimum held a finished turn back.
        final stats = _camera.streamStats;
        if (stats != null) _timings?.add(stats.describe(), Duration.zero);
        _timings?.add(
          'Turn reached → passed +'
          '${formatTiming(took - (turnReached ?? took))} '
          '(${_detector.frames} frames)',
          Duration.zero,
        );
        // The frame must be of the face that just passed: the same face ML
        // Kit has been tracking, not one swapped in mid-challenge.
        _picker.lockTo(faces.length == 1 ? faces.single.trackingId : null);
        if (_picker.hasFrame) {
          _startIdentify();
        } else {
          _frontalWaiting = Stopwatch()..start();
          _frontalTimer = Timer(frontalWait, _endFrontalWait);
          setState(() => _hint = t(_lang, T.lookStraight));
        }
        return;
      }
      final hint = _livenessHint;
      final progress = _detector.progress;
      if (hint != _hint || progress != _progress) {
        setState(() {
          _hint = hint;
          _progress = progress;
        });
      }
    });
  }

  /// Only said when something is wrong: the arrow and the bar say the rest.
  String get _livenessHint =>
      _detector.sawFace ? '' : t(_lang, T.keepFaceInView);

  /// A frontal frame arrived, or the wait for one is over.
  void _endFrontalWait() {
    if (_identifying) return;
    _frontalTimer?.cancel();
    final waited = _frontalWaiting?.elapsed ?? Duration.zero;
    _timings?.add(
      'Wait for frontal frame (${_picker.hasFrame ? 'found' : 'none'})',
      waited,
      person: true,
    );
    _startIdentify();
  }

  void _startIdentify() {
    if (_identifying || !mounted) return;
    _identifying = true;
    _identify();
  }

  Future<void> _identify() async {
    setState(() => _stage = _Stage.matching);
    widget.speech.say(Phrase.checkingFace);

    try {
      await _camera.stopStream();
      final candidates = widget.restrictTo != null
          ? [widget.restrictTo!]
          : widget.store.workers;

      // Fast path: the frontal frame from the challenge itself.
      final match = await _matchFromFrame(candidates) ??
          await _matchFromPhoto(candidates);
      if (!mounted) return;
      if (match == null) {
        _block(
          t(_lang, _noFace ? T.noFaceFound : T.notRecognised),
          Phrase.faceNotMatched,
        );
        return;
      }
      _worker = match.worker;

      // One session, one way: checked in on the gate phone means finishing
      // on the gate phone, and the same for their own phone.
      if (!widget.store.viaAllowed(match.worker.id, _via)) {
        _block(
          '${match.worker.name}: ${t(_lang, _via == PunchVia.gate ? T.inUseOnOwnPhone : T.inUseOnGate)}',
          Phrase.useSamePhone,
        );
        return;
      }
      // And not on the clock on another phone (connected app only; offline,
      // this cannot tell and lets the punch through).
      final elsewhere = PunchGuards.checkedInElsewhere;
      if (elsewhere != null &&
          await _time('Server: on another phone?',
                  () => elsewhere(match.worker)) ==
              true) {
        if (!mounted) return;
        _block('${match.worker.name}: ${t(_lang, T.inUseOnOtherPhone)}',
            Phrase.useSamePhone);
        return;
      }
      if (!mounted) return;

      // Hours may only land on the worker's own projects. Where several of
      // their projects share this place, the shift decides which.
      final choice = _timeSync(
        'Pick location',
        () => widget.store.siteFor(
          match.worker,
          [for (final r in _inRange) r.site],
        ),
      );
      final site = choice.site;
      if (site != null) {
        _plan(site);
      } else if (choice.options.isNotEmpty) {
        _waiting = Stopwatch()..start();
        setState(() {
          _projectOptions = choice.options;
          _stage = _Stage.choosingProject;
        });
      } else {
        _block('${match.worker.name}: ${t(_lang, T.notYourSite)}',
            Phrase.tooFar);
      }
    } catch (e) {
      _block('$e');
    }
  }

  bool _noFace = false;

  /// Matches the kept liveness frames, most frontal first (the first one
  /// also mirrored, in case the camera mirrors its stream but not its
  /// photos). Every frame is of the face that passed liveness, and each try
  /// must clear the same threshold and runner-up margin. Null when there was
  /// no usable frame or none matched: the photo path then decides.
  Future<Identification?> _matchFromFrame(List<Worker> candidates) async {
    final frames = _picker.candidates;
    if (frames.isEmpty) {
      _timings?.add('No frontal frame: using a photo', Duration.zero);
      return null;
    }
    final scores = <String>[];
    Identification? match;
    for (var n = 0; n < frames.length && match == null; n++) {
      final kept = frames[n];
      final which = frames.length == 1 ? '' : ', frame ${n + 1}';
      // The crop and the model run are the whole of it, so they are steps
      // (not details under one), and show in the console line too.
      final fromFrame = await widget.recognizer.embedFromFrame(
          kept.frame, kept.face,
          onStep: (step, took) => _timings?.add('$step$which', took));
      if (n == 0) {
        final frame = kept.frame;
        final box = kept.face.boundingBox;
        _timings?.add(
          'Frame ${frame.width}×${frame.height} turn ${frame.rotation}°, '
          'face ${box.left.round()},${box.top.round()} '
          '${box.width.round()}×${box.height.round()}',
          Duration.zero,
        );
      }
      if (fromFrame == null) continue;

      match = _timeSync(
        'Match face (${candidates.length} enrolled)$which',
        () => widget.recognizer.identify(fromFrame.embedding, candidates),
      );
      scores.add('frame${which.isEmpty ? '' : ' ${n + 1}'} '
          '${widget.recognizer.bestScore(fromFrame.embedding, candidates).toStringAsFixed(2)}');
      if (match == null && n == 0) {
        final mirrored = _timeSync('Mirrored frame → numbers',
            () => widget.recognizer.embedMirrored(fromFrame));
        match = _timeSync(
          'Match mirrored (${candidates.length} enrolled)',
          () => widget.recognizer.identify(mirrored, candidates),
        );
        scores.add('mirrored ${widget.recognizer.bestScore(mirrored, candidates).toStringAsFixed(2)}');
      }
      if (match != null) {
        _timings?.add(
            'Matched from frame${which.isEmpty ? '' : ' ${n + 1}'}, '
            'score ${match.score.toStringAsFixed(2)}',
            Duration.zero);
        // Started now, in the background; saved with the punch when ready.
        _photo = fromFrame.makeSelfie();
      }
    }
    // How close it came, against the threshold needed: the numbers that
    // say whether the frame path is working on this phone.
    _timings?.add(
        'Scores: ${scores.join(', ')} (need $faceMatchThreshold)', Duration.zero);
    if (match == null) {
      _timings?.add('No frame matched: trying a photo', Duration.zero);
    }
    return match;
  }

  /// The previous way, kept as the fallback: a still photo, decoded and
  /// searched for a face again.
  Future<Identification?> _matchFromPhoto(List<Worker> candidates) async {
    final path = await _time('Take photo', _camera.capturePhoto);
    final List<double>? embedding;
    try {
      final parts = <(String, Duration)>[];
      embedding = await _time(
        'Photo → face numbers',
        () => widget.recognizer.embedFromPhoto(
          path,
          onStep: (step, took) => parts.add((step, took)),
        ),
      );
      for (final (step, took) in parts) {
        _timings?.add(step, took, detail: true);
      }
      // Keep only a small copy, as evidence on the punch; the full-size
      // photo is deleted below whatever happens.
      final thumbnail = await _time(
          'Make selfie thumbnail', () => PunchPhotoStore.thumbnailOf(path));
      _photo = Future.value(thumbnail);
    } finally {
      await _time('Delete photo', () => FaceRecognizer.discardPhoto(path));
    }
    if (embedding == null) {
      _noFace = true;
      return null;
    }
    final match = _timeSync(
      'Match face (${candidates.length} enrolled)',
      () => widget.recognizer.identify(embedding!, candidates),
    );
    _timings?.add(
        'Photo score ${widget.recognizer.bestScore(embedding, candidates).toStringAsFixed(2)}',
        Duration.zero);
    return match;
  }

  /// The punch belongs to [site]: do what the worker asked for before the
  /// scan, if it is possible now.
  void _plan(Site site) {
    final worker = _worker;
    if (worker == null) return;
    _stopWaiting('Worker picks project');
    _site = site;
    _distance = _inRange
        .firstWhere((r) => r.site.id == site.id,
            orElse: () => _inRange.first)
        .meters;
    // Checked in elsewhere? The plan closes that location first (see
    // AttendanceStore.planAt), so "in / out" is a check-in here.
    final plan =
        _timeSync('Plan punch', () => widget.store.planAt(worker.id, site));
    final type = plan.resolve(widget.button);
    if (type == null) {
      _block('${worker.name}: ${t(_lang, T.checkInFirst)}');
      return;
    }
    _finish(type);
  }

  /// Time the worker spent choosing on screen, if they were asked.
  void _stopWaiting(String label) {
    final waiting = _waiting;
    if (waiting == null) return;
    _timings?.add(label, waiting.elapsed, person: true);
    _waiting = null;
  }

  void _finish(PunchType type) {
    final worker = _worker;
    final site = _site;
    final fix = _fix;
    if (worker == null || site == null || fix == null) return;

    Navigator.of(context).pop(PunchIntent(
      worker: worker,
      site: site,
      type: type,
      latitude: fix.latitude,
      longitude: fix.longitude,
      distanceMeters: _distance,
      photo: _photo,
      gpsTime: fix.fixTime,
      timings: _timings,
    ));
  }

  @override
  Widget build(BuildContext context) {
    // A refusal fills the screen in red, so nobody walks away thinking it
    // worked — readable from a distance, and without reading.
    if (_stage == _Stage.blocked) {
      return PunchFailureView(
        message: _message,
        lang: _lang,
        timings: _timings,
        onRetry: _run,
        onClose: () => Navigator.of(context).pop(),
      );
    }
    return Scaffold(
      appBar: AppBar(title: Text(t(_lang, T.scanFace))),
      body: switch (_stage) {
        _Stage.checking => _Centered(
            icon: Icons.my_location,
            title: t(_lang, T.findingSite),
          ),
        _Stage.matching => _Centered(
            icon: Icons.face_retouching_natural,
            title: t(_lang, T.matchingFace),
          ),
        // Drawn above, as a full red screen.
        _Stage.blocked => const SizedBox.shrink(),
        _Stage.liveness => _buildLiveness(),
        _Stage.choosingProject => _buildProjectChoice(),
      },
    );
  }

  Widget _buildLiveness() {
    final controller = _camera.controller;
    return Column(
      children: [
        Expanded(
          child: _camera.isReady && controller != null
              ? CameraPreview(controller)
              : const Center(child: CircularProgressIndicator()),
        ),
        Container(
          width: double.infinity,
          padding: const EdgeInsets.all(24),
          color: Theme.of(context).colorScheme.surfaceContainerHighest,
          child: Column(
            children: [
              _TurnCue(
                left: _detector.prompt == LivenessPrompt.turnLeft,
                label: t(
                  _lang,
                  _detector.prompt == LivenessPrompt.turnLeft
                      ? T.turnLeftNow
                      : T.turnRightNow,
                ),
                progress: _progress,
              ),
              if (_hint.isNotEmpty) ...[
                const SizedBox(height: 8),
                Text(_hint, textAlign: TextAlign.center),
              ],
              const SizedBox(height: 12),
              Chip(
                avatar: const Icon(Icons.place, size: 18),
                label: Text('${_site?.name ?? ''} · ${_distance.round()} m'),
              ),
            ],
          ),
        ),
      ],
    );
  }

  /// Only reached when two of the worker's projects share this place and
  /// both shifts are running: one big button per project.
  Widget _buildProjectChoice() {
    return Padding(
      padding: const EdgeInsets.all(24),
      child: Column(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          const Icon(Icons.apartment, size: 64),
          const SizedBox(height: 12),
          Text(
            _worker?.name ?? '',
            style: Theme.of(context).textTheme.headlineMedium,
          ),
          const SizedBox(height: 4),
          Text(t(_lang, T.whichProject), textAlign: TextAlign.center),
          const SizedBox(height: 32),
          for (final site in _projectOptions) ...[
            _ChoiceButton(
              color: Theme.of(context).colorScheme.primary,
              icon: Icons.apartment,
              label: '${widget.store.projectById(site.projectId)?.name ?? site.name}\n'
                  '${formatShiftTime(site.shiftStartMinutes)}–'
                  '${formatShiftTime(site.shiftEndMinutes)}',
              onPressed: () => _plan(site),
            ),
            const SizedBox(height: 16),
          ],
        ],
      ),
    );
  }

}

class _ChoiceButton extends StatelessWidget {
  const _ChoiceButton({
    required this.color,
    required this.icon,
    required this.label,
    required this.onPressed,
  });

  final Color color;
  final IconData icon;
  final String label;
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: double.infinity,
      height: 96,
      child: FilledButton.icon(
        onPressed: onPressed,
        icon: Icon(icon, size: 36),
        label: Text(
          label,
          style: const TextStyle(fontSize: 20, fontWeight: FontWeight.bold),
        ),
        style: FilledButton.styleFrom(backgroundColor: color),
      ),
    );
  }
}

/// A progress step: icon, title, spinner. Refusals use [PunchFailureView].
/// The head-turn challenge at a glance: a big arrow, two words, and a bar
/// that fills as the head turns, so nobody has to read or wait for speech.
class _TurnCue extends StatelessWidget {
  const _TurnCue({
    required this.left,
    required this.label,
    required this.progress,
  });

  final bool left;
  final String label;
  final double progress;

  @override
  Widget build(BuildContext context) {
    final colors = Theme.of(context).colorScheme;
    // The arrow points the way the worker's head goes, which is also the
    // way it moves in the mirrored preview. Pinned left-to-right so an RTL
    // language (Urdu) doesn't flip it.
    final arrow = Directionality(
      textDirection: TextDirection.ltr,
      child: Icon(
        left ? Icons.arrow_back_rounded : Icons.arrow_forward_rounded,
        key: ValueKey(left ? 'turn-left-arrow' : 'turn-right-arrow'),
        size: 88,
        color: colors.primary,
      ),
    );
    return Column(
      children: [
        arrow,
        Text(
          label,
          style: Theme.of(context)
              .textTheme
              .headlineMedium
              ?.copyWith(fontWeight: FontWeight.bold),
          textAlign: TextAlign.center,
        ),
        const SizedBox(height: 12),
        Directionality(
          textDirection: left ? TextDirection.rtl : TextDirection.ltr,
          child: ClipRRect(
            borderRadius: BorderRadius.circular(6),
            child: LinearProgressIndicator(
              value: progress,
              minHeight: 12,
            ),
          ),
        ),
      ],
    );
  }
}

class _Centered extends StatelessWidget {
  const _Centered({required this.icon, required this.title});

  final IconData icon;
  final String title;

  @override
  Widget build(BuildContext context) {
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(24),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Icon(icon, size: 56),
            const SizedBox(height: 16),
            Text(
              title,
              style: Theme.of(context).textTheme.titleLarge,
              textAlign: TextAlign.center,
            ),
            const SizedBox(height: 24),
            const CircularProgressIndicator(),
          ],
        ),
      ),
    );
  }
}
