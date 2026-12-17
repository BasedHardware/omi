import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The downsell shown once when the sign-up trial paywall is closed without a purchase: the same
/// Stripe checkout, with a 30-day trial instead of 7. Returns true when a trial was started, false
/// when the sheet was declined, and null when nothing was shown.
abstract final class TrialUpsellSheet {
  static const int trialDays = 30;

  /// [firstPresentation]: asked when the sheet is about to open, right where it is counted as
  /// shown. True counts it, false is the same sheet coming back after the app was killed on it (not
  /// counted again), null means it could not be kept and no sheet is shown.
  static Future<bool?> show(
    BuildContext context, {
    required String source,
    Future<bool?> Function()? firstPresentation,
  }) async {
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
    var counted = true;
    if (firstPresentation != null) {
      final first = await firstPresentation();
      if (first == null || !context.mounted) return null;
      counted = first;
    }
    if (counted) {
      PlatformManager.instance.analytics
          .track('Trial Upsell Shown', properties: {'source': source, 'trial_days': trialDays});
    }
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
  const TrialUpsellContent({
    super.key,
    required this.offer,
    required this.price,
    required this.source,
    this.checkout,
    this.downsell = true,
  });

  final PaywallOffer offer;
  final PaywallPrice price;
  final String source;

  /// False when the same sheet is a decline-moment arm (`PaywallDeclineExperiment`), which has its own
  /// events: the downsell's `Trial Upsell Claimed` then stays the downsell's alone.
  final bool downsell;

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
    if (widget.downsell) {
      PlatformManager.instance.analytics.track('Trial Upsell Claimed', properties: {'source': widget.source});
    }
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
              currency: widget.price.currency,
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
    // A Pro code from an Omi order (SCA-9589), low under No thanks: the Superwall paywall has no code
    // field, so this is where its readers find one. Not on a decline-moment arm: its page has its own.
    final codeEntry = widget.downsell && context.select<UsageProvider, bool>((usage) => usage.canRedeemPrepaidCode);
    final codeLabel = l10n.prepaidCodeEntry;
    final claimLabel = l10n.trialUpsellClaim(TrialUpsellSheet.trialDays);
    final terms = l10n.trialUpsellRenewalTerms(TrialUpsellSheet.trialDays);
    final priceLine = widget.price.trialLabel(context, TrialUpsellSheet.trialDays);
    final title = l10n.trialUpsellTitle(TrialUpsellSheet.trialDays);
    // The card note, renewal terms, price, Claim and No Thanks stay pinned together on the first screen,
    // under a whole first line of the scrolling title (Nik, 2026-11-30). At large sizes their text stops
    // growing just where all of it fits, which on small phones is below the system size.
    return LayoutBuilder(builder: (context, constraints) {
      final fit = _fit(context, constraints, title, l10n.trialUpsellCardNote, terms, priceLine,
          [claimLabel, l10n.pleaseWait], l10n.noThanks, codeEntry ? codeLabel : null);
      final gaps = fit.compact ? _Gaps.compact : _Gaps.regular;
      final media = MediaQuery.of(context);
      return Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Flexible(
            child: MediaQuery(
              data: media.copyWith(textScaler: fit.title),
              // Only whole title lines show; the rest scrolls up from below the last one.
              child: LayoutBuilder(
                builder: (context, area) => SizedBox(
                  height: _titleHeight(context, area, title, gaps),
                  child: SingleChildScrollView(
                    key: const Key('trial_upsell_scroll'),
                    padding: EdgeInsets.fromLTRB(OmiSpacing.md, gaps.titleTop, OmiSpacing.md, gaps.titleBottom),
                    child: Text(title,
                        key: const Key('trial_upsell_title'),
                        style: _titleStyle(fit.title),
                        textAlign: TextAlign.center),
                  ),
                ),
              ),
            ),
          ),
          // Never taller than the sheet: on a screen too small even at the floor the offer scrolls on its own.
          ConstrainedBox(
            constraints: BoxConstraints(maxHeight: math.max(0, constraints.maxHeight - fit.titleRoom)),
            child: MediaQuery(
              data: media.copyWith(textScaler: fit.offer),
              child: SingleChildScrollView(
                key: const Key('trial_upsell_offer'),
                padding: EdgeInsets.fromLTRB(OmiSpacing.md, gaps.top, OmiSpacing.md, gaps.bottom),
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    // Card and charge terms are purchase information: full-contrast text.
                    Text(l10n.trialUpsellCardNote,
                        key: const Key('trial_upsell_card_note'), style: _termsStyle, textAlign: TextAlign.center),
                    SizedBox(height: gaps.note),
                    Text(terms,
                        key: const Key('trial_upsell_renewal_terms'), style: _termsStyle, textAlign: TextAlign.center),
                    SizedBox(height: gaps.terms),
                    Text(priceLine,
                        key: const Key('trial_upsell_price_terms'),
                        style: OmiType.headline,
                        textAlign: TextAlign.center),
                    SizedBox(height: gaps.price),
                    // The onboarding pill at default size; grows and wraps instead of clipping at large text.
                    OmiButton(
                      key: const Key('trial_upsell_claim'),
                      label: _busy ? l10n.pleaseWait : claimLabel,
                      onPressed: _busy ? () {} : () => unawaited(_claim()),
                      expand: true,
                      pill: true,
                      maxLines: null,
                      height: gaps.claimHeight,
                      labelStyle: OmiType.headline,
                    ),
                    SizedBox(height: gaps.claim),
                    OmiButton.tertiary(
                      key: const Key('trial_upsell_decline'),
                      label: l10n.noThanks,
                      expand: true,
                      maxLines: null,
                      onPressed: _busy ? null : () => Navigator.of(context).pop(false),
                    ),
                    if (codeEntry)
                      PrepaidCodeEntry(
                        center: true,
                        style: _codeStyle,
                        // Redeemed: the reader is Pro now, so close the way a started trial does.
                        onRedeemed: () {
                          if (!mounted || _closed) return;
                          _closed = true;
                          Navigator.of(context).pop(true);
                        },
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

  static const double _declineHeight = 48;

  /// [PrepaidCodeEntry]'s tap target, and its icon and gap before the label.
  static const double _codeEntryHeight = 44;
  static const double _codeEntryIcon = 18 + OmiSpacing.xs;
  static TextStyle get _codeStyle => OmiType.footnote.copyWith(color: OmiColors.textSecondary);

  /// iOS's smallest text size (14 pt body): the pinned offer never draws smaller.
  static const double _minScale = 14 / 17;

  static TextStyle get _termsStyle => OmiType.body.copyWith(color: OmiColors.textPrimary);

  /// At accessibility sizes the title gets extra, evenly split line spacing: a mark above the next line
  /// (Arabic tanween, Japanese fallback glyphs) otherwise reaches into the last whole line on show.
  static TextStyle _titleStyle(TextScaler scaler) => scaler.scale(1) < _accessibilityScale
      ? OmiType.title2
      : OmiType.title2.copyWith(height: 1.7, leadingDistribution: TextLeadingDistribution.even);
  static const double _accessibilityScale = 1.6;

  /// The whole title when it fits in [area], else as many of its whole lines as fit.
  static double _titleHeight(BuildContext context, BoxConstraints area, String title, _Gaps gaps) {
    final scaler = MediaQuery.textScalerOf(context);
    final painter =
        _layout(context, title, _titleStyle(scaler), math.max(0, area.maxWidth - 2 * OmiSpacing.md), scaler);
    final lines = painter.computeLineMetrics();
    final whole = gaps.titleTop + painter.height + gaps.titleBottom;
    painter.dispose();
    if (whole <= area.maxHeight) return whole;
    var height = gaps.titleTop;
    for (final line in lines) {
      if (height + line.height > area.maxHeight) break;
      height += line.height;
    }
    return height > gaps.titleTop ? height : area.maxHeight;
  }

  static TextPainter _layout(BuildContext context, String text, TextStyle style, double maxWidth, TextScaler scaler) =>
      TextPainter(
        text: TextSpan(text: text, style: DefaultTextStyle.of(context).style.merge(style)),
        textAlign: TextAlign.center,
        textDirection: Directionality.of(context),
        textScaler: scaler,
        locale: Localizations.maybeLocaleOf(context),
      )..layout(maxWidth: maxWidth);

  /// The largest text that shows the title's first whole line above the whole pinned offer. In order:
  /// the reader's size; the offer capped (0.05 steps) down to 1x; tighter gaps; the title capped
  /// down to 1x; then title and offer together down to [_minScale]. Mirrors the layout above: same
  /// strings, styles, widths, gaps and button padding.
  _Fit _fit(BuildContext context, BoxConstraints constraints, String title, String cardNote, String terms,
      String priceLine, List<String> claimLabels, String declineLabel, String? codeLabel) {
    final system = MediaQuery.textScalerOf(context);
    final width = math.max(0.0, constraints.maxWidth - 2 * OmiSpacing.md);
    double measure(String text, TextStyle style, double maxWidth, TextScaler scaler) {
      final painter = _layout(context, text, style, maxWidth, scaler);
      final height = painter.height;
      painter.dispose();
      return height;
    }

    double titleRoom(TextScaler scaler, _Gaps gaps) {
      final painter = _layout(context, title, _titleStyle(scaler), width, scaler);
      final lines = painter.computeLineMetrics();
      final firstLine = lines.isEmpty ? painter.height : lines.first.height;
      painter.dispose();
      return gaps.titleTop + firstLine.ceilToDouble() + gaps.titleBottom;
    }

    double offerHeight(TextScaler scaler, _Gaps gaps) {
      final buttonTextWidth = width - 2 * OmiSpacing.xl;
      final claimText =
          claimLabels.map((label) => measure(label, OmiType.headline, buttonTextWidth, scaler)).reduce(math.max);
      final declineText =
          measure(declineLabel, OmiType.callout.copyWith(fontWeight: FontWeight.w600), buttonTextWidth, scaler);
      return gaps.top +
          measure(cardNote, _termsStyle, width, scaler) +
          gaps.note +
          measure(terms, _termsStyle, width, scaler) +
          gaps.terms +
          measure(priceLine, OmiType.headline, width, scaler) +
          gaps.price +
          math.max(gaps.claimHeight, claimText + 2 * OmiSpacing.sm) +
          gaps.claim +
          math.max(_declineHeight, declineText + 2 * OmiSpacing.sm) +
          (codeLabel == null
              ? 0
              : math.max(_codeEntryHeight, measure(codeLabel, _codeStyle, width - _codeEntryIcon, scaler))) +
          gaps.bottom;
    }

    _Fit fit(TextScaler title, TextScaler offer, bool compact) {
      final gaps = compact ? _Gaps.compact : _Gaps.regular;
      return (title: title, offer: offer, compact: compact, titleRoom: titleRoom(title, gaps));
    }

    final regular = fit(system, system, false);
    if (!constraints.hasBoundedHeight) return regular;
    bool fits(_Fit f) =>
        f.titleRoom + offerHeight(f.offer, f.compact ? _Gaps.compact : _Gaps.regular) <= constraints.maxHeight;
    if (fits(regular)) return regular;
    TextScaler cap(double scale) => system.clamp(maxScaleFactor: scale);
    final full = system.scale(17) / 17;
    final candidates = <_Fit Function()>[
      for (var scale = full - 0.05; scale > 1; scale -= 0.05) () => fit(system, cap(scale), false),
      for (var scale = full; scale > 1; scale -= 0.05) () => fit(cap(scale), cap(1), true),
      for (var scale = 1.0; scale > _minScale; scale -= 0.05) () => fit(cap(scale), cap(scale), true),
    ];
    for (final candidate in candidates) {
      final f = candidate();
      if (fits(f)) return f;
    }
    return fit(cap(_minScale), cap(_minScale), true);
  }
}

typedef _Fit = ({TextScaler title, TextScaler offer, bool compact, double titleRoom});

/// Title padding and pinned-offer spacing; [compact] once the offer is down to 1x and still too tall.
class _Gaps {
  const _Gaps(this.titleTop, this.titleBottom, this.top, this.note, this.terms, this.price, this.claim, this.bottom,
      this.claimHeight);

  final double titleTop, titleBottom, top, note, terms, price, claim, bottom, claimHeight;

  static const regular = _Gaps(OmiSpacing.lg, OmiSpacing.xs, OmiSpacing.sm, OmiSpacing.xs, OmiSpacing.sm, OmiSpacing.lg,
      OmiSpacing.xs, OmiSpacing.md, 56);
  static const compact = _Gaps(OmiSpacing.xs, OmiSpacing.xxs, OmiSpacing.xxs, OmiSpacing.xxs, OmiSpacing.xs,
      OmiSpacing.xs, OmiSpacing.xxs, OmiSpacing.xs, 48);
}
