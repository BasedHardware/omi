import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/models/subscription.dart';

const paidControl = wire.GeneratedPaidRenewalOfferResponse(arm: 'control', plan: 'month');

wire.GeneratedPaidRenewalOfferResponse paidQuote({bool yearly = false, Map<String, Object?> changes = const {}}) {
  final start = DateTime.now().year + 1;
  return wire.GeneratedPaidRenewalOfferResponse.fromJson({
    'experiment': 'cancel-paid-renewal',
    'arm': 'offer',
    'quote_id': 'sandbox_quote',
    'plan': yearly ? 'year' : 'month',
    'amount': yearly ? 13495 : 100,
    'regular': yearly ? 26991 : 2999,
    'today': 0,
    'currency': 'usd',
    'due': DateTime.utc(start, 1, 15).millisecondsSinceEpoch ~/ 1000,
    'renews': DateTime.utc(yearly ? start + 1 : start, yearly ? 1 : 2, 15).millisecondsSinceEpoch ~/ 1000,
    ...changes,
  });
}

Subscription paidSubscription() => Subscription(
      plan: PlanType.unlimitedV2,
      status: SubscriptionStatus.active,
      currentPeriodEnd: paidQuote().due,
      stripeSubscriptionId: 'sub_paid',
    );
