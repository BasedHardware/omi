import 'dart:async';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/core/app_shell.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/utils/alerts/app_snackbar.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

class MobileApp extends StatefulWidget {
  const MobileApp({super.key, this.onAdmitted});

  /// Called when the account check lets a signed-in account in (see [AccountDeletionGate.onAdmitted]).
  final VoidCallback? onAdmitted;

  /// Whether a signed-in launch lands on Home rather than consent or onboarding.
  static bool opensHome() =>
      SharedPreferencesUtil().aiConsentGiven &&
      SharedPreferencesUtil().onboardingCompleted &&
      !OnboardingWrapper.rerunForTesting;

  @override
  State<MobileApp> createState() => _MobileAppState();
}

class _MobileAppState extends State<MobileApp> {
  int _lastPresentedSessionExpiration = 0;

  void _presentSessionExpiration(int generation, AuthSessionExpirationReason? reason) {
    if (generation <= _lastPresentedSessionExpiration) return;
    _lastPresentedSessionExpiration = generation;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      final l10n = context.l10n;
      // A deleted account is not an expired token: signing in again with the
      // same account hits the same fence until the wipe finishes.
      AppSnackbar.showSnackbarError(
        reason == AuthSessionExpirationReason.accountDeleted
            ? l10n.accountDeletionInProgressSignInAgain
            : l10n.sessionExpiredSignInAgain,
      );
    });
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<AuthenticationProvider>(
      builder: (context, authProvider, child) {
        if (authProvider.requiresReauthentication) {
          _presentSessionExpiration(authProvider.sessionExpirationGeneration, authProvider.sessionExpirationReason);
          return const OnboardingWrapper(forceAuthPage: true);
        }
        if (authProvider.isSignedIn()) {
          // Cutover gate sits above onboarding and home so completed-onboarding
          // navigator replacements cannot bypass enforcement, and product
          // widgets are not constructed while blocked.
          return AccountDeletionGate(
            key: ValueKey(authProvider.user?.uid ?? SharedPreferencesUtil().uid),
            check: authProvider.checkAccountDeletion,
            onAdmitted: widget.onAdmitted,
            onErrorShown: (kind) => const TypedEvents().emit(AccountCheckErrorShown(
              reason: switch (kind) {
                ApiProblemKind.transport => AccountCheckErrorShownReason.network,
                ApiProblemKind.authTerminal || ApiProblemKind.authTransient => AccountCheckErrorShownReason.session,
                ApiProblemKind.server => AccountCheckErrorShownReason.server,
                _ => AccountCheckErrorShownReason.other,
              },
            )),
            onFinished: () =>
                Navigator.of(context).pushAndRemoveUntil(omiPageRoute(builder: (_) => const AppShell()), (_) => false),
            onRestored: () {
              unawaited(AccountCutoverRuntime.instance.refresh());
              Navigator.of(context).pushAndRemoveUntil(omiPageRoute(builder: (_) => const AppShell()), (_) => false);
            },
            productBuilder: (context) => AccountCutoverBlockingGate(
              // Re-read local consent and completion on auth rebuilds too.
              productBuilder: (_) => SignedInLanding(opensHome: MobileApp.opensHome()),
            ),
          );
        } else {
          // Signed out: the sign-in screen is the first screen (no separate welcome page).
          return const OnboardingWrapper();
        }
      },
    );
  }
}

/// Only listen once the signed-in account has passed both product gates.
class SignedInLanding extends StatefulWidget {
  const SignedInLanding({
    super.key,
    this.opensHome,
    this.home = const HomePageWrapper(),
    this.onboarding = const OnboardingWrapper(),
  });

  /// Snapshot passed by [MobileApp] so auth-driven rebuilds re-evaluate landing state.
  final bool? opensHome;
  final Widget home;
  final Widget onboarding;

  @override
  State<SignedInLanding> createState() => _SignedInLandingState();
}

class _SignedInLandingState extends State<SignedInLanding> {
  @override
  void initState() {
    super.initState();
    AuthService.onboardingStateVersion.addListener(_onRestored);
  }

  void _onRestored() {
    // Consent still comes first. The wrapper pushes the onboarding steps
    // above this route, so changing the child alone would leave them visible.
    if (!MobileApp.opensHome()) return;
    final landing = ModalRoute.of(context);
    if (landing != null && landing.isActive) {
      Navigator.of(context).popUntil((route) => route == landing);
    }
    setState(() {});
  }

  @override
  void dispose() {
    AuthService.onboardingStateVersion.removeListener(_onRestored);
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => MobileApp.opensHome() ? widget.home : widget.onboarding;
}
