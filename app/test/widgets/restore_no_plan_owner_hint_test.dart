import 'package:flutter_test/flutter_test.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../helpers/render_shells.dart';

const _hint = 'No active plan found. Did your purchase include Pro? Check your order email for a link or code.';

/// SCA-9589: Restore Purchases' order-email hint shows only on a phone that paired an Omi.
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
}
