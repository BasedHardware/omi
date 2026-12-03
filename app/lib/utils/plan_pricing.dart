import 'package:collection/collection.dart';
import 'package:omi/utils/billing_price.dart';

/// Render the exact catalog amount. Never trust legacy server-formatted copy.
String planBillingTotal(Map<String, dynamic> plan) =>
    formatBillingPrice((plan['unit_amount'] as num).toInt(), plan['currency'] as String? ?? 'usd');

/// Months saved by a tier's annual price, derived from the tier's own prices.
///
/// Discounts differ per tier — legacy Neo saves 2 months while Plus and
/// Unlimited save 3 — so this must never be hardcoded. [plans] is the raw
/// available-plans payload for a single tier, containing its `month` and `year`
/// entries with a Stripe `unit_amount`.
///
/// Returns the count rather than a label so the caller localizes it; null when
/// either price is missing or the annual plan isn't actually cheaper, so the
/// caller simply renders no badge.
int? annualMonthsFree(List<Map<String, dynamic>> plans) => _annualMonthsFree(plans);

/// Whole-percent discount of a tier's annual price vs paying monthly for a year.
///
/// Plus/Unlimited bill 9 of 12 months → 25%; legacy Neo → ~17%. Null when the
/// prices aren't usable or annual isn't cheaper.
int? annualDiscountPercent(List<Map<String, dynamic>> plans) {
  final prices = _monthlyAndYearly(plans);
  if (prices == null) return null;
  final (monthlyAmount, yearlyAmount) = prices;

  final percent = ((1 - (yearlyAmount / (monthlyAmount * 12))) * 100).round();
  return percent <= 0 ? null : percent;
}

/// Largest annual discount across tiers, for the shared yearly-billing toggle.
///
/// Tiers discount differently (Neo ~17%, Plus/Unlimited 25%), so the one shared
/// badge advertises the best available rather than a stale hardcoded number.
int? bestAnnualDiscountPercent(Iterable<List<Map<String, dynamic>>> tiers) {
  final percents = tiers.map(annualDiscountPercent).nonNulls;
  return percents.isEmpty ? null : percents.reduce((a, b) => a > b ? a : b);
}

/// Resolve the price for the exact selected tier and billing period.
///
/// Older single-tier catalogs have no tier selection, so matching by interval
/// remains valid there. A multi-tier catalog must never fall back to another
/// tier: that could send a Plus price to checkout after the user chose Unlimited.
Map<String, dynamic>? planForCheckout(
  List<Map<String, dynamic>> plans, {
  required String interval,
  String? selectedTierId,
}) {
  if (selectedTierId == null && plans.map((plan) => plan['plan_id']).toSet().length > 1) return null;
  return plans.firstWhereOrNull(
    (plan) => plan['interval'] == interval && (selectedTierId == null || plan['plan_id'] == selectedTierId),
  );
}

int? _annualMonthsFree(List<Map<String, dynamic>> plans) {
  final prices = _monthlyAndYearly(plans);
  if (prices == null) return null;
  final (monthlyAmount, yearlyAmount) = prices;

  final monthsFree = (12 - (yearlyAmount / monthlyAmount)).round();
  return monthsFree <= 0 ? null : monthsFree;
}

(double, double)? _monthlyAndYearly(List<Map<String, dynamic>> plans) {
  final monthly = plans.firstWhereOrNull((p) => p['interval'] == 'month');
  final yearly = plans.firstWhereOrNull((p) => p['interval'] == 'year');
  if ((monthly?['currency'] ?? 'usd') != (yearly?['currency'] ?? 'usd')) return null;
  final monthlyAmount = (monthly?['unit_amount'] as num?)?.toDouble();
  final yearlyAmount = (yearly?['unit_amount'] as num?)?.toDouble();
  if (monthlyAmount == null || yearlyAmount == null || monthlyAmount <= 0) return null;
  return (monthlyAmount, yearlyAmount);
}

/// Whether the mobile plans sheet should show Continue / Upgrade.
///
/// Locked (.github/agent-docs/plan-catalog.md) — do not restore `!isOnAnnualPlan`:
/// that hid Continue for every annual subscriber and blocked Plus → Unlimited.
/// Hide only when the user is already on the selected tier's annual price.
/// Desktop-entitled plans are manage-only on this sheet: same-tier
/// monthly→annual is still a management action, and switching onto Omi Pro
/// (`unlimited_v2`, which also grants desktop) is allowed; any other tier is not.
bool shouldShowPlanContinueButton({
  required bool isOnAnnualPlan,
  required bool hasScheduledUpgrade,
  required bool isCancelled,
  required bool plansLoaded,
  required String? selectedPriceId,
  String? selectedTierId,
  String? currentTierId,
  bool currentGrantsDesktop = false,
  bool selectedPriceIsCurrent = false,
}) {
  if (!plansLoaded ||
      selectedPriceId == null ||
      selectedPriceId.isEmpty ||
      isCancelled ||
      hasScheduledUpgrade ||
      selectedPriceIsCurrent) {
    return false;
  }
  if (currentGrantsDesktop &&
      selectedTierId != null &&
      currentTierId != null &&
      selectedTierId != currentTierId &&
      selectedTierId != 'unlimited_v2') {
    return false;
  }
  if (isOnAnnualPlan && (selectedTierId == null || selectedTierId == currentTierId)) return false;
  return true;
}
