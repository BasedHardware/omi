import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/local_wal_sync.dart' show isAutoUploadEligible;
import 'package:omi/utils/sync/offline_sync_amounts.dart';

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
/// where audio is, so the line names only recordings with a pending copy on this phone, and
/// promises a retry only when the automatic drain will take every one of them. Otherwise it
/// points at Sync, which the card offers again once the cooldown ends.
String? syncCooldownHint(
  RateLimitReason? reason,
  AppLocalizations l, {
  required Iterable<Wal> pending,
  int? nowSeconds,
}) {
  if (reason != RateLimitReason.backendBusy) return null;
  final now = nowSeconds ?? DateTime.now().millisecondsSinceEpoch ~/ 1000;
  final onPhone = pending
      .where((w) =>
          w.status == WalStatus.miss &&
          w.storage == WalStorage.disk &&
          !w.onDeviceOnly &&
          !walIsConversationCopy(w) &&
          w.countsAsPendingWork(nowSeconds: now))
      .toList();
  if (onPhone.isEmpty) return null;
  final prefs = SharedPreferencesUtil();
  final automatic = prefs.autoSyncOfflineRecordings &&
      !prefs.useCustomStt &&
      onPhone.every((w) => isAutoUploadEligible(w, nowSeconds: now));
  return automatic ? l.syncCardPausedRetries(onPhone.length) : l.syncCardPausedTapSync(onPhone.length);
}
