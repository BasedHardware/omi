import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

/// The phone's thermal headroom, normalized across platforms.
enum PhoneThermalState {
  /// iOS `nominal`; Android `none`.
  nominal(0),

  /// iOS `fair`; Android `light`.
  fair(1),

  /// iOS `serious`; Android `moderate`.
  serious(2),

  /// iOS `critical`; Android `severe`, `critical`, `emergency`, `shutdown`.
  critical(3);

  const PhoneThermalState(this.severity);

  /// Higher is warmer, so a threshold is one comparison.
  final int severity;

  /// Null for an absent or unrecognized snapshot value: an unknown state
  /// never slows work.
  static PhoneThermalState? parse(String? value) => switch (value) {
        'nominal' || 'none' => nominal,
        'fair' || 'light' => fair,
        'serious' || 'moderate' => serious,
        'critical' || 'severe' || 'emergency' || 'shutdown' => critical,
        _ => null,
      };
}

/// The phone's own power state (not the Omi device's battery).
@immutable
class PhonePowerState {
  const PhonePowerState({
    required this.isCharging,
    this.batteryPercent,
    this.thermalState,
    this.lowPowerMode = false,
  });

  static const unknown = PhonePowerState(isCharging: false);

  final bool isCharging;

  /// 0–100, or null when unknown.
  final int? batteryPercent;

  /// Null when the phone reported no thermal state.
  final PhoneThermalState? thermalState;

  /// iOS Low Power Mode or Android battery saver.
  final bool lowPowerMode;

  @override
  bool operator ==(Object other) =>
      other is PhonePowerState &&
      other.isCharging == isCharging &&
      other.batteryPercent == batteryPercent &&
      other.thermalState == thermalState &&
      other.lowPowerMode == lowPowerMode;

  @override
  int get hashCode => Object.hash(isCharging, batteryPercent, thermalState, lowPowerMode);
}

/// Uses the existing native UIDevice / BatteryManager snapshot channel.
abstract interface class PhonePowerSource {
  Future<PhonePowerState> read();
}

class NativePhonePowerSource implements PhonePowerSource {
  const NativePhonePowerSource();
  static const channel = MethodChannel('com.omi/phone_battery');
  @override
  Future<PhonePowerState> read() async {
    try {
      final data = await channel.invokeMapMethod<String, dynamic>('read');
      return PhonePowerState(
          isCharging: data?['battery_charging'] == true,
          batteryPercent: data?['battery_level'] as int?,
          thermalState: PhoneThermalState.parse(data?['thermal_state'] as String?),
          lowPowerMode: data?['os_battery_saver'] == true);
    } on PlatformException {
      return PhonePowerState.unknown;
    } on MissingPluginException {
      return PhonePowerState.unknown;
    }
  }
}

class UnknownPhonePowerSource implements PhonePowerSource {
  const UnknownPhonePowerSource();
  @override
  Future<PhonePowerState> read() async => PhonePowerState.unknown;
}
