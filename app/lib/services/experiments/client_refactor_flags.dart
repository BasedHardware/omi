import 'package:omi/utils/analytics/analytics_manager.dart';

/// Durable audio release is an opt-in. Unknown values stay off.
abstract final class ClientRefactorFlags {
  // Data release is an opt-in, never a default-on kill switch.
  static Future<bool> custodyRelease() => AnalyticsManager().isBooleanFeatureEnabled(_CustodyRelease.enabledFlag);
}

// Named enable keys keep the repository flag inventory mechanically discoverable.
abstract final class _CustodyRelease {
  static const enabledFlag = 'custody_durable_audio_release';
}
