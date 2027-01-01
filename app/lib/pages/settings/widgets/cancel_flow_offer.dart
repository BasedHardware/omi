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

  /// The longer-trial test (`product/experiments/cancel-trial-extension.md`), with arm names of its own on the
  /// wire so a build without its screen stays out of it.
  static const extensionFlagKey = 'cancel-trial-extension';

  /// The rule and arm this answer puts the reader in; null when it is not in a test this build knows.
  static (String, String)? assignment(wire.GeneratedCancelFlowOfferResponse response) => switch (response.arm) {
        'offer' || 'control' => (flagKey, response.arm!),
        'extend_offer' => (extensionFlagKey, 'offer'),
        'extend_control' => (extensionFlagKey, 'control'),
        _ => null,
      };

  /// `$feature_flag_called` once per identity and arm. True when an exposure was sent.
  static bool recordExposure(String arm, {String key = flagKey}) =>
      (debugRecordExposure ?? AnalyticsManager().recordFeatureFlagExposure)(key, arm);

  /// Test seam: replaces the analytics exposure.
  @visibleForTesting
  static bool Function(String key, String variant)? debugRecordExposure;
}

/// What the offer arm shows; built only from a complete server answer, never guessed.
@immutable
class CancelFlowTestOffer {
  const CancelFlowTestOffer._({
    required this.kind,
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
  static const trialTo30 = 'trial_to_30';
  static const trialTo45 = 'trial_to_45';

  final String kind;
  final String group;
  final int? extensionDays;
  final DateTime? trialEnd;
  final int? firstYearAmount;
  final int? monthlyAmount;
  final int? renewalAmount;
  final DateTime? chargeDate;
  final String currency;

  bool get isTrialExtension => kind == trialExtension;

  /// Has its own screen after Cancel Subscription ([CancelTrialOfferBody]) and never changes the last step.
  bool get isLongerTrial => kind == trialTo30 || kind == trialTo45;

  /// Null unless the answer is the offer arm with every term its screen states.
  static CancelFlowTestOffer? fromWire(wire.GeneratedCancelFlowOfferResponse response) {
    final longer = response.arm == 'extend_offer';
    if (response.arm != 'offer' && !longer) return null;
    DateTime? at(int? seconds) => seconds == null ? null : DateTime.fromMillisecondsSinceEpoch(seconds * 1000);
    final kind = response.offer;
    final group = response.group ?? '';
    if (longer) {
      final end = at(response.trialEnd);
      final renewal = response.renewalAmount;
      if ((kind != trialTo30 && kind != trialTo45) || end == null || renewal == null || renewal <= 0) return null;
      if (group != 'monthly_trial' && group != 'yearly_trial') return null;
      return CancelFlowTestOffer._(
        kind: kind!,
        group: group,
        trialEnd: end,
        renewalAmount: renewal,
        currency: response.currency ?? 'usd',
      );
    }
    if (kind == trialExtension) {
      final days = response.extensionDays;
      final end = at(response.trialEnd);
      if (days == null || days <= 0 || end == null) return null;
      return CancelFlowTestOffer._(kind: kind!, group: group, extensionDays: days, trialEnd: end);
    }
    if (kind == firstYear || kind == switchToYearly) {
      final first = response.firstYearAmount;
      final monthly = response.monthlyEquivalentAmount;
      final renewal = response.renewalAmount;
      final charge = at(response.chargeDate);
      if (first == null || monthly == null || renewal == null || charge == null || first <= 0 || monthly <= 0) {
        return null;
      }
      return CancelFlowTestOffer._(
        kind: kind!,
        group: group,
        firstYearAmount: first,
        monthlyAmount: monthly,
        renewalAmount: renewal,
        chargeDate: charge,
        currency: response.currency ?? 'usd',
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
    if (isTrialExtension || isLongerTrial) return true;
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
    return isTrialExtension || isLongerTrial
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

/// The longer trial's own step: the days it gives, what stays the same, and the reminder. Its price terms are
/// [CancelTrialOfferPrice], pinned above the button that takes it.
class CancelTrialOfferBody extends StatelessWidget {
  const CancelTrialOfferBody({super.key, required this.offer});

  final CancelFlowTestOffer offer;

  static String title(BuildContext context, CancelFlowTestOffer offer) =>
      offer.kind == CancelFlowTestOffer.trialTo30 ? context.l10n.cancelTrialTitle30 : context.l10n.cancelTrialTitle45;

  static String subtitle(BuildContext context, CancelFlowTestOffer offer) =>
      offer.kind == CancelFlowTestOffer.trialTo30 ? context.l10n.cancelTrialSub30 : context.l10n.cancelTrialSub45;

  static String acceptLabel(BuildContext context, CancelFlowTestOffer offer) =>
      offer.kind == CancelFlowTestOffer.trialTo30 ? context.l10n.cancelTrialAccept30 : context.l10n.cancelTrialAccept45;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final to30 = offer.kind == CancelFlowTestOffer.trialTo30;
    return CancelOfferCard(
      previous: to30 ? l10n.cancelTrialWas7 : l10n.cancelTrialWas30,
      headline: to30 ? l10n.cancelTrialFree30 : l10n.cancelTrialFree45,
      unit: l10n.cancelTrialUnit,
      todayBody: l10n.cancelTrialTodayBody,
      icon: FontAwesomeIcons.bell,
      fact: l10n.cancelTrialReminder,
      factBody: l10n.cancelTrialReminderBody,
    );
  }
}

/// The fourth step's offer and two facts. Price terms stay next to the action.
class CancelOfferCard extends StatelessWidget {
  const CancelOfferCard({
    super.key,
    required this.previous,
    required this.headline,
    required this.unit,
    required this.todayBody,
    required this.icon,
    required this.fact,
    required this.factBody,
    this.gradient,
  });

  final String? previous;
  final String headline, unit, todayBody, fact, factBody;
  final FaIconData icon;
  final Gradient? gradient;

  static const _banner = OmiFresh.blue;
  static const _onBanner = Colors.white;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xl),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.xl),
            decoration: BoxDecoration(color: _banner, gradient: gradient, borderRadius: OmiRadius.lgAll),
            child: Column(
              children: [
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.sm, vertical: OmiSpacing.xxs),
                  decoration: const BoxDecoration(color: _onBanner, borderRadius: OmiRadius.pillAll),
                  child: Text(
                    l10n.cancelTrialBadge,
                    textAlign: TextAlign.center,
                    style: OmiType.footnote.copyWith(color: _banner, fontWeight: FontWeight.w700),
                  ),
                ),
                const SizedBox(height: OmiSpacing.md),
                if (previous case final value?)
                  Text(
                    value,
                    style: OmiType.title3.copyWith(
                      color: _onBanner,
                      decoration: TextDecoration.lineThrough,
                      decorationColor: _onBanner,
                    ),
                  ),
                // Already display-sized: it fits the card's width instead of growing with the text size.
                MediaQuery.withNoTextScaling(
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      headline,
                      textAlign: TextAlign.center,
                      style: OmiType.title1.copyWith(
                        color: _onBanner,
                        fontSize: 64, // omi-ux-allow: font-size-literal -- the offer's one display number
                        height: 1.1,
                        fontWeight: FontWeight.w800,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: OmiSpacing.xs),
                Text(
                  unit,
                  textAlign: TextAlign.center,
                  style: OmiType.headline.copyWith(color: _onBanner),
                ),
              ],
            ),
          ),
          const SizedBox(height: OmiSpacing.sm),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.xs),
            decoration: BoxDecoration(
              color: OmiColors.surface1,
              borderRadius: OmiRadius.mdAll,
              border: Border.all(color: OmiColors.border),
            ),
            child: Column(
              children: [
                _fact(FontAwesomeIcons.gift, l10n.cancelTrialToday, todayBody),
                _fact(icon, fact, factBody),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _fact(FaIconData icon, String title, String body) => Padding(
        padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
        child: Row(
          children: [
            SizedBox(
              width: 24,
              child: Center(child: ExcludeSemantics(child: FaIcon(icon, size: 16, color: OmiColors.textSecondary))),
            ),
            const SizedBox(width: OmiSpacing.sm),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title,
                      style: OmiType.subhead.copyWith(color: OmiColors.textPrimary, fontWeight: FontWeight.w600)),
                  Text(body, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                ],
              ),
            ),
          ],
        ),
      );
}

/// The full price after the longer trial and the date it is charged, in readable text before the button.
class CancelTrialOfferPrice extends StatelessWidget {
  const CancelTrialOfferPrice({super.key, required this.offer});

  final CancelFlowTestOffer offer;

  @override
  Widget build(BuildContext context) {
    final date = OmiDateFormat.of(context).date(offer.trialEnd!);
    // No checkout follows this screen, so the dollar sign goes without the country prefix.
    final price = offer._money(offer.renewalAmount!).replaceFirst('US\$', '\$');
    return Text(
      offer.group == 'yearly_trial'
          ? context.l10n.cancelTrialTermsYear(date, price)
          : context.l10n.cancelTrialTermsMonth(date, price),
      textAlign: TextAlign.center,
      style: OmiType.subhead.copyWith(color: OmiColors.textPrimary),
    );
  }
}
