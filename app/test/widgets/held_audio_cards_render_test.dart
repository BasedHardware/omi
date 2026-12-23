import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';
import '../support/on_device_fakes.dart';

/// SCA-6157 C states, dark palette, iPhone width. Behaviour is asserted in every run;
/// `--dart-define=OMI_HELD_AUDIO_RENDER_DIR=<dir>` also writes each state as a 393-wide @3x PNG.
const _light = bool.fromEnvironment('OMI_HELD_AUDIO_LIGHT');
const _brightness = _light ? Brightness.light : Brightness.dark;
const _renderDir = String.fromEnvironment('OMI_HELD_AUDIO_RENDER_DIR');
final _boundary = GlobalKey();
final _now = DateTime(2026, 12, 2, 9);

class _FakeSync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _FakeSync(this.wals);

  final List<Wal> wals;
  int uploads = 0;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isRateLimited => false;
  @override
  List<Wal> get allWals => wals;
  @override
  List<Wal> get displaySortedWals => [...wals]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
  @override
  Future<int> uploadPhoneKeptAudio() async {
    uploads++;
    return 2;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Connectivity extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => true;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

Wal _kept(DateTime start, int seconds) => Wal(
      timerStart: start.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'phone',
      onDeviceOnly: true,
      keptForAllowance: true,
    );

Wal _heldUpload(DateTime start, int seconds) => Wal(
      timerStart: start.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.uploaded,
      uploadedAt: _now.millisecondsSinceEpoch ~/ 1000,
      storage: WalStorage.disk,
      device: 'omi',
      allowanceHeldUntil: DateTime(2027, 1, 1).millisecondsSinceEpoch ~/ 1000,
    );

UserSubscriptionResponse _subscription({int? remaining = 1800, CloudHeldAudio? held}) => UserSubscriptionResponse(
      subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 18000 - (remaining ?? 0),
      transcriptionSecondsLimit: 18000,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(
        mode: remaining == 0 ? 'on_device' : 'managed',
        reason: remaining == 0 ? 'plan_allowance_exhausted' : 'plan_allowance',
        remainingSeconds: remaining,
      ),
      cloudHeldAudio: held,
    );

const _held = CloudHeldAudio(count: 14, seconds: 3 * 3600 + 5 * 60);

Future<void> _loadFonts() async {
  final fonts = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List<dynamic>;
  for (final entry in fonts) {
    final loader = FontLoader(entry['family'] as String);
    for (final font in entry['fonts'] as List<dynamic>) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in const [
    'Roboto',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'FlutterTest',
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

OnDeviceTranscriptionController _controller(
    {OnDeviceModelPhase phase = OnDeviceModelPhase.installed, bool transcribing = false}) {
  return OnDeviceTranscriptionController(
    model: FakeOnDeviceModel(OnDeviceModelStatus(phase: phase, progress: .4)),
    power: FakePhonePowerSource(),
  )..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true, transcribing: transcribing);
}

Future<void> _pump(WidgetTester tester, Widget child,
    {_FakeSync? sync, UsageProvider? usage, double height = 852, bool page = false}) async {
  tester.view.physicalSize = Size(393, height);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  OmiColors.active = OmiColors.forBrightness(_brightness);
  final theme = buildOmiTheme(brightness: _brightness);
  final titleStyle = theme.appBarTheme.titleTextStyle ?? theme.textTheme.titleLarge ?? const TextStyle();
  await tester.pumpWidget(RepaintBoundary(
    key: _boundary,
    child: MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: sync ?? _FakeSync(const [])),
        ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
        if (usage != null) ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ],
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        locale: const Locale('en'),
        theme: theme.copyWith(
          platform: TargetPlatform.iOS,
          appBarTheme: theme.appBarTheme.copyWith(titleTextStyle: titleStyle.copyWith(fontFamily: 'Roboto')),
        ),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: page
            ? child
            : Scaffold(
                backgroundColor: OmiColors.surface0,
                body: SafeArea(
                  child: Padding(
                      padding: const EdgeInsets.all(OmiSpacing.md),
                      child: Align(alignment: Alignment.topCenter, child: child)),
                ),
              ),
      ),
    ),
  ));
  await tester.pump();
}

Future<void> _shot(WidgetTester tester, String name) async {
  expect(tester.takeException(), isNull);
  if (_renderDir.isEmpty) return;
  await tester.runAsync(() async {
    final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await render.toImage(pixelRatio: 3);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    await Directory(_renderDir).create(recursive: true);
    await File('$_renderDir/$name.png').writeAsBytes(Uint8List.sublistView(bytes!));
  });
}

UsageProvider _usage(UserSubscriptionResponse sub, {CloudHeldProcessRequest? process}) {
  final usage = UsageProvider(
    subscriptionRequest: () async => sub,
    cloudHeldProcessRequest: process,
  )..debugSetSubscription(sub);
  return usage;
}

void main() {
  setUpAll(_loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('Plan & Usage: on your phone, and waiting in the cloud', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final sync = _FakeSync([
        _kept(DateTime(2026, 12, 1, 18), 80 * 60),
        _kept(DateTime(2026, 12, 2, 8), 50 * 60),
      ]);
      final processed = <String?>[];
      final usage = _usage(_subscription(held: _held), process: ({required idempotencyKey, conversationId}) async {
        processed.add(conversationId);
        return const CloudHeldProcessReleased(releasedCount: 5, releasedSeconds: 1800, leftCount: 9, leftSeconds: 9300);
      });
      addTearDown(usage.dispose);
      final controller = _controller();
      addTearDown(controller.dispose);
      await _pump(tester, SingleChildScrollView(child: HeldAudioSection(controller: controller)),
          sync: sync, usage: usage);

      expect(find.text('2h 10m on your phone'), findsOneWidget);
      expect(find.text('Process on Phone Now'), findsOneWidget);
      expect(find.text("Use This Month's Minutes"), findsOneWidget);
      expect(find.text('3h 5m waiting'), findsOneWidget);
      expect(find.text('Saved on your phone. Our servers keep it 60\u00a0days.'), findsOneWidget);
      expect(find.text("Process now uses this month's minutes, newest first."), findsOneWidget);
      expect(find.text('Process Now'), findsOneWidget);
      // Beside Process Now, Upgrade stays short; no date is promised.
      expect(find.descendant(of: find.byKey(const Key('cloud_held_upgrade')), matching: find.text('Upgrade')),
          findsOneWidget);
      expect(find.textContaining('Processes free'), findsNothing);
      expect(find.textContaining('Jan 1'), findsNothing);
      await _shot(tester, '01-plan-usage-held-audio');

      await tester.tap(find.text("Use This Month's Minutes"));
      await tester.pump();
      expect(sync.uploads, 1);
      expect(find.text('Uploading with this month\'s minutes'), findsOneWidget);
      // Let that toast leave before the next one queues.
      await tester.pump(const Duration(seconds: 3));
      await tester.pump(const Duration(seconds: 1));

      await tester.tap(find.byKey(const Key('cloud_held_process')));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 500));
      expect(processed, [null]);
      expect(find.text("Processing 30m. 2h 35m didn't fit this month's minutes."), findsOneWidget);
      await tester.pump(const Duration(seconds: 5));
    });
  });

  testWidgets('cancelling the custom provider warning keeps phone-held audio local', (tester) async {
    await SharedPreferencesUtil().saveCustomSttConfig(const CustomSttConfig(
        provider: SttProvider.deepgramLive, apiKey: 'test', url: 'wss://api.deepgram.com/v1/listen'));
    final sync = _FakeSync([_kept(_now, 60)]);
    final controller = _controller();
    final usage = _usage(_subscription());
    addTearDown(controller.dispose);
    addTearDown(usage.dispose);
    await _pump(tester, PhoneKeptAudioCard(controller: controller), sync: sync, usage: usage);
    await tester.tap(find.text("Use This Month's Minutes"));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(sync.uploads, 0);
    expect(find.text('Cancel'), findsOneWidget);
    await tester.tap(find.text('Cancel'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 500));
    expect(sync.uploads, 0);
    expect(find.text('Cancel'), findsNothing);
    expect(sync.wals.single.onDeviceOnly, isTrue);
  });

  testWidgets('on your phone: recordings linked to a conversation count, without a promise to transcribe them here',
      (tester) async {
    Wal linked(int seconds) => _kept(DateTime(2026, 12, 1, 18), seconds)
      ..capturedOnDeviceOnly = false
      ..conversationId = 'conversation';
    final proved = linked(3600)..audioEvidence = WalAudioEvidence.serverAudio;
    final controller = _controller();
    addTearDown(controller.dispose);
    final usage = _usage(_subscription());
    addTearDown(usage.dispose);
    final plain = _kept(DateTime(2026, 12, 2, 8), 50 * 60);
    await _pump(tester, PhoneKeptAudioCard(controller: controller),
        sync: _FakeSync([plain, linked(80 * 60), proved]), usage: usage, height: 300);
    await _shot(tester, '11-phone-kept-with-linked');
    expect(find.text('2h 10m on your phone'), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsOneWidget);
    expect(find.text("Use This Month's Minutes"), findsOneWidget);

    await _pump(tester, PhoneKeptAudioCard(key: const Key('linked'), controller: controller),
        sync: _FakeSync([linked(80 * 60), proved]), usage: usage, height: 300);
    await _shot(tester, '12-phone-kept-only-linked');
    expect(find.text('1h 20m on your phone'), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsNothing);
    expect(find.text("Use This Month's Minutes"), findsOneWidget);
  });

  testWidgets('on your phone: transcribing now', (tester) async {
    final controller = _controller(transcribing: true);
    addTearDown(controller.dispose);
    final usage = _usage(_subscription(remaining: 0));
    addTearDown(usage.dispose);
    await _pump(tester, PhoneKeptAudioCard(controller: controller),
        sync: _FakeSync([_kept(DateTime(2026, 12, 2, 8), 50 * 60)]), usage: usage, height: 300);
    expect(find.text('Transcribing on this phone…'), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsNothing);
    expect(find.text("Use This Month's Minutes"), findsNothing);
    await _shot(tester, '02-phone-kept-transcribing');
  });

  testWidgets('on your phone: no minutes left this month', (tester) async {
    final controller = _controller();
    addTearDown(controller.dispose);
    final usage = _usage(_subscription(remaining: 0));
    addTearDown(usage.dispose);
    await _pump(tester, PhoneKeptAudioCard(controller: controller),
        sync: _FakeSync([_kept(DateTime(2026, 12, 2, 8), 95 * 60)]), usage: usage, height: 300);
    expect(find.text('1h 35m on your phone'), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsOneWidget);
    expect(find.text("Use This Month's Minutes"), findsNothing);
    expect(find.text('Upgrade'), findsOneWidget);
    await _shot(tester, '03-phone-kept-no-minutes');
  });

  testWidgets('on your phone: speech model still setting up, and waiting for Wi-Fi', (tester) async {
    final setUp = _controller(phase: OnDeviceModelPhase.downloading);
    addTearDown(setUp.dispose);
    final usage = _usage(_subscription(remaining: 0));
    addTearDown(usage.dispose);
    final sync = _FakeSync([_kept(DateTime(2026, 12, 2, 8), 50 * 60)]);
    await _pump(tester, PhoneKeptAudioCard(controller: setUp), sync: sync, usage: usage, height: 300);
    expect(find.text('Getting on-phone transcription ready'), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsNothing);
    await _shot(tester, '04-phone-kept-setting-up');

    final wifi = _controller(phase: OnDeviceModelPhase.waitingForWifi);
    addTearDown(wifi.dispose);
    await _pump(tester, PhoneKeptAudioCard(key: const Key('wifi'), controller: wifi),
        sync: sync, usage: usage, height: 300);
    expect(find.text('Connect to Wi-Fi to set up on-phone transcription'), findsOneWidget);
    await _shot(tester, '05-phone-kept-waiting-for-wifi');
  });

  testWidgets('on your phone: this phone cannot transcribe', (tester) async {
    final controller = _controller(phase: OnDeviceModelPhase.unsupported);
    addTearDown(controller.dispose);
    final usage = _usage(_subscription());
    addTearDown(usage.dispose);
    await _pump(tester, PhoneKeptAudioCard(controller: controller),
        sync: _FakeSync([_kept(DateTime(2026, 12, 2, 8), 50 * 60)]), usage: usage, height: 300);
    expect(find.text("This phone can't transcribe it. Use this month's minutes or upgrade."), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsNothing);
    expect(find.text("Use This Month's Minutes"), findsOneWidget);
    await _shot(tester, '06-phone-kept-unsupported');
  });

  testWidgets('waiting in the cloud: no minutes left, and processing', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final none = _usage(_subscription(remaining: 0, held: _held));
      addTearDown(none.dispose);
      await _pump(tester, const CloudHeldAudioCard(), usage: none, height: 300);
      expect(find.text('Saved on your phone. Our servers keep it 60\u00a0days.'), findsOneWidget);
      expect(find.text("Process now uses this month's minutes, newest first."), findsNothing);
      expect(find.byKey(const Key('cloud_held_process')), findsNothing);
      // Alone, the button carries what upgrading does: process it now.
      expect(
          find.descendant(
              of: find.byKey(const Key('cloud_held_upgrade')), matching: find.text('Upgrade to process now')),
          findsOneWidget);
      expect(find.textContaining('Processes free'), findsNothing);
      expect(find.textContaining('Jan 1'), findsNothing);
      await _shot(tester, '07-cloud-held-no-minutes');

      final running = _usage(_subscription(held: _held.copyWith(processing: true)));
      addTearDown(running.dispose);
      await _pump(tester, const CloudHeldAudioCard(key: Key('running')), usage: running, height: 300);
      expect(find.text('Processing'), findsOneWidget);
      expect(find.textContaining('Our servers keep it'), findsNothing);
      expect(find.text('Upgrade to process now'), findsNothing);
      expect(find.byKey(const Key('cloud_held_process')), findsNothing);
      await _shot(tester, '08-cloud-held-processing');
    });
  });

  testWidgets('the retention notice stays visible after the capture month', (tester) async {
    await withClock(Clock.fixed(DateTime.utc(2027, 2, 27, 23, 30)), () async {
      final usage = _usage(_subscription(held: _held));
      addTearDown(usage.dispose);
      await _pump(tester, const CloudHeldAudioCard(), usage: usage, height: 300);
      expect(find.text('Saved on your phone. Our servers keep it 60\u00a0days.'), findsOneWidget);
      expect(find.textContaining('Processes free'), findsNothing);
      expect(find.textContaining('Mar 1'), findsNothing);
    });
  });

  testWidgets('a card is as tall as its content, never stretched below its buttons', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final usage = _usage(_subscription(held: _held));
      addTearDown(usage.dispose);
      final controller = _controller();
      addTearDown(controller.dispose);
      // A tall viewport with loose height, the way Plan & Usage and On the Way lay the cards out.
      await _pump(tester, HeldAudioSection(controller: controller),
          sync: _FakeSync([_kept(DateTime(2026, 12, 2, 8), 50 * 60)]), usage: usage, height: 1400);
      for (final (card, lastButton) in [
        (const Key('phone_kept_audio_card'), const Key('phone_kept_upgrade')),
        (const Key('cloud_held_audio_card'), const Key('cloud_held_upgrade')),
      ]) {
        final below = tester.getBottomLeft(find.byKey(card)).dy - tester.getBottomLeft(find.byKey(lastButton)).dy;
        expect(below, lessThanOrEqualTo(OmiSpacing.md + 1), reason: '$card ends right below its buttons');
      }
      expect(tester.getSize(find.byType(HeldAudioSection)).height, lessThan(500));
    });
  });

  testWidgets('On the Way: kept and held audio, with a status for each day', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final sync = _FakeSync([
        _kept(DateTime(2026, 12, 2, 8), 50 * 60),
        _heldUpload(DateTime(2026, 12, 1, 15, 10), 2 * 3600),
        // Captured in a month that has closed: it still waits, like this month's upload.
        _heldUpload(DateTime(2026, 11, 28, 9, 30), 3600),
      ]);
      final usage = _usage(_subscription(held: _held));
      addTearDown(usage.dispose);
      final controller = _controller();
      addTearDown(controller.dispose);
      final original = OnDeviceTranscriptionController.instance;
      OnDeviceTranscriptionController.instance = controller;
      addTearDown(() => OnDeviceTranscriptionController.instance = original);
      await _pump(tester, OnTheWayPage(multiFileSync: true, clock: () => _now),
          sync: sync, usage: usage, page: true, height: 1100);
      expect(find.text('50m on your phone'), findsOneWidget);
      expect(find.text('3h 5m waiting'), findsOneWidget);
      // The cloud card describes the held uploads; no second row repeats them.
      expect(find.byKey(const Key('on_the_way_allowance_held')), findsNothing);
      expect(find.text('Waiting to process'), findsNWidgets(2));
      expect(find.text('Processing'), findsNothing);
      expect(find.textContaining('Processes free'), findsNothing);
      await _shot(tester, '09-on-the-way-held-and-kept');
    });
  });

  testWidgets('On the Way against a server that does not describe held audio yet', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final sync = _FakeSync([_heldUpload(DateTime(2026, 12, 1, 15, 10), 2 * 3600)]);
      final usage = _usage(_subscription());
      addTearDown(usage.dispose);
      await _pump(tester, OnTheWayPage(multiFileSync: true, clock: () => _now), sync: sync, usage: usage, page: true);
      // The notice title and the day's status both say it is waiting; no date is promised.
      expect(find.text('Waiting to process'), findsNWidgets(2));
      final notice = find.byKey(const Key('on_the_way_allowance_held'));
      expect(find.descendant(of: notice, matching: find.text('Waiting to process')), findsOneWidget);
      expect(find.descendant(of: notice, matching: find.text('Saved on your phone. Our servers keep it 60\u00a0days.')),
          findsOneWidget);
      // The whole row opens the plans; no trailing label squeezes the notice.
      expect(find.descendant(of: notice, matching: find.text('Upgrade')), findsNothing);
      expect(find.textContaining('Processes free'), findsNothing);
      expect(find.textContaining('Jan 1'), findsNothing);
      await _shot(tester, '10-on-the-way-legacy-server');
    });
  });
}
