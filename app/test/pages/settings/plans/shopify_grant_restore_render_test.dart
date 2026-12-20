import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../../helpers/render_shells.dart';

/// Restore Purchases with no plan (SCA-9589): the order-email hint with its "Enter code" action, and the code
/// sheet holding a typed Shopify claim code, over the real Home shell. With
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
    // The order-email hint is for phones that paired an Omi.
    await SharedPreferencesUtil().btDeviceSet(BtDevice(id: 'AA:BB', name: 'Omi', type: DeviceType.omi, rssi: 0));
    PlatformManager.initializeForLocalHarness();
  });

  UsageProvider usage() {
    final provider = UsageProvider()
      ..debugSetSubscription(UserSubscriptionResponse(
        subscription: Subscription(plan: PlanType.basic, status: SubscriptionStatus.active),
        transcriptionSecondsUsed: 0,
        transcriptionSecondsLimit: 18000,
        wordsTranscribedUsed: 0,
        insightsGainedUsed: 0,
        prepaidCodeRedeem: true,
      ));
    addTearDown(provider.dispose);
    return provider;
  }

  for (final brightness in [Brightness.dark, Brightness.light]) {
    final theme = brightness.name;
    final offset = brightness == Brightness.dark ? 0 : 2;
    String name(int index, String slug) => '${(index + offset).toString().padLeft(3, '0')}-mobile-ios-$slug-$theme';

    testWidgets('an empty restore points to the order email and offers Enter code ($theme)', (tester) async {
      await pumpSheetOnShell(
        tester,
        showRestoreNoPlanFeedback,
        brightness: brightness,
        providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage())],
      );
      expect(
        find.text('No active plan found. Did your purchase include Pro? Check your order email for a link or code.'),
        findsOneWidget,
      );
      expect(find.text('Enter code'), findsOneWidget);
      await captureRenderFrame(tester, name(1, 'restore-no-plan-hint'));
    });

    testWidgets('the code sheet takes the emailed OMS- claim code ($theme)', (tester) async {
      await pumpSheetOnShell(
        tester,
        (context) => showPrepaidCodeSheet(context, prepaidOnly: true),
        brightness: brightness,
        providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage())],
      );
      await tester.enterText(find.byKey(const ValueKey('prepaid_code_field')), 'OMS-7K2D-QX9M-4TRB');
      await settleRenderFrames(tester);
      expect(find.text('OMS-7K2D-QX9M-4TRB'), findsOneWidget);
      expect(isShopifyClaimCode('OMS-7K2D-QX9M-4TRB'), isTrue);
      await captureRenderFrame(tester, name(2, 'restore-enter-code-sheet'));
    });
  }
}
