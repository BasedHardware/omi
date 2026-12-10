import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';

import 'package:flutter/foundation.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart';

/// The Superwall SDK, used only to render the onboarding paywall's `superwall` arm
/// (`SuperwallPaywallExperiment`). It never sells anything: its paywall buttons fire custom
/// actions that open the shipped Stripe checkout ([SuperwallPaywallActions]), and the purchase
/// controller below refuses every store purchase. Nobody outside that arm configures it.
abstract final class SuperwallService {
  /// Public SDK keys of the "Omi - Smart Meeting Notes" Superwall project. Safe to ship: they
  /// only fetch paywalls and report paywall events. An empty key keeps that platform out of the
  /// experiment.
  static const _iosKey = 'pk_D0wTMVck9b0rN9WQsQsvu';
  static const _androidKey = String.fromEnvironment('OMI_SUPERWALL_ANDROID_KEY');

  /// The onboarding placement. Its campaign in the Superwall dashboard picks the paywall (and runs
  /// Superwall's own experiments on this arm's traffic).
  static const onboardingPlacement = 'omi_onboarding_paywall';

  /// Registered when the reader leaves the yearly checkout without buying; a campaign may show a
  /// decline paywall there (today's paywall offers monthly at that moment).
  static const checkoutAbandonedPlacement = 'omi_checkout_abandoned';

  static String get _key {
    if (kIsWeb) return '';
    if (Platform.isIOS) return _iosKey;
    if (Platform.isAndroid) return _androidKey;
    return '';
  }

  static bool get platformSupported => _key.isNotEmpty;

  static Completer<bool>? _configured;
  static String? _identified;

  /// Configures the SDK once per process, for [uid]. True when it is ready to show a paywall
  /// within [timeout]; false means the caller shows today's paywall instead.
  static Future<bool> prepare(String uid, Map<String, Object?> attributes,
      {Duration timeout = const Duration(seconds: 5)}) async {
    if (!platformSupported || uid.isEmpty) return false;
    try {
      var configured = _configured;
      if (configured == null) {
        configured = _configured = Completer<bool>();
        final options = SuperwallOptions()..logging.level = kDebugMode ? LogLevel.warn : LogLevel.error;
        Superwall.configure(
          _key,
          purchaseController: _RefusingPurchaseController(),
          options: options,
          completion: () {
            if (!configured!.isCompleted) configured.complete(true);
          },
        );
        Superwall.shared.setDelegate(SuperwallPaywallActions.delegate);
      }
      final ready = await configured.future.timeout(timeout, onTimeout: () => false);
      if (!ready) return false;
      // Every reader who sees this paywall is free: the router never sends a paid reader here.
      await Superwall.shared.setSubscriptionStatus(SubscriptionStatusInactive());
      if (_identified != uid) {
        if (_identified != null) await Superwall.shared.reset();
        await Superwall.shared.identify(uid);
        _identified = uid;
      }
      await Superwall.shared.setUserAttributes({...attributes, 'omi_sw_bucket': bucketFor(uid)});
      return true;
    } catch (_) {
      return false;
    }
  }

  /// 0 or 1, stable per account: the campaign's two audiences (one Superwall experiment each) split on it.
  static int bucketFor(String uid) => sha256.convert(utf8.encode('superwall-bucket:$uid')).bytes.first & 1;

  /// Registers [checkoutAbandonedPlacement]; the paywall, if the campaign has one, shows over the app.
  /// [onClosed] runs when that paywall closes, or when the campaign shows none.
  static Future<void> checkoutAbandoned(String interval, {required VoidCallback onClosed}) async {
    final handler = PaywallPresentationHandler()
      ..onDismiss((_, __) => onClosed())
      ..onSkip((_) => onClosed())
      ..onError((_) => onClosed());
    try {
      await Superwall.shared
          .registerPlacement(checkoutAbandonedPlacement, params: {'interval': interval}, handler: handler);
    } catch (_) {
      onClosed();
    }
  }

  /// Closes a paywall Superwall presented over the app (the decline paywall), if any.
  static Future<void> dismissPresented() async {
    try {
      if (await Superwall.shared.getIsPaywallPresented()) await Superwall.shared.dismiss();
    } catch (_) {}
  }
}

/// Routes the Superwall paywall's custom actions to the page that is showing it. One page at a time.
abstract final class SuperwallPaywallActions {
  static const buyYearly = 'omi_buy_yearly';
  static const buyMonthly = 'omi_buy_monthly';
  static const restore = 'omi_restore';
  static const close = 'omi_close';

  static const names = {buyYearly, buyMonthly, restore, close};

  static void Function(String name)? _handler;
  static void Function(PaywallInfo info)? _onPresented;

  static final SuperwallDelegate delegate = _Delegate();

  /// The page showing the paywall takes the actions; it clears them when it closes.
  static void attach(void Function(String name) handler, {void Function(PaywallInfo info)? onPresented}) {
    _handler = handler;
    _onPresented = onPresented;
  }

  static void detach(void Function(String name) handler) {
    if (identical(_handler, handler)) {
      _handler = null;
      _onPresented = null;
    }
  }

  /// Unknown names are ignored: the paywall can only ask for the actions this build knows.
  @visibleForTesting
  static void dispatch(String name) {
    if (!names.contains(name)) return;
    _handler?.call(name);
  }

  static void _presented(PaywallInfo info) => _onPresented?.call(info);
}

class _Delegate extends SuperwallDelegate {
  @override
  void handleCustomPaywallAction(String name) => SuperwallPaywallActions.dispatch(name);

  @override
  void didPresentPaywall(PaywallInfo paywallInfo) => SuperwallPaywallActions._presented(paywallInfo);

  @override
  void subscriptionStatusDidChange(SubscriptionStatus newValue) {}
  @override
  void handleSuperwallEvent(SuperwallEventInfo eventInfo) {}
  @override
  void willDismissPaywall(PaywallInfo paywallInfo) {}
  @override
  void willPresentPaywall(PaywallInfo paywallInfo) {}
  @override
  void didDismissPaywall(PaywallInfo paywallInfo) {}
  @override
  void paywallWillOpenURL(Uri url) {}
  @override
  void paywallWillOpenDeepLink(Uri url) {}
  @override
  void handleLog(String level, String scope, String? message, Map<dynamic, dynamic>? info, String? error) {}
  @override
  void handleSuperwallDeepLink(Uri fullURL, List<String> pathComponents, Map<String, String> queryParameters) {}
}

/// No store purchase ever runs through Superwall: the paywall carries no store products, and if a
/// misconfigured one did, this refuses it. Money only moves through the shipped Stripe checkout.
class _RefusingPurchaseController extends PurchaseController {
  @override
  Future<PurchaseResult> purchaseFromAppStore(String productId) async =>
      PurchaseResult.failed('Omi sells through its own checkout');

  @override
  Future<PurchaseResult> purchaseFromGooglePlay(String productId, String? basePlanId, String? offerId) async =>
      PurchaseResult.failed('Omi sells through its own checkout');

  @override
  Future<RestorationResult> restorePurchases() async => RestorationResult.failed('Use the paywall restore button');
}
