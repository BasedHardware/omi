import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The cancel-flow test (`product/experiments/cancel-flow-offer.md`): trial cancellers and yearly payers get an
/// offer by the reason they chose, or today's screen (control). The server enrolls and assigns the arm
/// (`backend/utils/cancel_flow_offer.py`); the app shows that arm and records the exposure.
abstract final class CancelFlowOfferExperiment {
  /// The Omi flag store rule and the exposure's flag name.
  static const flagKey = 'cancel-flow-offer';

  /// `$feature_flag_called` once per identity and arm. True when an exposure was sent.
  static bool recordExposure(String arm) =>
      (debugRecordExposure ?? AnalyticsManager().recordFeatureFlagExposure)(flagKey, arm);

  /// Test seam: replaces the analytics exposure.
  @visibleForTesting
  static bool Function(String key, String variant)? debugRecordExposure;
}

/// What the offer arm shows; built only from a complete server answer, never guessed.
@immutable
class CancelFlowTestOffer {
  const CancelFlowTestOffer._({
    required this.kind,
    required this.quoteId,
    required this.group,
    this.extensionDays,
    this.trialEnd,
    this.firstYearAmount,
    this.monthlyAmount,
    this.renewalAmount,
    this.chargeDate,
    this.currency = 'usd',
  });

  static const trialExtension = 'trial_extension';
  static const firstYear = 'first_year_199';
  static const switchToYearly = 'yearly_first_year_199';

  final String kind;
  final String quoteId;
  final String group;
  final int? extensionDays;
  final DateTime? trialEnd;
  final int? firstYearAmount;
  final int? monthlyAmount;
  final int? renewalAmount;
  final DateTime? chargeDate;
  final String currency;

  bool get isTrialExtension => kind == trialExtension;

  /// Null unless the answer is the offer arm with every term its screen states.
  static CancelFlowTestOffer? fromWire(wire.GeneratedCancelFlowOfferResponse response) {
    final quote = response.quoteId;
    if (response.arm != 'offer' || quote == null || quote.isEmpty) return null;
    DateTime? at(int? seconds) => seconds == null ? null : DateTime.fromMillisecondsSinceEpoch(seconds * 1000);
    final kind = response.offer;
    final group = response.group;
    if (group == null) return null;
    if (kind == trialExtension) {
      final days = response.extensionDays;
      final end = at(response.trialEnd);
      if ((group != 'monthly_trial' && group != 'yearly_trial') || days == null || days <= 0 || end == null)
        return null;
      return CancelFlowTestOffer._(kind: kind!, quoteId: quote, group: group, extensionDays: days, trialEnd: end);
    }
    if (kind == firstYear || kind == switchToYearly) {
      final first = response.firstYearAmount;
      final monthly = response.monthlyEquivalentAmount;
      final renewal = response.renewalAmount;
      final charge = at(response.chargeDate);
      if (response.currency != 'usd' ||
          (kind == switchToYearly ? group != 'monthly_trial' : group != 'yearly_trial' && group != 'paid_yearly') ||
          first == null ||
          monthly == null ||
          renewal == null ||
          charge == null ||
          first <= 0 ||
          monthly <= 0 ||
          renewal <= 0) {
        return null;
      }
      return CancelFlowTestOffer._(
        kind: kind!,
        quoteId: quote,
        group: group,
        firstYearAmount: first,
        monthlyAmount: monthly,
        renewalAmount: renewal,
        chargeDate: charge,
        currency: response.currency!,
      );
    }
    return null;
  }

  String _money(int amount) => formatBillingPrice(amount, currency);

  /// The primary button: take the offer.
  String acceptLabel(BuildContext context) => isTrialExtension
      ? context.l10n.cancelOfferMoreDaysAccept(extensionDays!)
      : context.l10n.cancelOfferStayPerMonth(_money(monthlyAmount!));

  /// Asks before a yearly offer is applied. App Review 3.1.2: on the screen that confirms the purchase the
  /// amount billed is the most prominent price (the title), and the per-month figure is secondary. More free
  /// days cost nothing and need no question.
  Future<bool> confirm(BuildContext context) async {
    if (isTrialExtension) return true;
    final l10n = context.l10n;
    final perMonth = _money(monthlyAmount!);
    final renewal = _money(renewalAmount!);
    return showOmiConfirm(
      context,
      title: l10n.cancelOfferConfirmTitle(_money(firstYearAmount!), OmiDateFormat.of(context).date(chargeDate!)),
      message: kind == switchToYearly
          ? l10n.cancelOfferConfirmSwitchBody(perMonth, renewal)
          : l10n.cancelOfferConfirmBody(perMonth, renewal),
      confirmLabel: kind == switchToYearly ? l10n.yearlySwitchTitle : l10n.cancelOfferConfirmKeep,
    );
  }

  /// The confirmation after it applied.
  String appliedMessage(BuildContext context) {
    final date = OmiDateFormat.of(context);
    return isTrialExtension
        ? context.l10n.cancelOfferMoreDaysApplied(date.date(trialEnd!))
        : context.l10n.cancelOfferBilledApplied(_money(firstYearAmount!), date.date(chargeDate!));
  }
}

/// The offer's terms, pinned right above the button that takes them. A yearly offer leads with the price a month,
/// and says right under it, in normal text, that it is billed once a year, how much, when, what it renews at, and
/// that nothing is charged today. [CancelFlowTestOffer.confirm] then leads with the amount billed.
class CancelFlowOfferTerms extends StatelessWidget {
  const CancelFlowOfferTerms({super.key, required this.offer});

  final CancelFlowTestOffer offer;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final date = OmiDateFormat.of(context);
    if (offer.isTrialExtension) {
      return _row(
        FontAwesomeIcons.gift,
        Text(
          l10n.cancelOfferMoreDaysBody(offer.extensionDays!, date.date(offer.trialEnd!)),
          style: OmiType.subhead.copyWith(color: OmiColors.textPrimary),
        ),
      );
    }
    final perMonth = offer._money(offer.monthlyAmount!);
    final headline = offer.group == 'paid_yearly'
        ? l10n.cancelOfferPerMonthNextYear(perMonth)
        : l10n.cancelOfferPerMonthFirstYear(perMonth);
    final amount = offer._money(offer.firstYearAmount!);
    final renewal = offer._money(offer.renewalAmount!);
    final when = date.date(offer.chargeDate!);
    final billed = offer.kind == CancelFlowTestOffer.switchToYearly
        ? l10n.cancelOfferSwitchToYearly(amount, when, renewal)
        : l10n.cancelOfferBilledYearly(amount, when, renewal);
    return _row(
      FontAwesomeIcons.tag,
      Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(headline, style: OmiType.headline.copyWith(color: OmiColors.textPrimary)),
          const SizedBox(height: OmiSpacing.xxs),
          Text(billed, style: OmiType.subhead.copyWith(color: OmiColors.textPrimary)),
        ],
      ),
    );
  }

  Widget _row(FaIconData icon, Widget text) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: OmiSpacing.xxs),
          child: ExcludeSemantics(child: FaIcon(icon, size: 14, color: OmiColors.textSecondary)),
        ),
        const SizedBox(width: OmiSpacing.sm),
        Expanded(child: text),
      ],
    );
  }
}
