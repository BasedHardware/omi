import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/onboarding/found_omi/found_omi_widget.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';

const _link = 'Did your Omi come with Omi Pro? Enter code';
const _hint = 'No active plan found. Did your purchase include Pro? Check your order email for a link or code.';

/// SCA-9589: the onboarding "Enter code" link for a Pro plan bundled with an Omi order, and Restore
/// Purchases' order-email hint only on a phone that paired an Omi. With
/// `--dart-define=OMI_RENDER_OUTPUT=<dir>` it writes the PR evidence PNGs.
void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'render-uid'});
    PackageInfo.setMockInitialValues(
      appName: 'Omi Test',
      packageName: 'com.omi.test',
      version: '1.0.0',
      buildNumber: '1',
      buildSignature: '',
    );
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  UsageProvider usage({PlanType plan = PlanType.basic, bool redeem = true}) {
    final provider = UsageProvider()
      ..debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        prepaidCodeRedeem: redeem,
      ));
    addTearDown(provider.dispose);
    return provider;
  }

  Future<void> pumpSurvey(WidgetTester tester, UsageProvider provider, {Brightness brightness = Brightness.dark}) {
    return pumpOnboardingShell(
      tester,
      FoundOmiWidget(goNext: () {}, saveSource: (_) async => true),
      brightness: brightness,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: provider)],
    );
  }

  testWidgets('the onboarding link opens the code sheet when a code can be redeemed', (tester) async {
    final provider = usage();
    expect(provider.canRedeemPrepaidCode, isTrue);
    await pumpSurvey(tester, provider);
    expect(find.text(_link), findsOneWidget);
    await tester.tap(find.byKey(const Key('found_omi_enter_code')));
    await settleRenderFrames(tester);
    expect(find.byKey(const ValueKey('prepaid_code_field')), findsOneWidget);
  });

  testWidgets('no onboarding link when a code cannot be redeemed', (tester) async {
    final provider = usage(redeem: false);
    expect(provider.canRedeemPrepaidCode, isFalse);
    await pumpSurvey(tester, provider);
    expect(find.text(_link), findsNothing);
  });

  testWidgets('Restore with no plan on a phone that never paired an Omi says Free Plan only', (tester) async {
    await pumpSheetOnShell(
      tester,
      showRestoreNoPlanFeedback,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage())],
    );
    expect(find.text('Free Plan'), findsOneWidget);
    expect(find.text(_hint), findsNothing);
    expect(find.text('Enter code'), findsNothing);
  });

  testWidgets('Restore with no plan on a phone that paired an Omi points to the order email', (tester) async {
    await SharedPreferencesUtil().btDeviceSet(BtDevice(id: 'AA:BB', name: 'Omi', type: DeviceType.omi, rssi: 0));
    await pumpSheetOnShell(
      tester,
      showRestoreNoPlanFeedback,
      providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage())],
    );
    expect(find.text(_hint), findsOneWidget);
    expect(find.text('Enter code'), findsOneWidget);
  });

  for (final brightness in [Brightness.dark, Brightness.light]) {
    final theme = brightness.name;
    final index = brightness == Brightness.dark ? 5 : 6;
    testWidgets('onboarding survey step with the Enter code link ($theme)', (tester) async {
      await pumpSurvey(tester, usage(), brightness: brightness);
      expect(find.text(_link), findsOneWidget);
      await captureRenderFrame(tester, '${index.toString().padLeft(3, '0')}-mobile-ios-onboarding-enter-code-$theme');
    });
  }
}
