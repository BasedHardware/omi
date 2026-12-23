import 'dart:async';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/models/user_usage.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/on_the_way_page.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/phone_transcription_help_sheet.dart';
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/transcription/transcription_phone_setup.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/on_device/asr_model_catalog.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/on_device/sherpa_on_device_model.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_sync_views.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

import '../helpers/render_shells.dart';
import '../support/on_device_fakes.dart';

/// SCA-6157 C states, dark palette, iPhone width. Behaviour is asserted in every run;
/// `--dart-define=OMI_FREE_PLAN_RENDER_DIR=<dir>` also writes each state as a 393-wide @3x PNG.
const _renderDir = String.fromEnvironment('OMI_FREE_PLAN_RENDER_DIR');
final _boundary = GlobalKey();
final _now = DateTime(2026, 12, 2, 9);

class _FakeSync extends ChangeNotifier with WalDerivedSyncViews implements SyncProvider {
  _FakeSync(this.wals, {this.reason});

  final List<Wal> wals;

  /// Why uploads are paused, when they are.
  final RateLimitReason? reason;
  int uploads = 0;

  @override
  SyncState get syncState => const SyncState();
  @override
  bool get isSyncing => false;
  @override
  bool get isRateLimited => reason != null;
  @override
  RateLimitReason? get rateLimitReason => reason;
  @override
  String? get syncError => null;
  @override
  Wal? get failedWal => null;
  @override
  bool get isLoadingWals => false;
  @override
  bool get isRingDownloading => false;
  @override
  int get readyRingSeconds => 0;
  @override
  ({int seconds, int bytes})? get freshRingBacklog => null;
  @override
  ({int doneSeconds, int totalSeconds, bool tracked}) get offlineServerProcessingSeconds =>
      (doneSeconds: 0, totalSeconds: 0, tracked: true);
  @override
  List<Wal> get uploadedWals => const [];
  @override
  List<Wal> get missingWals => wals;
  @override
  int get missingWalsInSeconds => wals.fold(0, (sum, wal) => sum + wal.seconds);
  @override
  int get needsAttentionWalsCount => 0;
  @override
  List<Wal> get syncedWals => const [];
  @override
  List<Wal> get pendingDeletableWals => wals;
  @override
  List<Wal> get retryableAttentionWals => const [];
  @override
  bool get syncCompleted => false;
  @override
  WalStatusFilter get statusFilter => WalStatusFilter.pending;
  @override
  StorageAmounts get storageAmounts => StorageAmounts.of(wals);
  @override
  int get pendingStatusCount => wals.length;
  @override
  int get syncedStatusCount => 0;
  @override
  int get corruptedStatusCount => 0;
  @override
  List<Wal> get filteredByStatusWals => wals;
  @override
  List<Wal> walsForDisplayFilter(WalDisplayFilter filter) => wals;
  @override
  Future<void> refreshWals() async {}
  @override
  Future<void> discoverDeviceWals({String? firmwareVersion}) async {}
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

/// Kept by the allowance, but part of a conversation Omi already saved.
Wal _linked(DateTime start, int seconds) => _kept(start, seconds)
  ..capturedOnDeviceOnly = false
  ..conversationId = 'conversation';

/// Waiting to upload while the server refuses this plan.
Wal _waiting(DateTime start, int seconds) => Wal(
      timerStart: start.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_waiting.bin',
    );

class _Device extends ChangeNotifier implements DeviceProvider {
  @override
  bool get havingNewFirmware => false;
  @override
  String currentFirmwareVersion = 'Unknown';
  @override
  bool isConnected = false;
  @override
  RingStatus? get ringStatus => null;
  @override
  Future<void> refreshRingStorageStatus() async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Account extends ChangeNotifier implements UserProvider {
  @override
  bool get privateCloudSyncEnabled => false;
  @override
  bool get privateCloudSyncKnown => true;
  @override
  bool get privateCloudSyncSaving => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

OnDeviceTranscriptionController _controller(
    {OnDeviceModelPhase phase = OnDeviceModelPhase.installed, bool transcribing = false, OnDeviceModel? model}) {
  return OnDeviceTranscriptionController(
    model: model ?? FakeOnDeviceModel(OnDeviceModelStatus(phase: phase, progress: .4)),
    power: FakePhonePowerSource(),
  )..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true, transcribing: transcribing);
}

UsageProvider _usage(UserSubscriptionResponse sub, {CloudHeldProcessRequest? process}) {
  final usage = UsageProvider(
    subscriptionRequest: () async => sub,
    cloudHeldProcessRequest: process,
  )..debugSetSubscription(sub);
  return usage;
}

enum _User { old, newPolicy, uploadsOnly }

UserSubscriptionResponse _sub(_User user, {CloudHeldAudio? held}) {
  final old = user == _User.old;
  final full = user == _User.newPolicy;
  return UserSubscriptionResponse(
    subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
    transcriptionSecondsUsed: full ? 0 : 2520,
    transcriptionSecondsLimit: 18000,
    wordsTranscribedUsed: 0,
    insightsGainedUsed: 0,
    transcriptionAllowance: TranscriptionAllowanceSnapshot.fromJson({
      'mode': full ? 'on_device' : 'managed',
      'reason': full ? 'plan_allowance_exhausted' : 'plan_within_allowance',
      'remaining_seconds': full ? 0 : 15480,
      if (!old) 'uploads_use_cloud_minutes': false,
      if (full) 'monthly_cloud_minutes': false,
    }),
    cloudHeldAudio: held,
  );
}

const _offer = PaywallOffer(
  tierId: 'unlimited_v2',
  monthly: PaywallPrice(priceId: 'price_month', interval: 'month', amountMinor: 2999, currency: 'usd'),
  yearly: PaywallPrice(priceId: 'price_year', interval: 'year', amountMinor: 26991, currency: 'usd'),
);

Future<void> _show(WidgetTester tester, Widget home, UsageProvider usage, Brightness b,
    {double height = 852, _FakeSync? sync}) async {
  tester.view.physicalSize = Size(393, height);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  OmiColors.active = OmiColors.forBrightness(b);
  await tester.pumpWidget(RepaintBoundary(
    key: _boundary,
    child: MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(
            value: sync ?? _FakeSync([_kept(DateTime(2026, 12, 2, 8), 95 * 60)])),
        ChangeNotifierProvider<DeviceProvider>.value(value: _Device()),
        ChangeNotifierProvider<UserProvider>.value(value: _Account()),
        ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ],
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        locale: const Locale('en'),
        theme: renderEvidenceTheme(brightness: b),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: home,
      ),
    ),
  ));
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
}

Future<void> _snap(WidgetTester tester, String name) async {
  expect(tester.takeException(), isNull);
  if (_renderDir.isEmpty) return;
  await precacheRenderImages(tester);
  await tester.runAsync(() async {
    final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await render.toImage(pixelRatio: 3);
    final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
    await Directory(_renderDir).create(recursive: true);
    await File('$_renderDir/$name.png').writeAsBytes(Uint8List.sublistView(bytes!));
  });
}

class _CloudRow extends StatelessWidget {
  const _CloudRow();
  @override
  Widget build(BuildContext context) {
    final usage = context.watch<UsageProvider>();
    final l10n = context.l10n;
    return Scaffold(
      body: SafeArea(
          child: Padding(
        padding: const EdgeInsets.all(OmiSpacing.md),
        child: OmiSettingsGroup(header: l10n.transcribeWith, children: [
          OmiSettingsRow(
              title: l10n.omiCloud,
              subtitle: cloudUsageLine(context, usage.subscription, showSubscriptionUI: true),
              trailing: const Icon(Icons.check, size: 22)),
          OmiSettingsRow(title: l10n.thisPhone),
        ]),
      )),
    );
  }
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  const phase = String.fromEnvironment('OMI_FREE_PLAN_PHASE', defaultValue: 'after');
  for (final user in _User.values) {
    for (final b in [Brightness.dark, Brightness.light]) {
      final tag = '$phase-${user.name}-${b.name}';
      testWidgets('free-plan wording $tag', (tester) async {
        final usage = UsageProvider()..debugSetSubscription(_sub(user));
        addTearDown(usage.dispose);
        await _show(tester, const _CloudRow(), usage, b, height: 330);
        await _snap(tester, '1-settings-transcription-$tag');
        await _show(
            tester,
            OutlinePaywallPage(
                source: 'usage_page', offer: _offer, checkout: (_, __, ___) async => PaywallCheckoutOutcome.cancelled),
            usage,
            b);
        await _snap(tester, '2-paywall-$tag');
        for (final phoneReady in [true, false]) {
          final controller = phoneReady
              ? _controller()
              : OnDeviceTranscriptionController(
                  model: FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.unsupported)),
                  power: FakePhonePowerSource());
          addTearDown(controller.dispose);
          await _show(
              tester,
              Scaffold(
                  body: SafeArea(
                      child: Padding(
                          padding: const EdgeInsets.all(OmiSpacing.md),
                          child: PhoneKeptAudioCard(controller: controller)))),
              usage,
              b,
              height: 340);
          await _snap(tester, '3-phone-kept-${phoneReady ? 'ready' : 'unsupported'}-$tag');
        }
      });
    }
  }

  for (final user in [_User.old, _User.newPolicy]) {
    for (final b in [Brightness.dark, Brightness.light]) {
      final tag = '$phase-${user.name}-${b.name}';
      testWidgets('cloud-held card $tag', (tester) async {
        final usage = UsageProvider()
          ..debugSetSubscription(_sub(user, held: const CloudHeldAudio(count: 14, seconds: 3 * 3600 + 5 * 60)));
        addTearDown(usage.dispose);
        await _show(
            tester,
            Scaffold(
                body: SafeArea(
                    child: Padding(padding: const EdgeInsets.all(OmiSpacing.md), child: const CloudHeldAudioCard()))),
            usage,
            b,
            height: 330);
        await _snap(tester, '4-cloud-held-process-now-$tag');
      });
    }
  }

  const noPhone = "This phone can't transcribe on-device. Upgrade to Omi Pro for cloud transcription.";
  final on = DateTime(2026, 12, 2, 8);
  for (final b in [Brightness.dark, Brightness.light]) {
    for (final (state, phase, wals, title, body) in [
      (
        'phone-kept-ready',
        OnDeviceModelPhase.installed,
        [_kept(on, 95 * 60)],
        '1h 35m on your phone',
        'Omi kept this on your phone. Your phone transcribes it for free while it charges.'
      ),
      (
        'linked-only',
        OnDeviceModelPhase.installed,
        [_linked(on, 80 * 60)],
        '1h 20m on your phone',
        "This audio belongs to saved conversations, so your phone can't transcribe it. "
            'Upgrade to Omi Pro for cloud transcription.'
      ),
      (
        'linked-mixed',
        OnDeviceModelPhase.installed,
        [_kept(on, 50 * 60), _linked(on.subtract(const Duration(days: 1)), 80 * 60)],
        '2h 10m on your phone',
        'Your phone transcribes 50m for free while it charges. '
            'The other 1h 20m belongs to saved conversations and needs Omi Pro.'
      ),
      ('unsupported-phone', OnDeviceModelPhase.unsupported, [_kept(on, 95 * 60)], '1h 35m on your phone', noPhone),
      ('uploads-refused', OnDeviceModelPhase.unsupported, [_waiting(on, 95 * 60)], 'Uploads paused for now', noPhone),
    ]) {
      testWidgets('Plan & Usage: $state (${b.name})', (tester) async {
        await withClock(Clock.fixed(_now), () async {
          final refused = state == 'uploads-refused';
          final controller = _controller(phase: phase);
          addTearDown(controller.dispose);
          final original = OnDeviceTranscriptionController.instance;
          OnDeviceTranscriptionController.instance = controller;
          addTearDown(() => OnDeviceTranscriptionController.instance = original);
          final usage = _usage(_sub(_User.newPolicy))
            ..debugSetUsage(
                'today',
                UsageStats(
                    transcriptionSeconds: 2 * 3600 + 14 * 60,
                    speechSeconds: 0,
                    wordsTranscribed: 18420,
                    insightsGained: 23,
                    memoriesCreated: 9),
                const []);
          addTearDown(usage.dispose);
          final sync = _FakeSync(wals, reason: refused ? RateLimitReason.planRefused : null);
          await _show(tester, const UsagePage(debugSkipFetch: true), usage, b, height: 1040, sync: sync);
          final card = find.byKey(Key(refused ? 'uploads_need_plan_card' : 'phone_kept_audio_card'));
          expect(find.descendant(of: card, matching: find.text(title)), findsOneWidget);
          final whyShown = state != 'phone-kept-ready';
          final shownBody = whyShown ? '$body Why?' : body;
          expect(find.descendant(of: card, matching: find.text(shownBody)), findsOneWidget);
          expect(find.byKey(const Key('phone_kept_info')),
              state == 'phone-kept-ready' || state == 'linked-mixed' ? findsOneWidget : findsNothing);
          expect(find.descendant(of: card, matching: find.text('Upgrade to Omi Pro')), findsOneWidget);
          expect(find.text('Transcribe on This Phone'),
              state == 'linked-mixed' || state == 'phone-kept-ready' ? findsOneWidget : findsNothing);
          expect(find.text("Use This Month's Minutes"), findsNothing);
          expect(find.text('Transcribed on this phone'),
              phase == OnDeviceModelPhase.unsupported ? findsNothing : findsOneWidget);
          await _snap(tester, '5-plan-usage-$state-${b.name}');

          await _show(tester, OnTheWayPage(multiFileSync: true, clock: () => _now), usage, b, sync: sync);
          expect(find.text('All recordings are synced'), findsNothing);
          expect(find.text(shownBody), findsOneWidget);
          await _snap(tester, '6-on-the-way-$state-${b.name}');

          if (!refused) return;
          await _show(tester, const AutoSyncPage(), usage, b, sync: sync);
          expect(find.text(title), findsOneWidget);
          expect(find.text(noPhone), findsOneWidget);
          expect(find.text('Upgrade'), findsOneWidget);
          await _snap(tester, '7-offline-sync-$state-${b.name}');
          await _show(tester, const SyncPage(), usage, b, sync: sync);
          expect(find.text(noPhone), findsOneWidget);
          expect(find.text('Upgrade'), findsOneWidget);
          await _snap(tester, '7-offline-sync-classic-$state-${b.name}');
        });
      });
    }

    // Days 1 to 7 of a new Omi: the cloud transcribes, whatever the phone can do, and the page says so.
    testWidgets('Plan & Usage: pairing-window-active (${b.name})', (tester) async {
      await withClock(Clock.fixed(DateTime(2026, 12, 24, 9)), () async {
        final controller = _controller();
        addTearDown(controller.dispose);
        final original = OnDeviceTranscriptionController.instance;
        OnDeviceTranscriptionController.instance = controller;
        addTearDown(() => OnDeviceTranscriptionController.instance = original);
        UserSubscriptionResponse sub(DateTime endsAt) => UserSubscriptionResponse(
              subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
              transcriptionSecondsUsed: 0,
              transcriptionSecondsLimit: 18000,
              wordsTranscribedUsed: 0,
              insightsGainedUsed: 0,
              transcriptionAllowance: TranscriptionAllowanceSnapshot.fromJson(
                  const {'mode': 'managed', 'reason': 'pairing_window', 'monthly_cloud_minutes': false}),
              pairingCloudWindowEndsAt: endsAt,
            );
        final usage = _usage(sub(DateTime(2026, 12, 30, 11)))
          ..debugSetUsage(
              'today',
              UsageStats(
                  transcriptionSeconds: 2 * 3600 + 14 * 60,
                  speechSeconds: 0,
                  wordsTranscribed: 18420,
                  insightsGained: 23,
                  memoriesCreated: 9),
              const []);
        addTearDown(usage.dispose);
        await _show(tester, const UsagePage(debugSkipFetch: true), usage, b, height: 1040, sync: _FakeSync(const []));
        expect(find.text('Cloud transcription through Dec 30'), findsOneWidget);
        expect(find.text('Transcribed on this phone'), findsNothing);
        await _snap(tester, '9-plan-usage-pairing-window-active-${b.name}');

        // Settings > Transcription's Omi cloud row reads the same line.
        await _show(tester, const _CloudRow(), usage, b, height: 330);
        expect(find.text('Cloud transcription through Dec 30'), findsOneWidget);

        // Over: back to this phone.
        usage.debugSetSubscription(sub(DateTime(2026, 12, 24, 8)));
        await _show(tester, const UsagePage(debugSkipFetch: true), usage, b, height: 1040, sync: _FakeSync(const []));
        expect(find.text('Transcribed on this phone'), findsOneWidget);
      });
    });
  }

  Future<SherpaOnDeviceModel> android({required int sdk, required bool arm64}) async {
    final model = SherpaOnDeviceModel(
      readDevice: () async => AsrDevice(androidSdk: sdk, arm64: arm64, ramMiB: 8192),
      readSettings: () => const OnDeviceSettings(),
      readLanguage: () => 'en',
      root: () async => Directory.systemTemp,
      power: FakePhonePowerSource(),
    );
    await model.refresh();
    return model;
  }

  const stays = 'Your recordings stay safely on your phone\u2014or upgrade to Omi Pro for instant cloud transcription.';
  for (final b in [Brightness.dark, Brightness.light]) {
    for (final (name, title, body, wals, readModel) in [
      (
        'unsupported-android17',
        "Why this phone can't transcribe",
        'Offline transcription is temporarily paused on Android 17 to prevent crashes. $stays',
        [_kept(on, 95 * 60)],
        () => android(sdk: 37, arm64: true),
      ),
      (
        'unsupported-processor',
        "Why this phone can't transcribe",
        'On-device transcription requires a supported 64-bit phone processor. $stays',
        [_kept(on, 95 * 60)],
        () => android(sdk: 34, arm64: false),
      ),
      (
        'unsupported-generic',
        "Why this phone can't transcribe",
        "On-device transcription isn't available for this phone or language yet. $stays",
        [_kept(on, 95 * 60)],
        () async => FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.unsupported)),
      ),
      (
        'how-phone-works',
        'How phone transcription works',
        'Tap Transcribe on This Phone to process immediately (uses battery).',
        [_kept(on, 95 * 60)],
        () async => FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.installed)),
      ),
      (
        'linked-why',
        "Why your phone can't transcribe this",
        'This audio is extra speech for conversations already saved in the cloud. Transcribing it on your phone would '
            'create duplicate conversations. Upgrade to Omi Pro to merge it into your saved conversations automatically.',
        [_kept(on, 50 * 60), _linked(on.subtract(const Duration(days: 1)), 80 * 60)],
        () async => FakeOnDeviceModel(const OnDeviceModelStatus(phase: OnDeviceModelPhase.installed)),
      ),
    ]) {
      testWidgets('help sheet: $name (${b.name})', (tester) async {
        final model = (await tester.runAsync(readModel))!;
        await withClock(Clock.fixed(_now), () async {
          final controller = _controller(model: model);
          addTearDown(controller.dispose);
          final original = OnDeviceTranscriptionController.instance;
          OnDeviceTranscriptionController.instance = controller;
          addTearDown(() => OnDeviceTranscriptionController.instance = original);
          final usage = _usage(_sub(_User.newPolicy))
            ..debugSetUsage(
                'today',
                UsageStats(
                    transcriptionSeconds: 2 * 3600 + 14 * 60,
                    speechSeconds: 0,
                    wordsTranscribed: 18420,
                    insightsGained: 23,
                    memoriesCreated: 9),
                const []);
          addTearDown(usage.dispose);
          await _show(tester, const UsagePage(debugSkipFetch: true), usage, b, sync: _FakeSync(wals));
          if (name == 'linked-why') await _snap(tester, 'card-with-info-and-why-${b.name}');
          if (name == 'unsupported-android17') await _snap(tester, 'card-unsupported-why-${b.name}');

          final trigger = name == 'how-phone-works' ? find.byKey(const Key('phone_kept_info')) : find.byType(WhyLine);
          await tester.tap(trigger);
          await settleRenderFrames(tester, frames: 12);
          expect(find.text(title), findsOneWidget);
          expect(find.text(body), findsOneWidget);
          await _snap(tester, 'sheet-$name-${b.name}');

          // Both ways out: the close button changes nothing, Upgrade closes the sheet first.
          await tester.tap(name == 'how-phone-works'
              ? find.byKey(const Key('phone_transcription_help_dismiss'))
              : find.byType(OmiCloseButton));
          await settleRenderFrames(tester, frames: 12);
          expect(find.text(title), findsNothing);
          expect(find.byKey(const Key('phone_kept_audio_card')), findsOneWidget);
        });
      });
    }
  }

  testWidgets('Upgrade in a help sheet answers true; without plans to show there is no Upgrade', (tester) async {
    final usage = _usage(_sub(_User.newPolicy));
    addTearDown(usage.dispose);
    late BuildContext page;
    await _show(tester, Builder(builder: (context) {
      page = context;
      return const Scaffold();
    }), usage, Brightness.dark);
    bool? answer;
    unawaited(showPhoneTranscriptionHelp(page, PhoneTranscriptionHelp.linked, canUpgrade: true)
        .then((value) => answer = value));
    await settleRenderFrames(tester, frames: 12);
    await tester.tap(find.byKey(const Key('phone_transcription_help_upgrade')));
    await settleRenderFrames(tester, frames: 12);
    expect(answer, isTrue);

    unawaited(showPhoneTranscriptionHelp(page, PhoneTranscriptionHelp.linked, canUpgrade: false)
        .then((value) => answer = value));
    await settleRenderFrames(tester, frames: 12);
    expect(find.byKey(const Key('phone_transcription_help_upgrade')), findsNothing);
    await tester.tap(find.byKey(const Key('phone_transcription_help_dismiss')));
    await settleRenderFrames(tester, frames: 12);
    expect(answer, isFalse);
  });

  testWidgets('a paid plan is never told its linked audio needs one', (tester) async {
    final usage = UsageProvider()
      ..debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(plan: PlanType.unlimited, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 0,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        transcriptionAllowance: const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'plan_unlimited'),
      ));
    addTearDown(usage.dispose);
    await _show(tester, const Scaffold(body: HeldAudioSection()), usage, Brightness.dark,
        sync: _FakeSync([_linked(on, 80 * 60)]));
    expect(find.byKey(const Key('phone_kept_audio_card')), findsNothing);
  });
}
