import 'dart:async';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';

/// The sign-up trial paywall and Pocket's 30-day downsell are offered once per onboarding run.
/// Once the reader has left one, a relaunch (including the one iOS forces after a permission change
/// in Settings) resumes at their step instead of offering it again. Where the run offers them (at
/// sign-up, or after the Connect step) is kept the same way, so a relaunch never moves them. Kept
/// per account next to the onboarding resume step and cleared with it when onboarding completes.
abstract final class SignupOffers {
  static String paywallKey(String uid) => 'onboarding/signupPaywall/$uid';
  static String upsellKey(String uid) => 'onboarding/trialUpsell/$uid';
  static String upsellPresentedKey(String uid) => 'onboarding/trialUpsellPresented/$uid';
  static String placementKey(String uid) => 'onboarding/trialPaywallPlacement/$uid';

  static const _closed = 'closed';
  static const _purchased = 'purchased';

  /// After-Connect order only: the paywall rendered its offer and has no answer yet.
  static const _presented = 'presented';

  /// The two arms of an enrolled run, as stored and as sent to analytics.
  static const atSignup = OnboardingTrialPaywallPlacement.atSignup;
  static const afterConnect = OnboardingTrialPaywallPlacement.afterConnect;
  static const _unassigned = 'unassigned';

  /// A run with no order yet whose sign-up paywall was never answered: the only kind an arm can
  /// still be assigned to.
  static bool undecided(String uid) {
    final prefs = SharedPreferencesUtil();
    return uid.isNotEmpty && prefs.getString(placementKey(uid)).isEmpty && prefs.getString(paywallKey(uid)).isEmpty;
  }

  /// Keeps [arm] for the run when it is still [undecided]. Runs off the path to the first step,
  /// while the reader is on the consent screen, and waits for the write so a relaunch finds it.
  static Future<void> assign(String uid, String arm) async {
    if (!undecided(uid) || (arm != afterConnect && arm != atSignup)) return;
    await SharedPreferencesUtil().saveString(placementKey(uid), arm);
  }

  /// Whether this onboarding run offers the paywall after the Connect step instead of at sign-up.
  /// Reads what is stored and nothing else: no network, no wait. A run without an assigned arm at
  /// this point is pinned to the sign-up order, unassigned, so nothing that arrives later (a slow
  /// lookup, a rule change, a relaunch) moves it.
  static bool offeredAfterConnect(String uid) {
    if (uid.isEmpty) return false;
    final prefs = SharedPreferencesUtil();
    final stored = prefs.getString(placementKey(uid));
    if (stored == afterConnect) return true;
    if (stored.isEmpty) {
      // Only the after-Connect order marks an offer as presented, so a run whose arm write was
      // lost (the app was killed before it reached disk) keeps its order.
      final wasAfterConnect = paywallPresented(uid) || upsellPresented(uid);
      unawaited(prefs.saveString(placementKey(uid), wasAfterConnect ? afterConnect : _unassigned));
      return wasAfterConnect;
    }
    return false;
  }

  /// Nothing is left to offer this run: the reader bought, or closed the paywall and answered the
  /// downsell.
  static bool settled(String uid) {
    if (uid.isEmpty) return false;
    final stored = SharedPreferencesUtil().getString(paywallKey(uid));
    return stored == _purchased || (stored == _closed && SharedPreferencesUtil().getBool(upsellKey(uid)));
  }

  /// The arm an active rule assigned this run ([atSignup] or [afterConnect]), or null when the run
  /// kept the sign-up order by default. Only an assigned run is an experiment exposure.
  static String? assignedPlacement(String uid) {
    final stored = uid.isEmpty ? '' : SharedPreferencesUtil().getString(placementKey(uid));
    return stored == afterConnect || stored == atSignup ? stored : null;
  }

  /// After-Connect order: the paywall rendered its offer. A relaunch before the reader answers
  /// brings the same paywall back without counting a second impression.
  static void markPaywallPresented(String uid) {
    if (uid.isEmpty || SharedPreferencesUtil().getString(paywallKey(uid)).isNotEmpty) return;
    unawaited(SharedPreferencesUtil().saveString(paywallKey(uid), _presented));
  }

  static bool paywallPresented(String uid) =>
      uid.isNotEmpty && SharedPreferencesUtil().getString(paywallKey(uid)) == _presented;

  /// After-Connect order: the same for the downsell sheet.
  static void markUpsellPresented(String uid) {
    if (uid.isNotEmpty) unawaited(SharedPreferencesUtil().saveBool(upsellPresentedKey(uid), true));
  }

  static bool upsellPresented(String uid) => uid.isNotEmpty && SharedPreferencesUtil().getBool(upsellPresentedKey(uid));

  /// Shows the sign-up paywall through [open] unless this account already left it. [open] returns
  /// whether the reader bought, or null when no paywall page was shown (nothing is stored then, so the
  /// next launch decides again exactly as the first did). Returns whether the reader bought.
  static Future<bool> paywall(String uid, Future<bool?> Function() open) async {
    final stored = SharedPreferencesUtil().getString(paywallKey(uid));
    if (uid.isNotEmpty && (stored == _closed || stored == _purchased)) return stored == _purchased;
    final purchased = await open();
    if (purchased == null) return false;
    if (uid.isNotEmpty) await SharedPreferencesUtil().saveString(paywallKey(uid), purchased ? _purchased : _closed);
    return purchased;
  }

  /// Shows the downsell through [open] unless this account already left it. [open] returns null when
  /// no sheet was shown (offline, plans not loaded): nothing is stored then.
  static Future<void> upsell(String uid, Future<bool?> Function() open) async {
    if (uid.isNotEmpty && SharedPreferencesUtil().getBool(upsellKey(uid))) return;
    final answer = await open();
    if (answer != null && uid.isNotEmpty) await SharedPreferencesUtil().saveBool(upsellKey(uid), true);
  }

  static void clear(String uid) {
    SharedPreferencesUtil().remove(paywallKey(uid));
    SharedPreferencesUtil().remove(upsellKey(uid));
    SharedPreferencesUtil().remove(upsellPresentedKey(uid));
    SharedPreferencesUtil().remove(placementKey(uid));
  }
}
