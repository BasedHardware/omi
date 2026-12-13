import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart';

import 'package:omi/services/wals/backlog_pacing.dart';

/// The phone's own power state (not the Omi device's battery).
@immutable
class PhonePowerState {
  const PhonePowerState({required this.isCharging, this.batteryPercent, this.thermal});

  static const unknown = PhonePowerState(isCharging: false);

  final bool isCharging;

  /// 0–100, or null when unknown.
  final int? batteryPercent;

  /// The platform's thermal pressure, or null when it reports none.
  final PhoneThermalLevel? thermal;

  /// The OS is already throttling for heat (iOS serious or worse, Android severe or worse).
  bool get isHot => thermal == PhoneThermalLevel.serious;

  @override
  bool operator ==(Object other) =>
      other is PhonePowerState &&
      other.isCharging == isCharging &&
      other.batteryPercent == batteryPercent &&
      other.thermal == thermal;

  @override
  int get hashCode => Object.hash(isCharging, batteryPercent, thermal);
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
          thermal: phoneThermalLevel(data?['thermal_state']));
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
