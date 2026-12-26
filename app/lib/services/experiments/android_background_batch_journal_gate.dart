import 'package:omi/utils/analytics/analytics_manager.dart';

/// Default-off Android-only native journal gate. Unknown or stale flag state is closed.
/// David's Dec 16 battery gate requires real-device Android battery measurement before
/// this feature can move above the 1% cohort.
abstract final class AndroidBackgroundBatchJournalGate {
  static const enabledFlag = 'android_bg_batch_journal_enabled';

  static bool enabled({bool Function(String key)? readFlag}) {
    try {
      return (readFlag ?? AnalyticsManager().isBooleanFeatureEnabledCached)(
        enabledFlag,
      );
    } catch (_) {
      return false;
    }
  }
}
