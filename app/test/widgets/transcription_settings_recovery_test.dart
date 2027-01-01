import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart' show captureRenderFrame, loadFonts, omiRenderOutput, renderEvidenceTheme;

const _boundary = Key('transcription_settings_screen');

// Only the settings-to-capture boundary is stubbed. Real capture retention is
// exercised separately by the CaptureReplayWorld tests.
class _Capture extends ChangeNotifier implements CaptureProvider {
  int changes = 0;
  @override
  bool get havingRecordingDevice => false;
  @override
  Future<void> onTranscriptionSettingsChanged() async => changes++;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Sync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  @override
  List<Wal> get allWals => const [];
  @override
  bool get hasPhoneOnlyPending => true;
  @override
  int get phoneOnlyPendingSeconds => 120;
  @override
  bool get canReviewPhoneRecordings => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Usage extends ChangeNotifier implements UsageProvider {
  @override
  bool get showSubscriptionUI => false;
  @override
  UserSubscriptionResponse? get subscription => null;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  if (omiRenderOutput.isNotEmpty) setUpAll(loadFonts);
  late _Capture capture;
  late _Usage usage;

  setUp(() async {
    SharedPreferences.setMockInitialValues({
      'uid': 'fixture-user',
      'unlimitedLocalStorageEnabled': true,
      'permissionStoreRecordingsEnabled': true,
      'cachedConversations': <String>['retain-conversation-cache'],
    });
    await SharedPreferencesUtil.init();
    capture = _Capture();
    usage = _Usage();
  });
  tearDown(() {
    capture.dispose();
    usage.dispose();
  });

  Future<void> open(WidgetTester tester, CustomSttConfig config, {SyncProvider? sync}) async {
    await SharedPreferencesUtil().saveCustomSttConfig(config);
    await SharedPreferencesUtil().saveConfigForProvider(config.provider, config);
    tester.view.physicalSize = const Size(1179, 2556);
    tester.view.devicePixelRatio = 3;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MultiProvider(
      providers: [
        if (sync != null) ChangeNotifierProvider<SyncProvider>.value(value: sync),
        ChangeNotifierProvider<CaptureProvider>.value(value: capture),
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ],
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        builder: (_, child) => RepaintBoundary(key: _boundary, child: child!),
        theme: omiRenderOutput.isEmpty ? buildOmiTheme() : renderEvidenceTheme(),
        localizationsDelegates: const [
          AppLocalizations.delegate,
          GlobalMaterialLocalizations.delegate,
          GlobalWidgetsLocalizations.delegate,
          GlobalCupertinoLocalizations.delegate,
        ],
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
            builder: (context) => TextButton(
                  onPressed: () => Navigator.of(context)
                      .push(MaterialPageRoute<void>(builder: (_) => const TranscriptionSettingsPage())),
                  child: const Text('Open settings'),
                )),
      ),
    ));
    await tester.tap(find.text('Open settings'));
    await tester.pumpAndSettle();
    // The debug-only model performance snackbar otherwise covers Save.
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
  }

  Future<void> select(WidgetTester tester, TranscriptionMode mode) async {
    final key = switch (mode) {
      TranscriptionMode.omi => 'transcription_source_omi',
      TranscriptionMode.onDevice => 'transcription_source_phone',
      TranscriptionMode.omiParakeet => 'transcription_source_parakeet',
      TranscriptionMode.cloudProvider => 'transcription_source_cloud_provider',
    };
    tester.testTextInput.hide();
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.byKey(Key(key)));
    await tester.tap(find.byKey(Key(key)));
    await tester.pumpAndSettle();
  }

  /// Omi, this phone and Omi Parakeet apply when picked: no Save, the page stays open.
  Future<void> applied(WidgetTester tester) async {
    expect(find.text('Save'), findsNothing);
    expect(find.text('Open settings'), findsNothing);
    expect(capture.changes, 1);
  }

  Future<void> save(WidgetTester tester) async {
    tester.testTextInput.hide();
    await tester.pumpAndSettle();
    await tester.tap(find.text('Save'));
    await tester.pumpAndSettle();
    expect(find.text('Open settings'), findsOneWidget);
    expect(capture.changes, 1);
  }

  Future<void> expectDataPreserved() async {
    final prefs = await SharedPreferences.getInstance();
    expect(prefs.getString('uid'), 'fixture-user');
    expect(prefs.getBool('unlimitedLocalStorageEnabled'), isTrue);
    expect(prefs.getBool('permissionStoreRecordingsEnabled'), isTrue);
    expect(prefs.getStringList('cachedConversations'), ['retain-conversation-cache']);
  }

  testWidgets('This phone stays checked during a slow or failed seal, then retry switches once', (tester) async {
    final sync = _Sync();
    addTearDown(sync.dispose);
    await open(tester, const CustomSttConfig(provider: SttProvider.onDeviceWhisper, sendRawAudioToOmi: false),
        sync: sync);
    expect(find.text('Review recordings'), findsNothing);
    final seal = Completer<void>();
    SharedPreferencesUtil.beforeSttRouteChange = () => seal.future;
    addTearDown(() => SharedPreferencesUtil.beforeSttRouteChange = null);
    final phone = find.byKey(const Key('transcription_source_phone'));
    final cloud = find.byKey(const Key('transcription_source_omi'));
    final checkedPhone = find.descendant(of: phone, matching: find.byIcon(Icons.check));
    await tester.tap(cloud);
    await tester.pump();
    expect(checkedPhone, findsOneWidget);
    expect(find.descendant(of: cloud, matching: find.byType(CircularProgressIndicator)), findsOneWidget);
    expect(capture.changes, 0);
    seal.completeError(StateError('disk full'));
    await tester.pumpAndSettle();
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.text("Couldn't save that change."), findsOneWidget);
    expect(checkedPhone, findsOneWidget);
    expect(SharedPreferencesUtil().onDeviceSttSelected, isTrue);
    expect(find.text('Review recordings'), findsNothing);
    expect(capture.changes, 0);
    SharedPreferencesUtil.beforeSttRouteChange = null;
    await tester.tap(cloud);
    await tester.pumpAndSettle();
    expect(SharedPreferencesUtil().onDeviceSttSelected, isFalse);
    expect(find.descendant(of: cloud, matching: find.byIcon(Icons.check)), findsOneWidget);
    expect(capture.changes, 1);
    expect(find.text('Review recordings'), findsOneWidget);
    expect(find.text('Send to cloud'), findsNothing);
  });

  testWidgets('edited Deepgram key reaches the effective saved request', (tester) async {
    await open(
        tester,
        const CustomSttConfig(
          provider: SttProvider.deepgramLive,
          apiKey: 'old-fixture-key',
          headers: {'Authorization': 'Token old-fixture-key', 'X-Custom': 'keep'},
          params: {'smart_format': 'true'},
        ));
    final keyField = find.byWidgetPredicate((w) => w is TextField && w.obscureText);
    await tester.enterText(keyField, 'new-fixture-key');
    await tester.ensureVisible(find.text('Advanced').last);
    await tester.tap(find.text('Advanced').last);
    await tester.pumpAndSettle();
    await save(tester);
    final saved = SharedPreferencesUtil().customSttConfig;
    expect(saved.apiKey, 'new-fixture-key');
    expect(saved.requestConfig['headers']['Authorization'], 'Token new-fixture-key');
    expect(saved.requestConfig['headers']['X-Custom'], 'keep');
    expect(saved.requestConfig['params']['smart_format'], 'true');
    await expectDataPreserved();
  });

  for (final mode in [TranscriptionMode.omi, TranscriptionMode.omiParakeet]) {
    testWidgets('cleared inactive Deepgram key cannot override $mode', (tester) async {
      await open(
          tester,
          const CustomSttConfig(
            provider: SttProvider.deepgramLive,
            apiKey: 'old-fixture-key',
            headers: {'Authorization': 'Token old-fixture-key'},
          ));
      await tester.enterText(find.byWidgetPredicate((w) => w is TextField && w.obscureText), '');
      await select(tester, mode);
      await applied(tester);
      expect(SharedPreferencesUtil().customSttConfig.provider, SttProvider.omi);
      expect(SharedPreferencesUtil().transcriptionModel, mode == TranscriptionMode.omi ? 'soniox' : 'parakeet');
      final inactive = SharedPreferencesUtil().getConfigForProvider(SttProvider.deepgramLive)!;
      expect(inactive.apiKey, isNull);
      expect(inactive.requestConfig['headers']['Authorization'], 'Token ');
      await expectDataPreserved();
    });

    testWidgets('missing inactive Whisper model does not block saving $mode', (tester) async {
      await open(
          tester,
          const CustomSttConfig(
            provider: SttProvider.onDeviceWhisper,
            url: '/fixture/missing-model.bin',
          ));
      await select(tester, mode);
      await applied(tester);
      expect(SharedPreferencesUtil().customSttConfig.provider, SttProvider.omi);
      expect(SharedPreferencesUtil().transcriptionModel, mode == TranscriptionMode.omi ? 'soniox' : 'parakeet');
      await expectDataPreserved();
    });
  }

  testWidgets('switching back from a pinned phone choice releases the pin', (tester) async {
    const phone = CustomSttConfig(provider: SttProvider.onDeviceWhisper, language: 'en', sendRawAudioToOmi: false);
    SharedPreferencesUtil().paywallOnDeviceSttConfigId = phone.sttConfigId;
    final sync = _Sync();
    addTearDown(sync.dispose);
    final previousPalette = OmiColors.active;
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    addTearDown(() => OmiColors.active = previousPalette);
    await open(tester, phone, sync: sync);
    expect(find.text('Save'), findsNothing, reason: 'This phone applies when picked');
    await select(tester, TranscriptionMode.omi);
    await applied(tester);
    expect(SharedPreferencesUtil().customSttConfig.provider, SttProvider.omi);
    expect(SharedPreferencesUtil().paywallOnDeviceSttConfigId, isEmpty);
    expect(find.text('Review recordings'), findsOneWidget);
    await captureRenderFrame(tester, 'cloud-after-switch', boundaryKey: _boundary);
  });

  testWidgets('the cloud provider keeps its Save bar', (tester) async {
    await open(tester, const CustomSttConfig(provider: SttProvider.deepgramLive, apiKey: 'fixture-key'));
    expect(find.text('Save'), findsOneWidget);
    bool isForm() => tester.widget<OmiPageBar>(find.byType(OmiPageBar)).isStep;
    expect(isForm(), isTrue, reason: 'the side rail offers no tab that would drop the edits');
    await select(tester, TranscriptionMode.omi);
    expect(find.text('Save'), findsNothing);
    expect(isForm(), isFalse);
  });
}
