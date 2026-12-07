import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shimmer/shimmer.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/pages/conversations/home/home_live_rows.dart';
import 'package:omi/pages/conversations/widgets/conversation_state_tile.dart';
import 'package:omi/pages/conversations/widgets/quiet_status_marks.dart';
import 'package:omi/pages/home/shortcut_refresh.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/live_preview/live_preview_controller.dart';
import 'package:omi/services/sockets/local_stt_failure.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/enums.dart';
import 'package:omi/widgets/ambient_motion.dart';
import 'package:omi/widgets/device_widget.dart';
import 'package:omi/widgets/scanning_ripple.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';

void main() {
  tearDown(() {
    TestWidgetsFlutterBinding.ensureInitialized().handleAppLifecycleStateChanged(AppLifecycleState.resumed);
  });

  test(
    'shortcut projection publishes only when connected or muted changes',
    () {
      final projection = HomeShortcutProjection();
      projection.remember(connected: false, muted: false);
      expect(projection.changed(connected: false, muted: false), isFalse);
      expect(projection.changed(connected: true, muted: false), isTrue);
      expect(projection.changed(connected: true, muted: false), isFalse);
      expect(projection.changed(connected: true, muted: true), isTrue);
      expect(projection.changed(connected: true, muted: true), isFalse);
    },
  );

  testWidgets(
    'live mark steps opacity without a vsync ticker and holds still when paused',
    (tester) async {
      await tester.pumpWidget(
        const MaterialApp(
          home: QuietLiveMark(key: Key('conversation_tile_live')),
        ),
      );
      expect(find.byKey(const Key('conversation_tile_live')), findsOneWidget);
      expect(find.byType(OmiBreathingDot), findsOneWidget);
      expect(_opacity(tester, QuietLiveMark), 1);

      for (var i = 0; i < 60; i++) {
        await tester.pump(const Duration(milliseconds: 16));
      }
      expect(tester.binding.transientCallbackCount, 0);
      expect(_opacity(tester, QuietLiveMark), 1);

      await tester.pump(kAmbientMotionStep);
      expect(tester.binding.transientCallbackCount, 0);
      expect(_opacity(tester, QuietLiveMark), 0.45);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      await tester.pump(kAmbientMotionStep);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(_opacity(tester, QuietLiveMark), 1);
      expect(tester.binding.transientCallbackCount, 0);

      await tester.pump(kAmbientMotionStep);
      expect(_opacity(tester, QuietLiveMark), 0.45);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('live mark holds still when tickers are disabled', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: TickerMode(enabled: false, child: QuietLiveMark()),
      ),
    );
    await tester.pump(kAmbientMotionStep);
    expect(_opacity(tester, QuietLiveMark), 1);
    expect(tester.binding.transientCallbackCount, 0);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'writing pen nods on a timer and is still under reduce motion or a muted ticker',
    (tester) async {
      await tester.pumpWidget(
        const MaterialApp(home: ConversationWritingPen()),
      );
      expect(find.byIcon(Icons.edit_rounded), findsOneWidget);
      final still = _matrix(tester);
      for (var i = 0; i < 60; i++) {
        await tester.pump(const Duration(milliseconds: 16));
      }
      expect(tester.binding.transientCallbackCount, 0);
      expect(_matrix(tester), still);

      await tester.pump(kAmbientMotionStep);
      expect(_matrix(tester), isNot(still));
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());

      await tester.pumpWidget(
        const MaterialApp(
          home: TickerMode(enabled: false, child: ConversationWritingPen()),
        ),
      );
      await tester.pump(kAmbientMotionStep);
      expect(find.byType(Transform), findsNothing);
      expect(find.byIcon(Icons.edit_rounded), findsOneWidget);

      await tester.pumpWidget(
        const MaterialApp(
          home: MediaQuery(
            data: MediaQueryData(disableAnimations: true),
            child: ConversationWritingPen(),
          ),
        ),
      );
      await tester.pump(kAmbientMotionStep);
      expect(find.byType(Transform), findsNothing);
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('home-row spinner paints a turning arc and does not schedule frames', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Center(
          child: QuietSpinner(
            key: Key('conversation_tile_transcribing'),
            size: OmiSpinnerSize.small,
          ),
        ),
      ),
    );
    expect(
      find.byKey(const Key('conversation_tile_transcribing')),
      findsOneWidget,
    );
    // A muted indeterminate CircularProgressIndicator freezes at t = 0 and
    // paints a dot at 12 o'clock, not an arc (SCA-7091 follow-up).
    expect(
      find.descendant(of: find.byType(QuietSpinner), matching: find.byType(CircularProgressIndicator)),
      findsNothing,
    );
    expect(tester.getSize(find.byType(QuietSpinner)), const Size.square(16));
    final first = _spinnerPainter(tester);
    expect(first.sweep, greaterThan(math.pi));
    expect(first.color, OmiColors.accent);
    expect(first.quarterTurns, 0);

    for (var i = 0; i < 60; i++) {
      await tester.pump(const Duration(milliseconds: 16));
    }
    expect(tester.binding.transientCallbackCount, 0);

    final turned = _spinnerPainter(tester).startAngle;
    await tester.pump(kQuietSpinnerStep);
    expect(_spinnerPainter(tester).startAngle, isNot(turned));
    expect(tester.binding.transientCallbackCount, 0);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('home-row spinner holds a still arc under reduce motion or a muted ticker', (
    tester,
  ) async {
    for (final home in const <Widget>[
      TickerMode(enabled: false, child: QuietSpinner()),
      MediaQuery(data: MediaQueryData(disableAnimations: true), child: QuietSpinner()),
    ]) {
      await tester.pumpWidget(MaterialApp(home: home));
      await tester.pump(kQuietSpinnerStep * 3);
      expect(_spinnerPainter(tester).quarterTurns, 0);
      expect(_spinnerPainter(tester).sweep, greaterThan(math.pi));
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
    }
  });

  testWidgets('ambient motion restarts its timer when the step changes', (
    tester,
  ) async {
    Widget probe(Duration step) => MaterialApp(
          home: AmbientMotion(
            step: step,
            builder: (context, active, phase) => Text('$phase', textDirection: TextDirection.ltr),
          ),
        );
    await tester.pumpWidget(probe(const Duration(seconds: 10)));
    await tester.pumpWidget(probe(const Duration(milliseconds: 100)));
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.text('1'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'device blob ticks only while its background is on, in front, and ticker-enabled',
    (tester) async {
      await tester.pumpWidget(
        const MaterialApp(
          home: Center(child: DeviceAnimationWidget(animatedBackground: false)),
        ),
      );
      await tester.pump();
      expect(tester.binding.transientCallbackCount, 0);

      await tester.pumpWidget(
        const MaterialApp(
          home: Center(
            child: _TickerGate(
              child: DeviceAnimationWidget(animatedBackground: true),
            ),
          ),
        ),
      );
      await tester.pump();
      expect(tester.binding.transientCallbackCount, greaterThan(0));

      tester.state<_TickerGateState>(find.byType(_TickerGate)).mute();
      await tester.pump();
      expect(tester.binding.transientCallbackCount, 0);

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      tester.state<_TickerGateState>(find.byType(_TickerGate)).unmute();
      await tester.pump();
      expect(tester.binding.transientCallbackCount, greaterThan(0));

      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
      expect(tester.binding.transientCallbackCount, 0);
      tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
      await tester.pump();
      expect(tester.binding.transientCallbackCount, greaterThan(0));
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('scanning ripple ticks only while scanning in the foreground', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: ScanningRippleWidget(isScanning: false, size: 30),
      ),
    );
    await tester.pump();
    expect(tester.binding.transientCallbackCount, 0);

    await tester.pumpWidget(
      const MaterialApp(
        home: TickerMode(
          enabled: false,
          child: ScanningRippleWidget(isScanning: true, size: 30),
        ),
      ),
    );
    await tester.pump();
    expect(tester.binding.transientCallbackCount, 0);

    await tester.pumpWidget(
      const MaterialApp(home: ScanningRippleWidget(isScanning: true, size: 30)),
    );
    await tester.pump();
    expect(tester.binding.transientCallbackCount, greaterThan(0));

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    expect(tester.binding.transientCallbackCount, 0);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    expect(tester.binding.transientCallbackCount, greaterThan(0));
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('shimmer is a static skeleton when tickers are off', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: TickerMode(
          enabled: false,
          child: ShimmerWithTimeout(child: SizedBox.square(dimension: 20)),
        ),
      ),
    );
    await tester.pump(const Duration(milliseconds: 100));
    expect(find.byType(Shimmer), findsNothing);
    expect(tester.binding.transientCallbackCount, 0);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets(
    'shortcut listener ignores unchanged capture and device notifies',
    (tester) async {
      var calls = 0;
      final device = _FakeDevice();
      final capture = _FakeCapture();
      await tester.pumpWidget(
        MultiProvider(
          providers: [
            ChangeNotifierProvider<DeviceProvider>.value(value: device),
            ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ],
          child: MaterialApp(
            home: HomeShortcutListener(
              onUpdate: (_) => calls++,
              child: const SizedBox.shrink(),
            ),
          ),
        ),
      );
      expect(calls, 0);

      device.notifyListeners();
      capture.notifyListeners();
      await tester.pump();
      expect(calls, 0);

      capture.recordingState = RecordingState.pause;
      capture.notifyListeners();
      await tester.pump();
      expect(calls, 1);

      capture.notifyListeners();
      device.notifyListeners();
      await tester.pump();
      expect(calls, 1);

      device.isConnected = true;
      device.notifyListeners();
      await tester.pump();
      expect(calls, 2);
      await tester.pumpWidget(const SizedBox.shrink());
    },
  );

  testWidgets('capture row selector ignores segment-version notifies', (
    tester,
  ) async {
    final counts = _Counts();
    final capture = _FakeCapture();
    await tester.pumpWidget(
      ChangeNotifierProvider<CaptureProvider>.value(
        value: capture,
        child: MaterialApp(
          home: Column(children: [_SelectorProbe(counts), _WatchProbe(counts)]),
        ),
      ),
    );
    expect(counts.selector, 1);
    expect(counts.watch, 1);
    expect(find.text('listening'), findsOneWidget);

    capture.version++;
    capture.notifyListeners();
    await tester.pump();
    expect(
      counts.selector,
      1,
      reason: 'a segment version bump does not change the row',
    );
    expect(counts.watch, 2, reason: 'a whole-provider watch still rebuilds');

    capture.paused = true;
    capture.notifyListeners();
    await tester.pump();
    expect(counts.selector, 2);
    expect(counts.watch, 3);
    expect(find.text('paused'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}

QuietSpinnerPainter _spinnerPainter(WidgetTester tester) {
  return tester
      .widget<CustomPaint>(
        find.descendant(of: find.byType(QuietSpinner), matching: find.byType(CustomPaint)),
      )
      .painter! as QuietSpinnerPainter;
}

double _opacity(WidgetTester tester, Type host) {
  return tester
      .widget<Opacity>(
        find.descendant(of: find.byType(host), matching: find.byType(Opacity)),
      )
      .opacity;
}

List<double> _matrix(WidgetTester tester) {
  return tester.widget<Transform>(find.byType(Transform).first).transform.storage.toList();
}

class _TickerGate extends StatefulWidget {
  const _TickerGate({required this.child});

  final Widget child;

  @override
  State<_TickerGate> createState() => _TickerGateState();
}

class _TickerGateState extends State<_TickerGate> {
  bool _enabled = true;

  void mute() => setState(() => _enabled = false);

  void unmute() => setState(() => _enabled = true);

  @override
  Widget build(BuildContext context) => TickerMode(enabled: _enabled, child: widget.child);
}

class _Counts {
  int selector = 0;
  int watch = 0;
}

class _SelectorProbe extends StatelessWidget {
  const _SelectorProbe(this.counts);

  final _Counts counts;

  @override
  Widget build(BuildContext context) {
    final snap = context.select<CaptureProvider, HomeCaptureRowSnapshot>(
      homeCaptureRowSnapshot,
    );
    counts.selector++;
    return Text(snap.state.name);
  }
}

class _WatchProbe extends StatelessWidget {
  const _WatchProbe(this.counts);

  final _Counts counts;

  @override
  Widget build(BuildContext context) {
    context.watch<CaptureProvider>();
    counts.watch++;
    return const SizedBox.shrink();
  }
}

class _FakeDevice extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;

  @override
  bool isConnected = false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeCapture extends ChangeNotifier implements CaptureProvider {
  @override
  RecordingState recordingState = RecordingState.record;

  bool paused = false;

  int version = 0;

  @override
  bool get isPaused => paused;

  @override
  bool get isCallActive => false;

  @override
  String? get liveCaptureSource => null;

  @override
  bool get pendantCaptureActionRequired => false;

  @override
  bool get pendantCaptureVerified => true;

  @override
  LocalSttFailure? get localSttFailure => null;

  @override
  MessageServiceStatusEvent? get terminalTranscriptionFailure => null;

  @override
  Duration? get customSttBufferingDuration => null;

  @override
  bool get liveWordsShown => false;

  @override
  LivePreviewController? get livePreview => null;

  @override
  BtDevice? get recordingDevice => null;

  @override
  bool get transcriptServiceReady => true;

  @override
  List<TranscriptSegment> segments = [];

  @override
  List<ConversationPhoto> photos = [];

  @override
  int get segmentsPhotosVersion => version;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
