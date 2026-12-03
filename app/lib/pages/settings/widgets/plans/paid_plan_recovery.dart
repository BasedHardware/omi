// Guides proof of both account sign-ins without replacing the active app session.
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
  return showDialog<String>(
    context: context,
    builder: (dialog) => SimpleDialog(
      title: Text(title),
      children: [
        SimpleDialogOption(
          onPressed: () => Navigator.pop(dialog, 'google'),
          child: Text(l10n.signInWithGoogle),
        ),
        if (defaultTargetPlatform == TargetPlatform.iOS)
          SimpleDialogOption(
            onPressed: () => Navigator.pop(dialog, 'apple'),
            child: Text(l10n.signInWithApple),
          ),
      ],
    ),
  );
}

Future<String?> _readCode(BuildContext context, String message) {
  String value = '';
  return showDialog<String>(
    context: context,
    builder: (dialog) => AlertDialog(
      title: Text(message),
      content: TextField(
        autofocus: true,
        autocorrect: false,
        enableSuggestions: false,
        obscureText: true,
        onChanged: (input) => value = input,
      ),
      actions: [
        TextButton(onPressed: () => Navigator.pop(dialog), child: Text(dialog.l10n.cancel)),
        TextButton(onPressed: () => Navigator.pop(dialog, value.trim()), child: Text(dialog.l10n.confirm)),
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
      final challenge = await requestPlanRecovery(action: '/email', canSend: canSend);
      if (!context.mounted || !canSend()) return;
      if (challenge?.status != 'challenge_sent' || challenge?.message == null) {
        throw StateError('Missing mailbox challenge');
      }
      final code = await _readCode(context, challenge!.message!);
      if (!canSend() || code == null) return;
      final result = await requestPlanRecovery(action: '/email/confirm', data: {'challenge': code}, canSend: canSend);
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
    final consent = await showDialog<bool>(
      context: context,
      builder: (dialog) => AlertDialog(
        title: Text(message),
        actions: [
          TextButton(onPressed: () => Navigator.pop(dialog, false), child: Text(l10n.cancel)),
          TextButton(onPressed: () => Navigator.pop(dialog, true), child: Text(l10n.confirm)),
        ],
      ),
    );
    if (consent != true || offer.offerKey == null || !canSend()) return;
    await requestPlanRecovery(
      action: '/link',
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

Future<void> showMatchedPlanRecovery(BuildContext context) async {
  final offer = context.read<UsageProvider>().planRecoveryOffer;
  if (offer != null && offer.status == 'available') await showPaidPlanRecovery(context, offer);
}
