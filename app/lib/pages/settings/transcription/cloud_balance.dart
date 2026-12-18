import 'package:flutter/widgets.dart';

import 'package:omi/models/subscription.dart';
import 'package:omi/utils/l10n_extensions.dart';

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
