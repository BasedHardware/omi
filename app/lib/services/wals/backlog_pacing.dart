// Background backlog pacing (Wave 5B, SCA-7171). While the phone is unplugged
// and warm, recording sync keeps the radio quieter: the interval is how far
// apart background sync wakes may start. Pure policy: no clocks, plugins or
// prefs are read inside it; the recording-transfer coordinator owns the reads
// and the timers.
import 'package:flutter/foundation.dart';

import 'package:omi/services/on_device/phone_power_source.dart';

/// How far apart background recording-sync wakes may start.
enum BacklogPacing {
  /// Charging, cool, or no thermal reading.
  normal,

  /// Unplugged and at least serious, or unplugged in Low Power Mode or battery
  /// saver and at least fair.
  paced,
}

/// Values, not readers: the caller samples the phone and passes the result.
@immutable
class BacklogPacingInputs {
  const BacklogPacingInputs({required this.isCharging, required this.thermalState, this.lowPowerMode = false});

  final bool isCharging;

  /// Null when the phone reported no thermal state; that never slows sync.
  final PhoneThermalState? thermalState;

  /// iOS Low Power Mode or Android battery saver.
  final bool lowPowerMode;
}

class BacklogPacingPolicy {
  const BacklogPacingPolicy({
    this.normalInterval = const Duration(minutes: 1),
    this.pacedInterval = const Duration(minutes: 5),
  });

  final Duration normalInterval;
  final Duration pacedInterval;

  BacklogPacing decide(BacklogPacingInputs inputs) {
    // Plugged in, the radio costs the charger rather than the battery.
    if (inputs.isCharging) return BacklogPacing.normal;
    final thermal = inputs.thermalState;
    if (thermal == null) return BacklogPacing.normal;
    if (thermal.severity >= PhoneThermalState.serious.severity) return BacklogPacing.paced;
    if (inputs.lowPowerMode && thermal.severity >= PhoneThermalState.fair.severity) {
      return BacklogPacing.paced;
    }
    return BacklogPacing.normal;
  }

  Duration interval(BacklogPacing pacing) => switch (pacing) {
        BacklogPacing.normal => normalInterval,
        BacklogPacing.paced => pacedInterval,
      };
}

/// Reads the pacing that applies now.
abstract interface class BacklogPacingSource {
  Future<BacklogPacing> read();
}

/// One snapshot of the existing phone battery channel. Never throws: an
/// unavailable reading keeps [BacklogPacing.normal].
class PhoneBacklogPacingSource implements BacklogPacingSource {
  const PhoneBacklogPacingSource({
    this.power = const NativePhonePowerSource(),
    this.policy = const BacklogPacingPolicy(),
  });

  final PhonePowerSource power;
  final BacklogPacingPolicy policy;

  @override
  Future<BacklogPacing> read() async {
    try {
      final state = await power.read();
      return policy.decide(
        BacklogPacingInputs(
          isCharging: state.isCharging,
          thermalState: state.thermalState,
          lowPowerMode: state.lowPowerMode,
        ),
      );
    } catch (_) {
      return BacklogPacing.normal;
    }
  }
}
