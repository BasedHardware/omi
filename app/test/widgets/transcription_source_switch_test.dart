import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/debug_log_manager.dart';

class _StubCaptureProvider extends ChangeNotifier implements CaptureProvider {
  int changes = 0;
  Object? nextError;

  @override
  bool get havingRecordingDevice => false;

  @override
  Future<void> onTranscriptionSettingsChanged() async {
    changes++;
    if (nextError != null) {
      final err = nextError!;
      nextError = null;
      throw err;
    }
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _StubUsageProvider extends ChangeNotifier implements UsageProvider {
  @override
  bool get showSubscriptionUI => false;

  @override
  UserSubscriptionResponse? get subscription => null;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory logDir;
  late _StubCaptureProvider capture;
  late _StubUsageProvider usage;
  late HomeProvider home;

  setUpAll(() async {
    logDir = await Directory.systemTemp.createTemp('transcription_source_switch_logs_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory') return logDir.path;
        return null;
      },
    );
  });

  tearDownAll(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    if (logDir.existsSync()) logDir.deleteSync(recursive: true);
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({
      'uid': 'fixture-user',
      'devLogsToFileEnabled': true,
    });
    await SharedPreferencesUtil.init();
    final logFile = await DebugLogManager.getLogFile();
    if (logFile != null && await logFile.exists()) {
      await logFile.writeAsString('');
    }
    capture = _StubCaptureProvider();
    usage = _StubUsageProvider();
    home = HomeProvider();
  });

  tearDown(() {
    SharedPreferencesUtil.beforeSttRouteChange = null;
    capture.dispose();
    usage.dispose();
    home.dispose();
  });

  Future<void> openPage(WidgetTester tester, CustomSttConfig config) async {
    await SharedPreferencesUtil().saveCustomSttConfig(config);
    await SharedPreferencesUtil().saveConfigForProvider(config.provider, config);
    tester.view.physicalSize = const Size(1179, 2556);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(
      MultiProvider(
        providers: [
          ChangeNotifierProvider<CaptureProvider>.value(value: capture),
          ChangeNotifierProvider<HomeProvider>.value(value: home),
          ChangeNotifierProvider<UsageProvider>.value(value: usage),
        ],
        child: MaterialApp(
          theme: buildOmiTheme(),
          localizationsDelegates: const [
            AppLocalizations.delegate,
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          supportedLocales: AppLocalizations.supportedLocales,
          home: const TranscriptionSettingsPage(),
        ),
      ),
    );
    await tester.pumpAndSettle();
  }

  Future<List<Map<String, dynamic>>> readLogEntries(WidgetTester tester) async {
    // Wait for any DebugLogManager writes queued inside this test's FakeAsync
    // zone to finish writing and settle _writeQueue before the zone closes.
    var settled = false;
    unawaited(DebugLogManager.logInfo('test_log_barrier').whenComplete(() => settled = true));
    for (var i = 0; i < 50 && !settled; i++) {
      await tester.runAsync(() => Future<void>.delayed(const Duration(milliseconds: 10)));
      await tester.pump();
    }
    expect(settled, isTrue, reason: 'DebugLogManager write queue should settle');
    return (await tester.runAsync(() async {
      final file = await DebugLogManager.getLogFile();
      if (file == null || !await file.exists()) return <Map<String, dynamic>>[];
      final lines = await file.readAsLines();
      return [
        for (final line in lines)
          if (line.trim().isNotEmpty) jsonDecode(line) as Map<String, dynamic>,
      ];
    }))!;
  }

  testWidgets('shows inline spinner on target row during switch and clears after completion',
      variant: TargetPlatformVariant.only(TargetPlatform.iOS), (tester) async {
    await openPage(tester, CustomSttConfig.defaultConfig);

    final seal = Completer<void>();
    SharedPreferencesUtil.beforeSttRouteChange = () => seal.future;

    final cloudRow = find.byKey(const Key('transcription_source_omi'));
    final phoneRow = find.byKey(const Key('transcription_source_phone'));
    final parakeetRow = find.byKey(const Key('transcription_source_parakeet'));
    final customRow = find.byKey(const Key('transcription_source_cloud_provider'));

    expect(cloudRow, findsOneWidget);
    expect(phoneRow, findsOneWidget);
    expect(parakeetRow, findsOneWidget);
    expect(customRow, findsOneWidget);
    expect(find.descendant(of: cloudRow, matching: find.byIcon(Icons.check)), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);

    await tester.tap(phoneRow);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 50));

    try {
      // While switching, target row shows a compact inline OmiSpinner and previous row stays checked.
      final omiSpinnerFinder = find.descendant(of: phoneRow, matching: find.byType(OmiSpinner));
      expect(omiSpinnerFinder, findsOneWidget);
      expect(tester.widget<OmiSpinner>(omiSpinnerFinder).size, OmiSpinnerSize.small);
      final spinnerFinder = find.descendant(of: phoneRow, matching: find.byType(CircularProgressIndicator));
      expect(spinnerFinder, findsOneWidget);
      final spinner = tester.widget<CircularProgressIndicator>(spinnerFinder);
      expect(spinner.strokeWidth, 2);
      expect(find.descendant(of: cloudRow, matching: find.byIcon(Icons.check)), findsOneWidget);
      expect(find.descendant(of: cloudRow, matching: find.byType(CircularProgressIndicator)), findsNothing);
    } finally {
      if (!seal.isCompleted) seal.complete();
      await tester.pumpAndSettle();
    }

    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.descendant(of: phoneRow, matching: find.byIcon(Icons.check)), findsOneWidget);
    expect(SharedPreferencesUtil().onDeviceSttSelected, isTrue);
    expect(capture.changes, 1);
  });

  testWidgets('logs switch failure on seal error and logs reconnect failure without false unsaved error',
      variant: TargetPlatformVariant.only(TargetPlatform.iOS), (tester) async {
    await openPage(tester, CustomSttConfig.defaultConfig);

    final seal = Completer<void>();
    SharedPreferencesUtil.beforeSttRouteChange = () => seal.future;

    final cloudRow = find.byKey(const Key('transcription_source_omi'));
    final phoneRow = find.byKey(const Key('transcription_source_phone'));

    await tester.tap(phoneRow);
    await tester.pump();

    seal.completeError(StateError('Audio is still waiting for durable storage'));
    await tester.pumpAndSettle();

    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.descendant(of: cloudRow, matching: find.byIcon(Icons.check)), findsOneWidget);
    expect(find.text("Couldn't save that change."), findsOneWidget);
    expect(SharedPreferencesUtil().onDeviceSttSelected, isFalse);
    expect(capture.changes, 0);

    final sealEntries = await readLogEntries(tester);
    final switchErrorEntry = sealEntries.firstWhere(
      (e) => e['level'] == 'ERROR' && e['message'] == 'Transcription source switch failed',
      orElse: () => <String, dynamic>{},
    );
    expect(switchErrorEntry, isNotEmpty, reason: 'switch errors must be logged via DebugLogManager.logError');
    expect(switchErrorEntry['error'], contains('Audio is still waiting for durable storage'));
    expect(switchErrorEntry['stack'], isA<String>());
    expect((switchErrorEntry['stack'] as String).isNotEmpty, isTrue);
    final switchExtra = switchErrorEntry['extra'] as Map<String, dynamic>?;
    expect(switchExtra, isNotNull);
    expect(switchExtra!['targetMode'], 'onDevice');
    expect(switchExtra['previousMode'], 'omi');

    // Dismiss the first error snackbar, then test persistence succeeding
    // while live socket reconnect throws.
    ScaffoldMessenger.of(tester.element(phoneRow)).clearSnackBars();
    await tester.pumpAndSettle();
    expect(find.text("Couldn't save that change."), findsNothing);
    SharedPreferencesUtil.beforeSttRouteChange = null;
    capture.nextError = StateError('live socket reconnect failed');

    await tester.tap(phoneRow);
    await tester.pumpAndSettle();

    expect(SharedPreferencesUtil().onDeviceSttSelected, isTrue);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.descendant(of: phoneRow, matching: find.byIcon(Icons.check)), findsOneWidget);
    expect(find.text("Couldn't save that change."), findsNothing);
    expect(find.textContaining('live socket reconnect failed'), findsOneWidget);
    expect(capture.changes, 1);

    final reconnectEntries = await readLogEntries(tester);
    final reconnectErrorEntry = reconnectEntries.firstWhere(
      (e) => e['level'] == 'ERROR' && e['message'] == 'Transcription source reconnect failed',
      orElse: () => <String, dynamic>{},
    );
    expect(reconnectErrorEntry, isNotEmpty,
        reason: 'reconnect errors must still be logged via DebugLogManager.logError');
    expect(reconnectErrorEntry['error'], contains('live socket reconnect failed'));
    expect(reconnectErrorEntry['stack'], isA<String>());
    final reconnectExtra = reconnectErrorEntry['extra'] as Map<String, dynamic>?;
    expect(reconnectExtra, isNotNull);
    expect(reconnectExtra!['targetMode'], 'onDevice');
    expect(reconnectExtra['previousMode'], 'omi');
  });
}
