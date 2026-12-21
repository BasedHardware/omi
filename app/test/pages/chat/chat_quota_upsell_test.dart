// A chat 402 offers plans only to a reader a purchase would help (paid readers hit a limit no plan lifts).
import 'dart:async';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/providers/usage_provider.dart';

UserSubscriptionResponse _plan(PlanType plan, {bool showSubscriptionUi = true}) => UserSubscriptionResponse(
      subscription: Subscription(plan: plan, status: SubscriptionStatus.active),
      transcriptionSecondsUsed: 0,
      transcriptionSecondsLimit: 0,
      wordsTranscribedUsed: 0,
      insightsGainedUsed: 0,
      phoneCallQuota: PhoneCallQuota(hasAccess: true, isPaid: plan != PlanType.basic),
      showSubscriptionUi: showSubscriptionUi,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('a paid reader whose plan is not loaded yet is never offered plans', () async {
    var reads = 0;
    final usage = UsageProvider(subscriptionRequest: () async {
      reads++;
      return _plan(PlanType.unlimited);
    });
    addTearDown(usage.dispose);
    expect(usage.subscription, isNull);
    expect(await chatQuotaUpsellAllowed(usage), isFalse);
    expect(reads, 1, reason: 'the first read is awaited before deciding');
  });

  test('a free reader is offered plans', () async {
    final usage = UsageProvider(subscriptionRequest: () async => _plan(PlanType.basic));
    addTearDown(usage.dispose);
    expect(await chatQuotaUpsellAllowed(usage), isTrue);
  });

  test('an unknown plan (the read failed) is never offered plans', () async {
    final usage = UsageProvider(subscriptionRequest: () async => null);
    addTearDown(usage.dispose);
    expect(await chatQuotaUpsellAllowed(usage), isFalse);
  });

  test('a build the server hides plans from is never offered plans', () async {
    final usage = UsageProvider(subscriptionRequest: () async => _plan(PlanType.basic, showSubscriptionUi: false));
    addTearDown(usage.dispose);
    expect(await chatQuotaUpsellAllowed(usage), isFalse);
  });

  test('a known paid plan decides at once while a refresh runs behind it', () async {
    var paid = true;
    Completer<void>? held;
    final usage = UsageProvider(subscriptionRequest: () async {
      await held?.future;
      return _plan(paid ? PlanType.unlimited : PlanType.basic);
    });
    addTearDown(usage.dispose);
    await usage.fetchSubscription();
    held = Completer<void>();
    paid = false;
    expect(await chatQuotaUpsellAllowed(usage), isFalse, reason: 'the refresh is not awaited');
    held.complete();
  });
}
