import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// A custom-store product can select a quoted Omi plan, never provide its own price.
/// Use a new identifier for changed terms so an older screen cannot sell the new terms.
typedef SuperwallProduct = ({
  String id,
  String paywall,
  int experiment,
  int variant,
  String priceId,
  String interval,
  String currency,
  int amountMinor,
  int trialDays
});

abstract final class SuperwallProducts {
  static Future<Object?> read(String? uid, {bool fresh = true}) async {
    if (uid == null || uid.isEmpty || AnalyticsManager.settledIdentity.value != uid) return null;
    final analytics = AnalyticsManager();
    if (fresh && !await analytics.reloadFeatureFlags()) return null;
    final payload = await analytics.getFeatureFlagPayload(SuperwallGate.enabledFlag);
    return AnalyticsManager.settledIdentity.value == uid ? payload : null;
  }

  /// Only a single, unambiguous offer per placement is exposed to the editor.
  static SuperwallProduct? forPlacement(Object? payload, String placement) {
    if (payload case {'ios_custom_products': Map products}) {
      SuperwallProduct? found;
      for (final entry in products.entries) {
        final id = entry.key;
        if (id is! String || id.isEmpty || SuperwallPurchases.intervalOf(id) != null) continue;
        if (entry.value
            case {
              'placement': String screen,
              'paywall': String identifier,
              'experiment': int experiment,
              'variant': int variant,
              'price_id': String priceId,
              'interval': String interval,
              'currency': 'usd',
              'amount_minor': int amount,
              'trial_days': int days,
            }) {
          if (screen != placement) continue;
          if (found != null ||
              identifier.isEmpty ||
              experiment <= 0 ||
              variant <= 0 ||
              priceId.isEmpty ||
              (interval != 'month' && interval != 'year') ||
              amount <= 0 ||
              days < 1 ||
              days > 30) {
            return null;
          }
          found = (
            id: id,
            paywall: identifier,
            experiment: experiment,
            variant: variant,
            priceId: priceId,
            interval: interval,
            currency: 'usd',
            amountMinor: amount,
            trialDays: days
          );
        }
      }
      return found;
    }
    return null;
  }
}
