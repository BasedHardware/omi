import 'dart:async';

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:provider/provider.dart';

import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// The one-time new-owner price for the first year of Omi Pro (`backend/utils/new_owner_offer.py`).
/// Offered once after a free reader closes the trial page without buying: the page finishes closing,
/// then this sheet rises over the screen they returned to. It reads like the 30-day trial downsell
/// ([TrialUpsellSheet]) whose slot it takes in onboarding: same sheet, title, terms, price line,
/// Claim and No thanks.
abstract final class NewOwnerCloseOffer {
  /// Long enough for the trial page's exit transition to finish.
  static const closeTransition = Duration(milliseconds: 350);

  /// True when the first year was bought, false when the sheet was declined or checkout was left,
  /// null when nothing was shown (no offer from the server, the window could not be opened, or the
  /// build does not sell through Stripe). The seams replace the server and checkout in tests.
  static Future<bool?> showAfterClose(
    BuildContext context, {
    required String source,
    NewOwnerOffer? offer,
    Future<NewOwnerOffer?> Function()? start,
    Future<PaywallCheckoutOutcome> Function(BuildContext context, NewOwnerOffer offer)? checkout,
    DateTime Function()? now,
  }) async {
    if (!context.mounted) return null;
    final usage = context.read<UsageProvider>();
    if (offer == null && !usage.mayOfferNewOwnerPrice) return null;
    NewOwnerOffer? known = offer ?? usage.newOwnerOffer;
    if (known == null) {
      try {
        known = await usage.loadNewOwnerOffer().timeout(const Duration(seconds: 2));
      } catch (_) {
        known = null;
      }
    }
    if (known == null || !known.canStart || !context.mounted) return null;
    await Future<void>.delayed(closeTransition);
    if (!context.mounted) return null;
    NewOwnerOffer? started;
    try {
      started = await (start ?? usage.startNewOwnerOffer)().timeout(const Duration(seconds: 4));
    } catch (_) {
      started = null;
    }
    if (!context.mounted || started == null || !started.isOpenAt((now ?? clock.now)())) return null;
    return present(context, started, source: source, checkout: checkout);
  }

  /// The sheet for an open offer, then its checkout on Claim: true when bought, false otherwise.
  static Future<bool> present(
    BuildContext context,
    NewOwnerOffer offer, {
    required String source,
    Future<PaywallCheckoutOutcome> Function(BuildContext context, NewOwnerOffer offer)? checkout,
  }) async {
    var redeemed = false;
    final claimed = await showOmiSheet<bool>(
      context: context,
      showCloseButton: false,
      builder: (_) => NewOwnerOfferSheet(offer: offer, onCodeRedeemed: () => redeemed = true),
    );
    // A Pro code redeemed from the sheet: the reader is Pro now, as after a purchase, with no checkout.
    if (redeemed) return true;
    if (claimed != true || !context.mounted) return false;
    final outcome = await (checkout?.call(context, offer) ?? startCheckout(context, offer, source: source));
    return outcome == PaywallCheckoutOutcome.purchased;
  }

  /// The yearly checkout at this offer's price (the server applies the coupon only while the window is open).
  static Future<PaywallCheckoutOutcome> startCheckout(BuildContext context, NewOwnerOffer offer,
          {required String source}) =>
      PaywallCheckout.start(
        context,
        priceId: offer.priceId!,
        plan: 'unlimited_v2',
        interval: 'year',
        source: source,
        currency: offer.currency,
        promotionCode: offer.promotionCode,
      );
}

/// "Before you go": one headline, the price on its own card with the date it ends, one button, and the
/// charge and renewal terms beside it (App Store 3.1.2). Built from the app theme (surfaces, type
/// scale, pill button), so it follows light and dark like every other sheet.
class NewOwnerOfferSheet extends StatelessWidget {
  const NewOwnerOfferSheet(
      {super.key, required this.offer, this.claimEnabled = true, this.claimPending = false, this.onCodeRedeemed});

  final NewOwnerOffer offer;
  final bool claimEnabled;
  final bool claimPending;

  /// Set: a reader who can redeem a Pro code from an Omi order (SCA-9589) gets the code entry under
  /// No thanks, and a redeemed code calls this, then closes the sheet with true. Unset (a decline-moment
  /// arm, whose page has its own code entry): no code entry.
  final VoidCallback? onCodeRedeemed;

  /// "US$199.00" reads as "US$199" on the card when it has no cents; the terms keep the exact amount.
  static String _whole(int amountMinor, String currency) {
    final formatted = formatBillingPrice(amountMinor, currency);
    return amountMinor % 100 == 0 ? formatted.replaceFirst(RegExp(r'[.,]00(?!\d)'), '') : formatted;
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final currency = offer.currency!;
    final exact = formatBillingPrice(offer.offerAmountMinor!, currency);
    final regular = formatBillingPrice(offer.regularAmountMinor!, currency);
    // The date never breaks across lines ("Nov" / "23").
    final codeEntry =
        onCodeRedeemed != null && context.select<UsageProvider?, bool>((usage) => usage?.canRedeemPrepaidCode ?? false);
    final until = OmiDateFormat.of(context).monthDay(offer.expiresAt!.toLocal()).replaceAll(' ', '\u00A0');
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.lg, OmiSpacing.xs, OmiSpacing.lg, OmiSpacing.md),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(l10n.newOwnerOfferTitle,
              key: const Key('new_owner_offer_title'), style: OmiType.title2, textAlign: TextAlign.center),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            l10n.newOwnerOfferSubtitle,
            style: OmiType.body.copyWith(color: OmiColors.textSecondary),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.lg),
          Container(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 20, OmiSpacing.md, OmiSpacing.md),
            decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.xlAll),
            child: Column(
              children: [
                Text.rich(
                  TextSpan(children: [
                    TextSpan(text: _whole(offer.offerAmountMinor!, currency), style: OmiType.largeTitle),
                    TextSpan(
                      text: ' ${l10n.newOwnerOfferPeriod}',
                      style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
                    ),
                  ]),
                  key: const Key('new_owner_offer_price'),
                  textAlign: TextAlign.center,
                ),
                const SizedBox(height: OmiSpacing.xxs),
                Text(
                  l10n.newOwnerOfferThen(regular),
                  style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                  textAlign: TextAlign.center,
                ),
                const SizedBox(height: OmiSpacing.md),
                Divider(height: 1, thickness: 1, color: OmiColors.border),
                const SizedBox(height: OmiSpacing.sm),
                Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(Icons.schedule_rounded, size: 16, color: OmiColors.textPrimary),
                    const SizedBox(width: 6),
                    Flexible(
                      child: Text(
                        l10n.newOwnerOfferEnds(until),
                        key: const Key('new_owner_offer_until'),
                        style: OmiType.footnote.copyWith(color: OmiColors.textPrimary, fontWeight: FontWeight.w600),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
          const SizedBox(height: OmiSpacing.lg),
          OmiButton(
            key: const Key('new_owner_offer_accept'),
            label: l10n.newOwnerOfferCta,
            isLoading: claimPending,
            onPressed: claimEnabled ? () => Navigator.of(context).pop(true) : null,
            expand: true,
            pill: true,
            maxLines: null,
            labelStyle: OmiType.headline,
          ),
          const SizedBox(height: OmiSpacing.sm),
          Text(
            l10n.newOwnerOfferFinePrint(exact, regular),
            key: const Key('new_owner_offer_terms'),
            style: OmiType.caption.copyWith(color: OmiColors.textTertiary, height: 1.35),
            textAlign: TextAlign.center,
          ),
          const SizedBox(height: OmiSpacing.xxs),
          OmiButton.tertiary(
            key: const Key('new_owner_offer_decline'),
            label: l10n.noThanks,
            expand: true,
            maxLines: null,
            onPressed: () => Navigator.of(context).pop(false),
          ),
          if (codeEntry)
            PrepaidCodeEntry(
              center: true,
              style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
              onRedeemed: () {
                if (!context.mounted) return;
                onCodeRedeemed!();
                Navigator.of(context).pop(true);
              },
            ),
        ],
      ),
    );
  }
}
