import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations_en.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/pages/held_audio/phone_transcription_help_sheet.dart';
import 'package:omi/pages/home/widgets/cloud_window_ending_row.dart';
import 'package:omi/pages/paywall/cloud_window_paywall_page.dart';
import 'package:omi/pages/settings/transcription_settings_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';
import '../../support/on_device_fakes.dart';

/// The last day of a new Omi's week of cloud transcription (R-20261223-01): Home's row in the real Home
/// shell, and the paywall-style page it opens. `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final l = AppLocalizationsEn();
  final now = DateTime(2026, 12, 29, 15);
  final row = find.byKey(const ValueKey('cloud_window_ending_row'));
  final page = find.byKey(const Key('cloud_window_paywall'));
  // Local, so the date in the copy is Dec 30 in every time zone.
  final ends = DateTime(2026, 12, 30, 11);

  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'render-uid'});
    PackageInfo.setMockInitialValues(
        appName: 'Omi Test', packageName: 'com.omi.test', version: '1.0.0', buildNumber: '1', buildSignature: '');
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    CloudWindowEnding.resetSession();
  });

  void phone(OnDeviceModelPhase phase, {bool resolved = true}) {
    final original = OnDeviceTranscriptionController.instance;
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(OnDeviceModelStatus(phase: phase), null, resolved),
      power: FakePhonePowerSource(),
      manageNativeCustody: false,
    )..debugActivate(settings: const OnDeviceSettings(), storefront: false, phoneFirst: true);
    OnDeviceTranscriptionController.instance = controller;
    addTearDown(() {
      OnDeviceTranscriptionController.instance = original;
      controller.dispose();
    });
  }

  UsageProvider usage(DateTime? endsAt, {PlanType plan = PlanType.basic}) {
    final provider = UsageProvider()
      ..debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        transcriptionAllowance: const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'pairing_window'),
        pairingCloudWindowEndsAt: endsAt,
      ));
    addTearDown(provider.dispose);
    return provider;
  }

  CloudWindowEnding? due(UsageProvider provider, {DateTime? at}) =>
      withClock(Clock.fixed(at ?? now), () => CloudWindowEnding.of(provider));

  test('the server field is Unix seconds and optional', () {
    final at = DateTime.utc(2026, 12, 28, 15);
    final json = usage(null).subscription!.toJson();
    UserSubscriptionResponse parse(int? value) => UserSubscriptionResponse.fromJson({
          ...json,
          'transcription_allowance': {
            ...json['transcription_allowance'] as Map<String, dynamic>,
            'pairing_cloud_window_ends_at': value,
          },
        });
    expect(UserSubscriptionResponse.fromJson(json).pairingCloudWindowEndsAt, isNull);
    expect(parse(null).pairingCloudWindowEndsAt, isNull);
    final known = parse(at.millisecondsSinceEpoch ~/ 1000);
    expect(known.pairingCloudWindowEndsAt, at);
    expect(known.withTrialEligible(true).pairingCloudWindowEndsAt, at);
    expect(UserSubscriptionResponse.fromJson(known.toJson()).pairingCloudWindowEndsAt, at);
  });

  test('not while a sent Omi Pro code has no answer', () {
    phone(OnDeviceModelPhase.installed);
    final provider = usage(now.add(const Duration(hours: 24)))..addPendingCode('OMI-TEST-CODE');
    expect(due(provider), isNull);
    provider.removePendingCode('OMI-TEST-CODE');
    expect(due(provider), isNotNull);
  });

  test('due only in the last 24 hours, on the free plan, once this phone knows what it can do', () {
    phone(OnDeviceModelPhase.installed);
    final day = now.add(const Duration(hours: 24));
    expect(due(usage(day)), isNotNull);
    expect(due(usage(day), at: now.subtract(const Duration(seconds: 1))), isNull);
    expect(due(usage(day), at: day), isNull);
    expect(due(usage(null)), isNull);
    expect(due(usage(day, plan: PlanType.unlimited)), isNull);
    phone(OnDeviceModelPhase.notDownloaded, resolved: false);
    expect(due(usage(day)), isNull);
  });

  for (final brightness in Brightness.values) {
    testWidgets('one dated row on Home, until the window ends (${brightness.name})', (tester) async {
      var at = now;
      await withClock(Clock(() => at), () async {
        phone(OnDeviceModelPhase.installed);
        await pumpHomeShell(tester,
            brightness: brightness, providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage(ends))]);
        expect(find.descendant(of: row, matching: find.text('Cloud transcription ends Dec 30')), findsOneWidget);
        expect(find.descendant(of: row, matching: find.byType(OmiButton)), findsNothing);
        expect(tester.getSize(row).height, lessThan(90));
        await captureRenderFrame(tester, 'home-cloud-window-row-${brightness.name}');

        // Opening and closing the page leaves the row.
        await tester.tap(row);
        await settleRenderFrames(tester, frames: 12);
        expect(page, findsOneWidget);
        await tester.tap(find.byKey(const Key('cloud_window_paywall_continue')));
        await settleRenderFrames(tester, frames: 12);
        expect(page, findsNothing);
        expect(row, findsOneWidget);

        at = ends;
        await tester.pump(ends.difference(now));
        await tester.pump();
        expect(row, findsNothing);
      });
    });
  }

  for (final brightness in Brightness.values) {
    testWidgets('Settings > Transcription dates the open window (${brightness.name})', (tester) async {
      await withClock(Clock.fixed(DateTime(2026, 12, 24, 9)), () async {
        phone(OnDeviceModelPhase.installed);
        await pumpRenderApp(tester, const TranscriptionSettingsPage(),
            brightness: brightness, providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage(ends))]);
        expect(
            find.descendant(
                of: find.byKey(const Key('transcription_source_omi')),
                matching: find.text('Cloud transcription through Dec 30')),
            findsOneWidget);
        await captureRenderFrame(tester, 'settings-pairing-window-active-${brightness.name}');
      });
    });
  }

  /// A Home stand-in with the row on it; returns its context.
  Future<BuildContext> pumpRow(WidgetTester tester, UsageProvider provider,
      {Future<void> Function(BuildContext)? openPlans}) async {
    late BuildContext home;
    await pumpRenderApp(
      tester,
      Builder(builder: (context) {
        home = context;
        final window = CloudWindowEnding.of(context.watch<UsageProvider>());
        return Scaffold(
            body: window == null ? const SizedBox() : CloudWindowEndingRow(window: window, openPlans: openPlans));
      }),
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: provider)],
      includeDefaultProviders: false,
    );
    return home;
  }

  for (final (state, phase) in [
    ('capable', OnDeviceModelPhase.installed),
    ('unsupported', OnDeviceModelPhase.unsupported),
  ]) {
    testWidgets('the page, $state phone', (tester) async {
      await withClock(Clock.fixed(now), () async {
        phone(phase);
        await pumpRow(tester, usage(ends));
        await tester.tap(row);
        await settleRenderFrames(tester, frames: 12);
        final capable = state == 'capable';
        Finder inPage(String text) => find.descendant(of: page, matching: find.text(text));
        expect(inPage('Cloud transcription ends Dec 30'), findsOneWidget);
        expect(inPage(l.cloudWindowPaywallBody), capable ? findsOneWidget : findsNothing);
        expect(
            inPage("This phone can't transcribe on-device. Upgrade to Omi Pro to keep transcribing after Dec 30. Why?"),
            capable ? findsNothing : findsOneWidget);
        expect(inPage('Upgrade to Omi Pro'), findsOneWidget);
        expect(inPage('Continue on This Phone'), capable ? findsOneWidget : findsNothing);
        await captureRenderFrame(tester, 'cloud-window-paywall-$state-dark');
        await tester.tap(find.byKey(const Key('cloud_window_paywall_close')));
        await settleRenderFrames(tester, frames: 12);
        expect(page, findsNothing);
      });
    });
  }

  testWidgets('Upgrade closes the page and opens the plans; closing opens nothing', (tester) async {
    await withClock(Clock.fixed(now), () async {
      phone(OnDeviceModelPhase.installed);
      var opened = 0;
      await pumpRow(tester, usage(ends), openPlans: (_) async => opened++);
      await tester.tap(row);
      await settleRenderFrames(tester, frames: 12);
      await tester.tap(find.byKey(const Key('cloud_window_paywall_continue')));
      await settleRenderFrames(tester, frames: 12);
      expect(opened, 0);
      await tester.tap(row);
      await settleRenderFrames(tester, frames: 12);
      await tester.tap(find.byKey(const Key('cloud_window_paywall_upgrade')));
      await settleRenderFrames(tester, frames: 12);
      expect(opened, 1);
      expect(page, findsNothing);
    });
  });

  testWidgets('Why? on an unsupported phone explains; its Upgrade leads to the plans', (tester) async {
    await withClock(Clock.fixed(now), () async {
      phone(OnDeviceModelPhase.unsupported);
      var opened = 0;
      await pumpRow(tester, usage(ends), openPlans: (_) async => opened++);
      await tester.tap(row);
      await settleRenderFrames(tester, frames: 12);
      await tester.tap(find.byType(WhyLine));
      await settleRenderFrames(tester, frames: 12);
      expect(find.text(l.phoneHelpUnavailableBody), findsOneWidget);
      await tester.tap(find.byType(OmiCloseButton));
      await settleRenderFrames(tester, frames: 12);
      expect(page, findsOneWidget);
      expect(opened, 0);

      await tester.tap(find.byType(WhyLine));
      await settleRenderFrames(tester, frames: 12);
      await tester.tap(find.byKey(const Key('phone_transcription_help_upgrade')));
      await settleRenderFrames(tester, frames: 12);
      expect(page, findsNothing);
      expect(opened, 1);
    });
  });

  testWidgets('opens by itself once per window, across restarts, only while Home is visible', (tester) async {
    await withClock(Clock.fixed(now), () async {
      phone(OnDeviceModelPhase.installed);
      final provider = usage(ends);
      final home = await pumpRow(tester, provider);
      final queue = PromptQueue(contextProvider: () => home);
      var visible = false, shown = 0;
      Future<void> openApp() async {
        CloudWindowEnding.openOnce(home, canShowNow: () => visible, onShown: () => shown++, queue: queue);
        queue.pump();
        await settleRenderFrames(tester, frames: 12);
      }

      await openApp();
      expect(page, findsNothing);
      visible = true;
      await openApp();
      expect(page, findsOneWidget);
      await tester.tap(find.byKey(const Key('cloud_window_paywall_close')));
      await settleRenderFrames(tester, frames: 12);
      expect(row, findsOneWidget);

      await openApp();
      CloudWindowEnding.resetSession(); // A restart: only the saved answer is left.
      await openApp();
      expect(page, findsNothing);
      expect(shown, 1);

      provider.debugSetSubscription(usage(ends.add(const Duration(hours: 1))).subscription);
      await tester.pump();
      await openApp();
      expect(page, findsOneWidget);
    });
  });

  testWidgets('a queued page does not open after an upgrade', (tester) async {
    await withClock(Clock.fixed(now), () async {
      phone(OnDeviceModelPhase.installed);
      final provider = usage(ends);
      final home = await pumpRow(tester, provider);
      final queue = PromptQueue(contextProvider: () => home);
      var visible = false;
      CloudWindowEnding.openOnce(home, canShowNow: () => visible, queue: queue);
      provider.debugSetSubscription(usage(ends, plan: PlanType.unlimited).subscription);
      await tester.pump();
      expect(row, findsNothing);
      visible = true;
      queue.pump();
      await settleRenderFrames(tester, frames: 12);
      expect(page, findsNothing);
    });
  });

  testWidgets('the page scrolls instead of overflowing at the largest text size', (tester) async {
    tester.platformDispatcher.textScaleFactorTestValue = 3;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await pumpRenderApp(tester, CloudWindowPaywallPage(endsAt: ends, phoneCanTranscribe: true),
        includeDefaultProviders: false);
    expect(tester.takeException(), isNull);
    await tester.scrollUntilVisible(find.byKey(const Key('cloud_window_paywall_continue')), 200);
  });
}
