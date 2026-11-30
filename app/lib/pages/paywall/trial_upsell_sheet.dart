import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The downsell shown once when the sign-up trial paywall is closed without a purchase: the same
/// Stripe checkout, with a 30-day trial instead of 7. Returns true when a trial was started, false
/// when the sheet was declined, and null when nothing was shown.
abstract final class TrialUpsellSheet {
  static const int trialDays = 30;

  static Future<bool?> show(BuildContext context, {required String source}) async {
    final usage = context.read<UsageProvider>();
    if (!usage.showSubscriptionUI) return null;
    if (usage.subscription?.subscription.plan.isPaid == true) return null;
    if (usage.subscription?.trialEligible != true) return null;
    // Stripe-only 30-day trial: Google Play sells only its own 7-day trial offer.
    if (usage.playBilledPurchaser) return null;
    if (usage.availablePlans == null) await usage.loadAvailablePlans();
    if (!context.mounted) return null;
    final offer = PaywallOffer.fromCatalog(usage.availablePlans);
    final price = offer?.yearly ?? offer?.monthly;
    if (offer == null || price == null) return null;
    PlatformManager.instance.analytics
        .track('Trial Upsell Shown', properties: {'source': source, 'trial_days': trialDays});
    final started = await showOmiSheet<bool>(
      context: context,
      showCloseButton: false,
      builder: (_) => TrialUpsellContent(offer: offer, price: price, source: source),
    );
    if (started != true) {
      PlatformManager.instance.analytics.track('Trial Upsell Declined', properties: {'source': source});
    }
    return started == true;
  }
}

class TrialUpsellContent extends StatefulWidget {
  const TrialUpsellContent({super.key, required this.offer, required this.price, required this.source, this.checkout});

  final PaywallOffer offer;
  final PaywallPrice price;
  final String source;

  /// Hermetic preview/test seam; production uses the shared checkout.
  final Future<PaywallCheckoutOutcome> Function(BuildContext, PaywallPrice, String)? checkout;

  @override
  State<TrialUpsellContent> createState() => TrialUpsellContentState();
}

class TrialUpsellContentState extends State<TrialUpsellContent> {
  bool _busy = false;
  bool _closed = false;

  Future<void> _claim() async {
    if (_busy) return;
    setState(() => _busy = true);
    PlatformManager.instance.analytics.track('Trial Upsell Claimed', properties: {'source': widget.source});
    try {
      final outcome = widget.checkout != null
          ? await widget.checkout!(context, widget.price, widget.offer.tierId)
          : await PaywallCheckout.start(
              context,
              priceId: widget.price.priceId,
              plan: widget.offer.tierId,
              interval: widget.price.interval,
              source: widget.source,
              trialDays: TrialUpsellSheet.trialDays,
            );
      if (!mounted) return;
      if (_closed) return;
      if (outcome == PaywallCheckoutOutcome.purchased || outcome == PaywallCheckoutOutcome.alreadyPaid) {
        _closed = true;
        Navigator.of(context).pop(outcome == PaywallCheckoutOutcome.purchased);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // This Stripe trial is never sold on a Play build: close if Play setup arrives while it is open.
    // Only while this sheet is the top route, so it never pops a route above it.
    if (context.select<UsageProvider, bool>((usage) => usage.buysThroughPlay) &&
        !_closed &&
        ModalRoute.of(context)?.isCurrent == true) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || _closed || ModalRoute.of(context)?.isCurrent != true) return;
        _closed = true;
        Navigator.of(context).pop(false);
      });
    }
    final claimLabel = l10n.trialUpsellClaim(TrialUpsellSheet.trialDays);
    final terms = l10n.trialUpsellRenewalTerms(TrialUpsellSheet.trialDays);
    final priceLine = widget.price.trialLabel(context, TrialUpsellSheet.trialDays);
    // The title and card note scroll at the reader's full text size. The renewal terms, price, Claim
    // and No Thanks stay pinned together on the first screen (Nik, 2026-11-30): at large sizes their
    // text stops growing just where all four still fit, which on small phones is below the system size.
    return LayoutBuilder(builder: (context, constraints) {
      final offerScaler =
          _offerScaler(context, constraints, terms, priceLine, [claimLabel, l10n.pleaseWait], l10n.noThanks);
      return Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Flexible(
            child: SingleChildScrollView(
              key: const Key('trial_upsell_scroll'),
              padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.lg, OmiSpacing.md, OmiSpacing.xs),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Text(l10n.trialUpsellTitle(TrialUpsellSheet.trialDays),
                      style: OmiType.title2, textAlign: TextAlign.center),
                  const SizedBox(height: OmiSpacing.sm),
                  Text(
                    l10n.trialUpsellCardNote,
                    key: const Key('trial_upsell_card_note'),
                    style: OmiType.body.copyWith(color: OmiColors.textPrimary),
                    textAlign: TextAlign.center,
                  ),
                ],
              ),
            ),
          ),
          // Never taller than the sheet: on a screen too small even at 1x the offer scrolls on its own.
          ConstrainedBox(
            constraints: BoxConstraints(maxHeight: math.max(0, constraints.maxHeight - _titleRoom)),
            child: MediaQuery(
              data: MediaQuery.of(context).copyWith(textScaler: offerScaler),
              child: SingleChildScrollView(
                key: const Key('trial_upsell_offer'),
                padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.md),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    // Card and charge terms are purchase information: full-contrast text.
                    Text(terms,
                        key: const Key('trial_upsell_renewal_terms'), style: _termsStyle, textAlign: TextAlign.center),
                    const SizedBox(height: OmiSpacing.sm),
                    Text(priceLine,
                        key: const Key('trial_upsell_price_terms'),
                        style: OmiType.headline,
                        textAlign: TextAlign.center),
                    const SizedBox(height: OmiSpacing.lg),
                    // The onboarding pill at default size; grows and wraps instead of clipping at large text.
                    OmiButton(
                      key: const Key('trial_upsell_claim'),
                      label: _busy ? l10n.pleaseWait : claimLabel,
                      onPressed: _busy ? () {} : () => unawaited(_claim()),
                      expand: true,
                      pill: true,
                      maxLines: null,
                      height: _claimHeight,
                      labelStyle: OmiType.headline,
                    ),
                    const SizedBox(height: OmiSpacing.xs),
                    OmiButton.tertiary(
                      key: const Key('trial_upsell_decline'),
                      label: l10n.noThanks,
                      expand: true,
                      maxLines: null,
                      onPressed: _busy ? null : () => Navigator.of(context).pop(false),
                    ),
                  ],
                ),
              ),
            ),
          ),
        ],
      );
    });
  }

  static const double _claimHeight = 56;
  static const double _declineHeight = 48;

  /// Room kept above the pinned offer so the start of the title still shows and scrolls.
  static const double _titleRoom = 72;

  static TextStyle get _termsStyle => OmiType.body.copyWith(color: OmiColors.textPrimary);

  /// The reader's text scaler, capped at the largest scale (in 0.05 steps, never below 1x) at which
  /// the renewal terms, price line, Claim and No Thanks fit together under [_titleRoom].
  /// Mirrors the pinned column below: same strings, styles, widths and button padding.
  TextScaler _offerScaler(BuildContext context, BoxConstraints constraints, String terms, String priceLine,
      List<String> claimLabels, String declineLabel) {
    final system = MediaQuery.textScalerOf(context);
    final full = system.scale(17) / 17;
    if (full <= 1 || !constraints.hasBoundedHeight) return system;
    final budget = constraints.maxHeight - _titleRoom;
    final width = constraints.maxWidth - 2 * OmiSpacing.md;
    final buttonTextWidth = width - 2 * OmiSpacing.xl;
    final ambient = DefaultTextStyle.of(context).style;
    final direction = Directionality.of(context);
    final locale = Localizations.maybeLocaleOf(context);
    double measure(String text, TextStyle style, double maxWidth, TextScaler scaler) {
      final painter = TextPainter(
        text: TextSpan(text: text, style: ambient.merge(style)),
        textAlign: TextAlign.center,
        textDirection: direction,
        textScaler: scaler,
        locale: locale,
      )..layout(maxWidth: maxWidth);
      final height = painter.height;
      painter.dispose();
      return height;
    }

    for (var scale = full; scale > 1; scale -= 0.05) {
      final scaler = system.clamp(maxScaleFactor: scale);
      final claimText =
          claimLabels.map((label) => measure(label, OmiType.headline, buttonTextWidth, scaler)).reduce(math.max);
      final declineText =
          measure(declineLabel, OmiType.callout.copyWith(fontWeight: FontWeight.w600), buttonTextWidth, scaler);
      final height = OmiSpacing.sm +
          measure(terms, _termsStyle, width, scaler) +
          OmiSpacing.sm +
          measure(priceLine, OmiType.headline, width, scaler) +
          OmiSpacing.lg +
          math.max(_claimHeight, claimText + 2 * OmiSpacing.sm) +
          OmiSpacing.xs +
          math.max(_declineHeight, declineText + 2 * OmiSpacing.sm) +
          OmiSpacing.md;
      if (height <= budget) return scaler;
    }
    return system.clamp(maxScaleFactor: 1);
  }
}
