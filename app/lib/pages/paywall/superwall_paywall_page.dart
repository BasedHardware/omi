import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart' as sw;

import 'package:omi/models/subscription.dart';
import 'package:omi/pages/paywall/held_account_button.dart';
import 'package:omi/pages/paywall/code_check_page.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_products.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/billing/superwall_session.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// A paywall served by Superwall (its editor, campaigns and experiments decide what it looks like),
/// embedded in this route. Its buy buttons are Superwall Purchase actions on the custom store
/// products approved for the presented screen; the SDK hands each purchase to this page, which
/// opens the shipped Stripe checkout over the paywall (same session, a trial the server
/// grants only to a first-time subscriber, same webhook that grants and revokes Pro) and answers
/// with its outcome, so Superwall counts the conversion and closes the paywall.
///
/// Pops `true` when a plan was bought or restored, `false` when the reader closed it, and
/// [notShown] when Superwall had no paywall to show in time: the opener then shows today's paywall.
class SuperwallPaywallPage extends StatefulWidget {
  const SuperwallPaywallPage({
    super.key,
    required this.source,
    this.placement,
    this.offer,
    this.onPresented,
    this.onOfferPresented,
    this.checkout,
    this.readProducts,
    this.restore,
    this.paywall,
    this.prepare,
    this.decline,
    this.markPaid,
    this.hold,
    this.onSignOut,
    this.loadTimeout = const Duration(seconds: 8),
    this.mayPresent,
  });

  /// The placement param a hard paywall is registered with. Each Superwall paywall on the
  /// onboarding placement hides its own close control when it is true and shows it when it is
  /// absent, so the agency's designs and their test stay one set of paywalls.
  static const hardParam = 'omi_hard';

  /// The placement param that lets a paywall show its "Have a code?" button. Absent (a reader with
  /// nothing to redeem, or a build that cannot open the sheet): the paywall shows its text instead.
  static const codeEntryParam = 'omi_code_entry';

  /// The route's result when Superwall showed nothing (skipped, holdout, no audience match, error,
  /// not ready, timeout).
  static const notShown = 'superwall_not_shown';

  final String source;

  /// The Superwall placement; by default the one for [source].
  final String? placement;

  /// Test seam: the catalog offer whose prices the paywall shows and sells. Without it the page
  /// loads the catalog and readies Superwall itself, behind its spinner.
  final PaywallOffer? offer;

  /// The Superwall paywall is on screen.
  final VoidCallback? onPresented;

  final VoidCallback? onOfferPresented;

  /// Test seam for the fresh account-specific product list.
  final Future<Object?> Function(String? uid)? readProducts;

  /// Test seam: replaces [PaywallCheckout.start].
  final Future<PaywallCheckoutOutcome> Function(BuildContext context, PaywallPrice price, String tierId)? checkout;

  /// Test seam: replaces [UsageProvider.restorePurchases].
  final Future<RestoreOutcome> Function()? restore;

  /// Test seam: replaces Superwall's platform view. It reports through the same callbacks.
  final Widget Function(SuperwallPaywallCallbacks callbacks)? paywall;

  /// Test seam: replaces [SuperwallSession.readyForPaywall].
  final Future<bool> Function(BuildContext context)? prepare;

  /// Onboarding's hard arms (`PaywallHold`). True when the paywall opens: it is registered with
  /// [hardParam] and system back does nothing. If it turns false while the paywall is open (the
  /// rule was switched off, or the server cannot be read), the page draws its own close control over
  /// the paywall, whose own one stays hidden for this presentation.
  final ValueListenable<bool>? hold;

  /// Signs the reader out from a held paywall, whose "Account" control ([HeldAccountButton]) needs it.
  final Future<void> Function()? onSignOut;

  /// Test seam: replaces [showDecline] for the yearly checkout the reader left.
  final Future<bool> Function(BuildContext context, String source)? decline;

  /// Test seam: replaces [SuperwallService.setPaid] after a redeemed code.
  final Future<void> Function(bool paid)? markPaid;

  /// How long the paywall may load before the opener's own paywall replaces it.
  final Duration loadTimeout;

  /// Asked right before the paywall is built and again right before it counts as shown. False ends
  /// the page with [notShown]. Only Pro moments pass it; without it nothing is asked.
  final bool Function()? mayPresent;

  /// What a placement is registered with: the opener, the catalog prices the paywall shows, and
  /// [hardParam] only for a paywall that opens hard (absent means the paywall shows its close control).
  @visibleForTesting
  static Map<String, Object> placementParams({
    required String source,
    required String placement,
    required bool hard,
    required PaywallOffer offer,
    bool codeEntry = false,
  }) =>
      {
        'source': source,
        if (hard) hardParam: true,
        if (codeEntry) codeEntryParam: true,
        if (placement == SuperwallService.checkoutAbandonedPlacement) 'interval': 'year',
        ...SuperwallSession.priceAttributes(offer),
      };

  /// The reader left the yearly checkout without buying: the `omi_checkout_abandoned` campaign may
  /// show a decline paywall (today's paywall offers monthly at this moment). True when a plan was
  /// bought on it. Shows nothing, at once, when the campaign has no paywall for this reader.
  static Future<bool> showDecline(BuildContext context, String source) async {
    const placement = SuperwallService.checkoutAbandonedPlacement;
    if (!await SuperwallService.wouldPresent(placement, {'source': source, 'interval': 'year'})) return false;
    if (!context.mounted) return false;
    final result = await routeOverSuperwall(context, SuperwallPaywallPage(source: source, placement: placement));
    return result == true;
  }

  @override
  State<SuperwallPaywallPage> createState() => _SuperwallPaywallPageState();
}

/// How an embedded paywall finished.
enum SuperwallPaywallFinish { purchased, restored, declined }

/// What the embedded paywall reports back to the page.
class SuperwallPaywallCallbacks {
  const SuperwallPaywallCallbacks({
    required this.params,
    required this.onPresent,
    required this.onFinished,
    required this.onSkip,
    required this.onError,
  });

  /// What the placement is registered with ([SuperwallPaywallPage.placementParams]).
  final Map<String, Object> params;

  /// The paywall is on screen; the ids of Superwall's experiment and variant, 0 when none.
  final void Function(int experimentId, int variantId, {String? paywall, List<String>? products}) onPresent;

  /// Superwall closed the paywall: after a purchase or restore it counted, or on its close button.
  final void Function(SuperwallPaywallFinish finish) onFinished;
  final VoidCallback onSkip;
  final VoidCallback onError;
}

class _SuperwallPaywallPageState extends State<SuperwallPaywallPage> implements SuperwallPurchaseHandler {
  bool _presented = false;
  bool _busy = false;
  bool _closed = false;
  bool _declineOffered = false;
  PaywallOffer? _offer;
  int _experimentId = 0;
  int _variantId = 0;
  SuperwallProduct? _quoted;
  String? _paywall;
  Set<String> _products = const {};
  CodeAccount? _presentedFor;
  AppLifecycleListener? _launchLifecycle;
  Future<void>? _catalogLoad;
  Timer? _loadTimer;
  Timer? _boughtTimer;

  /// The account whose code from this offer worked, and the one whose answer was lost: there only the plan can tell.
  CodeAccount? _redeemedBy;
  CodeAccount? _unansweredBy;
  Future<void>? _paidWrite;
  AppLifecycleListener? _codeLifecycle;
  bool _checkingCode = false;

  String get _placement => widget.placement ?? SuperwallService.placementFor(widget.source);

  /// The paywall was registered hard: its own close control is hidden for this presentation.
  bool _openedHard = false;

  /// The plan offer during setup is the only paywall with a code entry.
  /// Read once, when the paywall is registered: its params must not change while it is shown.
  late final bool _codeEntry =
      _placement == SuperwallService.onboardingPlacement && context.read<UsageProvider>().canRedeemPrepaidCode;

  bool get _held => widget.hold?.value == true;

  /// A code sent from this offer made its account Pro: nothing more is sold here and the offer closes.
  bool _proByCode(UsageProvider usage) {
    final account = usage.codeAccount;
    if (account == _redeemedBy) return true;
    final subscription = usage.subscription?.subscription;
    return account == _unansweredBy &&
        subscription?.plan.isPaid == true &&
        subscription?.status == SubscriptionStatus.active;
  }

  bool get _locked => _busy || _checkingCode || (mounted && _proByCode(context.read<UsageProvider>()));

  void _holdChanged() {
    if (mounted) setState(() {});
  }

  @override
  void initState() {
    super.initState();
    _openedHard = _held;
    widget.hold?.addListener(_holdChanged);
    SuperwallPurchases.attach(this);
    SuperwallPaywallActions.attach(_onCustomAction);
    if (widget.source == 'home_next_launch' && widget.placement == null) {
      // iOS can suspend SDK configuration until foreground. Do not time out the automatic
      // Home route or accept stale preparation results while the app is away.
      _launchLifecycle = AppLifecycleListener(onStateChange: _loadWhileResumed);
      _loadWhileResumed(WidgetsBinding.instance.lifecycleState);
    } else {
      _startLoading();
    }
  }

  void _loadWhileResumed(AppLifecycleState? state) {
    if (_presented || _closed) return;
    _loadTimer?.cancel();
    if (state == AppLifecycleState.resumed) _startLoading();
  }

  void _startLoading() {
    final timer = _loadTimer = Timer(widget.loadTimeout, () => _notShown(SuperwallPaywallFallbackReason.timeout));
    if (_offer == null) unawaited(_prepare(timer));
  }

  bool _matches(SuperwallProduct product, PaywallOffer offer) {
    final price = product.interval == 'year' ? offer.yearly : offer.monthly;
    return !offer.resubscribe &&
        price != null &&
        price.priceId == product.priceId &&
        price.interval == product.interval &&
        price.amountMinor == product.amountMinor &&
        price.currency.toLowerCase() == product.currency;
  }

  /// The catalog offer, and Superwall ready for this account with its prices. The opener's own
  /// paywall takes over when either is missing.
  Future<void> _prepare(Timer timer) async {
    // After this frame: loading the catalog notifies listeners, which a build in progress refuses.
    await null;
    if (!mounted || !timer.isActive) return;
    final usage = context.read<UsageProvider>();
    var offer = widget.offer ?? PaywallOffer.fromCatalog(usage.availablePlans);
    if (offer == null) {
      try {
        // A quick resume can overlap a catalog request. UsageProvider drops concurrent loads.
        _catalogLoad ??= usage.loadAvailablePlans().whenComplete(() => _catalogLoad = null);
        await _catalogLoad!.timeout(const Duration(seconds: 4));
      } catch (_) {} // omi-ux-allow: silent-catch -- no catalog means today's paywall, counted as a not_ready fallback
      offer = PaywallOffer.fromCatalog(usage.availablePlans);
    }
    if (!mounted || !timer.isActive) return;
    final ready = offer != null && await (widget.prepare ?? SuperwallSession.readyForPaywall)(context);
    if (!mounted || !timer.isActive || _presented || _closed) return;
    if (!ready) return _notShown(SuperwallPaywallFallbackReason.notReady);
    if (defaultTargetPlatform == TargetPlatform.iOS &&
        !usage.buysThroughPlay &&
        usage.subscription?.trialEligible == true) {
      final account = usage.codeAccount;
      final payload = await (widget.readProducts?.call(account.$2) ?? SuperwallProducts.read(account.$2, fresh: false));
      if (!mounted || !timer.isActive || _closed) return;
      if (usage.codeAccount != account) return _notShown(SuperwallPaywallFallbackReason.notReady);
      final product = SuperwallProducts.forPlacement(payload, _placement);
      if (product != null && _matches(product, offer)) {
        _quoted = product;
        _presentedFor = account;
      }
    }
    if (widget.mayPresent?.call() == false) return _leave();
    setState(() => _offer = offer);
  }

  @override
  void dispose() {
    _launchLifecycle?.dispose();
    _loadTimer?.cancel();
    _boughtTimer?.cancel();
    _codeLifecycle?.dispose();
    widget.hold?.removeListener(_holdChanged);
    SuperwallPurchases.detach(this);
    SuperwallPaywallActions.detach(_onCustomAction);
    super.dispose();
  }

  void _onPresent(int experimentId, int variantId, {String? paywall, List<String>? products}) {
    if (!mounted || _presented || _closed) return;
    if (widget.mayPresent?.call() == false) return _leave();
    _loadTimer?.cancel();
    setState(() {
      _presented = true;
      _experimentId = experimentId;
      _variantId = variantId;
      _paywall = paywall;
      _products = products?.toSet() ?? const {};
    });
    // Same pacing as today's paywalls: this is the account's latest one.
    PaywallPacing.markShown();
    const TypedEvents().emit(SuperwallPaywallShown(experimentId: experimentId, variantId: variantId));
    widget.onPresented?.call();
    widget.onOfferPresented?.call();
  }

  void _notShown(SuperwallPaywallFallbackReason reason) {
    if (!mounted || _presented || _closed) return;
    const TypedEvents().emit(SuperwallPaywallFallback(reason: reason));
    _leave();
  }

  /// Closes the page before its paywall has shown.
  void _leave() {
    _loadTimer?.cancel();
    final route = ModalRoute.of(context);
    if ((_launchLifecycle != null || widget.mayPresent != null) && route != null && !route.isCurrent) {
      // A notification or a call can open another page while this one is loading. Leave it on top.
      _closed = true;
      if (route.isActive) Navigator.of(context).removeRoute(route, SuperwallPaywallPage.notShown);
      return;
    }
    _pop(SuperwallPaywallPage.notShown);
  }

  void _pop(Object result) {
    if (_closed || !mounted) return;
    _closed = true;
    Navigator.of(context).pop(result);
  }

  void _emitAction(SuperwallPaywallActionAction action, SuperwallPaywallActionOutcome outcome) {
    const TypedEvents().emit(SuperwallPaywallAction(
      action: action,
      outcome: outcome,
      experimentId: _experimentId,
      variantId: _variantId,
    ));
  }

  void _onFinished(SuperwallPaywallFinish finish) {
    // Told that the account is Pro, Superwall can close its paywall itself; [_finishCode] closes the page.
    if (_boughtTimer == null && !_busy && _locked) return;
    if (finish != SuperwallPaywallFinish.declined) return _pop(true);
    if (_busy) return;
    _emitAction(SuperwallPaywallActionAction.close, SuperwallPaywallActionOutcome.none);
    PlatformManager.instance.analytics.upgradeModalDismissed();
    _pop(false);
  }

  void _onCustomAction(String action) => action == SuperwallPaywallActions.redeemCode
      ? unawaited(_redeemCode())
      : _onBuyAction(action == SuperwallPaywallActions.buyYearly);

  /// The paywall's "Have a code?": the same sheet as today's paywall. A redeemed code is Pro, so the
  /// page closes as it does after a purchase ([_finishCode]), however late the answer comes.
  Future<void> _redeemCode() async {
    final usage = context.read<UsageProvider>();
    if (_locked || _closed || !_presented || !_codeEntry || !usage.canRedeemPrepaidCode) return;
    final account = usage.codeAccount;
    setState(() => _busy = true);
    _paidWrite = null; // An earlier account's write says nothing about this one.
    // From here on the plan is read now and each time the app comes back, also under the open sheet.
    void unanswered() {
      if (!mounted) return;
      _unansweredBy = account;
      _codeLifecycle ??= AppLifecycleListener(onResume: _rereadPlan);
      _rereadPlan();
    }

    var unknown = false;
    try {
      unknown = await showPrepaidCodeSheet(context, onUnanswered: unanswered, onRedeemed: () {
        if (!mounted) return;
        setState(() => _redeemedBy = account);
      });
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (unknown) unanswered();
  }

  /// The answer to a sent code is lost or late: the plan says whether it worked.
  void _rereadPlan() {
    final usage = context.read<UsageProvider>();
    if (_closed || usage.codeAccount != _unansweredBy) return;
    unawaited(usage.fetchSubscription(fresh: true));
  }

  /// A sent code without an answer: "Checking…" covers the offer. Left without one, the offer closes as declined.
  Future<void> _checkCode() async {
    final usage = context.read<UsageProvider>();
    if (!mounted || _checkingCode || _closed || _locked || !usage.codePending) return;
    if (ModalRoute.of(context)?.isCurrent != true) return;
    _checkingCode = true;
    final account = usage.codeAccount;
    final result = await CodeCheckPage.open(context, usage, overSuperwall: true);
    _checkingCode = false;
    if (!mounted || _closed) return;
    if (account == usage.codeAccount) {
      if (result == CodeCheckResult.pro) {
        _paidWrite = null; // As in [_redeemCode].
        _redeemedBy = account;
      }
      if (result == CodeCheckResult.left) return _onFinished(SuperwallPaywallFinish.declined);
    }
    setState(() {});
  }

  /// Closes this page and never the one on top of it. [_page] asks again when this page is back on top.
  Future<void> _finishCode() async {
    // The account can change between the frame that asked and now: only the one whose code worked is marked Pro.
    if (!mounted || _closed || !_proByCode(context.read<UsageProvider>())) return;
    // A status write that never returns must not hold a reader who is Pro.
    final write = _paidWrite ??=
        (widget.markPaid ?? SuperwallService.setPaid)(true).timeout(const Duration(seconds: 10), onTimeout: () {});
    await write;
    // An earlier account's write, or its time limit, finishes nothing for the next one.
    if (!mounted || _closed || write != _paidWrite) return;
    if (!_proByCode(context.read<UsageProvider>())) return setState(() {}); // Another account signed in meanwhile.
    if (ModalRoute.of(context)?.isCurrent == true) _pop(true);
  }

  /// An Android paywall's custom buy action ([SuperwallPaywallActions]): the same checkout, and
  /// the page closes itself because no SDK purchase is waiting for the outcome.
  void _onBuyAction(bool yearly) {
    unawaited(() async {
      if (await _buy(yearly: yearly) != SuperwallPurchaseOutcome.purchased) return;
      await SuperwallService.setPaid(true);
      _pop(true);
    }());
  }

  @override
  Future<SuperwallPurchaseOutcome> buyProduct(String productId) async {
    if (_locked || _closed || !_presented || _boughtTimer != null) {
      return SuperwallPurchaseOutcome.failed;
    }
    final yearly = SuperwallPurchases.intervalOf(productId);
    if (yearly != null) {
      // A configured offer screen must never silently substitute an ordinary product.
      if (_quoted != null && _quoted!.paywall == _paywall) return SuperwallPurchaseOutcome.failed;
      return _buy(yearly: yearly);
    }
    final usage = context.read<UsageProvider>();
    final quote = _quoted;
    if (quote == null ||
        quote.id != productId ||
        quote.paywall != _paywall ||
        quote.experiment != _experimentId ||
        quote.variant != _variantId ||
        !_products.contains(productId) ||
        usage.codeAccount != _presentedFor ||
        usage.buysThroughPlay ||
        _offer?.resubscribe != false ||
        usage.subscription?.trialEligible != true) {
      return SuperwallPurchaseOutcome.failed;
    }
    setState(() => _busy = true);
    final Object? payload;
    try {
      payload =
          await (widget.readProducts ?? SuperwallProducts.read)(_presentedFor?.$2).timeout(SuperwallGate.readTimeout);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (!mounted || usage.codeAccount != _presentedFor || usage.buysThroughPlay) return SuperwallPurchaseOutcome.failed;
    final product = SuperwallProducts.forPlacement(payload, _placement);
    if (product == null || product != quote || ModalRoute.of(context)?.isCurrent != true) {
      return SuperwallPurchaseOutcome.failed;
    }
    return _buy(yearly: product.interval == 'year', product: product);
  }

  Future<SuperwallPurchaseOutcome> _buy({required bool yearly, SuperwallProduct? product}) async {
    final offer = _offer;
    if (_locked || _closed || !_presented || offer == null) return SuperwallPurchaseOutcome.failed;
    final price = yearly ? offer.yearly : offer.monthly;
    final action = yearly ? SuperwallPaywallActionAction.buyYearly : SuperwallPaywallActionAction.buyMonthly;
    if (price == null || (product != null && !_matches(product, offer))) {
      _emitAction(action, SuperwallPaywallActionOutcome.failed);
      return SuperwallPurchaseOutcome.failed;
    }
    // Never open a checkout that would charge at once under a free-trial button.
    if (context.read<UsageProvider>().subscription?.trialEligible != true) {
      _emitAction(action, SuperwallPaywallActionOutcome.failed);
      OmiFeedback.error(context, context.l10n.couldNotProcessSubscription);
      return SuperwallPurchaseOutcome.failed;
    }
    setState(() => _busy = true);
    PaywallCheckoutOutcome outcome;
    try {
      final start = widget.checkout ??
          (BuildContext context, PaywallPrice price, String tierId) => PaywallCheckout.start(
                context,
                priceId: price.priceId,
                plan: tierId,
                interval: price.interval,
                source: widget.source,
                trialDays: product?.trialDays ?? TrialPaywallPage.trialDays,
                currency: price.currency,
                superwallPaywall: true,
                onCheckoutSession: SuperwallPurchases.checkoutSession,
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
    switch (outcome) {
      case PaywallCheckoutOutcome.purchased:
        // Superwall closes the paywall once it has counted the purchase; this is only the net
        // under a finish that never arrives.
        _boughtTimer = Timer(const Duration(seconds: 4), () => _pop(true));
        return SuperwallPurchaseOutcome.purchased;
      case PaywallCheckoutOutcome.alreadyPaid:
        WidgetsBinding.instance.addPostFrameCallback((_) => _pop(false));
        return SuperwallPurchaseOutcome.cancelled;
      case PaywallCheckoutOutcome.cancelled:
        if (product == null && yearly && _placement != SuperwallService.checkoutAbandonedPlacement) {
          unawaited(_offerDecline());
        }
        return SuperwallPurchaseOutcome.cancelled;
      case PaywallCheckoutOutcome.failed:
        return SuperwallPurchaseOutcome.failed;
      case PaywallCheckoutOutcome.pending:
        return SuperwallPurchaseOutcome.pending;
    }
  }

  /// The decline paywall is offered once per visit, like today's paywall offers monthly once.
  Future<void> _offerDecline() async {
    if (_declineOffered || !mounted || _closed || _locked) return;
    _declineOffered = true;
    final bought = await (widget.decline ?? SuperwallPaywallPage.showDecline)(context, widget.source);
    if (bought) _pop(true);
  }

  @override
  Future<SuperwallRestoreOutcome> restore() async {
    if (_locked || _closed || !_presented) return SuperwallRestoreOutcome.failed;
    setState(() => _busy = true);
    RestoreOutcome outcome;
    try {
      outcome = await (widget.restore ?? context.read<UsageProvider>().restorePurchases)();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    switch (outcome) {
      case RestoreOutcome.paid:
        _emitAction(SuperwallPaywallActionAction.restore, SuperwallPaywallActionOutcome.purchased);
        if (mounted) OmiFeedback.confirm(context, context.l10n.unlimitedPlan);
        _boughtTimer = Timer(const Duration(seconds: 4), () => _pop(true));
        return SuperwallRestoreOutcome.paid;
      case RestoreOutcome.free:
        if (mounted) showRestoreNoPlanFeedback(context);
        _emitAction(SuperwallPaywallActionAction.restore, SuperwallPaywallActionOutcome.none);
        return SuperwallRestoreOutcome.free;
      case RestoreOutcome.failed:
        _emitAction(SuperwallPaywallActionAction.restore, SuperwallPaywallActionOutcome.failed);
        return SuperwallRestoreOutcome.failed;
    }
  }

  /// Busy meanwhile: no purchase starts on an account that is leaving.
  Future<void> _signOut() async {
    if (_locked || _closed || !mounted) return;
    setState(() => _busy = true);
    try {
      await widget.onSignOut!();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Widget _embedded(SuperwallPaywallCallbacks callbacks) {
    final custom = widget.paywall;
    if (custom != null) return custom(callbacks);
    return sw.PaywallView(
      placement: _placement,
      params: callbacks.params,
      onPresent: (info) => unawaited(() async {
        final experimentId = info.experiment?.id ?? '';
        var variantId = '';
        try {
          // The Dart PaywallInfo carries no variant; the confirmed assignment for its experiment does.
          final assignments = await sw.Superwall.shared.getAssignments();
          for (final assignment in assignments) {
            if (assignment.experimentId == experimentId) variantId = assignment.variant.id;
          }
        } catch (_) {} // omi-ux-allow: silent-catch -- an unknown variant blocks custom products and labels analytics with 0
        callbacks.onPresent(int.tryParse(experimentId) ?? 0, int.tryParse(variantId) ?? 0,
            paywall: info.identifier, products: info.productIds);
      }()),
      onFinished: (info, result, shouldDismiss) {
        if (!shouldDismiss) return;
        callbacks.onFinished(switch (result) {
          sw.PurchasedPaywallResult() => SuperwallPaywallFinish.purchased,
          sw.RestoredPaywallResult() => SuperwallPaywallFinish.restored,
          sw.DeclinedPaywallResult() => SuperwallPaywallFinish.declined,
        });
      },
      onSkip: (_) => callbacks.onSkip(),
      onError: (_) => callbacks.onError(),
    );
  }

  @override
  Widget build(BuildContext context) =>
      OmiEdgeToEdge(background: const ColoredBox(color: Colors.white), child: _page(context));

  Widget _page(BuildContext context) {
    final offer = _offer;
    final proByCode = context.select<UsageProvider, bool>(_proByCode);
    final locked = _busy || proByCode;
    // Rebuilt when this page is on top again, so a page that covered it (a call) stays where it is.
    if (ModalRoute.of(context)?.isCurrent == true && proByCode && !_busy && _boughtTimer == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _finishCode());
    }
    final codePending = context.select<UsageProvider, bool>((usage) => usage.codePending);
    if (ModalRoute.of(context)?.isCurrent == true && codePending && _presented && !locked) {
      WidgetsBinding.instance.addPostFrameCallback((_) => _checkCode());
    }
    final callbacks = SuperwallPaywallCallbacks(
      params: offer == null
          ? const {}
          : {
              ...SuperwallPaywallPage.placementParams(
                  source: widget.source, placement: _placement, hard: _openedHard, codeEntry: _codeEntry, offer: offer),
              if (_quoted case final product?) ...{
                'omi_custom_product_id': product.id,
                'omi_custom_trial_days': product.trialDays,
                'omi_custom_interval': product.interval,
              },
            },
      onPresent: _onPresent,
      onFinished: _onFinished,
      onSkip: () => _notShown(SuperwallPaywallFallbackReason.skipped),
      onError: () => _notShown(SuperwallPaywallFallbackReason.error),
    );
    return PopScope(
      // Before the paywall is on screen there is nothing to hold the reader on.
      canPop: !locked && !(_held && _presented),
      child: Scaffold(
        backgroundColor: Colors.white,
        body: Stack(
          fit: StackFit.expand,
          children: [
            if (_offer != null) _embedded(callbacks),
            // Released while open: the paywall was registered without a close control.
            // The paywall mirrors its header in right-to-left languages, with Restore across from this corner.
            if (_presented && _openedHard && !_held && !locked)
              PositionedDirectional(
                top: MediaQuery.paddingOf(context).top + 8,
                end: 12,
                child: Material(
                  color: Colors.white,
                  shape: const CircleBorder(),
                  elevation: 0.5,
                  child: IconButton(
                    key: const Key('superwall_paywall_released_close'),
                    tooltip: context.l10n.useFreePlan,
                    onPressed: () => _onFinished(SuperwallPaywallFinish.declined),
                    constraints: const BoxConstraints.tightFor(width: 44, height: 44),
                    icon: const Icon(Icons.close, color: Colors.black, size: 20),
                  ),
                ),
              ),
            // A paywall that opened soft keeps its own close control in this corner, even if the hold comes back.
            if (_presented && _openedHard && _held && !locked && widget.onSignOut != null)
              PositionedDirectional(
                top: MediaQuery.paddingOf(context).top + 8,
                end: 12,
                child: ConstrainedBox(
                  // Large text stops short of the paywall's centered "Omi Pro", about 80 wide.
                  constraints: BoxConstraints(maxWidth: MediaQuery.sizeOf(context).width / 2 - 12 - 40),
                  child: HeldAccountButton(
                    onSignOut: _signOut,
                    onAction: (action) => _emitAction(action, SuperwallPaywallActionOutcome.none),
                  ),
                ),
              ),
            if (!_presented || locked) const AbsorbPointer(child: Center(child: OmiSpinner())),
          ],
        ),
      ),
    );
  }
}
