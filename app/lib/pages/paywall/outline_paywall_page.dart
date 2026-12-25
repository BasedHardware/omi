import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/paywall/graphite.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/settings/widgets/plans/play_plans_content.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/settings/widgets/plans_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Variant `outline`: the soft paywall from PR #21412 (Graphite direction), on the app's real plan
/// catalog and the shared checkout. Black canvas, white accent, and "Use Free Plan" always visible,
/// so nobody is blocked. Prices come from the catalog; nothing here is hardcoded.
class OutlinePaywallPage extends StatefulWidget {
  const OutlinePaywallPage({super.key, required this.source, this.offer, this.checkout, this.onOpenPlans});

  final String source;

  /// Test seam: a fixed offer instead of the provider's catalog.
  final PaywallOffer? offer;

  /// Test seam: replaces [PaywallCheckout.start].
  final Future<PaywallCheckoutOutcome> Function(BuildContext context, PaywallPrice price, String tierId)? checkout;

  /// Test seam: replaces opening the plans sheet when the current price is missing.
  final VoidCallback? onOpenPlans;

  @override
  State<OutlinePaywallPage> createState() => _OutlinePaywallPageState();
}

class _OutlinePaywallPageState extends State<OutlinePaywallPage> with TickerProviderStateMixin {
  bool _yearly = true;
  bool _busy = false;
  bool _dismissed = false;
  String? _notice;

  @override
  void initState() {
    super.initState();
    PaywallPacing.markShown();
    if (widget.offer == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        final usage = context.read<UsageProvider>();
        if (usage.availablePlans == null) usage.loadAvailablePlans();
      });
    }
  }

  void _dismiss() {
    if (_dismissed) return;
    _dismissed = true;
    PlatformManager.instance.analytics.upgradeModalDismissed();
    Navigator.of(context).pop(false);
  }

  Future<void> _restore() async {
    final outcome = await context.read<UsageProvider>().restorePurchases();
    if (!mounted) return;
    final l10n = context.l10n;
    switch (outcome) {
      case RestoreOutcome.paid:
        OmiFeedback.confirm(context, l10n.unlimitedPlan);
        _dismissed = true;
        Navigator.of(context).pop(true);
      case RestoreOutcome.free:
        showRestoreNoPlanFeedback(context);
      case RestoreOutcome.failed:
        OmiFeedback.error(context, l10n.restorePurchasesFailed, actionLabel: l10n.tryAgain, onAction: _restore);
    }
  }

  Future<void> _purchase(PaywallOffer offer) async {
    final price = _yearly ? (offer.yearly ?? offer.monthly) : (offer.monthly ?? offer.yearly);
    if (price == null || _busy) return;
    setState(() => _busy = true);
    try {
      final start = widget.checkout ??
          (BuildContext context, PaywallPrice price, String tierId) => PaywallCheckout.start(
                context,
                priceId: price.priceId,
                plan: tierId,
                interval: price.interval,
                source: widget.source,
                currency: price.currency,
                surface: (message) {
                  if (mounted) setState(() => _notice = message);
                },
              );
      final outcome = await start(context, price, offer.tierId);
      if (!mounted) return;
      if (outcome == PaywallCheckoutOutcome.failed && _notice == null) {
        setState(() => _notice = context.l10n.anErrorOccurredTryAgain);
      }
      if (outcome == PaywallCheckoutOutcome.purchased || outcome == PaywallCheckoutOutcome.alreadyPaid) {
        _dismissed = true;
        Navigator.of(context).pop(outcome == PaywallCheckoutOutcome.purchased);
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openPlans() async {
    final override = widget.onOpenPlans;
    if (override != null) {
      override();
      return;
    }
    if (!mounted) return;
    final wave = AnimationController(duration: const Duration(milliseconds: 18000), vsync: this);
    final notes = AnimationController(duration: const Duration(milliseconds: 36000), vsync: this);
    final arrow = AnimationController(duration: const Duration(milliseconds: 600), vsync: this);
    try {
      await showOmiSheet<void>(
        context: context,
        padding: EdgeInsets.zero,
        builder: (_) => PlansSheet(
          waveController: wave,
          notesController: notes,
          arrowController: arrow,
          arrowAnimation: arrow,
          analyticsSource: widget.source,
        ),
      );
    } finally {
      wave.dispose();
      notes.dispose();
      arrow.dispose();
    }
  }

  @override
  Widget build(BuildContext context) =>
      OmiEdgeToEdge(background: const ColoredBox(color: _Graphite.background), child: _page(context));

  Widget _page(BuildContext context) {
    final l10n = context.l10n;
    // Paid outside Play on a Play build (the plan or Play setup arrived while open): close, nothing bought.
    // Only while this page is the top route: a code-success sheet above it stays until Done (ModalRoute.of
    // rebuilds this page when it is on top again).
    if (context.select<UsageProvider, bool>((usage) => usage.paywallClosedForPlay) &&
        !_dismissed &&
        ModalRoute.of(context)?.isCurrent == true) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted || _dismissed || ModalRoute.of(context)?.isCurrent != true) return;
        _dismissed = true;
        Navigator.of(context).pop(false);
      });
    }
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        if (!didPop) _dismiss();
      },
      child: Scaffold(
        backgroundColor: Graphite.background,
        body: Consumer<UsageProvider>(
          builder: (context, usage, _) {
            final subscription = usage.subscription?.subscription;
            final cancelPending = subscription?.cancelAtPeriodEnd == true;
            final offer = widget.offer ??
                PaywallOffer.forUsage(
                  usage,
                  cancelAtPeriodEnd: cancelPending,
                  currentPriceId: subscription?.currentPriceId,
                );
            final loading = offer == null &&
                widget.offer == null &&
                (usage.isLoadingPlans || usage.playOffersLoading || usage.billingProviderPending);
            final blocked = cancelPending && widget.offer == null && !loading && offer?.resubscribe != true;
            final freeMinutes = usage.subscription?.freeCloudMinutes ?? 0;
            final phoneOnlyFree = usage.subscription?.hasMonthlyCloudMinutes == false;
            final yearly = offer?.yearly;
            final monthly = offer?.monthly;
            final saving = offer?.yearlySavingPercent;
            return CustomScrollView(
              // The glow at the top runs on under iPhone Duo's clock.
              clipBehavior: Clip.none,
              slivers: [
                SliverToBoxAdapter(
                  child: GraphiteHero(
                    closeKey: const Key('outline_paywall_close'),
                    closeLabel: l10n.useFreePlan,
                    onClose: _dismiss,
                    trailing: TextButton(
                      key: const Key('outline_paywall_restore'),
                      onPressed: _restore,
                      child: Text(l10n.restoreAction, style: Graphite.label(size: 14)),
                    ),
                  ),
                ),
                SliverFillRemaining(
                  hasScrollBody: false,
                  child: OmiReadableWidth(
                    child: Padding(
                      padding: const EdgeInsets.fromLTRB(24, 16, 24, 16),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Text(l10n.paywallOutlineHeadline, style: Graphite.headline(30)),
                          const SizedBox(height: 10),
                          Text(
                            phoneOnlyFree
                                ? l10n.freePlanPhoneOnlyDesc
                                : (freeMinutes > 0 ? l10n.basicPlanDesc(freeMinutes) : l10n.unlimitedConversations),
                            style: Graphite.body(),
                          ),
                          const SizedBox(height: 18),
                          if (loading) ...[
                            const _Skeleton(height: 74),
                            const SizedBox(height: 10),
                            const _Skeleton(height: 74),
                          ] else if (offer == null && !blocked) ...[
                            if (usage.playBilledPurchaser || usage.billingProviderFailed)
                              const PlayPlansError()
                            else
                              Text(l10n.unableToLoadPlans, style: Graphite.body()),
                          ] else if (offer != null) ...[
                            if (yearly != null)
                              _PlanOption(
                                key: const Key('outline_paywall_yearly'),
                                title: l10n.billingYearly,
                                badge: saving == null ? null : l10n.savePercent(saving),
                                // Google Play shows only its own price strings, never a computed per-month.
                                subtitle: usage.playBilledPurchaser
                                    ? l10n.paywallTrialBilledYearly
                                    : yearly.formattedPerMonth + l10n.perMonthLabel,
                                price: yearly.formatted,
                                per: l10n.billingYearly,
                                selected: _yearly || monthly == null,
                                onTap: () => setState(() => _yearly = true),
                              ),
                            if (yearly != null && monthly != null) const SizedBox(height: 10),
                            if (monthly != null)
                              _PlanOption(
                                key: const Key('outline_paywall_monthly'),
                                title: l10n.billingMonthly,
                                subtitle: monthly.formatted,
                                price: monthly.formatted,
                                per: l10n.perMonthLabel,
                                selected: !_yearly || yearly == null,
                                onTap: () => setState(() => _yearly = false),
                              ),
                          ],
                          const Spacer(),
                          const SizedBox(height: 16),
                          if (_notice != null) ...[
                            Text(
                              _notice!,
                              key: const Key('outline_paywall_notice'),
                              textAlign: TextAlign.center,
                              style: Graphite.body(size: 13, color: Graphite.text),
                            ),
                            const SizedBox(height: 12),
                          ],
                          if (blocked) ...[
                            Text(
                              l10n.resubscribeFirstToChangePlans,
                              key: const Key('outline_paywall_blocked'),
                              textAlign: TextAlign.center,
                              style: Graphite.body(size: 14, color: Graphite.text),
                            ),
                            const SizedBox(height: 12),
                            GraphiteButton(
                              key: const Key('outline_paywall_open_plans'),
                              label: l10n.resubscribe,
                              onPressed: _openPlans,
                            ),
                          ] else
                            GraphiteButton(
                              key: const Key('outline_paywall_cta'),
                              label: offer?.resubscribe == true ? l10n.resubscribe : l10n.upgradeToUnlimited,
                              busy: _busy,
                              onPressed: offer == null || _busy ? null : () => _purchase(offer),
                            ),
                          const SizedBox(height: 8),
                          if (usage.playBilledPurchaser)
                            const PlayBillingDisclosure(color: Graphite.textTertiary)
                          else
                            Text(
                              l10n.paywallCancelAnytime,
                              textAlign: TextAlign.center,
                              style: Graphite.body(size: 12, color: Graphite.textTertiary),
                            ),
                          const SizedBox(height: 4),
                          GraphiteButton(
                            key: const Key('outline_paywall_free'),
                            label: l10n.useFreePlan,
                            kind: GraphiteButtonKind.text,
                            onPressed: _dismiss,
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ],
            );
          },
        ),
      ),
    );
  }
}

class _PlanOption extends StatelessWidget {
  const _PlanOption({
    super.key,
    required this.title,
    required this.subtitle,
    required this.price,
    required this.per,
    required this.selected,
    required this.onTap,
    this.badge,
  });

  final String title;
  final String subtitle;
  final String price;
  final String per;
  final bool selected;
  final VoidCallback onTap;
  final String? badge;

  @override
  Widget build(BuildContext context) {
    final badge = this.badge;
    return Semantics(
      selected: selected,
      button: true,
      child: GestureDetector(
        onTap: onTap,
        behavior: HitTestBehavior.opaque,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
          decoration: BoxDecoration(
            color: Graphite.surface,
            borderRadius: OmiRadius.lgAll,
            border: Border.all(color: selected ? Graphite.accent : Graphite.border, width: selected ? 2 : 1),
          ),
          child: Row(
            children: [
              AnimatedContainer(
                duration: const Duration(milliseconds: 150),
                width: 22,
                height: 22,
                decoration: BoxDecoration(
                  shape: BoxShape.circle,
                  color: selected ? Graphite.accent : Colors.transparent,
                  border: Border.all(color: selected ? Graphite.accent : Graphite.textTertiary, width: 1.5),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Wrap(
                      spacing: 8,
                      runSpacing: 4,
                      crossAxisAlignment: WrapCrossAlignment.center,
                      children: [
                        Text(title, style: Graphite.label(size: 16, weight: FontWeight.w600)),
                        if (badge != null)
                          Container(
                            padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 2),
                            decoration: const BoxDecoration(borderRadius: OmiRadius.smAll, color: Graphite.success),
                            child: Text(
                              badge.toUpperCase(),
                              style: Graphite.label(size: 10, weight: FontWeight.w700, color: Graphite.onAccent),
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 2),
                    Text(subtitle, style: Graphite.body(size: 13, height: 1.3)),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  Text(price, style: Graphite.label(size: 16, weight: FontWeight.w600)),
                  Text(per, style: Graphite.body(size: 12, color: Graphite.textTertiary)),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Skeleton extends StatelessWidget {
  const _Skeleton({required this.height});

  final double height;

  @override
  Widget build(BuildContext context) => Container(
        height: height,
        decoration: const BoxDecoration(color: Graphite.surface, borderRadius: OmiRadius.lgAll),
      );
}
