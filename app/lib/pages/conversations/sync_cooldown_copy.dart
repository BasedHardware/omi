import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/upload_health.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';

/// Includes both server-directed pacing and repeated unpaced transient 5xx.
/// Neither a network failure nor an authentication problem is a server wait.
bool get uploadsWaitingOnServer =>
    SyncRateLimiter.instance.repeatedlyPaused ||
    (UploadHealth.instance.lastFailure == UploadFailureKind.server && UploadHealth.instance.failing());

/// A cooldown always reads as a cooldown. Mapping any reason to the neutral
/// ready-count copy leaves a stalled sync looking like normal pending work,
/// which is how #10948 stayed invisible for a full day.
String syncCooldownTitle(RateLimitReason? reason, AppLocalizations l) => switch (reason) {
      RateLimitReason.backendBusy => uploadsWaitingOnServer ? l.deviceUploadsWaitingOnServer : l.syncCardBackendBusy,
      RateLimitReason.planRefused => l.syncCardBackendBusy,
      _ when autoUploadOff() != null =>
        reason == RateLimitReason.fairUse ? l.fairUseBannerStatus(l.syncCardBackendBusy) : l.syncCardBackendBusy,
      RateLimitReason.dispatchHold => l.syncCardUploadsPaused,
      RateLimitReason.edgeThrottle => l.syncCardThrottlePaused,
      _ => l.syncCardRateLimited,
    };

/// The line under a server-pacing title. The cooldown is account-wide and says nothing about
/// where audio is, so the line appears only when every recording still waiting has its file on
/// this phone: not on the pendant, not held for a manual upload, and indexed with a file path.
/// Never promise a deadline, or automatic retries while automatic upload is off.
String? syncCooldownHint(RateLimitReason? reason, AppLocalizations l, {required Iterable<Wal> pending}) {
  // Waiting does not end this one, so the line says what does.
  if (reason == RateLimitReason.planRefused) return l.phoneKeptAudioUnsupported;
  if (reason != RateLimitReason.backendBusy || pending.isEmpty) return null;
  final allOnPhone = pending.every((w) =>
      w.status == WalStatus.miss &&
      w.storage == WalStorage.disk &&
      (w.filePath?.isNotEmpty ?? false) &&
      !w.onDeviceOnly &&
      !w.holdForUser);
  if (!allOnPhone) return null;
  if (uploadsWaitingOnServer &&
      autoUploadOff() == null &&
      pending.every((w) => w.retryCount < walMaxAutoRetries && !OwnProviderHold.holds(w))) {
    return l.syncWaitingAutoRetry;
  }
  return l.syncCardPausedOnPhone;
}
