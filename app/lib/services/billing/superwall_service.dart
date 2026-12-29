import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:superwallkit_flutter/superwallkit_flutter.dart';

import 'package:omi/backend/http/api/payment.dart';

/// The Superwall SDK. Only an account the `superwall-paywalls` flag enrolls (`SuperwallGate`) ever
/// reaches [start]; for everyone else the SDK is never configured and makes no request.
///
/// Superwall renders paywalls and counts what happens on them. Money still moves only through the
/// shipped checkout: the paywalls sell two custom store products ([SuperwallPurchases]) and the
/// purchase controller below hands each purchase to the page showing the paywall, which opens
/// `PaywallCheckout` and reports its outcome back.
abstract final class SuperwallService {
  /// Public SDK keys of the "Omi" Superwall project (iOS app 58032, Android app 62018). Safe to
  /// ship: they only fetch paywalls and report paywall events.
  static const _iosKey = 'pk_D0wTMVck9b0rN9WQsQsvu';
  static const _androidKey = 'pk_m3-t_gDhbjMYq_85Xb-wl';

  /// The after-sign-up paywall.
  static const onboardingPlacement = 'omi_onboarding_paywall';

  /// Every other paywall opener; the opener's source goes along as the `source` param.
  static const paywallPlacement = 'omi_paywall';

  /// Pro moments (`ValueMomentPaywall.proMoment`), apart from [paywallPlacement] so its tests keep
  /// their own readers; `source` names the feature.
  static const proMomentPlacement = 'omi_pro_moment';

  /// Registered when the reader leaves the yearly checkout without buying; a campaign may show a
  /// decline paywall there (today's paywall offers monthly at that moment).
  static const checkoutAbandonedPlacement = 'omi_checkout_abandoned';

  /// The subscription cancel flow (`SuperwallCancelPage`): Superwall draws it, the app does the work.
  static const cancelPlacement = 'omi_cancel';

  /// The Superwall entitlement both products grant; a paid Omi plan holds it.
  static const entitlement = 'pro';

  static String placementFor(String source) => source == 'onboarding' ? onboardingPlacement : paywallPlacement;

  static String get _key {
    if (kIsWeb) return '';
    if (Platform.isIOS) return _iosKey;
    if (Platform.isAndroid) return _androidKey;
    return '';
  }

  static bool get platformSupported => _ready || _key.isNotEmpty;

  static Completer<bool>? _configured;
  static bool _ready = false;
  static String? _identified;
  static bool? _paid;

  /// The account asked for last, and a number that changes with it: a [start] whose turn is over touches nothing.
  static String? _wanted;
  static int _turn = 0;

  /// The account the native SDK was last given, settled or not.
  static String? _given;

  /// The SDK finished configuring in this process: a presentation question is answered locally.
  static bool get ready => _ready;

  /// The account Superwall is bound to; null before [start] and after [signedOut].
  static String? get identified => _identified;

  /// Configures the SDK once per process and binds it to [uid]. True when it is ready within
  /// [timeout]; false means the caller shows today's paywall. [paid] is the account's plan when it
  /// is known (null leaves Superwall's subscription status as it is).
  static Future<bool> start(
    String uid, {
    bool? paid,
    Map<String, Object?> attributes = const {},
    Duration timeout = const Duration(seconds: 5),
  }) async {
    if (!platformSupported || uid.isEmpty) return false;
    if (_wanted != uid) _turn++;
    _wanted = uid;
    final turn = _turn;
    try {
      var configured = _configured;
      if (configured == null) {
        configured = _configured = Completer<bool>();
        final options = SuperwallOptions()
          ..logging.level = kDebugMode ? LogLevel.warn : LogLevel.error
          // Every purchase is our own checkout, in every build: never Superwall's simulated one.
          ..testModeBehavior = TestModeBehavior.never
          // The checkout reports its own failures.
          ..paywalls.shouldShowPurchaseFailureAlert = false
          ..paywalls.restoreFailed.title = 'Nothing to restore'
          ..paywalls.restoreFailed.message =
              'We could not find an active Omi Pro subscription for this account. If you have one, check your connection and try again.';
        Superwall.configure(
          _key,
          purchaseController: _OmiPurchaseController(),
          options: options,
          completion: () {
            _ready = true;
            if (!configured!.isCompleted) configured.complete(true);
          },
        );
        Superwall.shared.setDelegate(SuperwallPaywallActions.delegate);
      }
      final ready = await configured.future.timeout(timeout, onTimeout: () => false);
      if (!ready || turn != _turn) return false;
      if (_identified != uid) {
        // Nobody, until the new account is settled: no plan can go to the wrong one meanwhile.
        _identified = null;
        _paid = null;
        if (_given != null && _given != uid) {
          await Superwall.shared.reset();
          if (turn != _turn) return false;
        }
        _given = uid;
        await Superwall.shared.identify(uid);
        if (turn != _turn) return false;
        _identified = uid;
      }
      if (attributes.isNotEmpty) await Superwall.shared.setUserAttributes(attributes);
      if (turn != _turn) return false;
      if (paid != null) await setPaid(paid);
      return turn == _turn;
    } catch (_) {
      return false;
    }
  }

  /// Superwall's subscription status for the identified account: a paid Omi plan is active with
  /// [entitlement], a free one inactive. Nothing happens before [start].
  static Future<void> setPaid(bool paid) async {
    final account = _identified;
    if (!_ready || account == null || _paid == paid) return;
    _paid = paid;
    try {
      await Superwall.shared.setSubscriptionStatus(
          paid ? SubscriptionStatusActive(entitlements: {Entitlement(id: entitlement)}) : SubscriptionStatusInactive());
    } catch (_) {
      if (_identified == account) _paid = null; // A late failure says nothing about the next account.
    }
  }

  /// Binds an account without configuring the SDK, which a test host cannot do. Null forgets everything.
  @visibleForTesting
  static void debugIdentify(String? uid, {Completer<bool>? configured}) {
    _configured = configured ?? (uid == null ? null : (Completer()..complete(true)));
    _ready = _configured != null;
    _identified = _given = _wanted = uid;
    _turn++;
    _paid = null;
  }

  static Future<void> setAttributes(Map<String, Object?> attributes) async {
    if (!_ready || _identified == null || attributes.isEmpty) return;
    try {
      await Superwall.shared.setUserAttributes(attributes);
    } catch (_) {}
  }

  /// Paywalls drawn from now on use the app's appearance instead of the phone's (the app can be
  /// pinned Light on a dark phone). Nothing happens before [start].
  static Future<void> setAppearance({required bool dark}) async {
    if (!_ready) return;
    try {
      await Superwall.shared.setInterfaceStyle(dark ? InterfaceStyle.dark : InterfaceStyle.light);
    } catch (_) {}
  }

  /// The account signed out: Superwall forgets it, and a [start] still on its way for it stops. Nothing else happens
  /// before [start].
  static Future<void> signedOut() async {
    _turn++;
    if (!_ready || _given == null) return;
    _given = null;
    _identified = null;
    _paid = null;
    try {
      await Superwall.shared.reset();
    } catch (_) {}
  }

  @visibleForTesting
  static bool Function(String placement)? wouldPresentForTesting;

  /// Whether registering [placement] would show a paywall to this reader now, answered from the
  /// configuration the SDK holds. False (holdout, no audience match, unknown placement, paywall
  /// not available, an error or no answer within [timeout]) means today's paywall.
  static Future<bool> wouldPresent(
    String placement,
    Map<String, Object> params, {
    Duration timeout = const Duration(milliseconds: 1500),
  }) async {
    final answer = wouldPresentForTesting;
    if (answer != null) return answer(placement);
    if (!_ready) return false;
    try {
      final result = await Superwall.shared.getPresentationResult(placement, params: params).timeout(timeout);
      return result is PaywallPresentationResult;
    } catch (_) {
      return false;
    }
  }
}

/// What the page showing a Superwall paywall does when the paywall asks to buy or restore. Both
/// return what the shipped checkout and restore returned.
abstract interface class SuperwallPurchaseHandler {
  Future<SuperwallPurchaseOutcome> buy({required bool yearly});
  Future<SuperwallRestoreOutcome> restore();
}

enum SuperwallPurchaseOutcome { purchased, cancelled, failed, pending }

enum SuperwallRestoreOutcome { paid, free, failed }

/// The custom store products the paywalls sell (Superwall custom store "Omi Stripe"). Each id names
/// one plan interval of the catalog; the price charged is always the catalog's, never Superwall's.
abstract final class SuperwallPurchases {
  static const yearlyProduct = 'omi_pro_yearly';
  static const monthlyProduct = 'omi_pro_monthly';

  static final List<SuperwallPurchaseHandler> _handlers = [];

  /// The page showing a paywall takes its purchases; the page opened last answers.
  static void attach(SuperwallPurchaseHandler handler) => _handlers.add(handler);

  static void detach(SuperwallPurchaseHandler handler) => _handlers.remove(handler);

  /// True for yearly, false for monthly, null for an id this build does not sell.
  static bool? intervalOf(String productId) => switch (productId) {
        yearlyProduct => true,
        monthlyProduct => false,
        _ => null,
      };

  /// A purchase the SDK asked for. Any other product id is refused: nothing is ever sold at a
  /// price its id does not name. With no paywall page open there is nobody to sell.
  static Future<PurchaseResult> purchase(String productId) async {
    final yearly = intervalOf(productId);
    if (yearly == null) return PurchaseResult.failed('Omi does not sell $productId');
    final handler = _handlers.lastOrNull;
    if (handler == null) return PurchaseResult.failed('No Omi paywall is open');
    _checkoutSession = null;
    final SuperwallPurchaseOutcome outcome;
    try {
      outcome = await handler.buy(yearly: yearly);
    } catch (_) {
      _checkoutSession = null;
      return PurchaseResult.failed('Checkout failed');
    }
    // Only a finished purchase keeps its session, for the report in [completed].
    if (outcome != SuperwallPurchaseOutcome.purchased) _checkoutSession = null;
    switch (outcome) {
      case SuperwallPurchaseOutcome.purchased:
        // The checkout finished; the plan read that confirms it may still be on its way.
        await SuperwallService.setPaid(true);
        return PurchaseResult.purchased;
      case SuperwallPurchaseOutcome.cancelled:
        return PurchaseResult.cancelled;
      case SuperwallPurchaseOutcome.pending:
        return PurchaseResult.pending;
      case SuperwallPurchaseOutcome.failed:
        return PurchaseResult.failed('Checkout failed');
    }
  }

  /// Where a finished purchase's Superwall transaction id goes: our backend, which names it on the
  /// revenue events it sends Superwall. Replaced in tests.
  @visibleForTesting
  static Future<void> Function(String customTransactionId, {String? sessionId}) report = reportSuperwallTransaction;

  static String? _checkoutSession;

  /// The Stripe Checkout session the purchase in flight opened. The page showing the paywall sets
  /// it; it is forgotten when that purchase does not finish and once it has been reported.
  static void checkoutSession(String sessionId) => _checkoutSession = sessionId;

  static final _uuid = RegExp(r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$');

  /// The SDK finished a purchase. For a custom store product its transaction id is the UUID the
  /// SDK made for that purchase (readable only now, after the checkout); anything else is not ours
  /// to report. The Checkout session goes along when the app still holds it. Nothing waits on the
  /// report, its answer is never read and its failure changes nothing.
  static void completed(String? transactionId) {
    final sessionId = _checkoutSession;
    _checkoutSession = null;
    if (transactionId == null || !_uuid.hasMatch(transactionId)) return;
    unawaited(report(transactionId, sessionId: sessionId).catchError((_) {}));
  }

  /// Only a paid plan completes the restore and lets the SDK dismiss the paywall.
  static Future<RestorationResult> restore() async {
    final handler = _handlers.lastOrNull;
    if (handler == null) return RestorationResult.failed('No Omi paywall is open');
    final SuperwallRestoreOutcome outcome;
    try {
      outcome = await handler.restore();
    } catch (_) {
      return RestorationResult.failed('Restore failed');
    }
    switch (outcome) {
      case SuperwallRestoreOutcome.paid:
        await SuperwallService.setPaid(true);
        return RestorationResult.restored;
      case SuperwallRestoreOutcome.free:
        await SuperwallService.setPaid(false);
        return RestorationResult.failed('Nothing to restore');
      case SuperwallRestoreOutcome.failed:
        return RestorationResult.failed('Restore failed');
    }
  }
}

class _OmiPurchaseController extends PurchaseController {
  @override
  Future<PurchaseResult> purchaseFromAppStore(String productId) => SuperwallPurchases.purchase(productId);

  @override
  Future<PurchaseResult> purchaseFromGooglePlay(String productId, String? basePlanId, String? offerId) =>
      SuperwallPurchases.purchase(productId);

  @override
  Future<RestorationResult> restorePurchases() => SuperwallPurchases.restore();
}

/// Android only: superwallkit_flutter 2.9.0 refuses a custom store product in its Android bridge
/// before the purchase reaches Dart, so an Android paywall's buy buttons fire these custom actions
/// instead of a Purchase action. iOS paywalls use Purchase actions and ignore them.
/// [redeemCode] works on both: a paywall's "Have a code?" opens the app's own code sheet.
abstract final class SuperwallPaywallActions {
  static const buyYearly = 'omi_buy_yearly';
  static const buyMonthly = 'omi_buy_monthly';
  static const redeemCode = 'omi_redeem_code';

  static final List<ValueChanged<String>> _handlers = [];

  static final SuperwallDelegate delegate = _Delegate();

  static bool get _platformUsesActions => !kIsWeb && Platform.isAndroid;

  /// The page showing a paywall takes the actions; the page opened last answers, and when it
  /// closes the page under it (the paywall a decline offer was opened from) answers again.
  static void attach(ValueChanged<String> handler) => _handlers.add(handler);

  static void detach(ValueChanged<String> handler) => _handlers.remove(handler);

  /// Unknown names are ignored: the paywall can only ask for the actions this build knows.
  @visibleForTesting
  static void dispatch(String name, {bool? platformUsesActions}) {
    final known = switch (name) {
      buyYearly || buyMonthly => platformUsesActions ?? _platformUsesActions,
      redeemCode => true,
      _ => false,
    };
    if (known) _handlers.lastOrNull?.call(name);
  }
}

class _Delegate extends SuperwallDelegate {
  @override
  void handleCustomPaywallAction(String name) => SuperwallPaywallActions.dispatch(name);

  @override
  void handleSuperwallEvent(SuperwallEventInfo eventInfo) {
    final event = eventInfo.event;
    if (event.type == EventType.transactionComplete) {
      SuperwallPurchases.completed(event.transaction?.originalTransactionIdentifier);
    }
  }

  @override
  void didPresentPaywall(PaywallInfo paywallInfo) {}
  @override
  void subscriptionStatusDidChange(SubscriptionStatus newValue) {}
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
