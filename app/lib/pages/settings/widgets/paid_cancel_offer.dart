import 'package:flutter/material.dart';

import 'package:font_awesome_flutter/font_awesome_flutter.dart';

import 'package:omi/pages/settings/widgets/cancel_flow_offer.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';

/// A local v3 preview. Nothing in the production entry point requests a paid offer.
/// The accept callback must revalidate this same quote before applying the discount.
class PaidCancelOffer {
  const PaidCancelOffer._(this.yearly, this.amount, this.regular, this.due, this.renews, this.accept);

  final bool yearly;
  final int amount, regular;
  final DateTime due, renews;
  final Future<bool> Function() accept;

  static PaidCancelOffer? parse(Map<String, dynamic> quote, Future<bool> Function(String) apply) {
    if (quote
        case {
          'quoteId': String id,
          'plan': String plan,
          'amount': int amount,
          'regular': int regular,
          'currency': 'usd',
          'due': int due,
          'renews': int renews,
          'today': 0,
        }) {
      if (id.trim().isEmpty || due <= DateTime.now().millisecondsSinceEpoch ~/ 1000 || renews <= due) {
        return null;
      }
      // Prices and dates come from the invoice. Reject a different discount or billing interval
      // instead of displaying the wrong one-period promise. Stripe periods are in UTC.
      final seconds = renews - due;
      const day = Duration.secondsPerDay;
      final valid = switch (plan) {
        'month' => amount == 100 && regular > amount && seconds >= 28 * day && seconds <= 31 * day,
        'year' => amount > 0 && regular ~/ 2 == amount && seconds >= 365 * day && seconds <= 366 * day,
        _ => false,
      };
      if (!valid || renews > DateTime.utc(10000).millisecondsSinceEpoch ~/ 1000) return null;
      final start = DateTime.fromMillisecondsSinceEpoch(due * 1000);
      return PaidCancelOffer._(
          plan == 'year',
          amount,
          regular,
          start,
          DateTime.fromMillisecondsSinceEpoch(renews * 1000),
          () async => start.isAfter(DateTime.now()) && await apply(id));
    }
    return null;
  }

  String _usd(int cents) =>
      formatBillingPrice(cents, 'usd').replaceFirst('US\$', '\$').replaceFirst(RegExp(r'\.00$'), '');
  String get price => _usd(amount);
  String get full => _usd(regular);

  // English v3 copy for the local prototype only.
  String get title => yearly ? 'Half of next year is on us' : 'Your next month for $price';
  String get label => yearly ? 'Claim 6 Months Free' : 'Claim My $price Month';

  String terms(BuildContext context) {
    final dates = OmiDateFormat.of(context);
    final first = yearly ? '$price for the year' : price;
    final unit = yearly ? 'year' : 'month';
    return '$first on ${dates.date(due)}, then $full/$unit from ${dates.date(renews)}. Cancel anytime.';
  }

  Widget card(BuildContext context) {
    final date = OmiDateFormat.of(context).date(due);
    return CancelOfferCard(
      previous: full,
      headline: yearly ? '6 months' : price,
      unit: yearly ? 'free on your next year' : 'for a full month of Omi Pro',
      todayBody: yearly ? "You're covered until $date." : 'Your $price month starts $date.',
      icon: FontAwesomeIcons.tag,
      fact: 'Everything stays unlocked',
      factBody: 'Keep all of Omi Pro.',
      gradient: LinearGradient(
        begin: Alignment.topLeft,
        end: Alignment.bottomRight,
        colors: [OmiColors.categorical.first, OmiFresh.blue],
      ),
    );
  }
}
