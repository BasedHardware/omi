import 'dart:convert';

import 'package:clock/clock.dart';
import 'package:fl_chart/fl_chart.dart';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/device_diagnostics.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/services.dart';
import 'package:omi/ui/omi_theme.dart';
import 'package:omi/ui/ui.dart' show OmiSettingsGroup;
import 'package:omi/ui/omi_tokens.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _NoConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async => [ConnectivityResult.none];

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

BleDisconnectEvent _event(int timestamp,
    {String eventType = 'disconnect', int timeToReconnectMs = 0, bool isManual = false}) {
  return BleDisconnectEvent(
    timestamp: timestamp,
    reason: eventType == 'fail_to_connect' ? 'connection_timeout' : 'clean_disconnect',
    reasonCode: 8,
    isManual: isManual,
    eventType: eventType,
    lastRssi: -70,
    connectionDurationMs: eventType == 'disconnect' ? 60000 : 0,
    appState: 'background',
    timeToReconnectMs: timeToReconnectMs,
    rssiTrend: 'sudden',
  );
}

class _Device extends DeviceProvider {
  void connect(bool connected) {
    isConnected = connected;
    notifyListeners();
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  final mockedChannels = <String>{};

  void mockBleHostApi(String method, Object? reply) {
    final channel = 'dev.flutter.pigeon.omi_pigeon.BleHostApi.$method';
    mockedChannels.add(channel);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(
      channel,
      (ByteData? message) async => BleHostApi.pigeonChannelCodec.encodeMessage(<Object?>[reply]),
    );
  }

  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    ConnectivityPlatform.instance = _NoConnectivityPlatform();
    try {
      await ServiceManager.init();
    } catch (_) {
      // Ignore if already initialized by another test.
    }
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    mockBleHostApi('getBatteryHistory', <Object?>[]);
    mockBleHostApi('startRssiStreaming', null);
    mockBleHostApi('stopRssiStreaming', null);
  });

  tearDown(() {
    for (final channel in mockedChannels) {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMessageHandler(channel, null);
    }
    mockedChannels.clear();
  });

  Future<void> pumpPage(WidgetTester tester, {DeviceProvider? deviceProvider}) async {
    final provider = deviceProvider ?? DeviceProvider();
    addTearDown(provider.dispose);
    await tester.pumpWidget(
      ChangeNotifierProvider.value(
        value: provider,
        child: MaterialApp(
          theme: buildOmiTheme(),
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: const [Locale('en')],
          home: const DeviceDiagnostics(deviceId: 'AA:BB:CC:DD:EE:FF'),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  BleDeviceDiagnostics diagnostics(
    List<BleDisconnectEvent> history, {
    int reconnectionCount = 10048,
    int failToConnectCount = 12,
    int? connectedAt,
  }) {
    return BleDeviceDiagnostics(
      disconnectHistory: history,
      reconnectionCount: reconnectionCount,
      connectedAt: connectedAt ?? DateTime.now().millisecondsSinceEpoch - 60000,
      failToConnectCount: failToConnectCount,
      nativeBackgroundBytesConsumed: 0,
      nativeBackgroundPacketsConsumed: 0,
    );
  }

  Color? textColor(WidgetTester tester, String text) => tester.widget<Text>(find.text(text)).style?.color;

  testWidgets('Day and Week anchor sparse readings and show a lone point', (tester) async {
    // The page's clock. The real one is a few milliseconds ahead of it, which hides a reading from "now".
    final now = clock.now().millisecondsSinceEpoch;
    mockBleHostApi('getDeviceDiagnostics', diagnostics(const []));
    mockBleHostApi('getExtendedDeviceDiagnostics', '{}');
    mockBleHostApi('getBatteryHistory', [BleBatteryPoint(timestamp: now - 3600000, level: 82)]);
    await pumpPage(tester);
    LineChartData chart() => tester.widget<LineChart>(find.byType(LineChart)).data;
    expect(chart().minX, -24);
    expect(chart().maxX, 0);
    expect(chart().titlesData.bottomTitles.sideTitles.interval, 4);
    expect(chart().lineBarsData.single.dotData.show, isTrue);
    mockBleHostApi('getBatteryHistory', [
      BleBatteryPoint(timestamp: now - 3600000, level: 82),
      BleBatteryPoint(timestamp: now, level: 75),
    ]);
    await tester.ensureVisible(find.text('Week'));
    await tester.tap(find.text('Week'));
    await tester.pumpAndSettle();
    expect(chart().minX, -168);
    expect(chart().maxX, 0);
    expect(chart().titlesData.bottomTitles.sideTitles.interval, 24);
    expect(chart().lineBarsData.single.spots, hasLength(2));
    expect(find.text('7d'), findsOneWidget);
    expect(find.text('0d'), findsOneWidget);
  });

  testWidgets('disabled health recording does not present empty data as a healthy week', (tester) async {
    addTearDown(AnalyticsManager.resetForTesting);
    await AnalyticsManager().optOutTracking();
    mockBleHostApi('getDeviceDiagnostics', diagnostics(const []));
    mockBleHostApi('getExtendedDeviceDiagnostics', '{}');
    await pumpPage(tester);
    expect(find.text('Connection history unavailable'), findsOneWidget);
    expect(find.text('Try Again'), findsNothing);
    expect(find.text('Reconnects on its own'), findsNothing);
  });

  testWidgets('failed connection history offers retry without a healthy verdict', (tester) async {
    mockBleHostApi('getDeviceDiagnostics', null);
    mockBleHostApi('getExtendedDeviceDiagnostics', '{}');
    await pumpPage(tester);
    expect(find.text('Connection history unavailable'), findsOneWidget);
    expect(find.text('No drops this week'), findsNothing);
    mockBleHostApi('getDeviceDiagnostics', diagnostics(const []));
    await tester.tap(find.text('Try Again'));
    await tester.pumpAndSettle();
    expect(find.text('Connection history unavailable'), findsNothing);
  });

  testWidgets('signal tooltips use measured dBm and disconnect clears live readings', (tester) async {
    mockBleHostApi('getDeviceDiagnostics', diagnostics(const []));
    mockBleHostApi('getExtendedDeviceDiagnostics', '{}');
    final device = _Device()..isConnected = true;
    await pumpPage(tester, deviceProvider: device);
    for (final value in [-32, -108]) {
      BleBridge.instance.onRssiUpdate('AA:BB:CC:DD:EE:FF', value);
      await tester.pump(const Duration(milliseconds: 100));
    }
    final data = tester.widget<LineChart>(find.byType(LineChart)).data;
    final bar = data.lineBarsData.single;
    final tips = data.lineTouchData.touchTooltipData.getTooltipItems([
      for (var i = 0; i < 2; i++) LineBarSpot(bar, 0, bar.spots[i]),
    ]);
    expect(tips.map((t) => t!.text), ['-32 dBm', '-108 dBm']);
    device.connect(false);
    await tester.pumpAndSettle();
    expect(find.byType(LineChart), findsNothing);
    final placeholders = find.descendant(
      of: find.ancestor(of: find.text('Right Now'), matching: find.byType(OmiSettingsGroup)),
      matching: find.text('--'),
    );
    expect(placeholders, findsNWidgets(3));
    mockBleHostApi('getDeviceDiagnostics',
        diagnostics([_event(DateTime.now().millisecondsSinceEpoch, eventType: 'fail_to_connect')]));
    device.connect(true);
    await tester.pumpAndSettle();
    expect(placeholders, findsNWidgets(2));
    expect(find.byType(LineChart), findsNothing);
    for (final value in [-60, -62]) {
      BleBridge.instance.onRssiUpdate('AA:BB:CC:DD:EE:FF', value);
      await tester.pump(const Duration(milliseconds: 100));
    }
    expect(find.byType(LineChart), findsOneWidget);
    await tester.pump(const Duration(seconds: 61));
    expect(find.byType(LineChart), findsNothing);
    expect(find.text('-62 dBm'), findsNothing);
  });

  testWidgets('Right Now shows no battery reading while the pendant is disconnected', (tester) async {
    mockBleHostApi('getDeviceDiagnostics', diagnostics(const [], connectedAt: 0));
    mockBleHostApi('getExtendedDeviceDiagnostics', '{}');
    // The last level seen before the link dropped; the provider keeps it after disconnecting.
    final provider = DeviceProvider()..batteryLevel = 73;
    expect(provider.isConnected, isFalse);

    await pumpPage(tester, deviceProvider: provider);

    expect(find.text('Right Now'), findsOneWidget);
    expect(find.text('73%'), findsNothing);
  });

  testWidgets('Right Now shows the battery while the pendant is connected', (tester) async {
    mockBleHostApi('getDeviceDiagnostics', diagnostics(const []));
    mockBleHostApi('getExtendedDeviceDiagnostics', '{}');
    final provider = DeviceProvider()
      ..batteryLevel = 73
      ..isConnected = true;

    await pumpPage(tester, deviceProvider: provider);

    expect(find.text('73%'), findsOneWidget);
  });

  testWidgets('Last 7 Days leads with the window counts and keeps lifetime in the footnote', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    final since = now - 3 * 24 * 3600 * 1000;
    mockBleHostApi(
      'getDeviceDiagnostics',
      diagnostics([
        _event(since - 24 * 3600 * 1000, timeToReconnectMs: 4000), // before the window anchor
        _event(since + 3600 * 1000, timeToReconnectMs: 5000), // recovered → counted
        _event(since + 90 * 60 * 1000, timeToReconnectMs: 7000), // recovered → counted
        _event(since + 2 * 3600 * 1000, eventType: 'fail_to_connect'), // counted as failed connect
        _event(since + 3 * 3600 * 1000, timeToReconnectMs: 0), // not yet reconnected → still a drop
      ]),
    );
    mockBleHostApi('getExtendedDeviceDiagnostics', jsonEncode({'counters_since': since}));

    await pumpPage(tester);

    expect(find.text('Right Now'), findsOneWidget);
    expect(find.text('Last 7 Days'), findsOneWidget);
    expect(find.text('Drops'), findsOneWidget);
    expect(find.text('3'), findsOneWidget);
    expect(find.text('Failed connections'), findsOneWidget);
    expect(find.text('1'), findsOneWidget);
    expect(find.text('Longest gap'), findsOneWidget);
    expect(find.text('7s'), findsOneWidget);
    expect(find.text('Since pairing: 10048 reconnections, 12 failed connections.'), findsOneWidget);
    // The failed connect is days old, so the verdict stays healthy; median of 5 s and 7 s.
    expect(find.byKey(const Key('diagnostics_verdict_ok')), findsOneWidget);
    expect(find.text('Brief drops, back in about 6s each time'), findsOneWidget);
    // Counts are neutral text, never status colours.
    expect(textColor(tester, '3'), OmiColors.textSecondary);
    expect(textColor(tester, '1'), OmiColors.textSecondary);
    // Lifetime numbers no longer hold the headline position.
    expect(find.text('10048'), findsNothing);
    expect(find.text('12'), findsNothing);
  });

  for (final hasRecentEvents in [false, true]) {
    testWidgets('seven-day cards expire retained events without another native write ($hasRecentEvents)', (
      tester,
    ) async {
      final now = DateTime.now().millisecondsSinceEpoch;
      const dayMs = 24 * 3600 * 1000;
      mockBleHostApi(
        'getDeviceDiagnostics',
        BleDeviceDiagnostics(
          disconnectHistory: [
            _event(now - 8 * dayMs, timeToReconnectMs: 5000),
            _event(now - 8 * dayMs, eventType: 'fail_to_connect'),
            if (hasRecentEvents) _event(now - dayMs, timeToReconnectMs: 6000),
            if (hasRecentEvents) _event(now - dayMs, eventType: 'fail_to_connect'),
          ],
          reconnectionCount: 10048,
          connectedAt: 0,
          failToConnectCount: 12,
          nativeBackgroundBytesConsumed: 0,
          nativeBackgroundPacketsConsumed: 0,
        ),
      );
      mockBleHostApi('getExtendedDeviceDiagnostics', jsonEncode({'counters_since': now - 14 * dayMs}));

      await pumpPage(tester);

      expect(find.text('Drops'), findsOneWidget);
      expect(find.text('Failed connections'), findsOneWidget);
      expect(find.text(hasRecentEvents ? '1' : '0'), findsNWidgets(2));
      expect(find.text('Since pairing: 10048 reconnections, 12 failed connections.'), findsOneWidget);
    });
  }

  testWidgets('missing anchor counts retained unrecovered drops and keeps lifetime reconnections separate',
      (tester) async {
    mockBleHostApi(
        'getDeviceDiagnostics', diagnostics([_event(DateTime.now().millisecondsSinceEpoch - 1000)], connectedAt: 0));
    // No counters_since: extended diagnostics came back empty.
    mockBleHostApi('getExtendedDeviceDiagnostics', jsonEncode({}));

    await pumpPage(tester);

    expect(find.text('Drops'), findsOneWidget);
    expect(find.text('1'), findsOneWidget);
    expect(find.text('Failed connections'), findsOneWidget);
    expect(find.text('0'), findsOneWidget);
    expect(find.text('Since pairing: 10048 reconnections, 12 failed connections.'), findsOneWidget);
    expect(find.text('No drops this week'), findsNothing);
    expect(find.byKey(const Key('diagnostics_verdict_ok')), findsNothing);
  });

  testWidgets('a failed connection in the last 24 hours turns the verdict', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    mockBleHostApi(
      'getDeviceDiagnostics',
      diagnostics([
        _event(now - 5 * 3600 * 1000, timeToReconnectMs: 2000),
        _event(now - 2 * 3600 * 1000, eventType: 'fail_to_connect'),
      ], failToConnectCount: 1),
    );
    mockBleHostApi('getExtendedDeviceDiagnostics', jsonEncode({'counters_since': now - 30 * 24 * 3600 * 1000}));

    await pumpPage(tester);

    expect(find.byKey(const Key('diagnostics_verdict_trouble')), findsOneWidget);
    expect(find.text('Having trouble connecting'), findsOneWidget);
    expect(find.text('Failed connections in the last 24 hours: 1'), findsOneWidget);
    expect(find.byKey(const Key('diagnostics_verdict_ok')), findsNothing);
  });

  testWidgets('history dots: red only for a failed connection in the last 24 hours', (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    const hour = 3600 * 1000;
    mockBleHostApi(
      'getDeviceDiagnostics',
      diagnostics([
        _event(now - 48 * hour), // no recorded reconnect time: still routine
        _event(now - 30 * hour, eventType: 'fail_to_connect'),
        _event(now - 2 * hour, eventType: 'fail_to_connect'),
      ], failToConnectCount: 2),
    );
    mockBleHostApi('getExtendedDeviceDiagnostics', jsonEncode({'counters_since': now - 30 * 24 * hour}));

    await pumpPage(tester);

    List<Color?> dots() => tester
        .widgetList<Container>(find.byType(Container))
        .map((c) => c.decoration)
        .whereType<BoxDecoration>()
        .where((d) => d.shape == BoxShape.circle)
        .map((d) => d.color)
        .toList();
    // An older failure is grey like any routine event: only the last 24 hours is red.
    expect(dots().where((c) => c == OmiColors.danger), hasLength(1));
    expect(dots().where((c) => c == OmiColors.warning), isEmpty);
    expect(dots().where((c) => c == OmiColors.textTertiary), hasLength(2));
  });

  testWidgets("David's week renders healthy: 357 recovered drops, one long gap, no failures", (tester) async {
    final now = DateTime.now().millisecondsSinceEpoch;
    const week = 7 * 24 * 3600 * 1000;
    mockBleHostApi(
      'getDeviceDiagnostics',
      diagnostics(
        [
          for (var i = 0; i < 357; i++)
            _event(now - week + (i + 1) * week ~/ 358, timeToReconnectMs: i == 100 ? 40000 : 1000 + (i % 3) * 1000),
        ],
        reconnectionCount: 368,
        failToConnectCount: 0,
      ),
    );
    mockBleHostApi('getExtendedDeviceDiagnostics', jsonEncode({'counters_since': now - 30 * 24 * 3600 * 1000}));

    await pumpPage(tester, deviceProvider: DeviceProvider()..isConnected = true);
    BleBridge.instance.onRssiUpdate('AA:BB:CC:DD:EE:FF', -68);
    await tester.pump();

    expect(tester.takeException(), isNull);
    expect(find.text('Reconnects on its own'), findsOneWidget);
    expect(find.text('Brief drops, back in about 2s each time'), findsOneWidget);
    expect(find.text('357'), findsOneWidget);
    expect(find.text('about 2 an hour'), findsOneWidget);
    expect(find.text('40s'), findsOneWidget);
    expect(find.text('Since pairing: 368 reconnections, 0 failed connections.'), findsOneWidget);
    expect(textColor(tester, '357'), OmiColors.textSecondary);
    // −68 dBm is Good, and Good is green.
    expect(find.text('Good'), findsOneWidget);
    expect(find.text('-68 dBm'), findsOneWidget);
  });

  group('thresholds', () {
    test('signal word and colour share one set of bands', () {
      expect(diagnosticsSignalFor(-55), DiagnosticsSignal.excellent);
      expect(diagnosticsSignalFor(-60), DiagnosticsSignal.excellent);
      expect(diagnosticsSignalFor(-68), DiagnosticsSignal.good);
      expect(diagnosticsSignalFor(-75), DiagnosticsSignal.good);
      expect(diagnosticsSignalFor(-76), DiagnosticsSignal.fair);
      expect(diagnosticsSignalFor(-85), DiagnosticsSignal.fair);
      expect(diagnosticsSignalFor(-86), DiagnosticsSignal.weak);
      expect(diagnosticsSignalColor(-60), OmiColors.textPrimary);
      expect(diagnosticsSignalColor(-68), OmiColors.textPrimary);
      expect(diagnosticsSignalColor(-75), OmiColors.textPrimary);
      expect(diagnosticsSignalColor(-76), OmiColors.textPrimary);
      expect(diagnosticsSignalColor(-85), OmiColors.textPrimary);
      expect(diagnosticsSignalColor(-86), OmiColors.danger);
    });

    test('battery is neutral above 10%, red at 10% and below', () {
      expect(diagnosticsBatteryColor(100), OmiColors.textPrimary);
      expect(diagnosticsBatteryColor(21), OmiColors.textPrimary);
      expect(diagnosticsBatteryColor(20), OmiColors.textPrimary);
      expect(diagnosticsBatteryColor(11), OmiColors.textPrimary);
      expect(diagnosticsBatteryColor(10), OmiColors.danger);
      expect(diagnosticsBatteryColor(0), OmiColors.danger);
    });
  });

  group('summarizeDiagnostics', () {
    const hour = 3600 * 1000;
    final now = DateTime(2026, 10, 3, 12).millisecondsSinceEpoch;

    test('long gaps never turn the verdict; only a failed connect in 24 h does', () {
      final gaps = summarizeDiagnostics(
        [
          _event(now - 2 * hour, timeToReconnectMs: 45 * 60 * 1000),
          _event(now - 30 * hour, eventType: 'fail_to_connect'),
        ],
        nowMs: now,
        sinceMs: now - 48 * hour,
      );
      expect(gaps.hasTrouble, isFalse);
      expect(gaps.longestGapMs, 45 * 60 * 1000);
      expect(gaps.failed, 1);
      expect(gaps.failedLast24h, 0);

      final recent = summarizeDiagnostics(
        [_event(now - 23 * hour, eventType: 'fail_to_connect')],
        nowMs: now,
        sinceMs: now - 48 * hour,
      );
      expect(recent.hasTrouble, isTrue);
      expect(recent.failedLast24h, 1);
    });

    test('unrecovered drops count but manual actions and audio recovery stamps do not', () {
      final summary = summarizeDiagnostics([
        _event(now - hour, timeToReconnectMs: 0),
        _event(now - hour, timeToReconnectMs: 2000, isManual: true),
        _event(now - hour, eventType: 'audio_recovered', timeToReconnectMs: 5000),
        _event(now - hour, eventType: 'fail_to_connect', timeToReconnectMs: 9000),
      ], nowMs: now, sinceMs: now - 2 * hour);
      expect(summary.drops, 1);
      expect(summary.failed, 1);
      expect(summary.medianReconnectMs, isNull);
      expect(summary.longestGapMs, isNull);
    });

    test('bundle and UI share the retained window even without an anchor or for future rows', () {
      final times = [now - 8 * 24 * hour, now - hour, now + hour];
      final events = [for (final t in times) _event(t)];
      final rows = [
        for (final t in times) {'timestamp': t, 'eventType': 'disconnect', 'isManual': false}
      ];
      expect(summarizeDiagnostics(events, nowMs: now).drops, 1);
      expect(
          diagnosticsWindowDropCount([
            ...rows,
            {'timestamp': now - hour, 'eventType': 'disconnect', 'isManual': true},
            {'timestamp': now - hour, 'eventType': 'audio_recovered', 'isManual': false},
          ], nowMs: now),
          1);
      expect(
          diagnosticsWindowDropCount([
            {'timestamp': now - hour, 'lostAudioResolvedAt': now},
          ], nowMs: now),
          0,
          reason: 'legacy recovery stamps are not BLE drops');
    });

    test('median, longest gap and hourly rate over the window', () {
      final summary = summarizeDiagnostics(
        [
          _event(now - 200 * hour, timeToReconnectMs: 99000), // before the anchor
          _event(now - 3 * hour, timeToReconnectMs: 1000),
          _event(now - 2 * hour, timeToReconnectMs: 3000),
          _event(now - 1 * hour, timeToReconnectMs: 2000),
          _event(now - 1 * hour, timeToReconnectMs: 0), // not reconnected
        ],
        nowMs: now,
        sinceMs: now - 2 * hour,
      );
      expect(summary.drops, 3);
      expect(summary.medianReconnectMs, 2500);
      expect(summary.longestGapMs, 3000);
      expect(summary.dropsPerHour, 2);
    });

    test('no drops and no window anchor leave the derived values empty', () {
      final summary = summarizeDiagnostics(const [], nowMs: now);
      expect(summary.drops, 0);
      expect(summary.medianReconnectMs, isNull);
      expect(summary.longestGapMs, isNull);
      expect(summary.dropsPerHour, isNull);
      expect(summary.hasTrouble, isFalse);
    });
  });
}
