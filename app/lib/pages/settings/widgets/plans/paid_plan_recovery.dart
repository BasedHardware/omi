// Guides proof of both account sign-ins without replacing the active app session.
// The server verifies billing ownership and transfers only the entitlement.
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:omi/backend/http/api/payment.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:provider/provider.dart';

Future<String?> _chooseProvider(BuildContext context, String title) {
  final l10n = context.l10n;
  return showOmiSheet<String>(
    context: context,
    title: l10n.accountSignInMethods,
    builder: (sheet) => Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      spacing: OmiSpacing.md,
      children: [
        Text(title),
        OmiButton.secondary(label: l10n.signInWithGoogle, onPressed: () => Navigator.pop(sheet, 'google')),
        if (defaultTargetPlatform == TargetPlatform.iOS)
          OmiButton.secondary(label: l10n.signInWithApple, onPressed: () => Navigator.pop(sheet, 'apple')),
        const SizedBox(height: OmiSpacing.md),
      ],
    ),
  );
}

Future<String?> _readCode(BuildContext context, String message) {
  String value = '';
  return showOmiSheet<String>(
    context: context,
    title: context.l10n.email,
    builder: (sheet) => Column(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.stretch,
      spacing: OmiSpacing.md,
      children: [
        Text(message),
        TextField(
          autofocus: true,
          autocorrect: false,
          enableSuggestions: false,
          obscureText: true,
          onChanged: (input) => value = input,
        ),
        OmiButton(label: sheet.l10n.continueText, onPressed: () => Navigator.pop(sheet, value.trim())),
        const SizedBox(height: OmiSpacing.md),
      ],
    ),
  );
}

Future<void> showPaidPlanRecovery(BuildContext context, PlanRecoveryResponse offer) async {
  final message = offer.message;
  if (message == null) return;
  final auth = AuthService.instance;
  final session = auth.captureSessionSnapshot();
  if (session == null) return;
  bool canSend() => context.mounted && auth.isSessionSnapshotCurrent(session);
  final usage = context.read<UsageProvider>();
  final l10n = context.l10n;
  try {
    final destination = await _chooseProvider(context, message);
    if (destination == null || !canSend()) return;
    final proof = await auth.proveBillingAccount(destination, originalAccount: false);
    if (!context.mounted || !canSend()) return;
    if (proof == null) throw StateError('Missing current account proof');
    if (offer.status == 'enrollment_available') {
      final challenge = await requestPlanRecovery(action: PlanRecoveryAction.enrollEmail, canSend: canSend);
      if (!context.mounted || !canSend()) return;
      if (challenge?.status != 'challenge_sent' || challenge?.message == null) {
        throw StateError('Missing mailbox challenge');
      }
      final code = await _readCode(context, challenge!.message!);
      if (!canSend() || code == null) return;
      final result = await requestPlanRecovery(
          action: PlanRecoveryAction.confirmEmail, data: {'challenge': code}, canSend: canSend);
      if (!context.mounted || !canSend()) return;
      if (result?.status != 'verified') throw StateError('Mailbox proof refused');
      OmiFeedback.confirm(context, l10n.done);
      return;
    }

    final source = await _chooseProvider(context, message);
    if (source == null || !canSend()) return;
    final sourceToken = await auth.proveBillingAccount(source, originalAccount: true);
    if (!context.mounted || !canSend()) return;
    if (sourceToken == null) throw StateError('Missing original account proof');
    final consent = await showOmiConfirm(
      context,
      title: l10n.paywallYourPlan,
      message: message,
      confirmLabel: l10n.continueText,
    );
    if (!consent || offer.offerKey == null || !canSend()) return;
    await requestPlanRecovery(
      action: PlanRecoveryAction.link,
      data: {'source_token': sourceToken, 'consent': true, 'offer_key': offer.offerKey},
      canSend: canSend,
    );
    if (!context.mounted || !canSend()) return;
    await usage.fetchSubscription(fresh: true);
    if (!context.mounted || !canSend()) return;
    if (usage.subscription?.subscription.plan.isPaid == true) {
      OmiFeedback.confirm(context, l10n.unlimitedPlan);
    } else {
      OmiFeedback.error(context, l10n.restorePurchasesFailed);
    }
  } catch (_) {
    if (context.mounted && canSend()) OmiFeedback.error(context, l10n.restorePurchasesFailed);
  }
}

class PaidPlanRecoveryOffer extends StatelessWidget {
  const PaidPlanRecoveryOffer({super.key, required this.message, required this.onContinue});

  final String message;
  final VoidCallback onContinue;

  @override
  Widget build(BuildContext context) => Padding(
        padding: const EdgeInsets.all(OmiSpacing.xl),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          spacing: OmiSpacing.md,
          children: [
            Text(message, style: OmiType.body),
            OmiButton(label: context.l10n.continueText, onPressed: onContinue),
          ],
        ),
      );
}

Future<void> showMatchedPlanRecovery(BuildContext context) async {
  final offer = context.read<UsageProvider>().planRecoveryOffer;
  if (offer != null && offer.status == 'available') await showPaidPlanRecovery(context, offer);
}
