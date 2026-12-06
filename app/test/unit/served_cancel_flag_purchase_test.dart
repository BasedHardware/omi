import 'package:flutter_test/flutter_test.dart';

import 'package:omi/utils/cancel_pending_purchase.dart';

// #27543: inputs are what the backend serves for the subscription (cancel_at_period_end,
// current_price_id) with BILLING_SERVED_CANCEL_FLAG_FIX on or off.
void main() {
  test('expired Basic cancellation: blocked when the stale flag is served, proceeds when it is not', () {
    expect(
      cancelPendingPurchase(cancelAtPeriodEnd: true, currentPriceId: null, priceId: 'price_pro_month'),
      CancelPendingPurchase.blocked,
    );
    expect(
      cancelPendingPurchase(cancelAtPeriodEnd: false, currentPriceId: null, priceId: 'price_pro_month'),
      CancelPendingPurchase.proceed,
    );
  });

  test('genuinely pending paid cancellation keeps resubscribe-only behaviour', () {
    expect(
      cancelPendingPurchase(cancelAtPeriodEnd: true, currentPriceId: 'price_pro_month', priceId: 'price_pro_month'),
      CancelPendingPurchase.resubscribe,
    );
    expect(
      cancelPendingPurchase(cancelAtPeriodEnd: true, currentPriceId: 'price_pro_month', priceId: 'price_pro_year'),
      CancelPendingPurchase.blocked,
    );
  });
}
