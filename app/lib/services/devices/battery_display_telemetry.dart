// Owns typed analytics emission for withheld and revealed Omi pendant battery readings
// and classifies firmware versions by their on-charger SOC reporting behavior so UI tips
// and telemetry stay aligned without free-form firmware strings in events.
import 'package:omi/services/devices/battery_display_policy.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/utils/analytics/registry/typed_events.dart';
import 'package:omi/utils/device.dart';
import 'package:version/version.dart';

/// Emits typed analytics for withheld and newly revealed Omi pendant battery readings,
/// and classifies firmware versions by their on-charger SOC reporting behavior.
void emitBatteryHidden(BatteryHideReason reason) =>
    const TypedEvents().emit(BatteryReadingHidden(reason: _hiddenReasonWire(reason)));

/// Returns [primary] when it carries a valid firmware version, falling back to [fallback].
String? resolveBatteryFirmwareRevision(String? primary, String? fallback) =>
    DeviceUtils.isValidFirmwareVersion(primary) ? primary : fallback;

void emitBatteryRevealed(BatteryReadingReveal reveal, {String? firmwareRevision}) {
  const TypedEvents().emit(
    BatteryReadingRevealed(
      reason: _revealedReasonWire(reveal.reason),
      elapsedSeconds: reveal.elapsed.inSeconds < 0 ? 0 : reveal.elapsed.inSeconds,
      firstCharge: reveal.firstCharge,
      wasCharging: reveal.wasCharging,
      firmwareFamily: classifyBatteryFirmwareFamily(firmwareRevision),
    ),
  );
}

/// Firmware 3.0.24–3.0.26 freeze a pre-charge low reading for the whole time on the dock
/// until the pendant is briefly taken off the charger.
bool firmwareFreezesLowReadingWhileCharging(String? firmwareRevision) =>
    classifyBatteryFirmwareFamily(firmwareRevision) == BatteryReadingRevealedFirmwareFamily.frozen3024Or26;

BatteryReadingRevealedFirmwareFamily classifyBatteryFirmwareFamily(String? firmwareRevision) {
  final normalized = DeviceUtils.normalizeFirmwareVersion(firmwareRevision);
  if (normalized.isEmpty) return BatteryReadingRevealedFirmwareFamily.unknown;
  try {
    final version = Version.parse(normalized);
    if (version < Version(3, 0, 24)) return BatteryReadingRevealedFirmwareFamily.legacy3021OrOlder;
    if (version <= Version(3, 0, 26)) return BatteryReadingRevealedFirmwareFamily.frozen3024Or26;
    return BatteryReadingRevealedFirmwareFamily.newer3027Plus;
  } catch (_) {
    return BatteryReadingRevealedFirmwareFamily.unknown;
  }
}

BatteryReadingHiddenReason _hiddenReasonWire(BatteryHideReason reason) => switch (reason) {
      BatteryHideReason.chargingLow => BatteryReadingHiddenReason.chargingLow,
      BatteryHideReason.firstPairing => BatteryReadingHiddenReason.firstPairing,
      BatteryHideReason.longCharge => BatteryReadingHiddenReason.longCharge,
      BatteryHideReason.flat => BatteryReadingHiddenReason.flat,
      BatteryHideReason.unconfirmed => BatteryReadingHiddenReason.unconfirmed,
    };

BatteryReadingRevealedReason _revealedReasonWire(BatteryHideReason reason) => switch (reason) {
      BatteryHideReason.chargingLow => BatteryReadingRevealedReason.chargingLow,
      BatteryHideReason.firstPairing => BatteryReadingRevealedReason.firstPairing,
      BatteryHideReason.longCharge => BatteryReadingRevealedReason.longCharge,
      BatteryHideReason.flat => BatteryReadingRevealedReason.flat,
      BatteryHideReason.unconfirmed => BatteryReadingRevealedReason.unconfirmed,
    };
