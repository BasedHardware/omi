import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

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
const _renderDir = String.fromEnvironment('OMI_HELD_AUDIO_RENDER_DIR');
final _boundary = GlobalKey();
final _now = DateTime(2026, 12, 2, 9);
final _expires = DateTime(2027, 1, 30).millisecondsSinceEpoch ~/ 1000;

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
      wordsTranscribedLimit: 0,
      insightsGainedUsed: 0,
      insightsGainedLimit: 0,
      transcriptionAllowance: TranscriptionAllowanceSnapshot(
        mode: remaining == 0 ? 'on_device' : 'managed',
        reason: remaining == 0 ? 'plan_allowance_exhausted' : 'plan_allowance',
        remainingSeconds: remaining,
      ),
      cloudHeldAudio: held,
    );

final _held = CloudHeldAudio(count: 14, seconds: 3 * 3600 + 5 * 60, earliestExpiresAt: _expires);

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
  OmiColors.active = OmiColors.forBrightness(Brightness.dark);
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
        theme: buildOmiTheme(brightness: Brightness.dark).copyWith(platform: TargetPlatform.iOS),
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
    heldAutoProcessRequest: (value) async => value,
  )..debugSetSubscription(sub);
  return usage;
}

void main() {
  setUpAll(_loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  testWidgets('Plan & Usage: on your phone, waiting in the cloud, and the auto-process toggle', (tester) async {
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
    await _pump(tester, SingleChildScrollView(child: HeldAudioSection(controller: controller, now: () => _now)),
        sync: sync, usage: usage);

    expect(find.text('2h 10m on your phone'), findsOneWidget);
    expect(find.text('Process on Phone Now'), findsOneWidget);
    expect(find.text("Use This Month's Minutes"), findsOneWidget);
    expect(find.text('3h 5m waiting in the cloud'), findsOneWidget);
    expect(find.text('Deleted on Jan 30 unless you process it'), findsOneWidget);
    expect(find.text('Auto-process when minutes renew'), findsOneWidget);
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

    await tester.tap(find.byKey(const Key('held_auto_process_toggle')));
    await tester.pump();
    expect(usage.cloudHeldAudio?.autoProcess, isTrue);
    await tester.pump(const Duration(seconds: 5));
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
    final none = _usage(_subscription(remaining: 0, held: _held));
    addTearDown(none.dispose);
    await _pump(tester, CloudHeldAudioCard(now: () => _now), usage: none, height: 300);
    expect(find.text('No minutes left this month. Upgrade to process it now.'), findsOneWidget);
    expect(find.byKey(const Key('cloud_held_process')), findsNothing);
    expect(find.byKey(const Key('cloud_held_upgrade')), findsOneWidget);
    await _shot(tester, '07-cloud-held-no-minutes');

    final running = _usage(_subscription(held: _held.copyWith(processing: true)));
    addTearDown(running.dispose);
    await _pump(tester, CloudHeldAudioCard(key: const Key('running'), now: () => _now), usage: running, height: 300);
    expect(find.text("Processing with this month's minutes"), findsOneWidget);
    expect(find.byKey(const Key('cloud_held_process')), findsNothing);
    await _shot(tester, '08-cloud-held-processing');
  });

  testWidgets('waiting in the cloud: the 30-day deletion warning (David 2026-12-01, contract v3)', (tester) async {
    expect(cloudHeldExpiryWarning(null, nowSeconds: 0), isFalse);
    final nowSeconds = _now.millisecondsSinceEpoch ~/ 1000;
    expect(cloudHeldExpiryWarning(nowSeconds + const Duration(days: 31).inSeconds, nowSeconds: nowSeconds), isFalse);
    expect(cloudHeldExpiryWarning(nowSeconds + const Duration(days: 30).inSeconds, nowSeconds: nowSeconds), isTrue);
    expect(cloudHeldExpiryWarning(nowSeconds - 60, nowSeconds: nowSeconds), isTrue);

    final soon = DateTime(2026, 12, 22).millisecondsSinceEpoch ~/ 1000;
    final usage =
        _usage(_subscription(held: CloudHeldAudio(count: 14, seconds: 3 * 3600 + 5 * 60, earliestExpiresAt: soon)));
    addTearDown(usage.dispose);
    await _pump(tester, CloudHeldAudioCard(now: () => _now), usage: usage, height: 300);
    expect(find.byKey(const Key('cloud_held_audio_card_warning')), findsOneWidget);
    expect(find.text('3h 5m will be deleted on Dec 22'), findsOneWidget);
    expect(find.text("Process it with this month's minutes, or upgrade to keep it."), findsOneWidget);
    expect(find.byKey(const Key('cloud_held_process')), findsOneWidget);
    expect(find.byKey(const Key('cloud_held_upgrade')), findsOneWidget);
    await _shot(tester, '11-cloud-held-deletion-warning');

    final none = _usage(_subscription(
        remaining: 0, held: CloudHeldAudio(count: 2, seconds: 40 * 60, earliestExpiresAt: nowSeconds - 3600)));
    addTearDown(none.dispose);
    await _pump(tester, CloudHeldAudioCard(key: const Key('past'), now: () => _now), usage: none, height: 300);
    expect(find.text('40m will be deleted soon'), findsOneWidget);
    expect(find.text('No minutes left this month. Upgrade to keep it.'), findsOneWidget);
    expect(find.byKey(const Key('cloud_held_process')), findsNothing);
    await _shot(tester, '12-cloud-held-deletion-warning-no-minutes');
  });

  testWidgets('On the Way: kept and held audio, and the uploads waiting for minutes', (tester) async {
    final sync = _FakeSync([
      _kept(DateTime(2026, 12, 2, 8), 50 * 60),
      _heldUpload(DateTime(2026, 11, 29, 15, 10), 2 * 3600),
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
    expect(find.text('3h 5m waiting in the cloud'), findsOneWidget);
    // The cloud card describes the held uploads; no second row repeats them.
    expect(find.byKey(const Key('on_the_way_allowance_held')), findsNothing);
    expect(find.text('Waiting for minutes'), findsNWidgets(2));
    await _shot(tester, '09-on-the-way-held-and-kept');
  });

  testWidgets('On the Way against a server that does not describe held audio yet', (tester) async {
    final sync = _FakeSync([_heldUpload(DateTime(2026, 11, 29, 15, 10), 2 * 3600)]);
    final usage = _usage(_subscription());
    addTearDown(usage.dispose);
    await _pump(tester, OnTheWayPage(multiFileSync: true, clock: () => _now), sync: sync, usage: usage, page: true);
    expect(find.text('Waiting for monthly minutes'), findsOneWidget);
    expect(find.text("Process with this month's minutes, or upgrade"), findsOneWidget);
    await _shot(tester, '10-on-the-way-legacy-server');
  });
}
