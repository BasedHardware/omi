import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';

import '../../helpers/render_shells.dart';
import '../../support/fake_play_billing.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'render-uid';
  });

  for (final brightness in Brightness.values) {
    for (final declined in [false, true]) {
      final theme = brightness.name;
      final state = declined ? 'after' : 'before';
      final index = (brightness == Brightness.light ? 1 : 3) + (declined ? 1 : 0);
      testWidgets('Home with a paid plan, payment issue $declined ($theme)', (tester) async {
        final play = defaultTargetPlatform == TargetPlatform.android;
        final platform = play ? 'android' : 'ios';
        final response = UserSubscriptionResponse(
          subscription: Subscription(plan: PlanType.unlimitedV2, status: SubscriptionStatus.active),
          playBilling: play ? playConfig : null,
          transcriptionSecondsUsed: 0,
          transcriptionSecondsLimit: 0,
          wordsTranscribedUsed: 0,
          insightsGainedUsed: 0,
          showSubscriptionUi: true,
          paymentIssue: declined ? const PaymentIssue(status: 'past_due', plan: PlanType.unlimitedV2) : null,
        );
        final store = FakePlayPlatform();
        final billing = PlayBilling(platform: () => store, verify: FakePlayServer().call, store: MemoryTokenStore());
        addTearDown(billing.dispose);
        final usage = UsageProvider(subscriptionRequest: () async => response, playBilling: billing);
        addTearDown(usage.dispose);
        await usage.fetchSubscription();
        await pumpHomeShell(
          tester,
          brightness: brightness,
          platform: defaultTargetPlatform,
          providers: [ChangeNotifierProvider<UsageProvider>.value(value: usage)],
        );

        expect(find.text('Your card was declined'), declined ? findsOneWidget : findsNothing);
        expect(find.text('Update it to keep Omi Pro'), declined && !play ? findsOneWidget : findsNothing);
        if (play && declined) expect(find.text('Omi Pro'), findsOneWidget);
        final number = play ? index + 4 : index;
        await captureRenderFrame(tester, '00$number-mobile-$platform-home-$state-$theme', pixelRatio: 2);
      }, variant: const TargetPlatformVariant({TargetPlatform.iOS, TargetPlatform.android}));
    }
  }
}
