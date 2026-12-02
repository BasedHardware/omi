import 'package:omi/backend/preferences.dart';

/// The sign-up trial paywall and Pocket's 30-day downsell are offered once per onboarding run.
/// Once the reader has left one, a relaunch (including the one iOS forces after a permission change
/// in Settings) resumes at their step instead of offering it again. Where the run offers them (at
/// sign-up, or after the Connect step) is decided once and kept the same way, so a relaunch never
/// moves them. Kept per account next to the onboarding resume step and cleared with it when
/// onboarding completes.
abstract final class SignupOffers {
  static String paywallKey(String uid) => 'onboarding/signupPaywall/$uid';
  static String upsellKey(String uid) => 'onboarding/trialUpsell/$uid';
  static String placementKey(String uid) => 'onboarding/trialPaywallPlacement/$uid';

  static const _closed = 'closed';
  static const _purchased = 'purchased';

  /// The two orders, as stored and as sent to analytics.
  static const atSignup = 'signup';
  static const afterConnect = 'after_connect';
  static const _unassigned = 'unassigned';

  /// Whether this onboarding run offers the paywall after the Connect step instead of at sign-up.
  /// [decide] is asked once per run and answers null when no rule assigned the account (no rule, a
  /// failed or slow read): the run then keeps the sign-up order without counting as assigned. A
  /// relaunch gets the stored answer. A reader who already left the sign-up paywall stays in the
  /// sign-up order, unassigned.
  static Future<bool> offeredAfterConnect(String uid, Future<bool?> Function() decide) async {
    final prefs = SharedPreferencesUtil();
    if (uid.isEmpty) return await decide() ?? false;
    final stored = prefs.getString(placementKey(uid));
    if (stored == afterConnect) return true;
    if (stored == atSignup || stored == _unassigned) return false;
    final answer = prefs.getString(paywallKey(uid)).isEmpty ? await decide() : null;
    await prefs.saveString(
      placementKey(uid),
      switch (answer) { true => afterConnect, false => atSignup, null => _unassigned },
    );
    return answer ?? false;
  }

  /// The order a rule assigned this run ([atSignup] or [afterConnect]), or null when the run kept
  /// the sign-up order by default. Only an assigned run is an experiment exposure.
  static String? assignedPlacement(String uid) {
    final stored = uid.isEmpty ? '' : SharedPreferencesUtil().getString(placementKey(uid));
    return stored == afterConnect || stored == atSignup ? stored : null;
  }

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
    SharedPreferencesUtil().remove(placementKey(uid));
  }
}
