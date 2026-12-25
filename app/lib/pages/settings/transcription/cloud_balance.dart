import 'package:flutter/widgets.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';

/// "Cloud transcription through Dec 30" while the week of cloud transcription a new Omi comes with is
/// open, else null. Said only where the reader looks up the plan, never offered on a paywall.
String? cloudWindowThroughLine(BuildContext context, UserSubscriptionResponse? subscription) {
  final endsAt = subscription?.openPairingCloudWindowEndsAt;
  if (endsAt == null) return null;
  return context.l10n.cloudTranscriptionThrough(OmiDateFormat.of(context).monthDay(endsAt.toLocal()));
}

/// A grant has its own balance, with no monthly total or reset date in the snapshot.
/// Funded usage may include speech seconds ahead of the displayed transcription counter.
String? cloudBalanceOutsidePlan(BuildContext context, UserSubscriptionResponse subscription) {
  final allowance = subscription.transcriptionAllowance;
  final remaining = allowance?.remainingSeconds;
  if (allowance == null || !allowance.isManaged || remaining == null || remaining <= 0) return null;
  final limit = subscription.transcriptionSecondsLimit;
  if (limit <= 0 || (allowance.reason != 'support_credit' && subscription.transcriptionSecondsUsed < limit)) {
    return null;
  }
  final l10n = context.l10n;
  return remaining < 60
      ? '${l10n.cloudTranscription} · ${l10n.lessThanAMinute}'
      : l10n.cloudMinutesAvailable(remaining ~/ 60);
}
