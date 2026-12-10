import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart' as sw;

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// The onboarding paywall's `superwall` arm: Superwall renders the paywall (its editor, templates
/// and its own experiments decide what it looks like), and every button that moves money opens the
/// shipped Stripe checkout, exactly as today's trial paywall does: same session, same 7-day trial
/// that the server grants only to a first-time subscriber, same webhook that grants and revokes Pro.
///
/// The paywall is embedded in this route, so the checkout opens over it and a reader who backs out
/// is back on it. Pops `true` when a plan was bought (or restored), `false` otherwise. When
/// Superwall cannot show a paywall in time, the reader gets today's trial paywall in its place.
class SuperwallPaywallPage extends StatefulWidget {
  const SuperwallPaywallPage({
    super.key,
    required this.source,
    this.offer,
    this.onOfferPresented,
    this.checkout,
    this.paywall,
    this.fallback,
    this.checkoutAbandoned,
    this.loadTimeout = const Duration(seconds: 8),
  });

  final String source;

  /// Test seam: the catalog offer whose prices the paywall shows and sells. Without it the page
  /// loads the catalog and configures Superwall itself, behind its spinner.
  final PaywallOffer? offer;

  final VoidCallback? onOfferPresented;

  /// Test seam: replaces [PaywallCheckout.start].
  final Future<PaywallCheckoutOutcome> Function(BuildContext context, PaywallPrice price, String tierId)? checkout;

  /// Test seam: replaces Superwall's platform view. It reports through the same callbacks.
  final Widget Function(SuperwallPaywallCallbacks callbacks)? paywall;

  /// Test seam: replaces [SuperwallService.checkoutAbandoned] for the yearly checkout.
  final Future<void> Function({required VoidCallback onClosed})? checkoutAbandoned;

  /// Test seam: replaces today's trial page as the fallback.
  final WidgetBuilder? fallback;

  /// How long the paywall may load before today's paywall replaces it.
  final Duration loadTimeout;

  /// The values the paywall's text reads (`{{ params.omi_yearly_price }}` and so on), sent as
  /// placement params and user attributes. Prices always come from our catalog, never typed
  /// into the Superwall editor.
  static Map<String, Object?> attributesFor(PaywallOffer offer) {
    final yearly = offer.yearly;
    final monthly = offer.monthly;
    return {
      'omi_trial_days': TrialPaywallPage.trialDays,
      'omi_currency': (yearly ?? monthly)?.currency,
      'omi_yearly_price': yearly?.formatted,
      'omi_yearly_per_month': yearly?.formattedPerMonth,
      'omi_monthly_price': monthly?.formatted,
      'omi_yearly_saving_percent': offer.yearlySavingPercent,
    };
  }

  @override
  State<SuperwallPaywallPage> createState() => _SuperwallPaywallPageState();
}

/// What the embedded paywall reports back to the page.
class SuperwallPaywallCallbacks {
  const SuperwallPaywallCallbacks({
    required this.onPresent,
    required this.onFinished,
    required this.onSkip,
    required this.onError,
  });

  /// The paywall is on screen; the ids of Superwall's experiment and variant, 0 when none.
  final void Function(int experimentId, int variantId) onPresent;

  /// The reader closed it with Superwall's own close button.
  final VoidCallback onFinished;
  final VoidCallback onSkip;
  final VoidCallback onError;
}

enum _Phase { loading, presented, fallback }

class _SuperwallPaywallPageState extends State<SuperwallPaywallPage> {
  _Phase _phase = _Phase.loading;
  bool _busy = false;
  bool _closed = false;
  bool _declinePresented = false;
  PaywallOffer? _offer;
  int _experimentId = 0;
  int _variantId = 0;
  Timer? _loadTimer;

  @override
  void initState() {
    super.initState();
    // Same pacing as today's trial page: this placement is the account's latest paywall.
    PaywallPacing.markShown();
    SuperwallPaywallActions.attach(_onAction);
    _loadTimer = Timer(widget.loadTimeout, () => _fallback(SuperwallPaywallFallbackReason.timeout));
    final offer = widget.offer;
    if (offer != null) {
      _offer = offer;
    } else {
      unawaited(_prepare());
    }
  }

  /// The catalog offer, and Superwall configured for this account with its prices. Today's
  /// paywall takes the slot when either is not ready.
  Future<void> _prepare() async {
    final usage = context.read<UsageProvider>();
    if (PaywallOffer.fromCatalog(usage.availablePlans) == null) {
      try {
        await usage.loadAvailablePlans().timeout(const Duration(seconds: 4));
      } catch (_) {} // omi-ux-allow: silent-catch -- no catalog means today's paywall, counted as a not_ready fallback
    }
    final offer = PaywallOffer.fromCatalog(usage.availablePlans);
    final ready = offer != null &&
        await SuperwallService.prepare(SharedPreferencesUtil().uid, SuperwallPaywallPage.attributesFor(offer));
    if (!mounted || _phase != _Phase.loading) return;
    if (!ready) return _fallback(SuperwallPaywallFallbackReason.notReady);
    setState(() => _offer = offer);
  }

  @override
  void dispose() {
    _loadTimer?.cancel();
    SuperwallPaywallActions.detach(_onAction);
    super.dispose();
  }

  void _presented(int experimentId, int variantId) {
    if (!mounted || _phase != _Phase.loading) return;
    _loadTimer?.cancel();
    setState(() {
      _phase = _Phase.presented;
      _experimentId = experimentId;
      _variantId = variantId;
    });
    const TypedEvents().emit(SuperwallPaywallShown(experimentId: experimentId, variantId: variantId));
    widget.onOfferPresented?.call();
  }

  void _fallback(SuperwallPaywallFallbackReason reason) {
    if (!mounted || _phase != _Phase.loading) return;
    _loadTimer?.cancel();
    const TypedEvents().emit(SuperwallPaywallFallback(reason: reason));
    // Today's paywall takes the slot; its own close and purchase pop this route.
    SuperwallPaywallActions.detach(_onAction);
    setState(() => _phase = _Phase.fallback);
  }

  void _close(bool bought) {
    if (_closed || !mounted) return;
    _closed = true;
    Navigator.of(context).pop(bought);
  }

  void _emitAction(SuperwallPaywallActionAction action, SuperwallPaywallActionOutcome outcome) {
    const TypedEvents().emit(SuperwallPaywallAction(
      action: action,
      outcome: outcome,
      experimentId: _experimentId,
      variantId: _variantId,
    ));
  }

  void _onAction(String name) {
    if (_closed || _phase == _Phase.fallback || _offer == null) return;
    switch (name) {
      case SuperwallPaywallActions.buyYearly:
        unawaited(_buy(yearly: true));
      case SuperwallPaywallActions.buyMonthly:
        unawaited(_buy(yearly: false));
      case SuperwallPaywallActions.restore:
        unawaited(_restore());
      case SuperwallPaywallActions.close:
        if (_busy) return;
        // Closing the decline paywall keeps the reader on this one, as today's monthly offer does.
        if (_declinePresented) {
          unawaited(_dismissDecline());
          return;
        }
        _emitAction(SuperwallPaywallActionAction.close, SuperwallPaywallActionOutcome.none);
        PlatformManager.instance.analytics.upgradeModalDismissed();
        _close(false);
    }
  }

  /// A decline paywall that Superwall presented over the app closes before checkout opens: the
  /// checkout is a page in this app and would otherwise sit under it.
  Future<void> _dismissDecline() async {
    if (!_declinePresented) return;
    _declinePresented = false;
    await SuperwallService.dismissPresented();
  }

  Future<void> _buy({required bool yearly}) async {
    if (_busy || _closed) return;
    final offer = _offer!;
    final price = yearly ? offer.yearly : offer.monthly;
    final action = yearly ? SuperwallPaywallActionAction.buyYearly : SuperwallPaywallActionAction.buyMonthly;
    if (price == null) {
      _emitAction(action, SuperwallPaywallActionOutcome.failed);
      return;
    }
    // Never open a checkout that would charge at once under a free-trial button.
    if (context.read<UsageProvider>().subscription?.trialEligible != true) {
      _emitAction(action, SuperwallPaywallActionOutcome.failed);
      OmiFeedback.error(context, context.l10n.couldNotProcessSubscription);
      return;
    }
    setState(() => _busy = true);
    PaywallCheckoutOutcome outcome;
    try {
      await _dismissDecline();
      if (!mounted) return;
      final start = widget.checkout ??
          (BuildContext context, PaywallPrice price, String tierId) => PaywallCheckout.start(
                context,
                priceId: price.priceId,
                plan: tierId,
                interval: price.interval,
                source: widget.source,
                trialDays: TrialPaywallPage.trialDays,
                currency: price.currency,
              );
      outcome = await start(context, price, offer.tierId);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    _emitAction(
        action,
        switch (outcome) {
          PaywallCheckoutOutcome.purchased => SuperwallPaywallActionOutcome.purchased,
          PaywallCheckoutOutcome.cancelled => SuperwallPaywallActionOutcome.cancelled,
          PaywallCheckoutOutcome.failed => SuperwallPaywallActionOutcome.failed,
          PaywallCheckoutOutcome.pending => SuperwallPaywallActionOutcome.pending,
          PaywallCheckoutOutcome.alreadyPaid => SuperwallPaywallActionOutcome.alreadyPaid,
        });
    if (!mounted) return;
    switch (outcome) {
      case PaywallCheckoutOutcome.purchased:
        _close(true);
      case PaywallCheckoutOutcome.alreadyPaid:
        _close(false);
      case PaywallCheckoutOutcome.cancelled when yearly:
        // Today's paywall offers monthly at this moment; here a Superwall campaign decides.
        _declinePresented = true;
        final abandoned = widget.checkoutAbandoned ??
            ({required VoidCallback onClosed}) => SuperwallService.checkoutAbandoned('year', onClosed: onClosed);
        await abandoned(onClosed: () => _declinePresented = false);
      case PaywallCheckoutOutcome.cancelled:
      case PaywallCheckoutOutcome.failed:
      case PaywallCheckoutOutcome.pending:
        break;
    }
  }

  Future<void> _restore() async {
    if (_busy || _closed) return;
    setState(() => _busy = true);
    RestoreOutcome outcome;
    try {
      await _dismissDecline();
      if (!mounted) return;
      outcome = await context.read<UsageProvider>().restorePurchases();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (!mounted) return;
    final l10n = context.l10n;
    switch (outcome) {
      case RestoreOutcome.paid:
        _emitAction(SuperwallPaywallActionAction.restore, SuperwallPaywallActionOutcome.purchased);
        OmiFeedback.confirm(context, l10n.unlimitedPlan);
        _close(true);
      case RestoreOutcome.free:
        _emitAction(SuperwallPaywallActionAction.restore, SuperwallPaywallActionOutcome.none);
        OmiFeedback.info(context, l10n.freePlan);
      case RestoreOutcome.failed:
        _emitAction(SuperwallPaywallActionAction.restore, SuperwallPaywallActionOutcome.failed);
        OmiFeedback.error(context, l10n.restorePurchasesFailed);
    }
  }

  Widget _embedded(SuperwallPaywallCallbacks callbacks) {
    final custom = widget.paywall;
    if (custom != null) return custom(callbacks);
    return sw.PaywallView(
      placement: SuperwallService.onboardingPlacement,
      params: {
        'source': widget.source,
        for (final entry in SuperwallPaywallPage.attributesFor(_offer!).entries)
          if (entry.value != null) entry.key: entry.value!,
      },
      onPresent: (info) => unawaited(() async {
        final experimentId = info.experiment?.id ?? '';
        var variantId = '';
        try {
          // The Dart PaywallInfo carries no variant; the confirmed assignment for its experiment does.
          final assignments = await sw.Superwall.shared.getAssignments();
          for (final assignment in assignments) {
            if (assignment.experimentId == experimentId) variantId = assignment.variant.id;
          }
        } catch (_) {} // omi-ux-allow: silent-catch -- the variant id only labels analytics; 0 means unknown
        callbacks.onPresent(int.tryParse(experimentId) ?? 0, int.tryParse(variantId) ?? 0);
      }()),
      onFinished: (info, result, shouldDismiss) {
        // Purchases never run through Superwall; any finish is the reader closing it.
        if (shouldDismiss) callbacks.onFinished();
      },
      onSkip: (_) => callbacks.onSkip(),
      onError: (_) => callbacks.onError(),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_phase == _Phase.fallback) {
      return widget.fallback?.call(context) ??
          TrialPaywallPage(source: widget.source, onOfferPresented: widget.onOfferPresented);
    }
    final callbacks = SuperwallPaywallCallbacks(
      onPresent: _presented,
      onFinished: () {
        if (_busy) return;
        _emitAction(SuperwallPaywallActionAction.close, SuperwallPaywallActionOutcome.none);
        PlatformManager.instance.analytics.upgradeModalDismissed();
        _close(false);
      },
      onSkip: () => _fallback(SuperwallPaywallFallbackReason.skipped),
      onError: () => _fallback(SuperwallPaywallFallbackReason.error),
    );
    return PopScope(
      canPop: !_busy,
      child: Scaffold(
        backgroundColor: Colors.white,
        body: Stack(
          fit: StackFit.expand,
          children: [
            if (_offer != null) _embedded(callbacks),
            if (_phase == _Phase.loading || _busy) const AbsorbPointer(child: Center(child: OmiSpinner())),
          ],
        ),
      ),
    );
  }
}
