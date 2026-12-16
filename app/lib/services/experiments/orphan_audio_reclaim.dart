import 'package:omi/utils/analytics/analytics_manager.dart';

/// Destructive policy: only a resolved false permits reclaim. Unknown retains.
class OrphanAudioReclaimPolicy {
  static const killSwitchFlag = 'orphan_audio_reclaim_off';
  static const existingRetentionOff = 'synced_audio_retention_existing_off';

  static Future<bool> existingRetentionEnabled({Future<bool?> Function()? read}) async {
    try {
      final off = await (read?.call() ?? AnalyticsManager().isFeatureEnabled(existingRetentionOff, fallback: true));
      return off == false;
    } catch (_) {
      return false;
    }
  }

  static Future<bool> isOff() => AnalyticsManager().isFeatureEnabled(killSwitchFlag, fallback: true);
}
