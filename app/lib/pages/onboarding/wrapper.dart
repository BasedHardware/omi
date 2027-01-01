import 'package:omi/pages/paywall/new_owner_offer_sheet.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'dart:async';

import 'package:clock/clock.dart';
import 'package:omi/services/auth/put_off_deletion.dart';
import 'package:omi/services/notifications.dart' show NotificationUtil;
import 'package:omi/services/onboarding_sync_runtime.dart';
import 'onboarding_step_telemetry.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/auth.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_flow.dart';
import 'package:omi/pages/onboarding/device_gate/device_gate_state.dart';
import 'package:omi/pages/onboarding/signup_offers.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/services/experiments/onboarding_paywall_hard_position.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';
import 'package:omi/services/experiments/paywall_decline_experiment.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';
import 'package:omi/services/retention_tuning.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/ui/ui.dart';

class OnboardingWrapper extends StatefulWidget {
  const OnboardingWrapper({super.key, this.forceAuthPage = false});

  final bool forceAuthPage;

  @visibleForTesting
  static bool? signupPaywallAnswerForTesting(
          {required bool shown, required bool purchased, Map<String, dynamic>? plans}) =>
      _OnboardingWrapperState.signupPaywallAnswer(shown: shown, purchased: purchased, plans: plans);

  /// Replace [signOutToAuthScreen] and [reopenApp] for a held reader's "Sign Out".
  @visibleForTesting
  static Future<void> Function()? signOutForTesting;
  @visibleForTesting
  static VoidCallback? reopenForTesting;

  /// Debug builds with `--dart-define=OMI_ONBOARDING_RERUN=1` walk onboarding again on a
  /// signed-in account; startup routing honours it so the reader lands in the wrapper.
  static bool get rerunForTesting => _OnboardingWrapperState._rerunForTesting;

  @override
  State<OnboardingWrapper> createState() => _OnboardingWrapperState();
}

class _OnboardingWrapperState extends State<OnboardingWrapper> with SingleTickerProviderStateMixin {
  static const int kAuthPage = 0;
  static const int kAiConsentPage = 1;

  static const _debugRerun = String.fromEnvironment('OMI_ONBOARDING_RERUN');
  static bool get _rerunForTesting => kDebugMode && _debugRerun == '1';

  int? _entryPage;
  late final AnimationController _backgroundAnimationController;
  late final Animation<double> _backgroundFadeAnimation;
  bool _enteringSteps = false;

  ProductAttempt? _onboardingAttempt;
  bool _finishing = false;
  bool _signupPaywallShown = false;
  late final _stepTelemetry = MobileOnboardingStepTelemetry(
    emit: const TypedEvents().emit,
    platform: () => switch (Theme.of(context).platform) {
      TargetPlatform.iOS => OnboardingStepCompletedPlatform.ios,
      TargetPlatform.android => OnboardingStepCompletedPlatform.android,
      _ => OnboardingStepCompletedPlatform.other,
    },
  );

  @override
  void initState() {
    super.initState();
    if (!widget.forceAuthPage && !SharedPreferencesUtil().onboardingCompleted) {
      _onboardingAttempt = ProductTelemetry.instance.start(
        ProductJourney.onboarding,
        surface: ProductSurface.onboarding,
      );
    }
    final signedIn = !widget.forceAuthPage && AuthService.instance.isSignedIn();
    _entryPage = signedIn ? (SharedPreferencesUtil().aiConsentGiven ? null : kAiConsentPage) : kAuthPage;
    if (_entryPage case final page?) _stepTelemetry.seed(page);

    // Initialize animation controllers
    _backgroundAnimationController = AnimationController(duration: const Duration(milliseconds: 500), vsync: this);

    // Initialize animations
    _backgroundFadeAnimation = Tween<double>(
      begin: 0.0,
      end: 1.0,
    ).animate(CurvedAnimation(parent: _backgroundAnimationController, curve: Curves.easeInOut));

    // Start initial animations
    _backgroundAnimationController.forward();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      if (mounted && _entryPage != null) unawaited(NotificationUtil.clearLaunchBadge());
      if (!widget.forceAuthPage && AuthService.instance.isSignedIn()) {
        if (mounted) {
          context.read<HomeProvider>().setupHasSpeakerProfile();
          // The consent gate is checked first and is independent of the
          // server-side onboardingCompleted flag. This ensures every user
          // — including someone signing back into a previously-onboarded
          // account on a fresh install — sees the consent screen at least
          // once before any AI processing begins.
          if (!SharedPreferencesUtil().aiConsentGiven) {
            _showConsent();
          } else if (SharedPreferencesUtil().onboardingCompleted && !_rerunForTesting) {
            await _routeHome(context);
          } else {
            _enterSteps();
          }
        }
      }
      // If not signed in, it stays at the Auth page (index 0)
    });
  }

  @override
  void dispose() {
    _hold?.dispose();
    _closeEnrollment();
    _onboardingAttempt?.complete(ProductOutcome.unobserved, failure: ProductFailure.incomplete);
    _backgroundAnimationController.dispose();
    super.dispose();
  }

  void _showConsent() {
    _lookUpPlacement();
    if (_entryPage == kAiConsentPage) return;
    _stepTelemetry.enter(kAiConsentPage);
    setState(() => _entryPage = kAiConsentPage);
  }

  void _completeOnboardingTelemetry() {
    _onboardingAttempt?.complete(ProductOutcome.success);
    _onboardingAttempt = null;
  }

  /// A returning account (onboarding already done on the server) goes straight Home. Home asks for
  /// notifications next to the first daily recap and for location at the first recording, instead
  /// of a permissions screen before Omi has shown anything.
  Future<void> _routeHome(BuildContext context) async {
    if (_entryPage != null) _stepTelemetry.exit();
    if (context.mounted) {
      routeToPage(context, const HomePageWrapper(), replace: true);
    }
  }

  /// Persists Pocket completion and routes home. A failed save leaves the step open.
  /// [plan]: a run in the hard/soft, start/end test whose paywall comes here, after the last step
  /// and before onboarding is saved as complete, so a relaunch on it comes back to it.
  Future<bool> _finishOnboarding({bool paywallShown = false, OnboardingPaywallPlan? plan}) async {
    if (_finishing) return false;
    _finishing = true;
    if (plan != null && plan.position == OnboardingPaywallPosition.end) {
      await _showPlannedPaywall(plan);
      if (_left || !context.mounted) {
        _finishing = false;
        return false;
      }
      paywallShown = paywallShown || _signupPaywallShown;
    }
    final saved = await OnboardingSyncRuntime.enqueue(completed: true);
    _finishing = false;
    if (!mounted || !context.mounted) return false;
    if (!saved) {
      OmiFeedback.error(context, context.l10n.somethingWentWrong);
      return false;
    }
    SharedPreferencesUtil().onboardingCompleted = true;
    SharedPreferencesUtil().remove('onboarding/resumeStep/${SharedPreferencesUtil().uid}');
    SignupOffers.clear(SharedPreferencesUtil().uid);
    if (_entryPage != null) _stepTelemetry.exit();
    _completeOnboardingTelemetry();
    PlatformManager.instance.analytics.onboardingCompleted();
    PaintingBinding.instance.imageCache.clear();
    if (!paywallShown) await _maybeShowOnboardingPaywall();
    if (!mounted) return true;
    // Sign-in happened inside onboarding, after the app shell's launch-time fetch, so Home and
    // Settings (Upgrade row, first-tap trial paywall) would otherwise have no subscription.
    unawaited(context.read<UsageProvider>().fetchSubscription());
    routeToPage(context, const HomePageWrapper(), replace: true);
    return true;
  }

  /// The experiment's end-of-onboarding placement: only arms whose payload asks for it, never
  /// control, and never when subscription UI is hidden (the router checks that). The `trial` arm
  /// has its placement right after sign-up instead ([_maybeShowSignupPaywall]).
  Future<void> _maybeShowOnboardingPaywall() async {
    final config = PaywallExperiment.current;
    if (!mounted || config.isControl || !config.onboardingPaywall) return;
    if (config.variant == PaywallVariant.trial) return;
    await PaywallRouter.openVariant(context, source: 'onboarding', config: config);
  }

  /// The `trial` arm's placement: once per onboarding run, right after sign-up and consent, before
  /// the first step. Dismissing it (close button) just continues onboarding; a relaunch after that
  /// resumes at the reader's step ([SignupOffers]).
  /// [placement] is the arm of a run enrolled in the placement experiment ([_placement]), and null
  /// for every other run, which gets the shipped sequence unchanged.
  /// [plan] is the plan of a run in the hard/soft, start/end test ([_paywallPlan]); [hold] is true
  /// while its paywall may not be closed.
  bool _signupPaywallPurchased = false;

  bool _signingOut = false;

  /// The reader left this account from the paywall (signed out, or deleted it): its page is gone
  /// before this one is disposed, and nothing here may answer, reopen or finish for them any more.
  bool get _left => !mounted || _signingOut || ModalRoute.of(context)?.isActive == false;

  /// "Sign Out" on a paywall that holds the reader.
  Future<void> _signOutWhileHeld() async {
    _signingOut = true;
    // Its reads are authenticated: none may refresh the token of the account that is leaving.
    _hold?.dispose();
    _closeEnrollment();
    try {
      await (OnboardingWrapper.signOutForTesting ?? signOutToAuthScreen)();
    } catch (error) {
      // Part of the account may be cleared already, so this page can't go on. Open the app again
      // with whoever is still signed in; nothing here was answered.
      Logger.error('Sign-out from the held paywall failed: ${error.runtimeType}');
      (OnboardingWrapper.reopenForTesting ?? reopenApp)();
      final root = globalNavigatorKey.currentContext;
      if (root == null || !root.mounted) return;
      OmiFeedback.error(root, root.l10n.somethingWentWrong,
          actionLabel: root.l10n.tryAgain, onAction: () => unawaited(_signOutWhileHeld()));
    }
  }

  /// The reader left a paywall that still held them (a hard arm): not an answer, nothing was stored.
  bool _leftWhileHeld = false;

  Future<void> _maybeShowSignupPaywall({
    String? placement,
    OnboardingPaywallPlan? plan,
    ValueListenable<bool>? hold,
  }) async {
    if (_signupPaywallShown) return;
    final config = PaywallExperiment.current;
    if (!mounted || config.variant != PaywallVariant.trial || !config.onboardingPaywall) return;
    _signupPaywallShown = true;
    _leftWhileHeld = false;
    final uid = SharedPreferencesUtil().uid;
    _signupPaywallPurchased = await SignupOffers.paywall(uid, () async {
      // The router needs the subscription (trial eligibility) that sign-in only started fetching.
      // After Connect it was just read again ([_showOffersAfterConnect]).
      final usage = context.read<UsageProvider>();
      if (placement != SignupOffers.afterConnect && usage.subscription == null) await usage.fetchSubscription();
      if (!mounted) return null;
      bool purchased = false;
      if (placement == null && plan == null) {
        final shown = await PaywallRouter.openVariant(
          context,
          source: 'onboarding',
          config: config,
          onResult: (result) => purchased = result == true,
        );
        return signupPaywallAnswer(shown: shown, purchased: purchased, plans: usage.availablePlans);
      }
      bool offered = false;
      final shown = await PaywallRouter.openVariant(
        context,
        source: 'onboarding',
        config: config,
        firstPresentation: () => plan != null
            ? SignupOffers.claimPlannedPaywallPresentation(uid, plan)
            : SignupOffers.claimPaywallPresentation(uid, placement!),
        onOfferPresented: () => offered = true,
        onResult: (result) => purchased = result == true,
        hold: hold,
        onSignOut: _signOutWhileHeld,
      );
      // Nothing is stored for an account that is signing out, a purchase included: the server has it.
      if (_signingOut || (!purchased && _left)) return null;
      final answer = enrolledPaywallAnswer(shown: shown, purchased: purchased, offered: offered);
      if (answer == false && hold?.value == true) {
        _leftWhileHeld = true;
        return null;
      }
      return answer;
    });
  }

  /// The paywall of a run in the hard/soft, start/end test, where its plan puts it: the same page
  /// and source as the shipped one, and for a paywall that can be closed the same 30-day downsell
  /// after it. A hard plan holds the reader only while the server confirms it ([PaywallHold]); with
  /// no confirmation, or once the rule is switched off, it is this same soft paywall. A held reader
  /// who still gets out without buying is not through: the paywall is presented again.
  Future<void> _showPlannedPaywall(OnboardingPaywallPlan plan) async {
    final uid = SharedPreferencesUtil().uid;
    if (SignupOffers.settled(uid)) return;
    // Pairing or the last step may be long after sign-up and the plan may have changed (another device, a code): a
    // hold needs a fresh read that still says free. The paywall itself opens on the last known plan.
    final fresh = plan.position == OnboardingPaywallPosition.start || await _freshPlanRead();
    if (!mounted) return;
    final hold = plan.dismissible || !fresh
        ? null
        : await PaywallHold.open(() => OnboardingPaywallHardPosition.readHard(plan.arm));
    if (!mounted) {
      hold?.dispose();
      return;
    }
    _hold = hold;
    try {
      var quickReturns = 0;
      while (mounted) {
        final open = clock.stopwatch()..start();
        _signupPaywallShown = false;
        await _maybeShowSignupPaywall(plan: plan, hold: hold?.held);
        if (_left || !_leftWhileHeld) break;
        // A held paywall that keeps closing at once is broken, not declined: stop holding.
        quickReturns = open.elapsed < const Duration(seconds: 2) ? quickReturns + 1 : 0;
        if (quickReturns >= 3) break;
      }
    } finally {
      hold?.dispose();
      _hold = null;
    }
    if (_left) return;
    if (_signupPaywallShown && !_signupPaywallPurchased) await _showDownsell(enrolled: true);
  }

  /// The hold of the hard paywall on screen, ended with this page if it goes first.
  PaywallHold? _hold;

  /// What the sign-up paywall's return counts as: bought, closed, or null (not stored) when no page
  /// was shown or the page could not load the plans and so offered nothing.
  static bool? signupPaywallAnswer({required bool shown, required bool purchased, Map<String, dynamic>? plans}) {
    if (!shown) return null;
    if (purchased) return true;
    return PaywallOffer.fromCatalog(plans) == null ? null : false;
  }

  /// The same for a run enrolled in the placement experiment, in either arm. [offered] comes from
  /// the page itself: it rendered an offer the reader could buy from the provider that sells on
  /// this build (Stripe's catalog or Google Play's offers), never the other one's.
  static bool? enrolledPaywallAnswer({required bool shown, required bool purchased, required bool offered}) {
    if (!shown) return null;
    if (purchased) return true;
    return offered ? false : null;
  }

  /// The 30-day downsell, once, after the paywall was closed without a purchase.
  Future<void> _showDownsell({bool enrolled = false}) {
    final uid = SharedPreferencesUtil().uid;
    return SignupOffers.upsell(uid, () async {
      // A decline-moment arm (30 days, or the first-year price) was this paywall's one offer: it was declined.
      if (PaywallDeclineExperiment.takeArmOfferShown()) return false;
      // The one-time new-owner price takes the downsell's slot when the server offers it; otherwise the
      // 30-day trial runs as before. Never both: one offer after the paywall closes.
      final newOwner = await NewOwnerCloseOffer.showAfterClose(context, source: 'onboarding');
      if (newOwner != null || !mounted) return newOwner;
      return TrialUpsellSheet.show(
        context,
        source: 'onboarding',
        firstPresentation: enrolled ? () => SignupOffers.claimUpsellPresentation(uid) : null,
      );
    });
  }

  /// The after-Connect order: the same paywall, then the same 30-day downsell when it was closed
  /// without a purchase. Runs when the reader leaves Connect and, after a relaunch past Connect,
  /// before the step that follows it. The plan may have changed since sign-up (another device, a
  /// code, Google Play), so only a fresh, successful read may offer a trial; a failed or slow read
  /// offers nothing and stores nothing, and the next launch tries again.
  static const _planReadWait = Duration(seconds: 4);

  Future<void> _showOffersAfterConnect() async {
    final uid = SharedPreferencesUtil().uid;
    if (SignupOffers.settled(uid)) return;
    if (!await _freshPlanRead() || !mounted) return;
    // This reader has had no paywall yet. A rule switched off since sign-up (the test ended, or the
    // hard/soft, start/end test took the account) still shows the deferred one here, once, so nobody
    // finishes onboarding without it. Only an answer that could not be read shows nothing: the next
    // launch asks again.
    if (await OnboardingTrialPaywallPlacement.readStillIn(SignupOffers.afterConnect) == null || !mounted) return;
    await _maybeShowSignupPaywall(placement: SignupOffers.afterConnect);
    if (!mounted) return;
    if (_signupPaywallShown && !_signupPaywallPurchased) await _showDownsell(enrolled: true);
  }

  /// A fresh, successful plan read within [_planReadWait]; false offers nothing this launch.
  Future<bool> _freshPlanRead() async {
    final usage = context.read<UsageProvider>();
    try {
      await usage.fetchSubscription(fresh: true).timeout(_planReadWait);
    } on TimeoutException {
      return false;
    }
    return mounted && !usage.subscriptionReadFailed && usage.subscription != null;
  }

  /// The `both` arm's second paywall: the same page, once, when the reader leaves Connect without having
  /// started a trial (a fresh read says still free and trial-eligible). No downsell follows it. Runs
  /// when the reader leaves Connect and, after a relaunch past Connect, before the step that follows.
  Future<void> _showSecondPaywall() async {
    final uid = SharedPreferencesUtil().uid;
    if (SignupOffers.purchased(uid) || SignupOffers.secondPaywallAnswered(uid)) return;
    if (!await _freshPlanRead() || !mounted) return;
    final usage = context.read<UsageProvider>();
    final subscription = usage.subscription!;
    if (subscription.subscription.plan.isPaid || !subscription.trialEligible) return;
    if (!await OnboardingTrialPaywallPlacement.stillIn(SignupOffers.both) || !mounted) return;
    final config = PaywallExperiment.current;
    if (config.variant != PaywallVariant.trial || !config.onboardingPaywall) return;
    var purchased = false;
    var offered = false;
    final shown = await PaywallRouter.openVariant(
      context,
      source: 'onboarding',
      config: config,
      // Counted where the page opens, once: the same presentation after a kill is not a second one.
      firstPresentation: () async {
        final first = await SignupOffers.claimSecondPaywallPresentation(uid);
        if (first == true) const TypedEvents().emit(const OnboardingSecondPaywallShown());
        return first;
      },
      onOfferPresented: () => offered = true,
      onResult: (result) => purchased = result == true,
    );
    final answer = enrolledPaywallAnswer(shown: shown, purchased: purchased, offered: offered);
    await SignupOffers.answerSecondPaywall(uid, answer);
    if (answer != null) {
      const TypedEvents().emit(OnboardingSecondPaywallAnswered(
        outcome:
            answer ? OnboardingSecondPaywallAnsweredOutcome.purchased : OnboardingSecondPaywallAnsweredOutcome.closed,
      ));
    }
  }

  Object? _enrollmentWindow;

  /// Starts the enrollment lookup for a run that has no arm yet. Off the path to the first step:
  /// the reader is on the consent screen and nothing waits for the answer.
  void _lookUpPlacement() {
    if (_enrollmentWindow != null) return;
    final config = PaywallExperiment.current;
    if (config.variant != PaywallVariant.trial || !config.onboardingPaywall) return;
    final uid = SharedPreferencesUtil().uid;
    if (SharedPreferencesUtil().onboardingCompleted || !SignupOffers.undecided(uid)) return;
    _enrollmentWindow = OnboardingTrialPaywallPlacement.lookUp(
      uid,
      assign: SignupOffers.assign,
      assignPlan: SignupOffers.assignPlan,
    );
  }

  /// The reader agreed, or left the consent screen: an answer that arrives from here on assigns
  /// nothing, and a lookup still waiting for the identity stops listening.
  void _closeEnrollment() {
    OnboardingTrialPaywallPlacement.close(_enrollmentWindow);
    _enrollmentWindow = null;
  }

  /// The arm of a run enrolled in the placement experiment, or null for every run no active rule
  /// enrolled. Read from what is stored, with no wait. Only the `trial` arm has a sign-up paywall to move.
  String? _placement() {
    final config = PaywallExperiment.current;
    if (config.variant != PaywallVariant.trial || !config.onboardingPaywall) return null;
    final uid = SharedPreferencesUtil().uid;
    final placement = SignupOffers.assignedPlacement(uid);
    if (placement != null) OnboardingTrialPaywallPlacement.recordExposure(uid, placement);
    return placement;
  }

  /// The plan of a run enrolled in the hard/soft, start/end test, or null for every other run. Read
  /// from what is stored, with no wait; entering the steps is the exposure, the same moment in every
  /// arm, because an end arm shows its paywall only to readers who get that far.
  OnboardingPaywallPlan? _paywallPlan() {
    final config = PaywallExperiment.current;
    if (config.variant != PaywallVariant.trial || !config.onboardingPaywall) return null;
    final uid = SharedPreferencesUtil().uid;
    final plan = SignupOffers.assignedPlan(uid);
    if (plan != null) OnboardingPaywallHardPosition.recordExposure(uid, plan.arm);
    return plan;
  }

  /// Pocket owns first-run onboarding after sign-in and consent.
  Future<void> _enterSteps() async {
    if (_enteringSteps) return;
    if (_entryPage != null) _stepTelemetry.exit();
    setState(() => _enteringSteps = true);
    try {
      _closeEnrollment();
      final uid = SharedPreferencesUtil().uid;
      final plan = _paywallPlan();
      final placement = plan == null ? _placement() : null;
      final afterConnect = placement == SignupOffers.afterConnect;
      final both = placement == SignupOffers.both;
      final resumesPastConnect = DeviceGateFlow.resumesPastConnect(uid) || PocketOnboardingFlow.resumesPastPairing(uid);
      final afterPairingPlan = plan?.position == OnboardingPaywallPosition.afterConnect ? plan : null;
      if (plan != null) {
        // A paired run saves training before it opens the offer. Resume even if killed during the read.
        if (plan.position == OnboardingPaywallPosition.start ||
            (afterPairingPlan != null &&
                (DeviceGateFlow.savedStep(uid) == DeviceGateFlowStep.training ||
                    SignupOffers.paywallUnanswered(uid)))) {
          await _showPlannedPaywall(plan);
          if (!mounted || _left) return;
        } else if (plan.position == OnboardingPaywallPosition.end && SignupOffers.paywallUnanswered(uid)) {
          // The app was closed on the end paywall: back to it and then Home, not the last step again.
          if (await _finishOnboarding(plan: plan) || !mounted || _left) return;
        }
      } else if (!afterConnect) {
        await _maybeShowSignupPaywall(placement: placement);
        if (!mounted) return;
        if (_signupPaywallShown && !_signupPaywallPurchased) {
          await _showDownsell(enrolled: placement != null);
          if (!mounted) return;
        }
      }
      // A relaunch past Connect: the offer the reader has not answered yet comes before the step.
      if (resumesPastConnect && (afterConnect || both)) {
        await (afterConnect ? _showOffersAfterConnect() : _showSecondPaywall());
        if (!mounted) return;
      }
      Future<bool> onComplete({required bool paywallShown}) =>
          _finishOnboarding(paywallShown: paywallShown || _signupPaywallShown, plan: plan);
      final afterPairing = afterConnect
          ? _showOffersAfterConnect
          : both
              ? _showSecondPaywall
              : null;
      final connectFirst = afterPairingPlan != null || _connectFirst(uid);
      // Who was shown which order, while both are given out; a relaunch in the middle is not a new run.
      if (DeviceGateFlow.savedStep(uid) == null &&
          !PocketOnboardingFlow.resumes(uid) &&
          RetentionKnob.onboardingConnectFirst.value > 0) {
        const TypedEvents().emit(OnboardingOrderShown(
          order: connectFirst ? OnboardingOrderShownOrder.connectFirst : OnboardingOrderShownOrder.previous,
        ));
      }
      await routeToPage(
        context,
        connectFirst
            ? DeviceGateFlow(
                onComplete: onComplete,
                onUseDifferentAccount: _useDifferentAccount,
                onAlreadyFinished: () => unawaited(_routeHome(context)),
                readStanding: _rerunForTesting ? () async => DeviceGateStanding.newcomer : readDeviceGateStanding,
                pairingRequiredForOffer: afterPairingPlan != null,
                afterPairing: afterPairingPlan == null ? afterPairing : () => _showPlannedPaywall(afterPairingPlan),
              )
            : PocketOnboardingFlow(onComplete: onComplete, afterPairing: afterPairing),
      );
    } finally {
      if (mounted) setState(() => _enteringSteps = false);
    }
  }

  /// Whether this run starts with an Omi ([DeviceGateFlow]). One past Connect ends in the order it
  /// began in; a new one, or one up to Connect, follows the tuning payload as it is here, after
  /// the paywall.
  bool _connectFirst(String uid) =>
      DeviceGateFlow.resumesPastConnect(uid) ||
      !PocketOnboardingFlow.resumes(uid) && RetentionTuning.picks(RetentionKnob.onboardingConnectFirst);

  /// "Use a Different Account" on the consent and connect steps: sign out and start again from the
  /// beginning.
  Future<void> _useDifferentAccount() async {
    _closeEnrollment();
    final navigator = Navigator.of(context, rootNavigator: true);
    final rootContext = globalNavigatorKey.currentContext;
    if (rootContext != null && rootContext.mounted) {
      await rootContext.read<AuthenticationProvider>().retireUserState(rootContext);
    }
    await SharedPreferencesUtil().clear();
    await AuthService.instance.signOut();
    if (navigator.mounted) {
      navigator.pushAndRemoveUntil(omiPageRoute(builder: (_) => const AppShell()), (_) => false);
    }
  }

  Widget _background() {
    return FadeTransition(
      opacity: _backgroundFadeAnimation,
      child: OnboardingBackground(assetPath: OnboardingBackdrop.welcome.assetPath),
    );
  }

  @override
  Widget build(BuildContext context) {
    final page = _entryPage;
    final pages = <Widget>[
      AuthComponent(
        onSignIn: () async {
          if (!mounted) return;
          final deletion = await context.read<AuthenticationProvider>().checkAccountDeletion();
          if (!context.mounted) return;
          if (deletion is! ApiSuccess<AccountDeletionStatus> || !opensAccount(deletion.data)) {
            Navigator.of(context).pushAndRemoveUntil(omiPageRoute(builder: (_) => const AppShell()), (_) => false);
            return;
          }
          PlatformManager.instance.analytics.onboardingStepCompleted('Auth');
          context.read<HomeProvider>().setupHasSpeakerProfile();
          // Refresh subscription on sign-in: AppShell only fetches it on mount,
          // so an in-session re-login would otherwise leave it null until the
          // Plan & Usage page is opened (missing Pro badge).
          context.read<UsageProvider>().fetchSubscription();
          unawaited(IntercomManager.instance.loginIdentifiedUser(SharedPreferencesUtil().uid).catchError((Object _) {
            debugPrint('Intercom identity sync failed after sign-in');
          }));
          // Consent is checked first regardless of server-side onboarding
          // state so a returning user signing in on a fresh install still
          // sees the consent screen before any AI processing begins.
          if (!SharedPreferencesUtil().aiConsentGiven) {
            _showConsent();
          } else if (SharedPreferencesUtil().onboardingCompleted) {
            await _routeHome(context);
          } else {
            _enterSteps();
          }
        },
      ),
      AiConsentWidget(
        onAgree: () async {
          if (!mounted) return;
          SharedPreferencesUtil().aiConsentGiven = true;
          PlatformManager.instance.analytics.onboardingStepCompleted('AI Consent');
          // If the server says this user already completed onboarding, jump
          // straight to home — their first-time onboarding ran in a previous
          // session and we don't want to re-run it.
          if (SharedPreferencesUtil().onboardingCompleted) {
            await _routeHome(context);
          } else {
            _enterSteps();
          }
        },
        onUseDifferentAccount: _useDifferentAccount,
      ),
    ];
    return GestureDetector(
      onTap: () => FocusScope.of(context).unfocus(),
      child: Scaffold(
        backgroundColor: OmiColors.surface0,
        body: Stack(
          children: [
            _background(),
            if (!_enteringSteps && page != null) Positioned.fill(child: pages[page]),
          ],
        ),
      ),
    );
  }
}
