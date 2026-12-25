import 'dart:async';
import 'package:omi/services/account_cutover/account_cutover_runtime.dart';
import 'package:omi/core/app_shell.dart';
import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/account_deletion.dart';
import 'package:omi/backend/http/api_fallback.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/pages/home/page.dart';
import 'package:omi/pages/settings/restore_account.dart';
import 'package:omi/pages/onboarding/wrapper.dart';
import 'package:omi/providers/auth_provider.dart';
import 'package:omi/services/account_cutover/account_cutover_blocking_gate.dart';
import 'package:omi/services/auth/auth_token_result.dart';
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
  AccountDeletionStatus? _admitted;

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

  /// Called when the app itself is built: reports, once per admission, which question about the account the
  /// server has not answered yet.
  void _reportMissingAnswers() {
    final deletion = _admitted;
    _admitted = null;
    final stateMissing = AccountCutoverRuntime.instance.admittedWithoutAnswer;
    if (deletion == null || (deletion.answered && !stateMissing)) return;
    const TypedEvents().emit(AppOpenedWithoutAccountAnswer(
      accountState: stateMissing
          ? AppOpenedWithoutAccountAnswerAccountState.missing
          : AppOpenedWithoutAccountAnswerAccountState.answered,
      deletion: switch (deletion.unanswered) {
        null => AppOpenedWithoutAccountAnswerDeletion.answered,
        ApiFallbackReason.offline => AppOpenedWithoutAccountAnswerDeletion.offline,
        ApiFallbackReason.timeout => AppOpenedWithoutAccountAnswerDeletion.slow,
        _ => AppOpenedWithoutAccountAnswerDeletion.error,
      },
    ));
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
            onAdmitted: (status) {
              _admitted = status;
              widget.onAdmitted?.call();
            },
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
              productBuilder: (context) {
                _reportMissingAnswers();
                // Returning users who haven't yet given consent under the new
                // model must see the consent screen before any AI processing
                // begins, even if the server says they completed onboarding
                // previously. OnboardingWrapper renders the consent step in
                // that case and routes them straight to home after Continue.
                // An onboarded account goes straight Home, even on a fresh install: Home asks for
                // notifications next to the first daily recap and for location at the first
                // recording, instead of a permissions screen up front.
                return MobileApp.opensHome() ? const HomePageWrapper() : const OnboardingWrapper();
              },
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
