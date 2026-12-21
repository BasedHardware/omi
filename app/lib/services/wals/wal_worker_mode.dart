import 'package:omi/utils/analytics/analytics_manager.dart';

/// Sample once on the calling isolate, before starting a read or cleanup pass.
bool walWorkerEnabled([bool Function()? off]) {
  const killSwitchFlag = 'wal_worker_mutations_off';
  try {
    return !(off?.call() ?? AnalyticsManager().isBooleanFeatureEnabledCached(killSwitchFlag));
  } catch (_) {
    return true;
  }
}
