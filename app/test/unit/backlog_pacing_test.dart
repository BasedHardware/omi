import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/on_device/phone_power_source.dart';
import 'package:omi/services/wals/backlog_pacing.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const policy = BacklogPacingPolicy();

  group('BacklogPacingPolicy', () {
    test('a phone on the charger is never paced, however warm', () {
      for (final thermal in [...PhoneThermalState.values, null]) {
        for (final lowPowerMode in [false, true]) {
          final inputs = BacklogPacingInputs(isCharging: true, thermalState: thermal, lowPowerMode: lowPowerMode);
          expect(policy.decide(inputs), BacklogPacing.normal, reason: '$thermal with lowPowerMode=$lowPowerMode');
        }
      }
    });

    test('no thermal reading never slows sync', () {
      for (final lowPowerMode in [false, true]) {
        final inputs = BacklogPacingInputs(isCharging: false, thermalState: null, lowPowerMode: lowPowerMode);
        expect(policy.decide(inputs), BacklogPacing.normal, reason: 'lowPowerMode=$lowPowerMode');
      }
    });

    test('unplugged and at least serious is paced, with or without Low Power Mode', () {
      for (final thermal in [PhoneThermalState.serious, PhoneThermalState.critical]) {
        for (final lowPowerMode in [false, true]) {
          final inputs = BacklogPacingInputs(isCharging: false, thermalState: thermal, lowPowerMode: lowPowerMode);
          expect(policy.decide(inputs), BacklogPacing.paced, reason: '$thermal with lowPowerMode=$lowPowerMode');
        }
      }
    });

    test('Low Power Mode or battery saver paces an unplugged phone from fair', () {
      const inputs = BacklogPacingInputs(isCharging: false, thermalState: PhoneThermalState.fair, lowPowerMode: true);
      expect(policy.decide(inputs), BacklogPacing.paced);
    });

    test('an unplugged phone that is only fair, or nominal, keeps the normal cadence', () {
      const fair = BacklogPacingInputs(isCharging: false, thermalState: PhoneThermalState.fair);
      const nominal = BacklogPacingInputs(isCharging: false, thermalState: PhoneThermalState.nominal);
      const nominalLowPower =
          BacklogPacingInputs(isCharging: false, thermalState: PhoneThermalState.nominal, lowPowerMode: true);
      expect(policy.decide(fair), BacklogPacing.normal);
      expect(policy.decide(nominal), BacklogPacing.normal);
      expect(policy.decide(nominalLowPower), BacklogPacing.normal);
    });

    test('normal work starts a minute apart and paced work five minutes apart', () {
      expect(policy.normalInterval, const Duration(minutes: 1));
      expect(policy.pacedInterval, const Duration(minutes: 5));
      expect(policy.interval(BacklogPacing.normal), const Duration(minutes: 1));
      expect(policy.interval(BacklogPacing.paced), const Duration(minutes: 5));
    });
  });

  group('PhoneThermalState.parse', () {
    test('maps the iOS and Android thermal names onto one scale', () {
      const expected = {
        'nominal': PhoneThermalState.nominal,
        'none': PhoneThermalState.nominal,
        'fair': PhoneThermalState.fair,
        'light': PhoneThermalState.fair,
        'serious': PhoneThermalState.serious,
        'moderate': PhoneThermalState.serious,
        'critical': PhoneThermalState.critical,
        'severe': PhoneThermalState.critical,
        'emergency': PhoneThermalState.critical,
        'shutdown': PhoneThermalState.critical,
      };
      for (final entry in expected.entries) {
        expect(PhoneThermalState.parse(entry.key), entry.value, reason: entry.key);
      }
      expect([for (final state in PhoneThermalState.values) state.severity], [0, 1, 2, 3]);
    });

    test('an absent or unrecognized value is unknown, not nominal', () {
      for (final value in [null, '', 'unsupported', 'Nominal', 'ok']) {
        expect(PhoneThermalState.parse(value), isNull, reason: '$value');
      }
    });
  });

  group('PhonePowerState', () {
    const base = PhonePowerState(
      isCharging: false,
      batteryPercent: 72,
      thermalState: PhoneThermalState.fair,
      lowPowerMode: false,
    );

    test('thermal state and Low Power Mode take part in equality', () {
      expect(base, const PhonePowerState(isCharging: false, batteryPercent: 72, thermalState: PhoneThermalState.fair));
      expect(base,
          isNot(const PhonePowerState(isCharging: false, batteryPercent: 72, thermalState: PhoneThermalState.serious)));
      expect(
          base,
          isNot(const PhonePowerState(
              isCharging: false, batteryPercent: 72, thermalState: PhoneThermalState.fair, lowPowerMode: true)));
      expect(base,
          isNot(const PhonePowerState(isCharging: true, batteryPercent: 72, thermalState: PhoneThermalState.fair)));
    });

    test('the unknown state has no thermal reading and no Low Power Mode', () {
      expect(PhonePowerState.unknown.thermalState, isNull);
      expect(PhonePowerState.unknown.lowPowerMode, isFalse);
    });
  });

  group('NativePhonePowerSource', () {
    const channel = MethodChannel('com.omi/phone_battery');
    late TestDefaultBinaryMessenger messenger;
    late Map<String, Object?>? reply;
    late Object? failure;

    setUp(() {
      messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      reply = null;
      failure = null;
      messenger.setMockMethodCallHandler(channel, (call) async {
        expect(call.method, 'read');
        final error = failure;
        if (error != null) throw error;
        return reply;
      });
    });

    tearDown(() {
      messenger.setMockMethodCallHandler(channel, null);
    });

    test('reports thermal state and Low Power Mode from the battery snapshot', () async {
      reply = {'battery_level': 72, 'battery_charging': false, 'thermal_state': 'moderate', 'os_battery_saver': true};

      final state = await const NativePhonePowerSource().read();

      expect(state.isCharging, isFalse);
      expect(state.batteryPercent, 72);
      expect(state.thermalState, PhoneThermalState.serious);
      expect(state.lowPowerMode, isTrue);
    });

    test('an older platform without thermal coverage reports no thermal state', () async {
      reply = {'battery_level': 100, 'battery_charging': true, 'os_battery_saver': false};

      final state = await const NativePhonePowerSource().read();

      expect(state, const PhonePowerState(isCharging: true, batteryPercent: 100));
      expect(state.thermalState, isNull);
    });

    test('a failed platform read is the unknown state', () async {
      failure = PlatformException(code: 'battery_unavailable');

      expect(await const NativePhonePowerSource().read(), PhonePowerState.unknown);
    });
  });

  group('PhoneBacklogPacingSource', () {
    const source = PhoneBacklogPacingSource();

    test('paces an unplugged phone once it is at least serious, or from fair in Low Power Mode', () async {
      const warm = PhonePowerState(isCharging: false, thermalState: PhoneThermalState.serious);
      const fairLowPower = PhonePowerState(isCharging: false, thermalState: PhoneThermalState.fair, lowPowerMode: true);

      expect(await const PhoneBacklogPacingSource(power: _Snapshot(warm)).read(), BacklogPacing.paced);
      expect(await const PhoneBacklogPacingSource(power: _Snapshot(fairLowPower)).read(), BacklogPacing.paced);
    });

    test('answers normal for a charging, cool or unreadable phone', () async {
      const hotOnCharger = PhonePowerState(isCharging: true, thermalState: PhoneThermalState.critical);
      const cool = PhonePowerState(isCharging: false, thermalState: PhoneThermalState.fair);

      expect(await const PhoneBacklogPacingSource(power: _Snapshot(hotOnCharger)).read(), BacklogPacing.normal);
      expect(await const PhoneBacklogPacingSource(power: _Snapshot(cool)).read(), BacklogPacing.normal);
      expect(
          await const PhoneBacklogPacingSource(power: _Snapshot(PhonePowerState.unknown)).read(), BacklogPacing.normal);
    });

    test('a source that throws answers normal instead of failing the wake', () async {
      final broken = _Snapshot(PhonePowerState.unknown, failure: PlatformException(code: 'battery_unavailable'));

      expect(await PhoneBacklogPacingSource(power: broken).read(), BacklogPacing.normal);
      expect(await source.read(), BacklogPacing.normal, reason: 'no platform handler is registered in this test');
    });

    test('the phone battery snapshot feeds the policy', () async {
      const channel = MethodChannel('com.omi/phone_battery');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      Map<String, Object?>? reply;
      messenger.setMockMethodCallHandler(channel, (call) async => reply);
      addTearDown(() => messenger.setMockMethodCallHandler(channel, null));

      reply = {'battery_level': 72, 'battery_charging': false, 'thermal_state': 'serious', 'os_battery_saver': false};
      expect(await source.read(), BacklogPacing.paced);

      reply = {'battery_level': 72, 'battery_charging': true, 'thermal_state': 'critical', 'os_battery_saver': true};
      expect(await source.read(), BacklogPacing.normal, reason: 'on the charger');

      reply = {'battery_level': 72, 'battery_charging': false, 'thermal_state': 'fair', 'os_battery_saver': true};
      expect(await source.read(), BacklogPacing.paced, reason: 'Low Power Mode from fair');

      reply = {'battery_level': 72, 'battery_charging': false, 'os_battery_saver': true};
      expect(await source.read(), BacklogPacing.normal, reason: 'no thermal reading');
    });
  });
}

class _Snapshot implements PhonePowerSource {
  const _Snapshot(this.state, {this.failure});

  final PhonePowerState state;
  final Object? failure;

  @override
  Future<PhonePowerState> read() async {
    final error = failure;
    if (error != null) throw error;
    return state;
  }
}
