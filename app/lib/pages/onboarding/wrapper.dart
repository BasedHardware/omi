import 'package:omi/providers/auth_provider.dart';
import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_result.dart';
import 'dart:async';

import 'package:omi/services/agent_connect/connect_ai_prompt.dart';
import 'package:omi/services/onboarding_sync_runtime.dart';
import 'onboarding_step_telemetry.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/gen/assets.gen.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/onboarding/ai_consent_widget.dart';
import 'package:omi/pages/onboarding/auth.dart';
import 'package:omi/pages/onboarding/signup_offers.dart';
import 'package:omi/pages/onboarding/variants/pocket/pocket_onboarding_flow.dart';
import 'package:omi/pages/paywall/trial_upsell_sheet.dart';
import 'package:omi/pages/paywall/paywall_checkout.dart';
import 'package:omi/pages/paywall/paywall_router.dart';
import 'package:omi/services/experiments/onboarding_trial_paywall_placement.dart';
import 'package:omi/services/experiments/paywall_experiment.dart';
import 'package:omi/pages/onboarding/widgets/onboarding_step_layout.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/analytics/intercom.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/analytics/product_telemetry.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/core/app_shell.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/auth/clear_user_state.dart';

class OnboardingWrapper extends StatefulWidget {
  const OnboardingWrapper({super.key, this.forceAuthPage = false});

  final bool forceAuthPage;

  @visibleForTesting
  static bool? signupPaywallAnswerForTesting(
          {required bool shown, required bool purchased, Map<String, dynamic>? plans}) =>
      _OnboardingWrapperState.signupPaywallAnswer(shown: shown, purchased: purchased, plans: plans);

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
    _onboardingAttempt?.complete(ProductOutcome.unobserved, failure: ProductFailure.incomplete);
    _backgroundAnimationController.dispose();
    super.dispose();
  }

  void _showConsent() {
    OnboardingTrialPaywallPlacement.warm(SharedPreferencesUtil().uid);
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
  Future<bool> _finishOnboarding({bool paywallShown = false}) async {
    if (_finishing) return false;
    _finishing = true;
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
    // Home offers connecting ChatGPT, Claude or an agent once the first day has some data in it.
    ConnectAiPrompt.instance.armAfterOnboarding();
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
  /// the first step, or after the Connect step ([_offersAfterConnect]). Dismissing it (close button)
  /// just continues onboarding; a relaunch after that resumes at the reader's step ([SignupOffers]).
  bool _signupPaywallPurchased = false;

  Future<void> _maybeShowSignupPaywall() async {
    if (_signupPaywallShown) return;
    final config = PaywallExperiment.current;
    if (!mounted || config.variant != PaywallVariant.trial || !config.onboardingPaywall) return;
    _signupPaywallShown = true;
    _signupPaywallPurchased = await SignupOffers.paywall(SharedPreferencesUtil().uid, () async {
      // The router needs the subscription (trial eligibility) that sign-in only started fetching.
      final usage = context.read<UsageProvider>();
      if (usage.subscription == null) await usage.fetchSubscription();
      if (!mounted) return null;
      bool purchased = false;
      final shown = await PaywallRouter.openVariant(
        context,
        source: 'onboarding',
        config: config,
        onResult: (result) => purchased = result == true,
      );
      return signupPaywallAnswer(shown: shown, purchased: purchased, plans: usage.availablePlans);
    });
  }

  /// What the sign-up paywall's return counts as: bought, closed, or null (not stored) when no page
  /// was shown or the page could not load the plans and so offered nothing.
  static bool? signupPaywallAnswer({required bool shown, required bool purchased, Map<String, dynamic>? plans}) {
    if (!shown) return null;
    if (purchased) return true;
    return PaywallOffer.fromCatalog(plans) == null ? null : false;
  }

  /// The sign-up paywall, then the 30-day downsell when it was closed without a purchase.
  Future<void> _showSignupOffers() async {
    await _maybeShowSignupPaywall();
    if (!mounted) return;
    if (_signupPaywallShown && !_signupPaywallPurchased) {
      await SignupOffers.upsell(
          SharedPreferencesUtil().uid, () => TrialUpsellSheet.show(context, source: 'onboarding'));
    }
  }

  /// Whether this run offers the sign-up paywall after the Connect step instead of before the
  /// first step. Decided once per run and kept ([SignupOffers.offeredAfterConnect]), so a relaunch
  /// never moves it. Only the `trial` arm has a sign-up paywall to move.
  Future<bool> _offersAfterConnect() async {
    final config = PaywallExperiment.current;
    if (config.variant != PaywallVariant.trial || !config.onboardingPaywall) return false;
    final uid = SharedPreferencesUtil().uid;
    final after = await SignupOffers.offeredAfterConnect(uid, () => OnboardingTrialPaywallPlacement.afterConnect(uid));
    // A run no rule assigned (no rule, no answer) is not an exposure.
    if (SignupOffers.assignedPlacement(uid) case final placement?) {
      OnboardingTrialPaywallPlacement.recordExposure(placement);
    }
    return after;
  }

  /// Pocket owns first-run onboarding after sign-in and consent.
  Future<void> _enterSteps() async {
    if (_enteringSteps) return;
    if (_entryPage != null) _stepTelemetry.exit();
    setState(() => _enteringSteps = true);
    try {
      final afterConnect = await _offersAfterConnect();
      if (!mounted) return;
      // A run that resumes past the Connect step without an answer is offered now, like a sign-up
      // paywall that could not be shown is on the next launch.
      if (!afterConnect || PocketOnboardingFlow.resumesPastPairing(SharedPreferencesUtil().uid)) {
        await _showSignupOffers();
        if (!mounted) return;
      }
      await routeToPage(
        context,
        PocketOnboardingFlow(
          onComplete: ({required bool paywallShown}) =>
              _finishOnboarding(paywallShown: paywallShown || _signupPaywallShown),
          afterPairing: afterConnect ? _showSignupOffers : null,
        ),
      );
    } finally {
      if (mounted) setState(() => _enteringSteps = false);
    }
  }

  /// "Use a Different Account" on the consent step: sign out and start again from the beginning.
  Future<void> _useDifferentAccount() async {
    final navigator = Navigator.of(context, rootNavigator: true);
    final rootContext = globalNavigatorKey.currentContext;
    if (rootContext != null && rootContext.mounted) clearAllUserState(rootContext);
    await SharedPreferencesUtil().clear();
    await AuthService.instance.signOut();
    navigator.pushAndRemoveUntil(omiPageRoute(builder: (_) => const AppShell()), (_) => false);
  }

  Widget _background() {
    final media = MediaQuery.of(context);
    return FadeTransition(
      opacity: _backgroundFadeAnimation,
      child: Container(
        height: media.size.height,
        decoration: BoxDecoration(
          image: DecorationImage(
            image: ResizeImage(
              AssetImage(Assets.images.onboardingBg2.path),
              width: (media.size.width * media.devicePixelRatio).round(),
              height: (media.size.height * media.devicePixelRatio).round(),
            ),
            fit: BoxFit.cover,
          ),
        ),
      ),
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
          if (deletion is! ApiSuccess<AccountDeletionStatus> || deletion.data.pendingDeletion) {
            Navigator.of(context).pushAndRemoveUntil(omiPageRoute(builder: (_) => const AppShell()), (_) => false);
            return;
          }
          PlatformManager.instance.analytics.onboardingStepCompleted('Auth');
          context.read<HomeProvider>().setupHasSpeakerProfile();
          // Refresh subscription on sign-in: AppShell only fetches it on mount,
          // so an in-session re-login would otherwise leave it null until the
          // Plan & Usage page is opened (missing Pro badge).
          context.read<UsageProvider>().fetchSubscription();
          IntercomManager.instance.loginIdentifiedUser(SharedPreferencesUtil().uid);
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
            OnboardingStepLayout(
              reserveHeader: false,
              child: _enteringSteps || page == null ? const SizedBox.shrink() : pages[page],
            ),
          ],
        ),
      ),
    );
  }
}
