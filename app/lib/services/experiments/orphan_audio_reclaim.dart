import 'package:omi/utils/analytics/analytics_manager.dart';

/// Destructive policy: only a resolved false permits reclaim. Unknown retains.
class OrphanAudioReclaimPolicy {
  static const killSwitchFlag = 'orphan_audio_reclaim_off';
  static Future<bool> isOff() => AnalyticsManager().isFeatureEnabled(killSwitchFlag, fallback: true);
}

abstract final class ExistingSyncedAudioRetention {
  static const killSwitchFlag = 'synced_audio_retention_existing_off';

  static Future<bool> enabled({Future<bool?> Function()? read}) async {
    try {
      final off = await (read?.call() ?? AnalyticsManager().isFeatureEnabled(killSwitchFlag, fallback: true));
      return off == false;
    } catch (_) {
      return false;
    }
  }
}
