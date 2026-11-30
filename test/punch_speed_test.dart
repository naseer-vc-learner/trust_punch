import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:google_mlkit_face_detection/google_mlkit_face_detection.dart'
    show Face;
import 'package:image/image.dart' as img;
import 'package:shared_preferences/shared_preferences.dart';
import 'package:trust_punch/src/models/attendance.dart';
import 'package:trust_punch/src/screens/kiosk_home.dart';
import 'package:trust_punch/src/screens/worker_home.dart';
import 'package:trust_punch/src/services/face_capture_service.dart';
import 'package:trust_punch/src/services/face_recognizer.dart';
import 'package:trust_punch/src/services/frame_picker.dart';
import 'package:trust_punch/src/services/speech_service.dart';
import 'package:trust_punch/src/services/supervisor_lock.dart';
import 'package:trust_punch/src/store/attendance_store.dart';

const _a = Site(
  id: 'a',
  name: 'Gate A',
  latitude: 25.2000,
  longitude: 55.2700,
  projectId: 'p1',
  shiftStartMinutes: 7 * 60,
  shiftEndMinutes: 16 * 60,
);
const _b = Site(
  id: 'b',
  name: 'Gate B',
  latitude: 25.2450,
  longitude: 55.2700,
  projectId: 'p1',
);
const _asha = Worker(
  id: 'w1',
  employeeId: 'E1',
  name: 'Asha',
  embeddings: [],
  projectId: 'p1',
);

final _day = DateTime(2027, 3, 2);
DateTime _at(int h, [int m = 0]) => _day.add(Duration(hours: h, minutes: m));

void main() {
  late AttendanceStore store;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    store = await AttendanceStore.load();
    await store.addSite(_a);
    await store.addSite(_b);
    await store.addWorker(_asha);
  });

  /// Presses [button] at [site] as the scan would, and saves the result.
  Future<PunchType?> press(PunchButton button, DateTime at,
      {Site site = _a}) async {
    final plan = store.planAt(_asha.id, site, now: at);
    final type = plan.resolve(button);
    if (type == null) return null;
    expect(plan.allows(type), isTrue);
    await store.recordPunch(
      plan,
      Punch(
        type: type,
        at: at,
        workerId: _asha.id,
        employeeId: _asha.employeeId,
        workerName: _asha.name,
        siteId: site.id,
        siteName: site.name,
        latitude: site.latitude,
        longitude: site.longitude,
        distanceMeters: 4,
      ),
    );
    return type;
  }

  group('the button pressed before the scan decides', () {
    test('IN / OUT: in when off, out when on the clock', () async {
      expect(await press(PunchButton.inOut, _at(7)), PunchType.checkIn);
      expect(await press(PunchButton.inOut, _at(16)), PunchType.checkOut);
    });

    test('BREAK: start, then end', () async {
      await press(PunchButton.inOut, _at(7));
      expect(await press(PunchButton.breakToggle, _at(12)), PunchType.breakStart);
      expect(await press(PunchButton.breakToggle, _at(12, 30)), PunchType.breakEnd);
    });

    test('OUT straight from a break is allowed, and the day stays valid',
        () async {
      await press(PunchButton.inOut, _at(7));
      await press(PunchButton.breakToggle, _at(12));
      expect(await press(PunchButton.inOut, _at(12, 40)), PunchType.checkOut);
      expect(AttendanceStore.validDay(store.punchesFor(_asha.id, _day)), isTrue);
      expect(store.breakOn(_asha.id, _day), const Duration(minutes: 40));
    });

    test('BREAK before checking in means nothing', () async {
      expect(await press(PunchButton.breakToggle, _at(7)), isNull);
      expect(store.punchesFor(_asha.id, _day), isEmpty);
    });

    test('moving location: IN / OUT checks in at the new one', () async {
      await press(PunchButton.inOut, _at(7));
      expect(await press(PunchButton.inOut, _at(12), site: _b),
          PunchType.checkIn);
      expect(store.punchesFor(_asha.id, _day).where((p) => p.auto), hasLength(1));
    });
  });

  group('a face from a liveness frame', () {
    // A 64 × 48 frame, as a camera delivers it: grey, with a white square
    // where the face is, so the crop can be checked.
    LiveFrame bgraFrame({int rotation = 0, bool inCorner = false}) {
      const w = 64, h = 48;
      final bytes = Uint8List(w * h * 4);
      for (var y = 0; y < h; y++) {
        for (var x = 0; x < w; x++) {
          final face = inCorner
              ? x >= 4 && x < 28 && y >= 4 && y < 28
              : x >= 20 && x < 44 && y >= 12 && y < 36;
          final i = (y * w + x) * 4;
          bytes[i] = face ? 255 : 60; // b
          bytes[i + 1] = face ? 255 : 60; // g
          bytes[i + 2] = face ? 255 : 200; // r: background reddish
          bytes[i + 3] = 255;
        }
      }
      return LiveFrame(
        bytes: bytes,
        width: w,
        height: h,
        bytesPerRow: w * 4,
        isNv21: false,
        rotation: rotation,
      );
    }

    // The white square's box in the frame as it arrives.
    FrameJob job(LiveFrame f, {double l = 20, double t = 12, double r = 44,
            double b = 36}) =>
        FrameJob(
          frame: f,
          left: l,
          top: t,
          right: r,
          bottom: b,
          size: 16,
          selfieWidth: 32,
          selfieQuality: 70,
        );

    test('crops the face box, mirrors it, and makes a small selfie', () {
      final out = prepareFrameFace(job(bgraFrame()))!;
      expect(out.faceRgb, hasLength(16 * 16 * 3));
      // The centre of the crop is the white face.
      final c = (8 * 16 + 8) * 3;
      expect(out.faceRgb.sublist(c, c + 3), [255, 255, 255]);
      // Mirroring keeps the size and is a real left-right flip.
      expect(out.mirroredRgb, hasLength(out.faceRgb.length));
      final selfie = img.decodeJpg(out.selfie)!;
      expect(selfie.width, 32);
    });

    test('turns the frame upright first, as ML Kit sees it', () {
      // A square in the top-left corner of the 64 × 48 frame. Turned 90°
      // clockwise (48 × 64 upright), it lands top-right: x 20–44, y 4–28.
      // Turned the wrong way it would land bottom-left, and this crop would
      // be the red background.
      final out = prepareFrameFace(job(bgraFrame(rotation: 90, inCorner: true),
          l: 20, t: 4, r: 44, b: 28))!;
      final c = (8 * 16 + 8) * 3;
      expect(out.faceRgb.sublist(c, c + 3), [255, 255, 255]);
      final wrongWay = prepareFrameFace(job(
          bgraFrame(rotation: 90, inCorner: true),
          l: 4, t: 36, r: 28, b: 60))!;
      expect(wrongWay.faceRgb.sublist(c, c + 3), isNot([255, 255, 255]));
    });

    test('a box too small to be a face is refused (photo fallback)', () {
      expect(prepareFrameFace(job(bgraFrame(), l: 30, t: 20, r: 32, b: 22)),
          isNull);
    });

    test('Android nv21 frames convert to the right colours', () {
      const w = 4, h = 2;
      // Y = 128 everywhere, U = V = 128: plain mid grey.
      final bytes = Uint8List(w * h + w * h ~/ 2)..fillRange(0, w * h * 3 ~/ 2, 128);
      final image = frameToImage(LiveFrame(
        bytes: bytes,
        width: w,
        height: h,
        bytesPerRow: w,
        isNv21: true,
        rotation: 0,
      ));
      final p = image.getPixel(1, 1);
      expect([p.r, p.g, p.b], [128, 128, 128]);
    });
  });

  group('the frame that gets matched', () {
    final frame = LiveFrame(
      bytes: Uint8List(4),
      width: 1,
      height: 1,
      bytesPerRow: 4,
      isNv21: false,
      rotation: 0,
    );
    Face face({int id = 1, double yaw = 0, double eyes = 0.9}) => Face(
          boundingBox: const Rect.fromLTWH(0, 0, 10, 10),
          landmarks: const {},
          contours: const {},
          headEulerAngleX: 0,
          headEulerAngleY: yaw,
          headEulerAngleZ: 0,
          leftEyeOpenProbability: eyes,
          rightEyeOpenProbability: eyes,
          trackingId: id,
        );

    test('keeps the most frontal open-eyed view', () {
      final p = FramePicker()
        ..consider(face(yaw: 10), frame)
        ..consider(face(yaw: 3), frame)
        ..consider(face(yaw: 8), frame)
        ..consider(face(yaw: 0, eyes: 0.1), frame) // mid-blink
        ..consider(face(yaw: 30), frame); // turned away
      expect(p.face!.headEulerAngleY, 3);
    });

    test('a blink that ends with no usable frame leaves none (then the wait)',
        () {
      final p = FramePicker()
        ..consider(face(eyes: 0.1), frame)
        ..consider(face(yaw: 25), frame);
      p.lockTo(1);
      expect(p.hasFrame, isFalse);
      // A frontal frame of the same face during the wait is taken...
      p.consider(face(yaw: 2), frame);
      expect(p.hasFrame, isTrue);
    });

    test('after passing, only the face that passed counts', () {
      final p = FramePicker()..lockTo(1);
      p.consider(face(id: 2, yaw: 0), frame);
      expect(p.hasFrame, isFalse, reason: 'someone else stepped in');
    });

    test('a pick of a face swapped in mid-challenge is dropped', () {
      final p = FramePicker()..consider(face(id: 2), frame);
      p.lockTo(1);
      expect(p.hasFrame, isFalse);
      p.consider(face(id: 2), frame);
      expect(p.hasFrame, isFalse);
    });

    test('no single face at the pass: the face already picked counts', () {
      final p = FramePicker()..consider(face(id: 1, yaw: 5), frame);
      p.lockTo(null);
      expect(p.hasFrame, isTrue);
      p.consider(face(id: 2, yaw: 0), frame);
      expect(p.face!.trackingId, 1);
    });
  });

  group('home screens offer the choice before the scan', () {
    Future<void> pumpWorker(WidgetTester tester) async {
      await store.setActiveWorker(_asha.id);
      await tester.pumpWidget(MaterialApp(
        home: WorkerHome(
          store: store,
          lock: await SupervisorLock.load(),
          recognizer: FaceRecognizer(),
          speech: SpeechService(),
          onSwitchRole: () {},
        ),
      ));
    }

    testWidgets('own phone: only start when off the clock', (tester) async {
      await pumpWorker(tester);
      expect(find.text('START WORK'), findsOneWidget);
      expect(find.text('TAKE BREAK'), findsNothing);
    });

    testWidgets('own phone, working: finish or take a break', (tester) async {
      await tester.runAsync(() => press(PunchButton.inOut,
          DateTime.now().subtract(const Duration(minutes: 1))));
      await pumpWorker(tester);
      expect(find.text('FINISH WORK'), findsOneWidget);
      expect(find.text('TAKE BREAK'), findsOneWidget);
    });

    testWidgets('own phone, on a break: back to work or finish',
        (tester) async {
      final now = DateTime.now();
      await tester.runAsync(() async {
        await press(PunchButton.inOut, now.subtract(const Duration(minutes: 2)));
        await press(PunchButton.breakToggle,
            now.subtract(const Duration(minutes: 1)));
      });
      await pumpWorker(tester);
      expect(find.text('BACK TO WORK'), findsOneWidget);
      expect(find.text('FINISH WORK'), findsOneWidget);
    });

    testWidgets('gate phone: IN / OUT and BREAK', (tester) async {
      await tester.pumpWidget(MaterialApp(
        home: KioskHome(
          store: store,
          recognizer: FaceRecognizer(),
          speech: SpeechService(),
          onSwitchRole: () {},
        ),
      ));
      await tester.pump();
      expect(find.text('IN / OUT'), findsOneWidget);
      expect(find.text('BREAK'), findsOneWidget);
      // No camera in tests: the warm-up fails quietly; scans open their own.
      expect(tester.takeException(), isNull);
    });
  });
}
