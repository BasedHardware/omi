// Controls pilot admission for account-linked recording reliability reports.
// A fresh evaluation is required before transmitting a snapshot.

import 'package:omi/utils/analytics/analytics_manager.dart';

abstract final class ChunkDiagnosticsGate {
  static const enabledFlag = 'mobile-private-chunk-diagnostics';

  static Future<bool> refresh() =>
      AnalyticsManager().refreshBooleanFeatureFlag(enabledFlag, requireSuccessfulReload: true);
}
