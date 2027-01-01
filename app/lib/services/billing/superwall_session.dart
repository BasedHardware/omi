import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:flutter/widgets.dart';

import 'package:omi/app_globals.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/trial_paywall_page.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/billing/superwall_service.dart';
import 'package:omi/services/experiments/superwall_gate.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// Keeps the Superwall SDK in step with the signed-in account, for accounts the
/// `superwall-paywalls` flag enrolls and nobody else:
///  - when the analytics identity settles, one fresh flag read; an enrolled account gets the SDK
///    configured and identified (so Superwall has its sessions and can preload paywalls);
///  - plan changes keep Superwall's subscription status and user attributes current;
///  - sign-out resets Superwall's identity.
abstract final class SuperwallSession {
  static UsageProvider? _usage;
  static bool _started = false;
  static ValueListenable<String?> _identity = AnalyticsManager.settledIdentity;
  static Future<bool> Function(String uid) _enrolls = SuperwallGate.refresh;
  static Future<bool> Function(String uid) _enrolledNow = SuperwallGate.enrolled;

  /// The plan last told to Superwall, and whose it is.
  static ({String uid, bool paid})? _reported;

  /// Called once, when the app's [UsageProvider] exists.
  static void start(
    UsageProvider usage, {
    @visibleForTesting ValueListenable<String?>? identity,
    @visibleForTesting Future<bool> Function(String uid)? enrolls,
    @visibleForTesting Future<bool> Function(String uid)? enrolledNow,
  }) {
    _usage = usage;
    if (_started || !SuperwallService.platformSupported) return;
    _started = true;
    _identity = identity ?? _identity;
    _enrolls = enrolls ?? _enrolls;
    _enrolledNow = enrolledNow ?? _enrolledNow;
    _identity.addListener(_identityChanged);
    usage.addListener(_usageChanged);
    _identityChanged();
  }

  @visibleForTesting
  static void debugStop() {
    _identity.removeListener(_identityChanged);
    _usage?.removeListener(_usageChanged);
    _identity = AnalyticsManager.settledIdentity;
    _enrolls = SuperwallGate.refresh;
    _enrolledNow = SuperwallGate.enrolled;
    _usage = null;
    _started = false;
    _reported = null;
  }

  static void _identityChanged() {
    final uid = SharedPreferencesUtil().uid;
    if (_identity.value == null) {
      // Signed out (not an identity that is only settling again).
      if (uid.isEmpty) {
        _reported = null;
        unawaited(SuperwallService.signedOut());
      }
      return;
    }
    unawaited(() async {
      final enrolled = await _enrolls(uid);
      if (SharedPreferencesUtil().uid != uid) return; // The answer is about an account that has left.
      if (enrolled) {
        // Analytics settling again says nothing new about the account Superwall holds; the plan in memory may even be
        // the one from before a purchase Superwall already knows of.
        if (SuperwallService.identified != uid) await _startSdk(uid);
      } else if (SuperwallService.identified != uid) {
        // Another account, not enrolled: Superwall must not keep the previous one.
        await SuperwallService.signedOut();
      }
    }());
  }

  static void _usageChanged() {
    final usage = _usage;
    final paid = usage?.subscription?.subscription.plan.isPaid;
    final uid = SharedPreferencesUtil().uid;
    // Until Superwall holds this account, its plan waits for [_startSdk].
    if (usage == null || paid == null || SuperwallService.identified != uid) return;
    if (_reported == (uid: uid, paid: paid)) return;
    _reported = (uid: uid, paid: paid);
    unawaited(SuperwallService.setPaid(paid));
    unawaited(SuperwallService.setAttributes(attributes(usage)));
  }

  static Future<bool> _startSdk(String uid, {BuildContext? context}) async {
    final usage = _usage;
    final ready = await SuperwallService.start(
      uid,
      paid: usage?.subscription?.subscription.plan.isPaid,
      attributes: usage == null ? const {} : attributes(usage, context: context),
    );
    // The plan may have arrived while the SDK was starting.
    final paid = usage?.subscription?.subscription.plan.isPaid;
    if (ready && paid != null && SharedPreferencesUtil().uid == uid && SuperwallService.identified == uid) {
      _reported = (uid: uid, paid: paid);
      await SuperwallService.setPaid(paid);
    }
    return ready;
  }

  /// A paywall is about to open for the signed-in reader: true when the flag enrolls the account
  /// right now and the SDK is ready for it. False means today's paywall.
  static Future<bool> readyForPaywall(BuildContext context) async {
    final uid = SharedPreferencesUtil().uid;
    if (!SuperwallService.platformSupported || !await _enrolledNow(uid)) return false;
    if (!context.mounted || SharedPreferencesUtil().uid != uid) return false;
    return _startSdk(uid, context: context);
  }

  /// What Superwall knows about the reader: campaign audiences filter on these and the paywall's
  /// text reads the price values (`{{ user.omi_yearly_price }}`). Prices always come from our
  /// catalog, never typed into the Superwall editor. Unknown values are left out.
  static Map<String, Object?> attributes(UsageProvider usage, {BuildContext? context}) {
    final subscription = usage.subscription;
    final locale = _languageCode(context);
    final offer = PaywallOffer.fromCatalog(usage.availablePlans);
    return {
      'omi_platform': defaultTargetPlatform == TargetPlatform.android ? 'android' : 'ios',
      if (locale != null) 'omi_locale': locale,
      'omi_billing': usage.billingProviderUnknown || subscription == null
          ? 'unknown'
          : usage.buysThroughPlay
              ? 'play'
              : 'stripe',
      if (subscription != null) ...{
        'omi_plan': subscription.subscription.plan.wireName,
        'omi_trial_eligible': subscription.trialEligible,
      },
      if (offer != null) ...priceAttributes(offer),
    };
  }

  /// The catalog prices the paywall shows, also sent as placement params.
  static Map<String, Object> priceAttributes(PaywallOffer offer) {
    final yearly = offer.yearly;
    final monthly = offer.monthly;
    final values = <String, Object?>{
      'omi_trial_days': TrialPaywallPage.trialDays,
      'omi_currency': (yearly ?? monthly)?.currency,
      'omi_yearly_price': yearly?.formatted,
      'omi_yearly_per_month': yearly?.formattedPerMonth,
      'omi_monthly_price': monthly?.formatted,
      'omi_yearly_saving_percent': offer.yearlySavingPercent,
    };
    return {
      for (final entry in values.entries)
        if (entry.value != null) entry.key: entry.value!,
    };
  }

  /// The language the reader sees the app in.
  static String? _languageCode(BuildContext? context) {
    final target = context != null && context.mounted ? context : globalNavigatorKey.currentContext;
    return target == null ? null : Localizations.maybeLocaleOf(target)?.languageCode;
  }
}
