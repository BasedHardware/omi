import 'dart:async';
import 'dart:ui' show FrameTiming;

import 'package:flutter/services.dart';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/utils/analytics/analytics_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/app_session_telemetry.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _FakeAnalyticsAdapter adapter;
  late AppSessionTelemetry telemetry;
  var nextId = 0;

  setUp(() async {
    nextId = 0;
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    adapter = _FakeAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
    telemetry = AppSessionTelemetry(
      createSessionId: () => 'session-${++nextId}',
    );
  });

  tearDown(AnalyticsManager.resetForTesting);

  for (final patch in [0, 3]) {
    test('first cold session carries the known running patch $patch without another event', () async {
      AnalyticsManager().setRunningPatch(patch);
      telemetry.recordColdStart();
      await AnalyticsManager.flushPending(force: true);
      expect(adapter.events.single.properties, containsPair('shorebird_patch', patch));
    });
  }

  test('late patch evidence does not relabel the earlier session or bypass opt-out', () async {
    telemetry.recordColdStart();
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.single.properties, isNot(contains('shorebird_patch')));
    AnalyticsManager().optOutTracking();
    AnalyticsManager().setRunningPatch(1);
    telemetry.recordBackgrounded();
    telemetry.recordResumed();
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events, hasLength(1));
  });

  test('records one cold-start session', () async {
    telemetry.recordColdStart();
    telemetry.recordColdStart();
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events, hasLength(1));
    expect(adapter.events.single.eventName, 'App Session Started');
    expect(adapter.events.single.properties, containsPair('app_session_id', 'session-1'));
    expect(adapter.events.single.properties, containsPair('start_kind', 'coldStart'));
  });

  testWidgets('uses the first raster wall time and sends only elapsed milliseconds', (tester) async {
    const channel = MethodChannel('com.omi/launch');
    final inputs = <MethodCall>[];
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(channel, (call) async {
      inputs.add(call);
      return 1700000000123456 - 61250000;
    });
    final duration = AppSessionTelemetry.iosFirstFrameMs();
    telemetry.recordColdStart(firstFrameMs: duration);
    final frame = FrameTiming(
      vsyncStart: 1,
      buildStart: 2,
      buildFinish: 3,
      rasterStart: 4,
      rasterFinish: 5,
      rasterFinishWallTime: 1700000000123456,
    );
    await tester.pump();
    await tester.pump(const Duration(seconds: 60));
    tester.binding.platformDispatcher.onReportTimings!([frame]);
    await tester.pump();
    expect(await duration, 61250);
    await AnalyticsManager.flushPending(force: true);
    expect(inputs.single.method, 'processStartMicros');
    expect(inputs.single.arguments, isNull);
    expect(adapter.events.single.properties, containsPair('process_to_first_frame_ms', 61250));
    expect(adapter.events.single.properties.values, isNot(contains(1700000000123456)));
  });

  testWidgets('older iOS engine without launch channel still records the session', (tester) async {
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('com.omi/launch'),
      (_) async => throw MissingPluginException(),
    );
    telemetry.recordColdStart(firstFrameMs: AppSessionTelemetry.iosFirstFrameMs());
    await tester.pump();
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.single.properties, isNot(contains('process_to_first_frame_ms')));
  });

  testWidgets('missing first frame timing leaves a coldStart without a duration', (tester) async {
    tester.binding.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('com.omi/launch'),
      (_) async => 1000,
    );
    telemetry.recordColdStart(firstFrameMs: AppSessionTelemetry.iosFirstFrameMs());
    await tester.pump();
    await tester.pump(const Duration(minutes: 3));
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.single.properties, isNot(contains('process_to_first_frame_ms')));
  });

  test('only coldStart carries process to first frame duration', () async {
    final frame = Completer<int?>();
    telemetry.recordColdStart(firstFrameMs: frame.future);
    frame.complete(105597);
    await frame.future;
    telemetry.recordBackgrounded();
    telemetry.recordResumed();
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events, hasLength(2));
    expect(adapter.events.first.properties, containsPair('process_to_first_frame_ms', 105597));
    expect(adapter.events.last.properties, isNot(contains('process_to_first_frame_ms')));
  });

  test('background before rasterization sends coldStart once without a stale timing', () async {
    final frame = Completer<int?>();
    telemetry.recordColdStart(firstFrameMs: frame.future);
    telemetry.recordBackgrounded();
    telemetry.recordResumed();
    frame.complete(2500);
    await frame.future;
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events.map((e) => e.properties['start_kind']), ['coldStart', 'foreground']);
    expect(adapter.events.every((e) => !e.properties.containsKey('process_to_first_frame_ms')), isTrue);
  });

  test('opting out while waiting for a frame never sends the pending event', () async {
    final frame = Completer<int?>();
    telemetry.recordColdStart(firstFrameMs: frame.future);
    AnalyticsManager().optOutTracking();
    frame.complete(400);
    await frame.future;
    await AnalyticsManager.flushPending(force: true);
    expect(adapter.events, isEmpty);
  });

  test('records a fresh session only after backgrounding', () async {
    telemetry.recordColdStart();
    telemetry.recordResumed();
    telemetry.recordBackgrounded();
    telemetry.recordResumed();
    telemetry.recordResumed();
    await AnalyticsManager.flushPending(force: true);

    expect(adapter.events.map((event) => event.eventName), ['App Session Started', 'App Session Started']);
    expect(adapter.events[0].properties, containsPair('app_session_id', 'session-1'));
    expect(adapter.events[0].properties, containsPair('start_kind', 'coldStart'));
    expect(adapter.events[1].properties, containsPair('app_session_id', 'session-2'));
    expect(adapter.events[1].properties, containsPair('start_kind', 'foreground'));
  });
}

class _FakeAnalyticsAdapter implements AnalyticsAdapter {
  final List<_RecordedEvent> events = [];

  @override
  bool get isInitialized => true;

  @override
  Future<void> init() async {}

  @override
  void identify({
    required String userId,
    Map<String, Object>? userProperties,
  }) {}

  @override
  void alias({required String newUserId}) {}

  @override
  void track({required String eventName, Map<String, Object>? properties}) {
    events.add(_RecordedEvent(eventName, properties ?? const {}));
  }

  @override
  void setInteractionContext({String? screenName, required String target}) {}

  @override
  void registerSuperProperties(Map<String, Object> properties) {}

  @override
  void enable() {}

  @override
  void disable() {}

  @override
  void reset() {}
}

class _RecordedEvent {
  const _RecordedEvent(this.eventName, this.properties);

  final String eventName;
  final Map<String, Object> properties;
}
