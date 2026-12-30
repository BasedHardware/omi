import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:provider/provider.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart' as sw;

import 'package:omi/backend/http/api/payment.dart' as payment_api;
import 'package:omi/backend/schema/gen/payments_wire.g.dart' as wire;
import 'package:omi/pages/settings/device_settings.dart';
import 'package:omi/pages/settings/widgets/cancel_flow_offer.dart';
import 'package:omi/pages/settings/widgets/cancel_subscription_sheet.dart';
import 'package:omi/pages/settings/widgets/paid_cancel_offer.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/billing/superwall_session.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/billing_price.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

// Owns the subscription cancel flow when Superwall draws it (placement `omi_cancel`). Superwall draws the
// steps and nothing else: offer terms, taking an offer, keeping the plan and cancelling all go through our API
// from here, and the reader gets the app's own flow whenever Superwall shows nothing.

/// What the embedded cancel screen reports back to the page.
class SuperwallCancelCallbacks {
  const SuperwallCancelCallbacks({
    required this.onPresent,
    required this.onClosed,
    required this.onSkip,
    required this.onError,
    required this.onCallback,
  });

  final VoidCallback onPresent;

  /// The reader left the screen with its back button.
  final VoidCallback onClosed;
  final VoidCallback onSkip;
  final VoidCallback onError;

  /// A callback the screen asked for; null is answered as a failure.
  final Future<Map<String, Object>?> Function(String name, Map<String, Object>? variables) onCallback;
}

/// The subscription cancel flow drawn by Superwall (placement [SuperwallService.cancelPlacement]),
/// for iOS readers the `superwall-paywalls` rule enrolls who read the app in English. Everyone else,
/// and anyone Superwall has nothing to show in time, gets [CancelSubscriptionFlow].
///
/// Superwall only draws. This page reads the offer from our server, hands the screen its terms as
/// formatted text, and does the work behind each button: take the offer, keep the plan, cancel. No
/// price, coupon or Stripe call lives in Superwall, so the price shown is the price charged.
///
/// Pops `true` when the subscription was cancelled, `false` when the reader kept it or left, and
/// [notShown] when Superwall showed nothing.
class SuperwallCancelPage extends StatefulWidget {
  const SuperwallCancelPage({
    super.key,
    this.paywall,
    this.loadOffer,
    this.loadTestOffer,
    this.acceptOffer,
    this.acceptTestOffer,
    this.devicePage,
    this.loadPaidOffer,
    this.acceptPaidOffer,
    this.loadTimeout = const Duration(seconds: 5),
  });

  static const notShown = 'superwall_cancel_not_shown';

  /// The callbacks the screen may ask for (`superwall/paywalls/cancel/components/bridge.ts`).
  static const reasonCallback = 'omi_cancel_reason';
  static const checkDeviceCallback = 'omi_cancel_check_device';
  static const offerCallback = 'omi_cancel_offer';
  static const acceptCallback = 'omi_cancel_accept';
  static const keepCallback = 'omi_cancel_keep';
  static const confirmCallback = 'omi_cancel_confirm';

  static const reasons = {
    'too_expensive',
    'not_using_enough',
    'missing_features',
    'audio_quality',
    'battery_drain',
    'found_alternative',
    'other',
  };

  /// Test seam: replaces Superwall's platform view.
  final Widget Function(SuperwallCancelCallbacks callbacks)? paywall;

  /// Test seams; production calls the retention and cancel-flow offer endpoints.
  final Future<wire.GeneratedRetentionOfferResponse?> Function()? loadOffer;
  final Future<wire.GeneratedCancelFlowOfferResponse?> Function(String? reason)? loadTestOffer;
  final Future<bool> Function()? acceptOffer;
  final Future<bool> Function(String? reason)? acceptTestOffer;
  final Widget Function()? devicePage;
  final LoadPaidOffer? loadPaidOffer;
  final AcceptPaidOffer? acceptPaidOffer;

  /// How long the screen may load before the app's own cancel flow replaces it.
  final Duration loadTimeout;

  /// Test seams: who gets the Superwall screen, and the page that shows it.
  @visibleForTesting
  static Future<bool> Function(BuildContext context)? showsForTesting;
  @visibleForTesting
  static Widget Function()? pageForTesting;

  static bool get _platformSupported => !kIsWeb && Platform.isIOS;

  static Future<bool> _shows(BuildContext context) async {
    if (!_platformSupported || Localizations.maybeLocaleOf(context)?.languageCode != 'en') return false;
    final dark = Theme.of(context).brightness == Brightness.dark;
    if (!await SuperwallSession.readyForPaywall(context)) return false;
    // The screen follows the app's appearance, not the phone's.
    await SuperwallService.setAppearance(dark: dark);
    return SuperwallService.wouldPresent(SuperwallService.cancelPlacement, const {});
  }

  /// Shows the Superwall cancel flow when it has a screen for this reader. Null means nothing was
  /// shown and the caller opens its own flow; otherwise whether the subscription was cancelled.
  static Future<bool?> showInstead(BuildContext context) async {
    if (!await (showsForTesting ?? _shows)(context)) return null;
    if (!context.mounted) return null;
    final result = await routeToPage(context, (pageForTesting ?? SuperwallCancelPage.new)());
    // Only a screen that never showed hands over to the app's own flow; leaving while it loads is leaving.
    return result == notShown ? null : result == true;
  }

  @override
  State<SuperwallCancelPage> createState() => _SuperwallCancelPageState();
}

class _SuperwallCancelPageState extends State<SuperwallCancelPage> {
  bool _presented = false;
  bool _closed = false;
  bool _busy = false;
  bool _confirming = false;
  PaidOfferLookup? _paidLookup;
  PaidCancelOffer? _paidOffer;
  int _loadGeneration = 0;
  Timer? _loadTimer;

  String? _reason;

  /// The last step opened while the subscription was in its free trial; the abandon event carries it.
  bool _trialNotice = false;
  wire.GeneratedRetentionOfferResponse? _offer;
  CancelFlowTestOffer? _testOffer;

  late final DateTime? _trialEnd;
  Map<String, Object>? _params;

  @override
  void initState() {
    super.initState();
    final sub = context.read<UsageProvider>().subscription?.subscription;
    _trialEnd = cancelFlowTrialEnd(sub, DateTime.now());
    _loadTimer = Timer(widget.loadTimeout, () => _notShown(SuperwallPaywallFallbackReason.timeout));
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_presented || _closed) return;
    final sub = context.read<UsageProvider>().subscription?.subscription;
    final periodEnd = sub?.currentPeriodEnd;
    final trialEnd = _trialEnd;
    final end = trialEnd ?? (periodEnd == null ? null : DateTime.fromMillisecondsSinceEpoch(periodEnd * 1000));
    // Set once: a changed param would make the native view fetch the screen again.
    _params ??= {
      'omi_cancel_trial': trialEnd != null,
      if (end != null) 'omi_cancel_date': OmiDateFormat.of(context).date(end),
      'omi_cancel_has_device': cancelFlowHasOmi(context.read<DeviceProvider?>()),
    };
  }

  @override
  void dispose() {
    _loadTimer?.cancel();
    super.dispose();
  }

  void _pop(Object result) {
    if (_closed || !mounted) return;
    _closed = true;
    // The longer trial's own step may be on top of this page.
    final route = ModalRoute.of(context);
    Navigator.of(context)
      ..popUntil((r) => r == route)
      ..pop(result);
  }

  void _onPresent() {
    if (!mounted || _presented || _closed) return;
    _loadTimer?.cancel();
    _paidLookup = PaidOfferLookup(context.read<UsageProvider>().subscription?.subscription, widget.loadPaidOffer);
    setState(() => _presented = true);
    PlatformManager.instance.analytics.subscriptionCancelFlowStarted();
  }

  void _notShown(SuperwallPaywallFallbackReason reason) {
    if (!mounted || _presented || _closed) return;
    _loadTimer?.cancel();
    const TypedEvents().emit(SuperwallPaywallFallback(reason: reason));
    _pop(SuperwallCancelPage.notShown);
  }

  void _abandoned() {
    if (_closed || _busy || _confirming) return;
    PlatformManager.instance.analytics.subscriptionCancelAbandoned(step: 1, reason: _reason, trialNotice: _trialNotice);
    _pop(false);
  }

  String? _reasonOf(Map<String, Object>? variables) {
    final reason = variables?['reason'];
    return reason is String && SuperwallCancelPage.reasons.contains(reason) ? reason : null;
  }

  Future<Map<String, Object>?> _onCallback(String name, Map<String, Object>? variables) async {
    if (!mounted || _closed || _busy || _confirming) return null;
    final reason = _reasonOf(variables);
    if (reason != null) _reason = reason;
    switch (name) {
      case SuperwallCancelPage.reasonCallback:
        if (reason == null) return null;
        PlatformManager.instance.analytics.subscriptionCancelReasonSelected(reason: reason);
        return const {};
      case SuperwallCancelPage.checkDeviceCallback:
        const TypedEvents().emit(SubscriptionCancelHelpTapped(
            reason: SubscriptionCancelHelpTappedReason.values
                .firstWhere((r) => r.wireName == _reason, orElse: () => SubscriptionCancelHelpTappedReason.unknown)));
        unawaited(routeOverSuperwall(context, widget.devicePage?.call() ?? const DeviceSettings()));
        return const {};
      case SuperwallCancelPage.offerCallback:
        return _loadOffers();
      case SuperwallCancelPage.acceptCallback:
        return _accept();
      case SuperwallCancelPage.keepCallback:
        PlatformManager.instance.analytics
            .subscriptionCancelKeptPlan(step: 3, reason: _reason, trialNotice: _trialEnd != null);
        _pop(false);
        return const {};
      case SuperwallCancelPage.confirmCallback:
        final text = variables?['details'];
        final details = text is String && text.trim().isNotEmpty ? text.trim() : null;
        if (_reason == null) return null;
        _confirming = true;
        try {
          _loadGeneration++;
          final paid = _paidOffer;
          if (paid != null && paid.matches(context.read<UsageProvider>().subscription?.subscription)) {
            final failure = context.l10n.failedToCancelSubscription;
            await routeOverSuperwall(
                context,
                CancelOfferStep.paid(
                  offer: paid,
                  reason: _reason,
                  accept: widget.acceptPaidOffer,
                  onAccepted: () => _pop(false),
                  onCancel: () async => await _cancel(details) == null ? failure : null,
                ));
            return _closed ? const {} : const {'dismissed': true};
          }
          final test = _offer == null ? _testOffer : null;
          if (test != null && test.isLongerTrial) return await _offerLongerTrial(test, details);
          return await _cancel(details);
        } finally {
          _confirming = false;
        }
      default:
        return null;
    }
  }

  /// The last step opened: the live stay offer and the cancel-flow test's arm, read and recorded as
  /// [CancelSubscriptionFlow] does. The live offer wins when both load. The answer is the offer's
  /// terms as text, or `offer: none`.
  Future<Map<String, Object>> _loadOffers() async {
    if (_trialEnd != null) _trialNotice = true;
    final reason = _reason;
    _offer = null;
    _testOffer = null;
    _paidOffer = null;
    final generation = ++_loadGeneration;
    bool active() => mounted && !_closed && generation == _loadGeneration && _reason == reason;
    final decision = _paidLookup?.resolve(
      () => active() ? context.read<UsageProvider>().subscription?.subscription : null,
    );
    final legacy = Future.wait<Object?>([
      (widget.loadOffer ?? payment_api.getRetentionOffer)(),
      (widget.loadTestOffer ?? payment_api.getCancelFlowOffer)(reason),
    ]);
    final paid = await decision;
    if (!active()) return const {'offer': 'none'};
    if (paid != null) {
      _paidOffer = paid;
      return const {'offer': 'none'};
    }
    final answers = await legacy;
    if (!mounted || !active() || _busy || _confirming) return const {'offer': 'none'};

    final live = answers[0] as wire.GeneratedRetentionOfferResponse?;
    if (live != null && live.eligible && live.discountedAmount != null) {
      _offer = live;
      PlatformManager.instance.analytics
          .track('Retention Offer Shown', properties: {'reason': reason, 'percent_off': live.percentOff});
    }

    final response = answers[1] as wire.GeneratedCancelFlowOfferResponse?;
    final assignment = response == null ? null : CancelFlowOfferExperiment.assignment(response);
    if (response != null && assignment != null) {
      final (key, arm) = assignment;
      final offer = CancelFlowTestOffer.fromWire(response);
      // An offer answer missing its terms shows nothing and records nothing, so control stays clean.
      if (arm == 'control' || offer != null) {
        CancelFlowOfferExperiment.recordExposure(arm, key: key);
        const TypedEvents().emit(SubscriptionCancelOfferShown(
          arm: arm == 'offer' ? SubscriptionCancelOfferShownArm.offer : SubscriptionCancelOfferShownArm.control,
          offer: SubscriptionCancelOfferShownOffer.values
              .firstWhere((o) => o.wireName == offer?.kind, orElse: () => SubscriptionCancelOfferShownOffer.none),
          reason: SubscriptionCancelOfferShownReason.values.firstWhere((r) => r.wireName == (reason ?? 'none'),
              orElse: () => SubscriptionCancelOfferShownReason.unknown),
        ));
        _testOffer = offer;
      }
    }

    final date = OmiDateFormat.of(context);
    final shown = _offer;
    if (shown != null) {
      return {
        'offer': 'retention',
        'price_per_month': formatBillingPrice(shown.discountedAmount!, shown.currency ?? 'usd'),
        'months': shown.durationMonths,
        'percent_off': shown.percentOff,
      };
    }
    final test = _testOffer;
    // The longer trial is the app's own step after Cancel Subscription; this screen stays as it is.
    if (test == null || test.isLongerTrial) return const {'offer': 'none'};
    if (test.isTrialExtension) {
      return {
        'offer': test.kind,
        'group': test.group,
        'days': test.extensionDays!,
        'trial_end_date': date.date(test.trialEnd!),
      };
    }
    String money(int amount) => formatBillingPrice(amount, test.currency);
    return {
      'offer': test.kind,
      'group': test.group,
      'price_per_month': money(test.monthlyAmount!),
      'amount': money(test.firstYearAmount!),
      'renewal': money(test.renewalAmount!),
      'charge_date': date.date(test.chargeDate!),
    };
  }

  /// Cancel Subscription with a longer trial on offer: the app's own step, the same one its own flow opens. Going
  /// back leaves the screen as it was.
  Future<Map<String, Object>?> _offerLongerTrial(CancelFlowTestOffer offer, String? details) async {
    if (_busy || _reason == null) return null;
    final l10n = context.l10n;
    await routeToPage(
      context,
      CancelTrialOfferStep(
        offer: offer,
        onAccept: () async => await _accept() == null ? l10n.anErrorOccurredTryAgain : null,
        onCancel: () async => await _cancel(details) == null ? l10n.failedToCancelSubscription : null,
      ),
    );
    return _closed ? const {} : const {'dismissed': true};
  }

  /// Takes the offer [_loadOffers] last answered with. Null (a failure) leaves the screen as it is.
  Future<Map<String, Object>?> _accept() async {
    if (_busy) return null;
    final live = _offer;
    final test = live == null ? _testOffer : null;
    if (live == null && test == null) return null;
    // The yearly offer's own question leads with the amount billed (App Review 3.1.2); it stays the app's.
    if (test != null && (!await test.confirm(context) || !mounted)) return const {'dismissed': true};
    setState(() => _busy = true);
    final bool ok;
    if (live != null) {
      PlatformManager.instance.analytics
          .track('Retention Offer Accepted', properties: {'reason': _reason, 'percent_off': live.percentOff});
      ok = await (widget.acceptOffer ?? payment_api.acceptRetentionOffer)();
    } else {
      ok = await (widget.acceptTestOffer ?? payment_api.acceptCancelFlowOffer)(_reason);
      const TypedEvents().emit(SubscriptionCancelOfferAccepted(
        offer: SubscriptionCancelOfferAcceptedOffer.values.firstWhere((o) => o.wireName == test!.kind),
        outcome: ok ? SubscriptionCancelOfferAcceptedOutcome.applied : SubscriptionCancelOfferAcceptedOutcome.failed,
      ));
    }
    if (!mounted) return null;
    if (!ok) {
      setState(() => _busy = false);
      return null;
    }
    await context
        .read<UsageProvider>()
        .refreshAfterCancelOffer(priceChanged: live == null && test?.kind == CancelFlowTestOffer.switchToYearly);
    if (!mounted) return null;
    OmiFeedback.confirm(
      context,
      live != null
          ? context.l10n.retentionOfferApplied(live.percentOff, live.durationMonths)
          : test!.appliedMessage(context),
    );
    setState(() => _busy = false);
    _pop(false);
    return const {};
  }

  Future<Map<String, Object>?> _cancel(String? details) async {
    final reason = _reason;
    if (_busy || reason == null) return null;
    setState(() => _busy = true);
    final provider = context.read<UsageProvider>();
    final attempt =
        ProductTelemetry.instance.start(ProductJourney.subscriptionCancel, surface: ProductSurface.settings);
    final trialNotice = _trialEnd != null;
    if (!trialNotice) {
      PlatformManager.instance.analytics.subscriptionCancelConfirmed(reason: reason, details: details);
    }
    try {
      final success = await provider.cancelUserSubscription(reason: reason, reasonDetails: details);
      if (!mounted) return null;
      setState(() => _busy = false);
      if (!success) {
        attempt.complete(ProductOutcome.failure, failure: ProductFailure.server);
        return null;
      }
      if (trialNotice) {
        PlatformManager.instance.analytics
            .subscriptionCancelConfirmed(reason: reason, details: details, trialNotice: true);
      }
      attempt.complete(ProductOutcome.success);
      OmiFeedback.confirm(context, context.l10n.subscriptionSetToCancel);
      _pop(true);
      return const {};
    } catch (_) {
      attempt.complete(ProductOutcome.failure, failure: ProductFailure.network);
      if (mounted) setState(() => _busy = false);
      return null;
    }
  }

  Widget _embedded(SuperwallCancelCallbacks callbacks) {
    final custom = widget.paywall;
    if (custom != null) return custom(callbacks);
    return sw.PaywallView(
      placement: SuperwallService.cancelPlacement,
      params: _params,
      onPresent: (_) => callbacks.onPresent(),
      onFinished: (info, result, shouldDismiss) {
        if (shouldDismiss) callbacks.onClosed();
      },
      onSkip: (_) => callbacks.onSkip(),
      onError: (_) => callbacks.onError(),
      onCustomCallback: (callback) async {
        final data = await callbacks.onCallback(callback.name, callback.variables);
        return data == null ? sw.CustomCallbackResult.failure() : sw.CustomCallbackResult.success(data);
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    final callbacks = SuperwallCancelCallbacks(
      onPresent: _onPresent,
      onClosed: _abandoned,
      onSkip: () => _notShown(SuperwallPaywallFallbackReason.skipped),
      onError: () => _notShown(SuperwallPaywallFallbackReason.error),
      onCallback: _onCallback,
    );
    return PopScope(
      canPop: !_busy,
      onPopInvokedWithResult: (didPop, _) {
        // The system back gesture left the flow: the same abandon the screen's own back button records.
        if (didPop && !_closed && _presented) {
          _closed = true;
          PlatformManager.instance.analytics
              .subscriptionCancelAbandoned(step: 1, reason: _reason, trialNotice: _trialNotice);
        }
      },
      child: Scaffold(
        backgroundColor: OmiColors.surface0,
        body: Stack(
          fit: StackFit.expand,
          children: [
            _embedded(callbacks),
            if (!_presented) const AbsorbPointer(child: Center(child: OmiSpinner())),
          ],
        ),
      ),
    );
  }
}
