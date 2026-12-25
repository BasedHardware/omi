import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/onboarding_paywall_hard_position.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';

/// The sign-up trial paywall and Pocket's 30-day downsell are offered once per onboarding run.
/// Once the reader has left one, a relaunch (including the one iOS forces after a permission change
/// in Settings) resumes at their step instead of offering it again. Where the run offers them (at
/// sign-up, after the Connect step, or both) is kept the same way, so a relaunch never moves them.
/// The `both` arm's second paywall, after Connect, is offered once the same way. A run in the
/// hard/soft, start/end test keeps its plan here instead of a placement arm. Kept per account next
/// to the onboarding resume step and cleared with it when onboarding completes.
abstract final class SignupOffers {
  static String paywallKey(String uid) => 'onboarding/signupPaywall/$uid';
  static String upsellKey(String uid) => 'onboarding/trialUpsell/$uid';
  static String upsellPresentedKey(String uid) => 'onboarding/trialUpsellPresented/$uid';
  static String placementKey(String uid) => 'onboarding/trialPaywallPlacement/$uid';
  static String secondPaywallKey(String uid) => 'onboarding/secondPaywall/$uid';
  static String paywallPlanKey(String uid) => 'onboarding/paywallPlan/$uid';

  static const _closed = 'closed';
  static const _purchased = 'purchased';

  /// Enrolled runs only: the paywall was opened and has no answer yet.
  static const _presented = 'presented';

  /// The arms of an enrolled run, as stored and as sent to analytics.
  static const atSignup = OnboardingTrialPaywallPlacement.atSignup;
  static const afterConnect = OnboardingTrialPaywallPlacement.afterConnect;
  static const both = OnboardingTrialPaywallPlacement.both;

  /// A run with no arm whose sign-up paywall was never answered: the only kind an arm can still be
  /// assigned to.
  static bool undecided(String uid) {
    final prefs = SharedPreferencesUtil();
    return uid.isNotEmpty &&
        prefs.getString(placementKey(uid)).isEmpty &&
        prefs.getString(paywallPlanKey(uid)).isEmpty &&
        prefs.getString(paywallKey(uid)).isEmpty;
  }

  /// Keeps the hard/soft, start/end [plan] for the run when it is still [undecided], the same way
  /// [assign] keeps a placement arm. A run has one or the other, never both.
  static Future<void> assignPlan(String uid, OnboardingPaywallPlan plan) async {
    if (!undecided(uid)) return;
    await SharedPreferencesUtil().saveString(paywallPlanKey(uid), plan.encode());
  }

  /// The plan an active rule assigned this run, or null for a run outside that test. Reads only.
  static OnboardingPaywallPlan? assignedPlan(String uid) =>
      uid.isEmpty ? null : OnboardingPaywallPlan.decode(SharedPreferencesUtil().getString(paywallPlanKey(uid)));

  /// The paywall was opened and the reader has neither bought nor closed it: the app was closed on
  /// it, or it holds them (a hard arm). A relaunch comes back to it.
  static bool paywallUnanswered(String uid) =>
      uid.isNotEmpty && SharedPreferencesUtil().getString(paywallKey(uid)) == _presented;

  /// Keeps [arm] for the run when it is still [undecided]. Runs off the path to the first step,
  /// while the reader is on the consent screen, and waits for the write so a relaunch finds it.
  static Future<void> assign(String uid, String arm) async {
    if (!undecided(uid) || !OnboardingTrialPaywallPlacement.arms.contains(arm)) return;
    await SharedPreferencesUtil().saveString(placementKey(uid), arm);
  }

  /// The arm an active rule assigned this run ([atSignup], [afterConnect] or [both]), or null for a
  /// run outside the experiment, which stores nothing. Reads only.
  static String? assignedPlacement(String uid) {
    final stored = uid.isEmpty ? '' : SharedPreferencesUtil().getString(placementKey(uid));
    return OnboardingTrialPaywallPlacement.arms.contains(stored) ? stored : null;
  }

  /// The sign-up paywall of this run ended in a purchase.
  static bool purchased(String uid) =>
      uid.isNotEmpty && SharedPreferencesUtil().getString(paywallKey(uid)) == _purchased;

  /// The [both] arm's second paywall was answered (bought or closed): it is not offered again.
  static bool secondPaywallAnswered(String uid) {
    final stored = uid.isEmpty ? '' : SharedPreferencesUtil().getString(secondPaywallKey(uid));
    return stored == _closed || stored == _purchased;
  }

  /// The same boundary as [claimPaywallPresentation], for the [both] arm's second paywall.
  static Future<bool?> claimSecondPaywallPresentation(String uid) async {
    if (uid.isEmpty) return null;
    final prefs = SharedPreferencesUtil();
    final stored = prefs.getString(secondPaywallKey(uid));
    if (stored == _presented) return false;
    if (stored.isNotEmpty) return null;
    return await prefs.saveString(secondPaywallKey(uid), _presented) ? true : null;
  }

  /// Stores the second paywall's answer; null (no page, or no price shown) stores nothing.
  static Future<void> answerSecondPaywall(String uid, bool? purchased) async {
    if (purchased == null || uid.isEmpty) return;
    await SharedPreferencesUtil().saveString(secondPaywallKey(uid), purchased ? _purchased : _closed);
  }

  /// Nothing is left to offer this run: the reader bought, or closed the paywall and answered the
  /// downsell.
  static bool settled(String uid) {
    if (uid.isEmpty) return false;
    final stored = SharedPreferencesUtil().getString(paywallKey(uid));
    return stored == _purchased || (stored == _closed && SharedPreferencesUtil().getBool(upsellKey(uid)));
  }

  /// Enrolled runs, either arm: the paywall is about to open and count as an impression. True for
  /// its first presentation, stored before it counts; false when the same presentation is coming
  /// back after the app was killed on it; null when it could not be stored, and then it is not
  /// shown. The arm is written again with it, so a stored presentation always has its arm.
  static Future<bool?> claimPaywallPresentation(String uid, String arm) async {
    if (uid.isEmpty) return null;
    final prefs = SharedPreferencesUtil();
    final stored = prefs.getString(paywallKey(uid));
    if (stored == _presented) return false;
    if (stored.isNotEmpty) return null;
    if (!await prefs.saveString(placementKey(uid), arm)) return null;
    return await prefs.saveString(paywallKey(uid), _presented) ? true : null;
  }

  /// [claimPaywallPresentation] for a run in the hard/soft, start/end test: its plan is written
  /// again with the presentation instead of a placement arm.
  static Future<bool?> claimPlannedPaywallPresentation(String uid, OnboardingPaywallPlan plan) async {
    if (uid.isEmpty) return null;
    final prefs = SharedPreferencesUtil();
    final stored = prefs.getString(paywallKey(uid));
    if (stored == _presented) return false;
    if (stored.isNotEmpty) return null;
    if (!await prefs.saveString(paywallPlanKey(uid), plan.encode())) return null;
    return await prefs.saveString(paywallKey(uid), _presented) ? true : null;
  }

  /// Enrolled runs, either arm: the same boundary for the downsell sheet.
  static Future<bool?> claimUpsellPresentation(String uid) async {
    if (uid.isEmpty) return null;
    final prefs = SharedPreferencesUtil();
    if (prefs.getBool(upsellPresentedKey(uid))) return false;
    return await prefs.saveBool(upsellPresentedKey(uid), true) ? true : null;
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
    SharedPreferencesUtil().remove(upsellPresentedKey(uid));
    SharedPreferencesUtil().remove(placementKey(uid));
    SharedPreferencesUtil().remove(secondPaywallKey(uid));
    SharedPreferencesUtil().remove(paywallPlanKey(uid));
  }
}
