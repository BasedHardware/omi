// Read the mobile kill switches for the CV1 3.0.20/3.0.21 legacy ring fixes:
// bounded read windows, content-fingerprinted dedup receipts, and the
// off-charger shutdown backoff.
import 'package:flutter/foundation.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

/// On by default. Each `-off` flag set true returns its part to the shipped
/// behaviour. Missing, unloaded or failing flag reads keep the fix on. Callers
/// read each switch once per ring pass.
abstract final class LegacyRingFixGates {
  static const windowsKillSwitch = LegacyRingWindowsGate.killSwitchFlag;
  static const dedupKillSwitch = LegacyRingDedupGate.killSwitchFlag;
  static const backoffKillSwitch = LegacyRingBackoffGate.killSwitchFlag;

  @visibleForTesting
  static bool Function(String)? readFlag;

  /// Bounded 13-byte CMD_RING_READ windows instead of one unbounded read.
  static bool get windows => _on(windowsKillSwitch);

  /// Skip records the phone already holds, proven by content fingerprint.
  static bool get dedup => _on(dedupKillSwitch);

  /// Defer reads after repeated shutdowns early in a read while off the charger.
  static bool get backoff => _on(backoffKillSwitch);

  static bool _on(String killSwitch) {
    try {
      return !(readFlag ?? AnalyticsManager().isBooleanFeatureEnabledCached)(killSwitch);
    } catch (_) {
      return true;
    }
  }
}

abstract final class LegacyRingWindowsGate {
  static const killSwitchFlag = 'mobile-ring-legacy-windows-off';
}

abstract final class LegacyRingDedupGate {
  static const killSwitchFlag = 'mobile-ring-legacy-dedup-off';
}

abstract final class LegacyRingBackoffGate {
  static const killSwitchFlag = 'mobile-ring-legacy-backoff-off';
}
