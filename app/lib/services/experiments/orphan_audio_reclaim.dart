import 'package:omi/utils/analytics/analytics_manager.dart';

/// Off in this release. No server flag turns it on.
class OrphanAudioReclaimPolicy {
  static Future<bool> isOff() async => true;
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
