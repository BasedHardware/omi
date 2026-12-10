import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';

/// A cooldown always reads as a cooldown. Mapping any reason to the neutral
/// ready-count copy leaves a stalled sync looking like normal pending work,
/// which is how #10948 stayed invisible for a full day.
String syncCooldownTitle(RateLimitReason? reason, AppLocalizations l) => switch (reason) {
      RateLimitReason.backendBusy => l.syncCardBackendBusy,
      RateLimitReason.dispatchHold => l.syncCardUploadsPaused,
      RateLimitReason.edgeThrottle => l.syncCardThrottlePaused,
      _ => l.syncCardRateLimited,
    };

/// The line under a server-pacing title. The cooldown is account-wide and says nothing about
/// where audio is, so the line appears only when every recording still waiting has its file on
/// this phone: not on the pendant, not held for a manual upload, and indexed with a file path.
/// It makes no promise about when or how the upload resumes.
String? syncCooldownHint(RateLimitReason? reason, AppLocalizations l, {required Iterable<Wal> pending}) {
  if (reason != RateLimitReason.backendBusy || pending.isEmpty) return null;
  final allOnPhone = pending.every((w) =>
      w.status == WalStatus.miss &&
      w.storage == WalStorage.disk &&
      (w.filePath?.isNotEmpty ?? false) &&
      !w.onDeviceOnly &&
      !w.holdForUser);
  return allOnPhone ? l.syncCardPausedOnPhone : null;
}
