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
import 'package:omi/pages/home/widgets/cloud_window_ending_card.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/on_device/on_device_model.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../helpers/render_shells.dart';
import '../../support/on_device_fakes.dart';

/// The Home card for the last day of a new Omi's week of cloud transcription (R-20261223-01), in the
/// real Home shell. `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final l = AppLocalizationsEn();
  final now = DateTime.utc(2026, 12, 28, 15);
  final card = find.byKey(const ValueKey('cloud_window_ending_card'));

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

  test('the server field is read as Unix seconds or ISO 8601 and is optional', () {
    final json = usage(null).subscription!.toJson();
    UserSubscriptionResponse parse(Object? value) => UserSubscriptionResponse.fromJson({
          ...json,
          'transcription_allowance': {
            ...json['transcription_allowance'] as Map<String, dynamic>,
            'pairing_cloud_window_ends_at': value,
          },
        });
    expect(UserSubscriptionResponse.fromJson(json).pairingCloudWindowEndsAt, isNull);
    expect(parse(now.millisecondsSinceEpoch ~/ 1000).pairingCloudWindowEndsAt, now);
    expect(parse('2026-12-28T15:00:00+00:00').pairingCloudWindowEndsAt, now);
    for (final bad in [null, 'soon', 0, true]) {
      expect(parse(bad).pairingCloudWindowEndsAt, isNull, reason: '$bad');
    }
    expect(parse('2026-12-28T15:00:00Z').withTrialEligible(true).pairingCloudWindowEndsAt, now);
  });

  test('due only in the last 24 hours, on the free plan, once this phone knows what it can do', () {
    phone(OnDeviceModelPhase.installed);
    final ends = now.add(const Duration(hours: 24));
    expect(due(usage(ends)), isNotNull);
    expect(due(usage(ends), at: now.subtract(const Duration(seconds: 1))), isNull);
    expect(due(usage(ends), at: ends), isNull);
    expect(due(usage(null)), isNull);
    expect(due(usage(ends, plan: PlanType.unlimited)), isNull);
    phone(OnDeviceModelPhase.notDownloaded, resolved: false);
    expect(due(usage(ends)), isNull);
  });

  test('an answer holds for its window, across restarts, and not for another window', () async {
    phone(OnDeviceModelPhase.installed);
    final provider = usage(now.add(const Duration(hours: 6)));
    await due(provider)!.answer();
    expect(due(provider), isNull);
    CloudWindowEnding.resetSession();
    expect(due(provider), isNull);
    expect(due(usage(now.add(const Duration(hours: 7)))), isNotNull);
  });

  for (final brightness in Brightness.values) {
    for (final (state, phase) in [
      ('capable', OnDeviceModelPhase.installed),
      ('unsupported', OnDeviceModelPhase.unsupported),
    ]) {
      testWidgets('Home, $state phone (${brightness.name})', (tester) async {
        await withClock(Clock.fixed(now), () async {
          phone(phase);
          await pumpHomeShell(
            tester,
            brightness: brightness,
            providers: [
              ChangeNotifierProvider<UsageProvider>.value(value: usage(now.add(const Duration(hours: 20)))),
            ],
          );
          expect(card, findsOneWidget);
          expect(find.text('Unlimited cloud transcription ends soon'), findsOneWidget);
          final capable = state == 'capable';
          expect(find.text(l.cloudWindowEndingBody), capable ? findsOneWidget : findsNothing);
          expect(find.text(l.phoneKeptAudioUnsupported), capable ? findsNothing : findsOneWidget);
          expect(find.text(l.upgradeToPro), findsOneWidget);
          expect(find.text(l.continueOnThisPhone), capable ? findsOneWidget : findsNothing);
          await captureRenderFrame(tester, '8-home-cloud-window-ending-$state-${brightness.name}');

          await tester.tap(find.byTooltip(l.dismiss).evaluate().isNotEmpty
              ? find.byTooltip(l.dismiss)
              : find.descendant(of: card, matching: find.byIcon(Icons.close_rounded)));
          await settleRenderFrames(tester);
          expect(card, findsNothing);
        });
      });
    }
  }

  testWidgets('Continue closes the card without plans; Upgrade opens them', (tester) async {
    phone(OnDeviceModelPhase.installed);
    var answered = 0, opened = 0;
    Future<void> pump(DateTime endsAt) => pumpRenderApp(
          tester,
          Scaffold(
            body: CloudWindowEndingCard(
              window: CloudWindowEnding(endsAt: endsAt, phoneCanTranscribe: true),
              onAnswered: () => answered++,
              openPlans: (_) async => opened++,
            ),
          ),
          includeDefaultProviders: false,
        );
    await pump(now);
    await tester.tap(find.byKey(const Key('cloud_window_ending_continue')));
    await tester.pump();
    expect((answered, opened), (1, 0));
    await pump(now.add(const Duration(days: 1)));
    await tester.tap(find.byKey(const Key('cloud_window_ending_upgrade')));
    await tester.pump();
    expect((answered, opened), (2, 1));
  });
}
