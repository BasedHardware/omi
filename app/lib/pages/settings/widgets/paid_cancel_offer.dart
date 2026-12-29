// Shared paid renewal step for both cancellation entry points.
// Show only terms from a current Stripe preview and never delay cancellation to load them.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/settings/widgets/cancel_flow_offer.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

typedef LoadPaidOffer = Future<wire.GeneratedPaidRenewalOfferResponse?> Function();
typedef AcceptPaidOffer = Future<bool> Function(String quoteId);

/// One optional read per flow, started while the reader chooses a reason. Only step three
/// consumes it. Leaving earlier never counts as an exposure and cancelling never awaits it.
class PaidOfferLookup {
  PaidOfferLookup(Subscription? sub, LoadPaidOffer? load)
      : _subscriptionId = sub?.stripeSubscriptionId,
        _response = PaidCancelOffer.eligible(sub) ? _read(load) : null;

  static const timeout = Duration(seconds: 5);
  final String? _subscriptionId;
  final Future<wire.GeneratedPaidRenewalOfferResponse?>? _response;

  static Future<wire.GeneratedPaidRenewalOfferResponse?> _read(LoadPaidOffer? load) async {
    try {
      return await (load ?? payment_api.getPaidRenewalOffer)().timeout(timeout);
    } catch (error) {
      recordFallback(ApiFallbackEvent(
        reason: error is TimeoutException ? ApiFallbackReason.timeout : ApiFallbackReason.error,
        outcome: ApiFallbackOutcome.recovered,
      ));
      return null;
    }
  }

  /// [current] returns null for an abandoned or superseded step.
  Future<PaidCancelOffer?> resolve(Subscription? Function() current) async {
    final response = await _response;
    if (response == null || response.experiment != PaidCancelOffer.flagKey || response.arm == null) return null;
    final sub = current();
    if (!PaidCancelOffer.eligible(sub) || sub!.stripeSubscriptionId != _subscriptionId) return null;
    if (response.arm == 'control' &&
        (response.plan == 'year' || response.plan == 'month') &&
        response.quoteId == null) {
      CancelFlowOfferExperiment.recordExposure('control', key: PaidCancelOffer.flagKey);
      return null;
    }
    final offer = PaidCancelOffer.fromWire(response, subscriptionId: _subscriptionId);
    if (offer == null || !offer.matches(sub)) {
      recordFallback(
          const ApiFallbackEvent(reason: ApiFallbackReason.partialDecode, outcome: ApiFallbackOutcome.recovered));
      return null;
    }
    CancelFlowOfferExperiment.recordExposure('offer', key: PaidCancelOffer.flagKey);
    return offer;
  }
}

/// One discounted renewal. Only the server decides the arm, quote and two invoice dates.
@immutable
class PaidCancelOffer {
  const PaidCancelOffer._(
      this._id, this._subscriptionId, this.yearly, this.amount, this.regular, this.due, this.renews);

  static const flagKey = 'cancel-paid-renewal';

  final String _id;
  final String? _subscriptionId;
  final bool yearly;
  final int amount, regular;
  final DateTime due, renews;

  static bool eligible(Subscription? sub) {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    return sub != null &&
        sub.status == SubscriptionStatus.active &&
        sub.plan == PlanType.unlimitedV2 &&
        !sub.prepaid &&
        !sub.cancelAtPeriodEnd &&
        (sub.provider == null || sub.provider == 'stripe') &&
        (sub.stripeSubscriptionId?.startsWith('sub_') ?? false) &&
        (sub.trialEnd ?? 0) <= now &&
        (sub.currentPeriodEnd ?? 0) > now;
  }

  bool matches(Subscription? sub) =>
      eligible(sub) &&
      sub!.stripeSubscriptionId == _subscriptionId &&
      sub.currentPeriodEnd == due.millisecondsSinceEpoch ~/ 1000;

  static PaidCancelOffer? fromWire(wire.GeneratedPaidRenewalOfferResponse quote, {String? subscriptionId}) {
    final id = quote.quoteId;
    final amount = quote.amount;
    final regular = quote.regular;
    final due = quote.due;
    final renews = quote.renews;
    if (quote.experiment != flagKey ||
        quote.arm != 'offer' ||
        quote.currency != 'usd' ||
        quote.today != 0 ||
        id == null ||
        id.trim().isEmpty ||
        id.length > 256 ||
        id != id.trim() ||
        amount == null ||
        regular == null ||
        due == null ||
        renews == null ||
        due <= DateTime.now().millisecondsSinceEpoch ~/ 1000 ||
        renews <= due ||
        renews >= DateTime.utc(10000).millisecondsSinceEpoch ~/ 1000) {
      return null;
    }
    // Stripe supplies the exact odd-cent rounding. Preserve the invoice amount on screen.
    final seconds = renews - due;
    const day = Duration.secondsPerDay;
    final valid = switch (quote.plan) {
      'month' => amount == 100 && regular > amount && seconds >= 28 * day && seconds <= 31 * day,
      'year' => amount > 0 &&
          regular > amount &&
          (2 * amount - regular).abs() <= 1 &&
          seconds >= 365 * day &&
          seconds <= 366 * day,
      _ => false,
    };
    if (!valid) return null;
    return PaidCancelOffer._(id, subscriptionId, quote.plan == 'year', amount, regular,
        DateTime.fromMillisecondsSinceEpoch(due * 1000), DateTime.fromMillisecondsSinceEpoch(renews * 1000));
  }

  String get _kind => yearly ? 'paid_year_half' : 'paid_month_1';

  void shown(String? reason) {
    const TypedEvents().emit(SubscriptionCancelOfferShown(
      arm: SubscriptionCancelOfferShownArm.offer,
      offer: SubscriptionCancelOfferShownOffer.values.firstWhere((o) => o.wireName == _kind),
      reason: SubscriptionCancelOfferShownReason.values.firstWhere((r) => r.wireName == (reason ?? 'none'),
          orElse: () => SubscriptionCancelOfferShownReason.unknown),
    ));
  }

  Future<bool> claim(Subscription? sub, AcceptPaidOffer? accept) async {
    var ok = false;
    try {
      ok = matches(sub) && await (accept ?? payment_api.acceptPaidRenewalOffer)(_id);
      return ok;
    } finally {
      const TypedEvents().emit(SubscriptionCancelOfferAccepted(
        offer: SubscriptionCancelOfferAcceptedOffer.values.firstWhere((o) => o.wireName == _kind),
        outcome: ok ? SubscriptionCancelOfferAcceptedOutcome.applied : SubscriptionCancelOfferAcceptedOutcome.failed,
      ));
    }
  }

  String _usd(int cents) =>
      formatBillingPrice(cents, 'usd').replaceFirst('US\$', '\$').replaceFirst(RegExp(r'\.00$'), '');
  String get price => _usd(amount);
  String get full => _usd(regular);

  String title(BuildContext context) =>
      yearly ? context.l10n.cancelPaidTitleYear : context.l10n.cancelPaidTitleMonth(price);

  String label(BuildContext context) =>
      yearly ? context.l10n.cancelPaidAcceptYear : context.l10n.cancelPaidAcceptMonth(price);

  String terms(BuildContext context) {
    final dates = OmiDateFormat.of(context);
    final terms = yearly ? context.l10n.cancelPaidTermsYear : context.l10n.cancelPaidTermsMonth;
    return terms(price, dates.date(due), full, dates.date(renews));
  }

  Widget card(BuildContext context) {
    final date = OmiDateFormat.of(context).date(due);
    final l10n = context.l10n;
    return CancelOfferCard(
      previous: yearly ? null : full,
      headline: yearly ? l10n.cancelPaidFreeYear : price,
      unit: yearly ? l10n.cancelPaidUnitYear : l10n.cancelPaidUnitMonth,
      todayBody: yearly ? l10n.cancelPaidTodayYear(date) : l10n.cancelPaidTodayMonth(price, date),
      icon: FontAwesomeIcons.tag,
      fact: l10n.cancelPaidFact,
      factBody: l10n.cancelPaidFactBody,
      gradient: LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [OmiColors.categorical.first, OmiFresh.blue],
      ),
    );
  }
}
