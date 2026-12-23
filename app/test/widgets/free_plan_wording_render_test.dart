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
import 'package:omi/pages/paywall/outline_paywall_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/transcription/transcription_phone_setup.dart';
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
import 'package:omi/utils/l10n_extensions.dart';

import '../helpers/sfpro_font_fixtures.dart';
import '../support/on_device_fakes.dart';

/// SCA-6157 C states, dark palette, iPhone width. Behaviour is asserted in every run;
/// `--dart-define=OMI_FREE_PLAN_RENDER_DIR=<dir>` also writes each state as a 393-wide @3x PNG.
const _renderDir = String.fromEnvironment('OMI_FREE_PLAN_RENDER_DIR');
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

Future<void> _show(WidgetTester tester, Widget home, UsageProvider usage, Brightness b, {double height = 852}) async {
  tester.view.physicalSize = Size(393, height);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  OmiColors.active = OmiColors.forBrightness(b);
  final theme = buildOmiTheme(brightness: b);
  await tester.pumpWidget(RepaintBoundary(
    key: _boundary,
    child: MultiProvider(
      providers: [
        ChangeNotifierProvider<SyncProvider>.value(value: _FakeSync([_kept(DateTime(2026, 12, 2, 8), 95 * 60)])),
        ChangeNotifierProvider<ConnectivityProvider>.value(value: _Connectivity()),
        ChangeNotifierProvider<UsageProvider>.value(value: usage),
      ],
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        locale: const Locale('en'),
        theme: theme.copyWith(platform: TargetPlatform.iOS),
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
  await tester.runAsync(() async {
    final render = _boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
    final image = await render.toImage(pixelRatio: 2);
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
  setUpAll(_loadFonts);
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
              height: 300);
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
}
