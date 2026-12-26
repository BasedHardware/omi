import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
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

  testWidgets('home-row spinner turns the OmiSpinner arc at 30 fps without a vsync ticker', (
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
    final arc = tester.widget<OmiSpinnerArc>(find.byType(OmiSpinnerArc));
    expect(arc.size, OmiSpinnerSize.small);
    expect(OmiSpinnerArc.sweep, greaterThan(math.pi));
    expect(debugQuietSpinnerClockSpinners, 1);

    // The arc is a cached layer: turning it moves the layer and never
    // re-records the stroke.
    final boundary = tester.renderObject<RenderRepaintBoundary>(
      find.ancestor(of: find.byType(OmiSpinnerArc), matching: find.byType(RepaintBoundary)).first,
    );
    boundary.debugResetMetrics();

    // Small even steps (12 degrees), 30 a second: smooth, not quarter-turn jumps.
    final angles = <double>[];
    for (var i = 0; i < 30; i++) {
      await tester.pump(kQuietSpinnerFrame);
      angles.add(_spinnerTurns(tester));
      expect(tester.binding.transientCallbackCount, 0);
    }
    for (var i = 1; i < angles.length; i++) {
      final step = (angles[i] - angles[i - 1]) % 1;
      expect(step, closeTo(1 / 30, 0.002));
    }
    expect(angles.toSet().length, 30);
    expect(boundary.debugSymmetricPaintCount, 0);
    expect(boundary.debugAsymmetricPaintCount, greaterThan(0));

    await tester.pumpWidget(const SizedBox.shrink());
    expect(debugQuietSpinnerClockSpinners, 0);
  });

  testWidgets('home-row spinners share one clock and turn together', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Column(children: [QuietSpinner(), QuietSpinner(), QuietSpinner()]),
      ),
    );
    expect(debugQuietSpinnerClockSpinners, 3);
    await tester.pump(kQuietSpinnerFrame * 7);
    final turns = tester
        .widgetList<Transform>(
          find.descendant(of: find.byType(QuietSpinner), matching: find.byType(Transform)),
        )
        .map((t) => t.transform.storage[1])
        .toSet();
    expect(turns.length, 1);
    expect(turns.single, isNot(0));
    await tester.pumpWidget(const SizedBox.shrink());
    expect(debugQuietSpinnerClockSpinners, 0);
  });

  testWidgets('home-row spinner settles to a slow pulse after its timeout and spins again on return', (
    tester,
  ) async {
    await tester.pumpWidget(const MaterialApp(home: Center(child: QuietSpinner())));
    await tester.pump(kQuietSpinnerTimeout - kQuietSpinnerFrame);
    expect(_spinnerTransform, findsOneWidget);

    await tester.pump(kQuietSpinnerFrame);
    expect(_spinnerTransform, findsNothing);
    expect(debugQuietSpinnerClockSpinners, 0);
    expect(find.byType(OmiSpinnerArc), findsOneWidget);
    expect(_opacity(tester, QuietSpinner), 1);
    await tester.pump(kAmbientMotionStep);
    expect(_opacity(tester, QuietSpinner), 0.45);
    expect(tester.binding.transientCallbackCount, 0);

    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pump();
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    expect(_spinnerTransform, findsOneWidget);
    expect(debugQuietSpinnerClockSpinners, 1);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('home-row spinner holds a still arc under reduce motion, a muted ticker, or in the background', (
    tester,
  ) async {
    for (final home in const <Widget>[
      TickerMode(enabled: false, child: QuietSpinner()),
      MediaQuery(data: MediaQueryData(disableAnimations: true), child: QuietSpinner()),
    ]) {
      await tester.pumpWidget(MaterialApp(home: home));
      await tester.pump(kQuietSpinnerFrame * 10);
      expect(_spinnerTransform, findsNothing);
      expect(find.byType(OmiSpinnerArc), findsOneWidget);
      expect(debugQuietSpinnerClockSpinners, 0);
      expect(tester.binding.transientCallbackCount, 0);
      await tester.pumpWidget(const SizedBox.shrink());
    }

    await tester.pumpWidget(const MaterialApp(home: QuietSpinner()));
    expect(debugQuietSpinnerClockSpinners, 1);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pump(kQuietSpinnerFrame * 10);
    expect(_spinnerTransform, findsNothing);
    expect(debugQuietSpinnerClockSpinners, 0);
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump();
    expect(debugQuietSpinnerClockSpinners, 1);
    await tester.pumpWidget(const SizedBox.shrink());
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

Finder get _spinnerTransform => find.descendant(of: find.byType(QuietSpinner), matching: find.byType(Transform));

/// The spinner's rotation as a fraction of a turn, in [0, 1).
double _spinnerTurns(WidgetTester tester) {
  final m = tester.widget<Transform>(_spinnerTransform).transform.storage;
  return (math.atan2(m[1], m[0]) / (2 * math.pi)) % 1;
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
  bool get pausePending => false;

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
