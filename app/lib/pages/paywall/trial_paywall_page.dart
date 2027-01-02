import 'dart:async';
import 'dart:math' as math;

import 'package:clock/clock.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:intl/intl.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/payment.dart' as payment_api
    show confirmPaywallDeclineOfferShown, getPaywallDeclineOffer;
import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/paywall_decline_offer.dart';
import 'package:omi/pages/paywall/held_account_button.dart';
import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/settings/widgets/plans/play_plans_content.dart';
import 'package:omi/pages/settings/widgets/plans/prepaid_code_sheet.dart';
import 'package:omi/pages/paywall/paywall_pacing.dart';
import 'package:omi/pages/paywall/trial_paywall_proof.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/play_billing.dart';
import 'package:omi/services/experiments/onboarding_paywall_tests.dart';
import 'package:omi/services/experiments/paywall_decline_experiment.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Variant `trial`: a free-trial paywall shown once right after sign-up. A feature carousel, a
/// timeline of what happens on which date, the Unlimited feature list, month/year, and a
/// "Try for a formatted zero amount" button that opens the shared Stripe checkout with a trial. Light canvas on
/// purpose: it sits between the light onboarding steps. Prices come from the catalog.
class TrialPaywallPage extends StatefulWidget {
  const TrialPaywallPage({
    super.key,
    required this.source,
    this.offer,
    this.checkout,
    this.now,
    this.clock,
    this.onOfferPresented,
    this.declineOffer,
    this.confirmDeclineOfferShown,
    this.newOwnerCheckout,
    this.hold,
    this.onSignOut,
  });

  /// Days before the first charge; the backend only honors it for a first-time subscriber.
  static const int trialDays = 7;

  final String source;

  /// Called once, when the page first renders an offer the reader can buy from the provider that
  /// sells on this build (Stripe's catalog, or Google Play's offers). Never for a page that only
  /// loaded, or failed to load, its prices.
  final VoidCallback? onOfferPresented;

  /// Onboarding's hard arms (`PaywallHold`): while it is true and the page shows an offer the reader
  /// can buy, there is no close control and system back does nothing. Buying, a restore and a code
  /// still leave the page. A page that has no offer to show keeps its close control.
  final ValueListenable<bool>? hold;

  /// Signs the reader out from a held page, whose "Account" control ([HeldAccountButton]) needs it.
  final Future<void> Function()? onSignOut;

  /// Test seam: a fixed offer instead of the provider's catalog.
  final PaywallOffer? offer;

  /// Test seam: replaces [PaywallCheckout.start].
  final Future<PaywallCheckoutOutcome> Function(BuildContext context, PaywallPrice price, String tierId)? checkout;

  /// Test seam: replaces the server's decline-moment answer ([payment_api.getPaywallDeclineOffer]).
  final Future<PaywallDeclineOffer?> Function()? declineOffer;

  /// Test seam: confirms that the first-year sheet was shown.
  final Future<NewOwnerOffer?> Function()? confirmDeclineOfferShown;

  /// Test seam: replaces the first-year arm's checkout ([NewOwnerCloseOffer.startCheckout]).
  final Future<PaywallCheckoutOutcome> Function(BuildContext context, NewOwnerOffer offer)? newOwnerCheckout;

  /// Test seam: the clock the timeline dates are computed from.
  final DateTime? now;

  /// The time source when [now] is not pinned; tests move it across midnight.
  @visibleForTesting
  final Clock? clock;

  @override
  State<TrialPaywallPage> createState() => _TrialPaywallPageState();
}

enum _TrialTerms { unknown, freeTrial, chargedToday }

class _TrialPaywallPageState extends State<TrialPaywallPage> with WidgetsBindingObserver {
  final _slides = PageController(viewportFraction: 0.86);
  int _slide = 0;
  bool _yearly = true;
  bool _busy = false;
  bool _dismissed = false;
  bool _monthlyOffered = false;
  bool _offerReported = false;
  Timer? _dayTimer;
  Timer? _firstYearExpiryTimer;

  OnboardingPaywallArms? _arms;
  bool _readingArms = false;
  bool _termsExposed = false;

  _TrialTerms _termsFor(PaywallPrice? price, UsageProvider usage) {
    if (price == null || price.interval == 'year' || usage.playBilledPurchaser) return _TrialTerms.freeTrial;
    if (_arms == null) return _TrialTerms.unknown;
    return _arms!.yearlyOnly ? _TrialTerms.chargedToday : _TrialTerms.freeTrial;
  }

  Future<void> _readArms() async {
    if (_readingArms || _dismissed) return;
    setState(() => _readingArms = true);
    final arms = await OnboardingPaywallTests.read(assign: widget.source == 'onboarding', termsOnly: true)
        .timeout(const Duration(seconds: 4))
        .catchError((_) => null);
    if (!mounted || _dismissed) return;
    setState(() {
      _arms = arms;
      _readingArms = false;
    });
  }

  /// `$feature_flag_called` for the trial-terms arm, once, when this page shows an offer to a reader in it.
  void _exposeTerms() {
    final arm = _arms?.trialTerms;
    if (_termsExposed || !TrialTerms.arms.contains(arm)) return;
    _termsExposed = true;
    TrialTerms.recordExposure(arm!);
  }

  void _reportOffer() {
    if (_offerReported) return;
    _offerReported = true;
    widget.onOfferPresented?.call();
  }

  Clock get _clock => widget.clock ?? clock;

  /// The dates on the page are projections from today: redraw them when the local day changes.
  void _scheduleDayChange() {
    _dayTimer?.cancel();
    if (widget.now != null) return;
    final now = _clock.now();
    final midnight = DateTime(now.year, now.month, now.day + 1);
    _dayTimer = Timer(midnight.difference(now) + const Duration(seconds: 1), () {
      if (!mounted) return;
      setState(() {});
      _scheduleDayChange();
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed && mounted) {
      setState(() {});
      _scheduleDayChange();
    }
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    widget.hold?.addListener(_holdChanged);
    _scheduleDayChange();
    PaywallPacing.markShown();
    PaywallDeclineExperiment.takeArmOfferShown();
    // Read the new-owner price now, so it is on hand when the page closes (`NewOwnerCloseOffer`).
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final usage = context.read<UsageProvider>();
      if (usage.mayOfferNewOwnerPrice) unawaited(usage.loadNewOwnerOffer().catchError((_) => null));
    });
    if (widget.offer == null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (!mounted) return;
        final usage = context.read<UsageProvider>();
        if (usage.availablePlans == null) usage.loadAvailablePlans();
      });
    }
    if (widget.offer == null || OnboardingPaywallTests.overridden) {
      unawaited(_readArms());
    } else {
      _arms = const OnboardingPaywallArms();
    }
  }

  @override
  void dispose() {
    _dayTimer?.cancel();
    _firstYearExpiryTimer?.cancel();
    widget.hold?.removeListener(_holdChanged);
    WidgetsBinding.instance.removeObserver(this);
    _slides.dispose();
    super.dispose();
  }

  /// One operation at a time: a checkout or restore in flight owns the page until it settles, and
  /// nothing that settles after a dismissal may navigate again.
  bool get _locked => _busy || _dismissed;

  /// The page as last built holds the reader: it showed an offer while [TrialPaywallPage.hold] was true.
  bool _held = false;

  void _holdChanged() {
    if (mounted) setState(() {});
  }

  void _dismiss() {
    if (_locked || _held) return;
    _dismissed = true;
    PlatformManager.instance.analytics.upgradeModalDismissed();
    Navigator.of(context).pop(false);
  }

  Future<void> _signOut() async {
    if (_locked || !mounted) return;
    setState(() => _busy = true);
    try {
      await widget.onSignOut!();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _restore() async {
    if (_locked) return;
    setState(() => _busy = true);
    try {
      final outcome = await context.read<UsageProvider>().restorePurchases();
      if (!mounted || _dismissed) return;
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
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// The trial page only sells plans Google Play lists with a free-trial phase for this account; any
  /// plan without one sends the reader to the plain Play plans (price, Subscribe, renewal disclosure).
  static bool _everyPlayPlanHasTrial(UsageProvider usage) {
    final offers = usage.playOffers;
    if (offers == null) return false;
    final plans = [offers.monthly, offers.yearly].whereType<PlayPlanOffer>();
    return plans.isNotEmpty && plans.every((plan) => plan.trial != null && (plan.trialDays ?? 0) > 0);
  }

  /// A free-trial button may only open checkout while the backend still offers that trial.
  bool get _canCheckout => context.read<UsageProvider>().subscription?.trialEligible == true;

  /// The CTA. A reader back from the yearly checkout without buying is offered monthly, once.
  Future<void> _checkout(
      PaywallOffer offer, PaywallPrice price, _TrialTerms displayedTerms, Map<String, Object>? trialOffer) async {
    final outcome = await _purchase(offer, price, displayedTerms, trialOffer);
    if (price.interval == 'year' &&
        outcome == PaywallCheckoutOutcome.cancelled &&
        mounted &&
        _termsFor(offer.monthly, context.read<UsageProvider>()) == _TrialTerms.freeTrial) {
      await _offerMonthly(offer);
    }
  }

  /// The selected plan's checkout; null when none opened.
  Future<PaywallCheckoutOutcome?> _purchase(
      PaywallOffer offer, PaywallPrice price, _TrialTerms displayedTerms, Map<String, Object>? trialOffer) async {
    final usage = context.read<UsageProvider>();
    final terms = _termsFor(price, usage);
    if (_locked ||
        terms == _TrialTerms.unknown ||
        terms != displayedTerms ||
        (price.display != null) != usage.playBilledPurchaser) {
      return null;
    }
    final arm = usage.playBilledPurchaser ? null : _arms?.trialTerms;
    final trialDays = usage.playBilledPurchaser
        ? price.trialDays
        : terms == _TrialTerms.freeTrial
            ? TrialPaywallPage.trialDays
            : null;
    // Never open a checkout that would charge at once under a free-trial button.
    if (!_canCheckout) {
      OmiFeedback.error(context, context.l10n.couldNotProcessSubscription);
      return null;
    }
    setState(() => _busy = true);
    try {
      final start = widget.checkout ??
          (BuildContext context, PaywallPrice price, String tierId) => PaywallCheckout.start(
                context,
                priceId: price.priceId,
                plan: tierId,
                interval: price.interval,
                source: widget.source,
                trialDays: trialDays,
                trialOffer: trialOffer,
                currency: price.currency,
              );
      final outcome = await start(context, price, offer.tierId);
      if (TrialTerms.arms.contains(arm)) {
        const TypedEvents().emit(PaywallTrialTermsCheckout(
          arm: arm == TrialTerms.yearlyOnly
              ? PaywallTrialTermsCheckoutArm.yearlyOnly
              : PaywallTrialTermsCheckoutArm.control,
          interval: price.interval == 'year'
              ? PaywallTrialTermsCheckoutInterval.year
              : PaywallTrialTermsCheckoutInterval.month,
          trial: trialDays != null,
          outcome: switch (outcome) {
            PaywallCheckoutOutcome.purchased => PaywallTrialTermsCheckoutOutcome.purchased,
            PaywallCheckoutOutcome.cancelled => PaywallTrialTermsCheckoutOutcome.cancelled,
            _ => PaywallTrialTermsCheckoutOutcome.failed,
          },
        ));
      }
      if (mounted &&
          !_dismissed &&
          (outcome == PaywallCheckoutOutcome.purchased || outcome == PaywallCheckoutOutcome.alreadyPaid)) {
        _dismissed = true;
        Navigator.of(context).pop(outcome == PaywallCheckoutOutcome.purchased);
      }
      return outcome;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  /// "Not ready for a year?", once per page. Its button runs the Monthly card's checkout.
  Future<void> _offerMonthly(PaywallOffer offer) async {
    final monthly = offer.monthly;
    if (_monthlyOffered || monthly == null || !mounted || _locked) return;
    final playBilled = context.read<UsageProvider>().playBilledPurchaser;
    if (playBilled && monthly.trialDays == null) return;
    final trialDays = playBilled ? monthly.trialDays! : TrialPaywallPage.trialDays;
    _monthlyOffered = true;
    // Leaving before the success page does not prove nothing was bought: ask the server first.
    final usage = context.read<UsageProvider>();
    setState(() => _busy = true);
    try {
      await usage.fetchSubscription(fresh: true).timeout(const Duration(seconds: 4));
    } catch (_) {
      return;
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (!mounted ||
        _dismissed ||
        usage.error != null ||
        usage.subscription == null ||
        usage.subscription!.subscription.plan.isPaid ||
        !usage.subscription!.trialEligible ||
        !usage.showSubscriptionUI) {
      return;
    }
    final uid = SharedPreferencesUtil().uid;
    final arm = await _declineArm(offer, playBilled || usage.buysThroughPlay);
    if (!mounted || _dismissed || ModalRoute.of(context)?.isCurrent != true || SharedPreferencesUtil().uid != uid) {
      return;
    }
    if (usage.playBilledPurchaser != playBilled || _termsFor(monthly, usage) != _TrialTerms.freeTrial) return;
    if (arm?.arm == PaywallDeclineArm.firstYear) {
      final newOwner = arm!.newOwnerOffer;
      if (newOwner != null) {
        final now = _clock.now();
        if (newOwner.isOpenAt(now) || (newOwner.canStart && newOwner.expiresAt?.isAfter(now) == true)) {
          final fallback = await _offerFirstYear(uid, newOwner);
          if (!fallback ||
              !mounted ||
              _locked ||
              ModalRoute.of(context)?.isCurrent != true ||
              SharedPreferencesUtil().uid != uid ||
              usage.playBilledPurchaser != playBilled ||
              _termsFor(monthly, usage) != _TrialTerms.freeTrial) {
            return;
          }
        }
        if (newOwner.state == NewOwnerOfferState.expired) {
          PaywallDeclineExperiment.recordExposure(uid, PaywallDeclineArm.firstYear);
        }
      }
    } else if (arm?.arm case final assigned?) {
      PaywallDeclineExperiment.recordExposure(uid, assigned);
      if (assigned == PaywallDeclineArm.longTrial) return _offerLongTrial(offer);
    }
    final control = arm?.arm == PaywallDeclineArm.control;
    if (control) const TypedEvents().emit(const PaywallDeclineOfferShown(arm: PaywallDeclineOfferShownArm.control));
    final trial = usage.subscription?.trialEligible == true;
    const TypedEvents().emit(PaywallMonthlyFallbackShown(trial: trial));
    Map<String, Object>? trialOffer;
    final accepted = await showOmiSurfaceSheet<bool>(
      context: context,
      surface: () => _Paper.card,
      builder: (_) => OmiSheetScaffold(
        showCloseButton: false,
        padding: EdgeInsets.zero,
        child: _MonthlyOffer(
            price: monthly, trialDays: trialDays, plan: offer.tierId, onTap: (value) => trialOffer = value),
      ),
    );
    if (accepted != true) {
      const TypedEvents().emit(PaywallMonthlyFallbackDismissed(trial: trial));
      if (control) {
        const TypedEvents().emit(const PaywallDeclineOfferDismissed(arm: PaywallDeclineOfferDismissedArm.control));
      }
      return;
    }
    PaywallCheckoutOutcome? outcome;
    if (mounted && !_locked) {
      setState(() => _yearly = false);
      outcome = await _purchase(offer, monthly, _TrialTerms.freeTrial, trialOffer);
    }
    // After the checkout settles, so the event carries what happened, not just the tap.
    const TypedEvents().emit(PaywallMonthlyFallbackAccepted(
      trial: trial,
      outcome: switch (outcome) {
        PaywallCheckoutOutcome.purchased => PaywallMonthlyFallbackAcceptedOutcome.purchased,
        PaywallCheckoutOutcome.cancelled => PaywallMonthlyFallbackAcceptedOutcome.cancelled,
        // A pending Play payment has not been paid yet; the closed enum has no pending value.
        PaywallCheckoutOutcome.failed ||
        PaywallCheckoutOutcome.pending ||
        PaywallCheckoutOutcome.alreadyPaid ||
        null =>
          PaywallMonthlyFallbackAcceptedOutcome.failed,
      },
    ));
    if (control) _declineAccepted(PaywallDeclineOfferAcceptedArm.control, outcome);
  }

  /// The decline-moment arm (`PaywallDeclineExperiment`), asked once the reader is back from the yearly
  /// checkout. Null (the shipped monthly sheet, no exposure) for a Google Play build, a reader the server
  /// leaves out, a failed or slow read, or a long-trial answer this build cannot show.
  Future<PaywallDeclineOffer?> _declineArm(PaywallOffer offer, bool buysThroughPlay) async {
    if (buysThroughPlay) return null;
    final PaywallDeclineOffer? answer;
    setState(() => _busy = true);
    try {
      answer = await _readDeclineOffer();
    } finally {
      if (mounted) setState(() => _busy = false);
    }
    if (answer?.arm == PaywallDeclineArm.longTrial &&
        (answer!.trialDays != TrialUpsellSheet.trialDays || offer.yearly == null)) {
      return null;
    }
    return answer;
  }

  /// Arm B: the yearly plan with a 30-day free trial, on the onboarding downsell's sheet.
  Future<void> _offerLongTrial(PaywallOffer offer) async {
    PaywallDeclineExperiment.markArmOfferShown();
    const TypedEvents().emit(const PaywallDeclineOfferShown(arm: PaywallDeclineOfferShownArm.longTrial));
    PaywallCheckoutOutcome? outcome;
    final started = await showOmiSheet<bool>(
      context: context,
      showCloseButton: false,
      builder: (_) => TrialUpsellContent(
        offer: offer,
        price: offer.yearly!,
        source: widget.source,
        downsell: false,
        checkout: widget.checkout,
        onOutcome: (value) => outcome = value,
      ),
    );
    _declineAnswered(PaywallDeclineArm.longTrial, outcome, bought: started == true);
  }

  /// Arm C: the first year at the new-owner price, in the reader's own window.
  /// Returns true when the page should offer the monthly fallback.
  Future<bool> _offerFirstYear(String uid, NewOwnerOffer preview) async {
    final confirmation = Completer<NewOwnerOffer?>();
    var fallback = false;
    var scheduled = false;
    final claimed = await showOmiSheet<bool>(
      context: context,
      showCloseButton: false,
      builder: (sheetContext) {
        if (!scheduled) {
          scheduled = true;
          final route = ModalRoute.of(sheetContext);
          bool sheetIsCurrent() =>
              mounted && !_dismissed && route?.isCurrent == true && SharedPreferencesUtil().uid == uid;
          void showMonthlyFallback() {
            if (!sheetIsCurrent()) return;
            fallback = true;
            route?.navigator?.pop();
          }

          WidgetsBinding.instance.addPostFrameCallback((_) async {
            if (!sheetIsCurrent()) {
              confirmation.complete(null);
              return;
            }
            PaywallDeclineExperiment.markArmOfferShown();
            PaywallDeclineExperiment.recordExposure(uid, PaywallDeclineArm.firstYear);
            const TypedEvents().emit(const PaywallDeclineOfferShown(arm: PaywallDeclineOfferShownArm.firstYear199));
            var offer = preview.canStart ? await _confirmFirstYearShown() : preview;
            if (offer == null && sheetIsCurrent()) {
              offer = await _recoverFirstYearOffer();
            }
            confirmation.complete(offer);
            if (!sheetIsCurrent()) return;

            final now = _clock.now();
            if (offer == null || !offer.isOpenAt(now)) {
              showMonthlyFallback();
            } else {
              _firstYearExpiryTimer = Timer(offer.expiresAt!.difference(now), showMonthlyFallback);
            }
          });
        }
        return FutureBuilder<NewOwnerOffer?>(
          future: confirmation.future,
          builder: (_, snapshot) {
            final offer = snapshot.data ?? preview;
            return NewOwnerOfferSheet(
              offer: offer,
              claimEnabled: offer.isOpenAt(_clock.now()),
              claimPending: preview.canStart && snapshot.connectionState == ConnectionState.waiting,
            );
          },
        );
      },
    );
    _firstYearExpiryTimer?.cancel();
    _firstYearExpiryTimer = null;
    PaywallCheckoutOutcome? outcome;
    if (claimed == true && mounted && !_dismissed && SharedPreferencesUtil().uid == uid) {
      setState(() => _busy = true);
      try {
        final offer = await confirmation.future;
        if (!mounted || _dismissed || SharedPreferencesUtil().uid != uid) return false;
        if (offer != null && offer.isOpenAt(_clock.now())) {
          outcome = await (widget.newOwnerCheckout ??
              (context, offer) =>
                  NewOwnerCloseOffer.startCheckout(context, offer, source: widget.source))(context, offer);
        } else {
          fallback = true;
        }
      } finally {
        if (mounted) setState(() => _busy = false);
      }
    }
    _declineAnswered(PaywallDeclineArm.firstYear, outcome, bought: outcome == PaywallCheckoutOutcome.purchased);
    return fallback;
  }

  Future<NewOwnerOffer?> _recoverFirstYearOffer() async {
    // A timed-out confirmation can still have committed. Read once without opening another window.
    final answer = await _readDeclineOffer();
    final offer = answer?.newOwnerOffer;
    return answer?.arm == PaywallDeclineArm.firstYear && offer?.isOpenAt(_clock.now()) == true ? offer : null;
  }

  Future<PaywallDeclineOffer?> _readDeclineOffer() async {
    try {
      return await (widget.declineOffer ?? payment_api.getPaywallDeclineOffer)().timeout(const Duration(seconds: 3));
    } catch (_) {
      return null;
    }
  }

  Future<NewOwnerOffer?> _confirmFirstYearShown() async {
    try {
      final offer = await (widget.confirmDeclineOfferShown ?? payment_api.confirmPaywallDeclineOfferShown)()
          .timeout(const Duration(seconds: 4));
      return offer?.isOpenAt(_clock.now()) == true ? offer : null;
    } catch (_) {
      return null;
    }
  }

  /// A purchase closes the page like the main button's; otherwise the reader is back on the page.
  void _declineAnswered(PaywallDeclineArm arm, PaywallCheckoutOutcome? outcome, {required bool bought}) {
    final wire = arm == PaywallDeclineArm.longTrial
        ? PaywallDeclineOfferAcceptedArm.longTrial
        : PaywallDeclineOfferAcceptedArm.firstYear199;
    if (outcome == null) {
      const TypedEvents().emit(PaywallDeclineOfferDismissed(
          arm: arm == PaywallDeclineArm.longTrial
              ? PaywallDeclineOfferDismissedArm.longTrial
              : PaywallDeclineOfferDismissedArm.firstYear199));
    } else {
      _declineAccepted(wire, outcome);
    }
    final paid = bought || outcome == PaywallCheckoutOutcome.alreadyPaid;
    if (paid && mounted && !_dismissed) {
      _dismissed = true;
      Navigator.of(context).pop(outcome == PaywallCheckoutOutcome.purchased);
    }
  }

  static void _declineAccepted(PaywallDeclineOfferAcceptedArm arm, PaywallCheckoutOutcome? outcome) {
    const TypedEvents().emit(PaywallDeclineOfferAccepted(
      arm: arm,
      outcome: switch (outcome) {
        PaywallCheckoutOutcome.purchased => PaywallDeclineOfferAcceptedOutcome.purchased,
        PaywallCheckoutOutcome.cancelled => PaywallDeclineOfferAcceptedOutcome.cancelled,
        PaywallCheckoutOutcome.failed ||
        PaywallCheckoutOutcome.pending ||
        PaywallCheckoutOutcome.alreadyPaid ||
        null =>
          PaywallDeclineOfferAcceptedOutcome.failed,
      },
    ));
  }

  @override
  Widget build(BuildContext context) =>
      OmiEdgeToEdge(background: const ColoredBox(color: _Paper.background), child: _page(context));

  Widget _page(BuildContext context) {
    final l10n = context.l10n;
    final top = MediaQuery.paddingOf(context).top;
    final bottom = MediaQuery.paddingOf(context).bottom;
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
    final now = widget.now ?? _clock.now();
    final dateFormat = DateFormat.yMMMd(Localizations.localeOf(context).toString());
    String onDay(int days) => dateFormat.format(now.add(Duration(days: days)));
    final slides = _slideSpecs(l10n);
    // At accessibility text sizes the pinned footer would fill the screen, so the cancel note and the
    // code hint scroll with the page there; at every other size they stay pinned under the button.
    final notesScroll = _accessibilityText(context);
    final canRedeemCode = context.select<UsageProvider, bool>((usage) => usage.canRedeemPrepaidCode);
    final playBilled = context.select<UsageProvider, bool>((usage) => usage.playBilledPurchaser);
    final notes = [
      // Google Play readers: renewal at the shown price, managed and cancelled in Google Play (Terms and
      // Privacy stay in this page's own footer).
      if (playBilled)
        const PlayBillingDisclosure(color: _Paper.textSecondary, legalLinks: false)
      else
        Text(
          l10n.paywallTrialCancelNote,
          textAlign: TextAlign.center,
          style: _Paper.label(size: 13, color: _Paper.success, weight: FontWeight.w600),
        ),
      const SizedBox(height: 4),
      // Shopify buyers with an included year land here, not on the plans sheet with
      // its code field; their code goes in Stripe Checkout's promotion code box.
      // Server switch on, or a Google Play build: redeem a prepaid code right here, no card.
      if (canRedeemCode)
        IgnorePointer(
          ignoring: _locked,
          child: PrepaidCodeEntry(
            center: true,
            // Stripe Checkout takes a discount code; Google Play cannot.
            prepaidOnly: playBilled,
            style: _Paper.label(size: 13, color: _Paper.textSecondary),
            // Redeemed: the reader is Pro now, so close the paywall the way a restored purchase does.
            onRedeemed: () {
              if (!mounted || _dismissed) return;
              _dismissed = true;
              Navigator.of(context).pop(true);
            },
          ),
        )
      else if (!playBilled)
        Text(
          l10n.paywallTrialCodeHint,
          key: const Key('trial_paywall_code_hint'),
          textAlign: TextAlign.center,
          style: _Paper.label(size: 13, color: _Paper.textSecondary),
        ),
    ];
    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, _) {
        // Popped from outside (the host navigated away): the widget stays mounted through the exit
        // animation, so mark it dismissed now and let any pending checkout or restore settle silently.
        if (didPop) {
          _dismissed = true;
          return;
        }
        _dismiss();
      },
      // The paper is always light, so the system bars keep dark icons in dark mode too. Android's
      // navigation bar takes the paper's colour; the stock style paints it black.
      child: AnnotatedRegion<SystemUiOverlayStyle>(
        value: SystemUiOverlayStyle.dark.copyWith(
          systemNavigationBarColor: _Paper.background,
          systemNavigationBarIconBrightness: Brightness.dark,
        ),
        child: Scaffold(
          backgroundColor: _Paper.background,
          body: OmiReadableWidth(
            child: Consumer<UsageProvider>(
              builder: (context, usage, _) {
                // Google Play did not list the free-trial offer for this account: sell the base plan with
                // honest copy instead of a trial button that cannot start a trial.
                if (widget.offer == null &&
                    usage.playBilledPurchaser &&
                    usage.playOffers != null &&
                    (usage.subscription?.trialEligible != true || !_everyPlayPlanHasTrial(usage))) {
                  _held = false;
                  _reportOffer();
                  return SafeArea(
                    child: Column(
                      children: [
                        Align(
                          alignment: Alignment.centerRight,
                          child: IconButton(
                            key: const Key('trial_paywall_play_close'),
                            icon: const Icon(Icons.close),
                            tooltip: MaterialLocalizations.of(context).closeButtonTooltip,
                            onPressed: _dismiss,
                          ),
                        ),
                        Expanded(
                          child: PlayPlansContent(
                            analyticsSource: widget.source,
                            onPurchased: () {
                              _dismissed = true;
                              Navigator.of(context).pop(true);
                            },
                          ),
                        ),
                      ],
                    ),
                  );
                }
                final offer = widget.offer ?? PaywallOffer.forUsage(usage);
                // Held only with something to buy on screen: a page that could not load its prices is
                // never a dead end.
                _held = widget.hold?.value == true && offer != null;
                if (offer != null) {
                  _reportOffer();
                  if (!usage.playBilledPurchaser) _exposeTerms();
                }
                final loading = offer == null &&
                    widget.offer == null &&
                    (usage.isLoadingPlans || usage.playOffersLoading || usage.billingProviderPending);
                final yearly = offer?.yearly;
                final monthly = offer?.monthly;
                final selected = _yearly ? (yearly ?? monthly) : (monthly ?? yearly);
                // Yearly-only arm with monthly picked: no free days, so no trial timeline, date or $0 button.
                final terms = _termsFor(selected, usage);
                final termsUnknown = terms == _TrialTerms.unknown;
                // Google Play readers: Play's own trial length for the selected plan, never the constant.
                final trialDays =
                    (usage.playBilledPurchaser ? selected?.trialDays : null) ?? TrialPaywallPage.trialDays;
                // Until Play's offer has loaded (or when it failed) a Play reader sees no trial length,
                // date or timeline: there is no Play trial to describe yet. The same holds on Android
                // while the billing provider is still unknown: the reader may turn out to be Play-billed.
                final playTrialUnknown = (widget.offer == null && usage.billingProviderUnknown) ||
                    (usage.playBilledPurchaser && selected?.trialDays == null);
                final currency = selected?.currency ?? 'usd';
                final zero = formatBillingPrice(0, currency);
                // App Review 3.1.2: the amount billed is the most prominent price. Yearly leads with the
                // yearly charge; its per-month equivalent is the smaller line under it. Google Play readers
                // see Play's own strings only, so nothing is computed next to them.
                final perMonth = !usage.playBilledPurchaser;
                final yearlySavingPercent = perMonth ? offer?.yearlySavingPercent : null;
                final monthlyEquivalent = perMonth && selected?.interval == 'year' && !notesScroll
                    ? l10n.paywallTrialPerMonth(selected!.formattedPerMonth)
                    : null;
                final firstCharge = selected != null &&
                        terms == _TrialTerms.freeTrial &&
                        !playTrialUnknown &&
                        usage.subscription?.trialEligible == true
                    ? l10n.paywallTrialFirstChargeOn(onDay(trialDays))
                    : null;
                final priceTerms = selected == null
                    ? null
                    : switch (terms) {
                        _TrialTerms.unknown => _readingArms ? selected.recurringLabel(context) : l10n.unableToLoadPlans,
                        _TrialTerms.chargedToday => l10n.paywallTrialChargedToday(selected.recurringLabel(context)),
                        _TrialTerms.freeTrial => selected.trialLabel(context, trialDays),
                      };
                final action = switch (terms) {
                  _TrialTerms.unknown => _readingArms ? l10n.loading : l10n.tryAgain,
                  _TrialTerms.chargedToday => l10n.subscribe,
                  _TrialTerms.freeTrial when !usage.playBilledPurchaser => l10n.paywallTrialCta(zero),
                  _TrialTerms.freeTrial =>
                    selected?.trialDisplay != null ? l10n.paywallTrialCta(selected!.trialDisplay!) : l10n.subscribe,
                };
                final variant = playBilled ? 'trial' : _arms?.trialTerms ?? 'trial';
                return Column(
                  children: [
                    Padding(
                      padding: EdgeInsets.only(top: top + OmiSpacing.xs),
                      child: _Header(
                        onClose: _held ? null : _dismiss,
                        // Like Superwall's page: no leaving in the middle of a checkout, restore or sign-out.
                        onSignOut: widget.onSignOut == null || _locked ? null : _signOut,
                        onRestore: _restore,
                        brand: l10n.paywallTrialBrand,
                      ),
                    ),
                    Expanded(
                      child: ListView(
                        padding: const EdgeInsets.only(bottom: OmiSpacing.md),
                        clipBehavior: Clip.hardEdge,
                        children: [
                          const SizedBox(height: 18),
                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 24),
                            // No trial on the selected plan: the trial headline would not be true.
                            child: Text(
                                switch (terms) {
                                  _TrialTerms.freeTrial when widget.source == 'phone_calls' =>
                                    l10n.paywallPhoneCallsHeadline,
                                  _TrialTerms.freeTrial => l10n.paywallTrialHeadline,
                                  _ => l10n.paywallPlanHeadline,
                                },
                                textAlign: TextAlign.center,
                                style: _Paper.headline(30)),
                          ),
                          const SizedBox(height: 20),
                          SizedBox(
                            // On a short window (a foldable) the whole card and its dots show above the price;
                            // the largest text sizes need the full height for the caption.
                            height: MediaQuery.sizeOf(context).height - top < 600 && !notesScroll ? 170 : 250,
                            child: PageView.builder(
                              controller: _slides,
                              itemCount: slides.length,
                              onPageChanged: (index) => setState(() => _slide = index),
                              itemBuilder: (context, index) => Padding(
                                padding: const EdgeInsets.symmetric(horizontal: 6),
                                child: _SlideCard(spec: slides[index]),
                              ),
                            ),
                          ),
                          const SizedBox(height: 14),
                          _Dots(count: slides.length, current: _slide),
                          const SizedBox(height: 22),
                          if (terms != _TrialTerms.freeTrial)
                            const SizedBox.shrink()
                          else if (playTrialUnknown)
                            loading
                                ? const Padding(
                                    key: Key('trial_paywall_timeline_pending'),
                                    padding: EdgeInsets.symmetric(horizontal: 16),
                                    child: _Skeleton(height: 120),
                                  )
                                : const SizedBox.shrink()
                          else
                            _Card(
                              key: const Key('trial_paywall_timeline'),
                              child: Column(
                                children: [
                                  _TimelineRow(
                                    icon: Icons.lock_open_rounded,
                                    title: l10n.paywallTrialTodayTitle,
                                    body: l10n.paywallTrialTodayBody,
                                    date: onDay(0),
                                    emphasis: _TimelineEmphasis.first,
                                  ),
                                  _TimelineRow(
                                    icon: Icons.check_circle_outline_rounded,
                                    title: l10n.paywallTrialInDaysTitle(trialDays),
                                    body: selected?.trialLabel(context, trialDays) ?? l10n.paywallTrialEndsBody,
                                    date: onDay(trialDays),
                                    emphasis: _TimelineEmphasis.plain,
                                    last: true,
                                  ),
                                ],
                              ),
                            ),
                          const SizedBox(height: 16),
                          _Card(
                            child: Column(
                              children: [
                                _FeatureRow(
                                    icon: Icons.description_outlined, label: l10n.paywallTrialSlideSummariesTitle),
                                _FeatureRow(
                                    icon: Icons.graphic_eq_rounded, label: l10n.paywallTrialSlideTranscriptionTitle),
                                _FeatureRow(icon: Icons.auto_awesome_outlined, label: l10n.paywallTrialFeatureModels),
                                _FeatureRow(
                                    icon: Icons.record_voice_over_outlined, label: l10n.paywallTrialSlideSpeakersTitle),
                                _FeatureRow(
                                    icon: Icons.chat_bubble_outline_rounded,
                                    label: l10n.paywallTrialFeatureAsk,
                                    last: true),
                              ],
                            ),
                          ),
                          const SizedBox(height: 16),
                          TrialPaywallProof(
                            oneQuote: notesScroll,
                            labelStyle: _Paper.label(size: 13, color: _Paper.textSecondary, weight: FontWeight.w600),
                            quoteStyle: _Paper.label(size: 16, weight: FontWeight.w600),
                            byStyle: _Paper.body(size: 13),
                          ),
                          const SizedBox(height: 16),
                          Padding(
                            padding: const EdgeInsets.symmetric(horizontal: 16),
                            child: loading
                                ? const Row(children: [
                                    Expanded(child: _Skeleton(height: 96)),
                                    SizedBox(width: 10),
                                    Expanded(child: _Skeleton(height: 96)),
                                  ])
                                : offer == null
                                    ? (usage.playBilledPurchaser || usage.billingProviderFailed
                                        ? const PlayPlansError()
                                        : Text(l10n.unableToLoadPlans,
                                            textAlign: TextAlign.center, style: _Paper.body()))
                                    : IgnorePointer(
                                        // The CTA captures the selected price before the
                                        // session request resolves. Letting a card change
                                        // the selection in that window redraws the terms
                                        // for one plan while the other plan's cart opens.
                                        ignoring: _locked,
                                        child: _PlanCards(
                                          stacked: notesScroll,
                                          children: [
                                            if (monthly != null)
                                              _PlanCard(
                                                key: const Key('trial_paywall_monthly'),
                                                title: l10n.billingMonthly,
                                                price: perMonth
                                                    ? l10n.paywallTrialPerMonth(monthly.formattedPerMonth)
                                                    : monthly.formatted,
                                                footnote: _termsFor(monthly, usage) == _TrialTerms.chargedToday
                                                    ? l10n.paywallTrialMonthlyNoTrial
                                                    : l10n.paywallTrialBilledMonthly,
                                                selected: !_yearly || yearly == null,
                                                onTap: () => setState(() => _yearly = false),
                                              ),
                                            if (yearly != null)
                                              _PlanCard(
                                                key: const Key('trial_paywall_yearly'),
                                                title: l10n.billingYearly,
                                                price: perMonth ? yearly.recurringLabel(context) : yearly.formatted,
                                                // Play gives no "per month" or "saving" string; computed
                                                // amounts are never shown next to Play's own prices.
                                                footnote: perMonth
                                                    ? l10n.paywallTrialPerMonth(yearly.formattedPerMonth)
                                                    : l10n.paywallTrialBilledYearly,
                                                saving: yearlySavingPercent == null
                                                    ? null
                                                    : l10n.paywallTrialSavePercent(yearlySavingPercent),
                                                selected: _yearly || monthly == null,
                                                onTap: () => setState(() => _yearly = true),
                                              ),
                                          ],
                                        ),
                                      ),
                          ),
                          if (notesScroll)
                            Padding(
                              padding: const EdgeInsets.fromLTRB(20, 16, 20, 0),
                              child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: notes),
                            ),
                        ],
                      ),
                    ),
                    _Footer(
                      key: const Key('trial_paywall_footer'),
                      accessibilityText: notesScroll,
                      padding: EdgeInsets.fromLTRB(20, 8, 20, bottom + 8),
                      offer: [
                        if (selected != null) ...[
                          Text(
                            priceTerms!,
                            key: const Key('trial_paywall_price_terms'),
                            textAlign: TextAlign.center,
                            style: OmiType.subhead.copyWith(color: _Paper.text, fontWeight: FontWeight.w600),
                          ),
                          // The yearly per-month equivalent, smaller, under the charge. At accessibility sizes
                          // the yearly card carries it so the price line and the button keep the first screen.
                          if (monthlyEquivalent != null) ...[
                            const SizedBox(height: 2),
                            Text(
                              monthlyEquivalent,
                              key: const Key('trial_paywall_price_per_month'),
                              textAlign: TextAlign.center,
                              style: _Paper.body(size: 12, color: _Paper.textSecondary),
                            ),
                          ],
                          // The dated timeline sits under the carousel, so its charge row is under this footer on
                          // most phones (and scrolls away at accessibility sizes): the first charge's date stays
                          // beside the button at every text size. It is an estimate for a trial started today (the
                          // timeline's own date), shown only while the reader can still start the trial.
                          if (firstCharge != null) ...[
                            Text(
                              firstCharge,
                              key: const Key('trial_paywall_first_charge_date'),
                              textAlign: TextAlign.center,
                              style: _Paper.body(size: 12, color: _Paper.textSecondary, height: 1.2),
                            ),
                          ],
                          const SizedBox(height: 10),
                        ],
                        _Button(
                          key: const Key('trial_paywall_cta'),
                          // Google Play readers: Play's own trial-phase string, never an app-formatted zero.
                          label: action,
                          busy: _busy,
                          onPressed: offer == null || selected == null || _locked
                              ? null
                              : termsUnknown
                                  ? (_readingArms ? null : _readArms)
                                  : () => _checkout(
                                      offer,
                                      selected,
                                      terms,
                                      terms != _TrialTerms.freeTrial
                                          ? null
                                          : selected.trialOfferAtTap(
                                              context,
                                              variant: variant,
                                              plan: offer.tierId,
                                              days: trialDays,
                                              priceTerms: priceTerms!,
                                              action: action,
                                              firstCharge: firstCharge,
                                              monthlyEquivalent: monthlyEquivalent,
                                              renewalTerms:
                                                  playBilled ? l10n.playRenewalTerms : l10n.paywallTrialCancelNote,
                                              billingNote: playBilled ? l10n.playBilledByGoogle : null,
                                            )),
                        ),
                        if (!notesScroll) ...[const SizedBox(height: 10), ...notes],
                      ],
                      // Like the plan cards: nothing on the page reacts while a checkout or restore runs.
                      legal: IgnorePointer(ignoring: _locked, child: const _LegalLinks()),
                    ),
                  ],
                );
              },
            ),
          ),
        ),
      ),
    );
  }

  List<_SlideSpec> _slideSpecs(dynamic l10n) => [
        _SlideSpec(
          caption: l10n.paywallTrialSlideSummariesTitle,
          colors: const [Color(0xFF1F2937), Color(0xFF4B5563)], // omi-ux-allow: color-literal -- fixed card gradient
          art: _SummaryArt(body: l10n.paywallTrialSlideSummariesBody),
        ),
        _SlideSpec(
          caption: l10n.paywallTrialSlideTranscriptionTitle,
          colors: const [Color(0xFF5CC8F5), Color(0xFF5B7CF0)], // omi-ux-allow: color-literal -- fixed card gradient
          art: _ChipArt(labels: [
            l10n.paywallTrialChipDetails,
            l10n.paywallTrialChipSpeakers,
            l10n.paywallTrialChipNoise,
            l10n.paywallTrialChipAccents,
            l10n.paywallTrialChipJargon,
          ]),
        ),
        _SlideSpec(
          caption: l10n.paywallTrialSlideSpeakersTitle,
          colors: const [Color(0xFF7ED957), Color(0xFF2FB24C)], // omi-ux-allow: color-literal -- fixed card gradient
          art: const _SpeakersArt(),
        ),
        _SlideSpec(
          caption: l10n.paywallTrialSlideAskTitle,
          colors: const [Color(0xFFF5A35C), Color(0xFFE85D5D)], // omi-ux-allow: color-literal -- fixed card gradient
          art: _BubbleArt(lines: [
            l10n.paywallTrialBubbleFollowUp,
            l10n.paywallTrialBubbleConflicts,
            l10n.paywallTrialBubbleBlockers,
          ]),
        ),
        _SlideSpec(
          caption: l10n.paywallTrialSlideAppsTitle,
          colors: const [Color(0xFFD8E25A), Color(0xFFE2B23A)], // omi-ux-allow: color-literal -- fixed card gradient
          art: const _AppsArt(),
        ),
      ];
}

/// The first iOS accessibility text size (AX1); Android's largest font sizes reach it too.
const _accessibilityScale = 1.6;

/// iOS accessibility text sizes (AX1 and up) and Android's largest font sizes.
bool _accessibilityText(BuildContext context) => MediaQuery.textScalerOf(context).scale(1) >= _accessibilityScale;

/// The pinned offer at the bottom of the page: price line, button, then the legal links.
///
/// At accessibility text sizes its text stops growing at [_footerMaxScale] and it takes at most
/// [_footerMaxHeight] of the screen, so the whole price line and the button are on the first screen
/// together and the page above keeps room. If a long translation still does not fit, the price line and
/// button shrink together as one block rather than either being cut off; the legal links scroll inside
/// the footer under the button. Everything above the footer keeps the reader's full text size.
class _Footer extends StatelessWidget {
  const _Footer(
      {super.key, required this.accessibilityText, required this.padding, required this.offer, required this.legal});

  final bool accessibilityText;
  final EdgeInsets padding;
  final List<Widget> offer;
  final Widget legal;

  @override
  Widget build(BuildContext context) {
    if (!accessibilityText) {
      return Padding(
        padding: padding,
        child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: [...offer, legal]),
      );
    }
    final screen = MediaQuery.sizeOf(context);
    final maxHeight = screen.height * _footerMaxHeight;
    final width = math.min(screen.width, OmiReadableWidth.page) - padding.horizontal;
    return ConstrainedBox(
      constraints: BoxConstraints(maxHeight: maxHeight),
      child: MediaQuery.withClampedTextScaling(
        maxScaleFactor: _footerMaxScale,
        child: Padding(
          padding: padding,
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              // The legal links keep their own height; the offer takes the rest and scales down to fit it.
              Flexible(
                child: FittedBox(
                  fit: BoxFit.scaleDown,
                  child: SizedBox(
                    width: width,
                    child: Column(crossAxisAlignment: CrossAxisAlignment.stretch, children: offer),
                  ),
                ),
              ),
              legal,
            ],
          ),
        ),
      ),
    );
  }
}

/// The footer's largest text scale at accessibility sizes (AX5 body text draws at 29pt there instead of
/// 53pt): the most at which the German renewal line and the button fit half of a 320x568 phone.
const _footerMaxScale = 1.7;

/// The footer's share of the screen height at accessibility text sizes.
const _footerMaxHeight = 0.5;

/// Light paper tokens for this one screen: it sits between the light onboarding pages.
abstract final class _Paper {
  static const background = Color(0xFFF5F5F7); // omi-ux-allow: color-literal -- fixed light design canvas
  static const card = Color(0xFFFFFFFF); // omi-ux-allow: color-literal -- fixed light design canvas
  static const border = Color(0xFFE5E5EA); // omi-ux-allow: color-literal -- fixed light design canvas
  static const text = Color(0xFF111111); // omi-ux-allow: color-literal -- fixed light design canvas
  static const textSecondary = Color(0xFF6E6E73); // omi-ux-allow: color-literal -- fixed light design canvas
  static const textTertiary = Color(0xFF9A9AA0); // omi-ux-allow: color-literal -- fixed light design canvas
  static const accent = Color(0xFF111111); // omi-ux-allow: color-literal -- fixed light design canvas
  static const onAccent = Color(0xFFFFFFFF); // omi-ux-allow: color-literal -- fixed light design canvas
  static const success = Color(0xFF2E9E4F); // omi-ux-allow: color-literal -- fixed light design canvas
  static const dateChip = Color(0xFFE8F0FE); // omi-ux-allow: color-literal -- fixed light design canvas
  static const dateText = Color(0xFF2F6FDB); // omi-ux-allow: color-literal -- fixed light design canvas
  static const ink = Color(0xFF1F2937); // omi-ux-allow: color-literal -- fixed light design canvas
  static const peach = Color(0xFFF59E8B); // omi-ux-allow: color-literal -- fixed light design canvas

  static TextStyle headline(double size) => TextStyle(
        fontSize: size,
        height: 1.1,
        fontWeight: FontWeight.w700,
        letterSpacing: -0.02 * size,
        color: text,
      );

  static TextStyle body({double size = 15, Color? color, double height = 1.4}) =>
      TextStyle(fontSize: size, height: height, fontWeight: FontWeight.w400, color: color ?? textSecondary);

  static TextStyle label({double size = 15, Color? color, FontWeight weight = FontWeight.w500}) =>
      TextStyle(fontSize: size, fontWeight: weight, color: color ?? text);
}

class _Header extends StatelessWidget {
  const _Header({required this.onClose, required this.onSignOut, required this.onRestore, required this.brand});

  /// Null on a held paywall: "Account" takes the slot, or it stays empty, so the brand keeps its place.
  final VoidCallback? onClose;
  final VoidCallback? onSignOut;
  final VoidCallback onRestore;
  final String brand;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // Equal side slots keep the brand centred. Each side is 3/8 of the width, so a long Restore label
    // ("Wiederherstellen") keeps its full size at the default text size; at large text sizes the Restore
    // label shrinks to its slot and, at accessibility sizes, so does the brand instead of cutting off.
    return ConstrainedBox(
      constraints: const BoxConstraints(minHeight: 44),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          Expanded(
            flex: 3,
            child: Padding(
              padding: const EdgeInsets.only(left: 8),
              child: Align(
                alignment: Alignment.centerLeft,
                child: TextButton(
                  key: const Key('trial_paywall_restore'),
                  onPressed: onRestore,
                  // 44pt tall like the Close button, so the header keeps its 44pt height.
                  style: TextButton.styleFrom(
                      minimumSize: const Size(44, 44), tapTargetSize: MaterialTapTargetSize.shrinkWrap),
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(l10n.restoreAction, style: _Paper.label(size: 13, color: _Paper.textTertiary)),
                  ),
                ),
              ),
            ),
          ),
          Flexible(
            flex: 2,
            child: _accessibilityText(context)
                ? FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      brand,
                      key: const Key('trial_paywall_brand'),
                      maxLines: 1,
                      textAlign: TextAlign.center,
                      style: _Paper.label(size: 19, color: _Paper.textTertiary, weight: FontWeight.w600),
                    ),
                  )
                : Text(
                    brand,
                    key: const Key('trial_paywall_brand'),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    textAlign: TextAlign.center,
                    style: _Paper.label(size: 19, color: _Paper.textTertiary, weight: FontWeight.w600),
                  ),
          ),
          Expanded(
            flex: 3,
            child: Padding(
              padding: const EdgeInsets.only(right: 16),
              child: Align(
                alignment: Alignment.centerRight,
                child: onClose == null
                    ? switch (onSignOut) {
                        final signOut? => HeldAccountButton(
                            onSignOut: signOut,
                            // The app's own page has no Superwall experiment to name.
                            onAction: (action) => const TypedEvents().emit(SuperwallPaywallAction(
                              action: action,
                              outcome: SuperwallPaywallActionOutcome.none,
                              experimentId: 0,
                              variantId: 0,
                            )),
                          ),
                        null => const SizedBox(width: 44, height: 44),
                      }
                    : Material(
                        color: _Paper.card,
                        shape: const CircleBorder(),
                        elevation: 0.5,
                        child: IconButton(
                          key: const Key('trial_paywall_close'),
                          tooltip: l10n.useFreePlan,
                          onPressed: onClose,
                          constraints: const BoxConstraints.tightFor(width: 44, height: 44),
                          style: IconButton.styleFrom(tapTargetSize: MaterialTapTargetSize.shrinkWrap),
                          icon: const Icon(Icons.close, color: _Paper.text, size: 20),
                        ),
                      ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

/// Terms of Use and Privacy Policy beside the trial button (App Store 3.1.2), each a 44pt target.
class _LegalLinks extends StatelessWidget {
  const _LegalLinks();

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final style = OmiType.caption.copyWith(color: _Paper.textSecondary);
    Widget link(Key key, String label, void Function(AuthenticationProvider auth) open) => Semantics(
          link: true,
          child: InkWell(
            key: key,
            onTap: () => open(context.read<AuthenticationProvider>()),
            child: ConstrainedBox(
              constraints: const BoxConstraints(minWidth: 44, minHeight: 44),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs),
                child: Center(
                  widthFactor: 1,
                  child: Text(label,
                      textAlign: TextAlign.center,
                      style:
                          style.copyWith(decoration: TextDecoration.underline, decorationColor: _Paper.textSecondary)),
                ),
              ),
            ),
          ),
        );
    return Wrap(
      alignment: WrapAlignment.center,
      crossAxisAlignment: WrapCrossAlignment.center,
      children: [
        link(const Key('trial_paywall_terms'), l10n.termsOfUse, (auth) => auth.openTermsOfService()),
        ExcludeSemantics(child: Text(' · ', style: style)),
        link(const Key('trial_paywall_privacy'), l10n.privacyPolicy, (auth) => auth.openPrivacyPolicy()),
      ],
    );
  }
}

class _SlideSpec {
  const _SlideSpec({required this.caption, required this.colors, required this.art});

  final String caption;
  final List<Color> colors;
  final Widget art;
}

class _SlideCard extends StatelessWidget {
  const _SlideCard({required this.spec});

  final _SlideSpec spec;

  @override
  Widget build(BuildContext context) => ClipRRect(
        borderRadius: BorderRadius.circular(OmiRadius.xl),
        child: DecoratedBox(
          decoration: BoxDecoration(
            gradient: LinearGradient(begin: Alignment.topCenter, end: Alignment.bottomCenter, colors: spec.colors),
          ),
          child: Column(
            children: [
              // The art is designed at a fixed 280pt width and scaled down to whatever room the card
              // has, so a narrow phone or a three-line caption never overflows it.
              Expanded(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 18, 16, 0),
                  child: FittedBox(fit: BoxFit.scaleDown, child: SizedBox(width: 280, child: spec.art)),
                ),
              ),
              Padding(
                padding: const EdgeInsets.fromLTRB(16, 6, 16, 18),
                child: Text(
                  spec.caption,
                  textAlign: TextAlign.center,
                  maxLines: 2,
                  style: _Paper.label(size: 21, color: _Paper.onAccent, weight: FontWeight.w700),
                ),
              ),
            ],
          ),
        ),
      );
}

class _SummaryArt extends StatelessWidget {
  const _SummaryArt({required this.body});

  final String body;

  @override
  Widget build(BuildContext context) => Align(
        alignment: Alignment.topCenter,
        child: ClipRRect(
          borderRadius: BorderRadius.circular(OmiRadius.lg),
          child: Container(
            constraints: const BoxConstraints(maxWidth: 240),
            padding: const EdgeInsets.fromLTRB(16, 14, 16, 0),
            decoration: const BoxDecoration(color: _Paper.card),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(body, maxLines: 4, overflow: TextOverflow.fade, style: _Paper.body(size: 11, height: 1.35)),
                const SizedBox(height: 8),
              ],
            ),
          ),
        ),
      );
}

class _ChipArt extends StatelessWidget {
  const _ChipArt({required this.labels});

  final List<String> labels;

  @override
  Widget build(BuildContext context) => Center(
        child: Wrap(
          alignment: WrapAlignment.center,
          spacing: 8,
          runSpacing: 8,
          children: [
            for (final label in labels)
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                decoration: BoxDecoration(color: _Paper.card, borderRadius: BorderRadius.circular(OmiRadius.pill)),
                child: Text(label, style: _Paper.label(size: 12, weight: FontWeight.w600)),
              ),
          ],
        ),
      );
}

class _SpeakersArt extends StatelessWidget {
  const _SpeakersArt();

  @override
  Widget build(BuildContext context) {
    Widget bar(double fraction) => FractionallySizedBox(
          alignment: Alignment.centerLeft,
          widthFactor: fraction,
          child: Container(
            height: 7,
            decoration: BoxDecoration(
              color: _Paper.card.withValues(alpha: 0.55),
              borderRadius: BorderRadius.circular(OmiRadius.pill),
            ),
          ),
        );
    Widget row(String initial, String name, String time, Alignment pill) => Stack(
          clipBehavior: Clip.none,
          children: [
            Container(
              height: 54,
              padding: const EdgeInsets.fromLTRB(16, 20, 16, 0),
              decoration: BoxDecoration(
                color: _Paper.card.withValues(alpha: 0.35),
                borderRadius: BorderRadius.circular(OmiRadius.md),
              ),
              child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [bar(0.85), const SizedBox(height: 6), bar(0.55)]),
            ),
            Positioned(
              right: 12,
              top: 6,
              child: Text(time, style: _Paper.label(size: 11, weight: FontWeight.w600)),
            ),
            Positioned(
              left: pill == Alignment.topLeft ? 8 : null,
              right: pill == Alignment.topRight ? 8 : null,
              top: -12,
              child: Container(
                padding: const EdgeInsets.fromLTRB(4, 3, 10, 3),
                decoration: BoxDecoration(color: _Paper.card, borderRadius: BorderRadius.circular(OmiRadius.pill)),
                child: Row(mainAxisSize: MainAxisSize.min, children: [
                  CircleAvatar(
                    radius: 8,
                    backgroundColor: _Paper.success,
                    child: Text(initial, style: _Paper.label(size: 9, color: _Paper.onAccent, weight: FontWeight.w700)),
                  ),
                  const SizedBox(width: 5),
                  Text(name, style: _Paper.label(size: 12, weight: FontWeight.w700)),
                ]),
              ),
            ),
          ],
        );
    return Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        row('J', 'John', '0:06', Alignment.topLeft), // omi-ux-allow: hardcoded-text -- illustration sample names
        const SizedBox(height: 22),
        row('A', 'Alex', '0:09', Alignment.topRight), // omi-ux-allow: hardcoded-text -- illustration sample names
      ],
    );
  }
}

class _BubbleArt extends StatelessWidget {
  const _BubbleArt({required this.lines});

  final List<String> lines;

  @override
  Widget build(BuildContext context) {
    Widget bubble(String text, {double size = 12}) => Container(
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
          decoration: BoxDecoration(color: _Paper.card, borderRadius: BorderRadius.circular(OmiRadius.lg)),
          child: Text(text, style: _Paper.label(size: size, weight: FontWeight.w500)),
        );
    // Two small bubbles share the row; the big one takes the width it has. Nothing here is a fixed
    // pixel width, so a 320pt phone lays out the same as a 430pt one.
    return Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Flexible(child: bubble(lines[0], size: 11)),
            const SizedBox(width: 10),
            Flexible(child: bubble(lines[1], size: 11)),
          ],
        ),
        const SizedBox(height: 10),
        Padding(padding: const EdgeInsets.symmetric(horizontal: 8), child: bubble(lines[2], size: 14)),
      ],
    );
  }
}

class _AppsArt extends StatelessWidget {
  const _AppsArt();

  @override
  Widget build(BuildContext context) {
    Widget tile(Widget child) => Container(
          width: 52,
          height: 52,
          decoration: BoxDecoration(color: _Paper.card, borderRadius: BorderRadius.circular(OmiRadius.md)),
          child: Center(child: child),
        );
    return Center(
      child: Wrap(
        spacing: 14,
        runSpacing: 14,
        alignment: WrapAlignment.center,
        children: [
          tile(Assets.images.googleLogo.image(width: 28, height: 28)),
          tile(Assets.images.calendarLogo.image(width: 30, height: 30)),
          tile(Assets.images.appleRemindersLogo.image(width: 30, height: 30)),
          tile(Assets.images.emailLogo.image(width: 28, height: 28)),
          tile(Assets.images.appleLogo.image(width: 26, height: 26)),
          tile(Assets.images.instagramLogo.image(width: 28, height: 28)),
        ],
      ),
    );
  }
}

class _Dots extends StatelessWidget {
  const _Dots({required this.count, required this.current});

  final int count;
  final int current;

  @override
  Widget build(BuildContext context) => Row(
        mainAxisAlignment: MainAxisAlignment.center,
        children: [
          for (var i = 0; i < count; i++)
            AnimatedContainer(
              duration: const Duration(milliseconds: 150),
              margin: const EdgeInsets.symmetric(horizontal: 4),
              width: 9,
              height: 9,
              decoration: BoxDecoration(shape: BoxShape.circle, color: i == current ? _Paper.text : _Paper.border),
            ),
        ],
      );
}

class _Card extends StatelessWidget {
  const _Card({super.key, required this.child});

  final Widget child;

  @override
  Widget build(BuildContext context) => Container(
        margin: const EdgeInsets.symmetric(horizontal: 16),
        padding: const EdgeInsets.fromLTRB(16, 6, 16, 6),
        decoration: BoxDecoration(color: _Paper.card, borderRadius: BorderRadius.circular(OmiRadius.xl)),
        child: child,
      );
}

enum _TimelineEmphasis { first, accent, plain }

class _TimelineRow extends StatelessWidget {
  const _TimelineRow({
    required this.icon,
    required this.title,
    required this.body,
    required this.date,
    required this.emphasis,
    this.last = false,
  });

  final IconData icon;
  final String title;
  final String body;
  final String date;
  final _TimelineEmphasis emphasis;
  final bool last;

  @override
  Widget build(BuildContext context) {
    // At accessibility text sizes the date goes on its own line under the body, where it wraps by word;
    // beside the title it squeezed "Today" to one letter per line.
    final dateBelow = _accessibilityText(context);
    final dateChip = Container(
      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
      decoration: BoxDecoration(color: _Paper.dateChip, borderRadius: BorderRadius.circular(OmiRadius.sm)),
      child: Text(date, style: _Paper.label(size: 12, color: _Paper.dateText, weight: FontWeight.w600)),
    );
    final ring = switch (emphasis) {
      _TimelineEmphasis.first => Border.all(color: _Paper.text, width: 1.2),
      _TimelineEmphasis.accent => null,
      _TimelineEmphasis.plain => Border.all(color: _Paper.border, width: 1),
    };
    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SizedBox(
            width: 48,
            child: Column(
              children: [
                Container(
                  width: 44,
                  height: 44,
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: _Paper.card,
                    border: ring,
                    gradient: emphasis == _TimelineEmphasis.accent
                        ? const LinearGradient(colors: [_Paper.ink, _Paper.peach])
                        : null,
                  ),
                  child: emphasis == _TimelineEmphasis.accent
                      ? Container(
                          margin: const EdgeInsets.all(1.5),
                          decoration: const BoxDecoration(shape: BoxShape.circle, color: _Paper.card),
                          child: Icon(icon, size: 22, color: _Paper.ink),
                        )
                      : Icon(icon, size: 22, color: _Paper.text),
                ),
                if (!last)
                  Expanded(
                    child: Container(
                      width: 1.5,
                      color: emphasis == _TimelineEmphasis.first ? _Paper.text : _Paper.border,
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(width: 14),
          Expanded(
            child: Container(
              padding: const EdgeInsets.fromLTRB(0, 10, 0, 14),
              decoration: last ? null : const BoxDecoration(border: Border(bottom: BorderSide(color: _Paper.border))),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(title, style: _Paper.label(size: 17, weight: FontWeight.w600)),
                        const SizedBox(height: 3),
                        Text(body, style: _Paper.body(size: 13)),
                        if (dateBelow) ...[const SizedBox(height: 6), dateChip],
                      ],
                    ),
                  ),
                  if (!dateBelow) ...[const SizedBox(width: 8), dateChip],
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _FeatureRow extends StatelessWidget {
  const _FeatureRow({required this.icon, required this.label, this.last = false});

  final IconData icon;
  final String label;
  final bool last;

  @override
  Widget build(BuildContext context) => Container(
        padding: const EdgeInsets.symmetric(vertical: 14),
        decoration: last ? null : const BoxDecoration(border: Border(bottom: BorderSide(color: _Paper.border))),
        child: Row(
          children: [
            Icon(icon, size: 24, color: _Paper.text),
            const SizedBox(width: 14),
            Expanded(child: Text(label, style: _Paper.label(size: 16, weight: FontWeight.w600))),
            const Icon(Icons.check_rounded, color: _Paper.success, size: 24),
          ],
        ),
      );
}

/// The plan cards: side by side, or stacked at accessibility text sizes, where two cards side by side
/// leave each word and price too little width.
class _PlanCards extends StatelessWidget {
  const _PlanCards({required this.stacked, required this.children});

  final bool stacked;
  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    if (stacked) {
      return Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final (index, card) in children.indexed) ...[if (index > 0) const SizedBox(height: 10), card],
        ],
      );
    }
    return IntrinsicHeight(
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          for (final (index, card) in children.indexed) ...[
            if (index > 0) const SizedBox(width: 10),
            Expanded(child: card),
          ],
        ],
      ),
    );
  }
}

class _PlanCard extends StatelessWidget {
  const _PlanCard({
    super.key,
    required this.title,
    required this.price,
    required this.footnote,
    required this.selected,
    required this.onTap,
    this.saving,
  });

  final String title;
  final String price;
  final String footnote;
  final String? saving;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final saving = this.saving;
    // At accessibility text sizes the plan name and each price stay on one line, scaled down to the card
    // if they must, instead of breaking mid-word or mid-number.
    final fit = _accessibilityText(context);
    Widget oneLine(Widget text) =>
        fit ? FittedBox(fit: BoxFit.scaleDown, alignment: AlignmentDirectional.centerStart, child: text) : text;
    return Semantics(
      selected: selected,
      button: true,
      child: GestureDetector(
        onTap: onTap,
        behavior: HitTestBehavior.opaque,
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 150),
          padding: const EdgeInsets.fromLTRB(14, 14, 14, 14),
          decoration: BoxDecoration(
            color: _Paper.card,
            borderRadius: BorderRadius.circular(OmiRadius.lg),
            border: Border.all(color: selected ? _Paper.text : _Paper.card, width: selected ? 1.5 : 1),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(child: oneLine(Text(title, style: _Paper.label(size: 14, weight: FontWeight.w500)))),
                  Container(
                    width: 22,
                    height: 22,
                    decoration: BoxDecoration(
                      shape: BoxShape.circle,
                      color: selected ? _Paper.text : _Paper.card,
                      border: Border.all(color: _Paper.text, width: 1.5),
                    ),
                    child: selected ? const Icon(Icons.check, size: 14, color: _Paper.onAccent) : null,
                  ),
                ],
              ),
              const SizedBox(height: 6),
              // The price stays on one line at every size ("US\$269.91/year" is wider than a half card at 22).
              FittedBox(
                fit: BoxFit.scaleDown,
                alignment: AlignmentDirectional.centerStart,
                child: Text(price, maxLines: 1, style: _Paper.label(size: 22, weight: FontWeight.w700)),
              ),
              const SizedBox(height: 14),
              Text.rich(
                TextSpan(children: [
                  TextSpan(text: footnote, style: _Paper.body(size: 12, color: _Paper.textSecondary)),
                  if (saving != null) TextSpan(text: ' · ', style: _Paper.body(size: 12, color: _Paper.textSecondary)),
                  if (saving != null)
                    TextSpan(
                        text: saving, style: _Paper.label(size: 12, color: _Paper.success, weight: FontWeight.w600)),
                ]),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Button extends StatelessWidget {
  const _Button({super.key, required this.label, required this.onPressed, this.busy = false});

  final String label;
  final VoidCallback? onPressed;
  final bool busy;

  @override
  Widget build(BuildContext context) {
    final radius = BorderRadius.circular(OmiRadius.pill);
    return Opacity(
      opacity: onPressed == null && !busy ? 0.35 : 1,
      child: Material(
        color: _Paper.accent,
        shape: RoundedRectangleBorder(borderRadius: radius),
        child: InkWell(
          borderRadius: radius,
          onTap: onPressed,
          // A minimum, not a fixed height: at large text sizes the label grows instead of clipping.
          child: ConstrainedBox(
            constraints: const BoxConstraints(minHeight: 56),
            child: Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: OmiSpacing.xs),
              // While busy the label stays laid out, hidden under the spinner, so the button keeps its size and
              // the page around it does not move when a checkout starts or fails.
              child: Center(
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    Opacity(
                      opacity: busy ? 0 : 1,
                      child: Text(
                        label,
                        textAlign: TextAlign.center,
                        style: _Paper.label(size: 17, color: _Paper.onAccent, weight: FontWeight.w600),
                      ),
                    ),
                    if (busy) const OmiSpinner(size: OmiSpinnerSize.small, color: _Paper.onAccent),
                  ],
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The sheet for a trial-eligible reader who left the yearly checkout, at the monthly catalog price.
class _MonthlyOffer extends StatelessWidget {
  const _MonthlyOffer({required this.price, required this.trialDays, required this.plan, required this.onTap});

  final String plan;
  final ValueChanged<Map<String, Object>?> onTap;

  final PaywallPrice price;
  final int trialDays;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final priceTerms = l10n.paywallMonthlyFallbackTrialBody(trialDays, price.formatted);
    final action = l10n.paywallMonthlyFallbackTrialCta;
    return SingleChildScrollView(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, 0, OmiSpacing.xl, OmiSpacing.xl),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Text(l10n.paywallMonthlyFallbackTitle, style: _Paper.headline(26)),
          const SizedBox(height: OmiSpacing.xs),
          Text(
            priceTerms,
            key: const Key('trial_paywall_monthly_offer_terms'),
            style: _Paper.body(size: 17, height: 1.3),
          ),
          const SizedBox(height: OmiSpacing.xxl),
          _Button(
            key: const Key('trial_paywall_monthly_offer_accept'),
            label: action,
            onPressed: () {
              onTap(price.trialOfferAtTap(context,
                  variant: 'monthly_fallback', plan: plan, days: trialDays, priceTerms: priceTerms, action: action));
              Navigator.of(context).pop(true);
            },
          ),
          const SizedBox(height: OmiSpacing.xs),
          TextButton(
            key: const Key('trial_paywall_monthly_offer_decline'),
            onPressed: () => Navigator.of(context).pop(false),
            child: Text(l10n.paywallNotNow, style: _Paper.label(size: 17, weight: FontWeight.w600)),
          ),
        ],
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
        decoration: BoxDecoration(color: _Paper.card, borderRadius: BorderRadius.circular(OmiRadius.lg)),
      );
}
