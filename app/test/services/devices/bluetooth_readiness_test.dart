import 'package:flutter_test/flutter_test.dart';
import 'package:omi/services/devices/bluetooth_readiness.dart';

void main() {
  group('BluetoothReadiness', () {
    test('blocks a powered-off discovery and publishes one actionable guidance event', () async {
      final readiness = BluetoothReadiness(readState: () async => 'off', observeBridge: false);

      expect(await readiness.ensureReady(BluetoothUse.discovery), isFalse);
      expect(readiness.state, BluetoothAdapterState.off);
      expect(readiness.guidance?.use, BluetoothUse.discovery);

      final firstGuidance = readiness.guidance!;
      readiness.dismissGuidance(firstGuidance.id);
      expect(await readiness.ensureReady(BluetoothUse.discovery), isFalse);
      expect(readiness.guidance, isNull, reason: 'periodic scans must not reopen a dismissed prompt');
    });

    test('clears a dismissed blocked state when Bluetooth comes back on', () async {
      var nativeState = 'off';
      final readiness = BluetoothReadiness(readState: () async => nativeState, observeBridge: false);

      await readiness.ensureReady(BluetoothUse.connection);
      readiness.dismissGuidance(readiness.guidance!.id);
      readiness.onNativeStateChangedForTesting('on');
      nativeState = 'off';

      expect(await readiness.ensureReady(BluetoothUse.connection), isFalse);
      expect(readiness.guidance?.state, BluetoothAdapterState.off);
    });

    test('refreshes state after Android enable request instead of trusting its result', () async {
      var nativeState = 'off';
      final readiness = BluetoothReadiness(
        readState: () async => nativeState,
        requestEnable: () async {
          nativeState = 'on';
          return false;
        },
        observeBridge: false,
      );

      expect(await readiness.requestEnable(BluetoothUse.discovery), isTrue);
      expect(readiness.state, BluetoothAdapterState.on);
      expect(readiness.guidance, isNull);
    });

    test('does not reopen guidance when the Android enable prompt is cancelled', () async {
      final readiness = BluetoothReadiness(
        readState: () async => 'off',
        requestEnable: () async => false,
        observeBridge: false,
      );

      await readiness.ensureReady(BluetoothUse.connection);
      await readiness.requestEnable(BluetoothUse.connection);

      expect(readiness.guidance, isNull);
      expect(await readiness.ensureReady(BluetoothUse.connection), isFalse);
      expect(readiness.guidance, isNull);
    });

    test('contains a failed enable request without reopening its guidance', () async {
      final readiness = BluetoothReadiness(
        readState: () async => 'off',
        requestEnable: () async => throw StateError('platform channel unavailable'),
        observeBridge: false,
      );

      await readiness.ensureReady(BluetoothUse.connection);

      expect(await readiness.requestEnable(BluetoothUse.connection), isFalse);
      expect(readiness.guidance, isNull);
    });

    test('contains a failed state refresh after an enable request', () async {
      var reads = 0;
      final readiness = BluetoothReadiness(
        readState: () async {
          reads++;
          if (reads == 1) return 'off';
          throw StateError('platform channel unavailable');
        },
        requestEnable: () async => true,
        observeBridge: false,
      );

      await readiness.ensureReady(BluetoothUse.connection);

      expect(await readiness.requestEnable(BluetoothUse.connection), isFalse);
      expect(readiness.guidance, isNull);
    });

    test('shares one guidance event across overlapping blocked operations', () async {
      final readiness = BluetoothReadiness(readState: () async => 'off', observeBridge: false);

      await readiness.ensureReady(BluetoothUse.discovery);
      final firstGuidanceId = readiness.guidance!.id;
      await readiness.ensureReady(BluetoothUse.connection);

      expect(readiness.guidance?.id, firstGuidanceId);
    });

    test('surfaces revoked Bluetooth permission separately from adapter power', () async {
      final readiness = BluetoothReadiness(
        readState: () async => 'on',
        permissionState: (_) async => BluetoothAdapterState.unauthorized,
        observeBridge: false,
      );

      expect(await readiness.ensureReady(BluetoothUse.discovery), isFalse);
      expect(readiness.state, BluetoothAdapterState.unauthorized);
      expect(readiness.guidance?.state, BluetoothAdapterState.unauthorized);
    });
  });

  group('BluetoothReadiness with AccessorySetupKit (iOS 18+)', () {
    test('a device the picker authorized connects although iOS reports no Bluetooth permission', () async {
      var permissionReads = 0;
      final readiness = BluetoothReadiness(
        readState: () async => 'on',
        // What iOS reports once AccessorySetupKit owns pairing: the permission was never granted.
        permissionState: (_) async {
          permissionReads++;
          return BluetoothAdapterState.unauthorized;
        },
        accessorySetupActive: () async => true,
        observeBridge: false,
      );

      expect(await readiness.ensureReady(BluetoothUse.connection), isTrue);
      expect(await readiness.ensureReady(BluetoothUse.discovery), isTrue);
      expect(readiness.guidance, isNull);
      expect(permissionReads, 0, reason: 'the Bluetooth permission is not consulted at all');
    });

    test('an unauthorized or not-yet-known central blocks without an Open Settings prompt', () async {
      for (final native in ['unauthorized', 'unknown']) {
        final readiness = BluetoothReadiness(
          readState: () async => native,
          accessorySetupActive: () async => true,
          observeBridge: false,
        );
        expect(await readiness.ensureReady(BluetoothUse.connection), isFalse, reason: native);
        expect(readiness.guidance, isNull, reason: native);
        expect(readiness.state, BluetoothReadiness.parse(native));
      }
    });

    test('Bluetooth switched off still asks the reader to turn it on', () async {
      final readiness = BluetoothReadiness(
        readState: () async => 'off',
        accessorySetupActive: () async => true,
        observeBridge: false,
      );
      expect(await readiness.ensureReady(BluetoothUse.connection), isFalse);
      expect(readiness.guidance?.state, BluetoothAdapterState.off);
    });

    test('iOS 17 and older and Android keep the permission gate', () async {
      final readiness = BluetoothReadiness(
        readState: () async => 'on',
        permissionState: (_) async => BluetoothAdapterState.unauthorized,
        accessorySetupActive: () async => false,
        observeBridge: false,
      );
      expect(await readiness.ensureReady(BluetoothUse.connection), isFalse);
      expect(readiness.guidance?.state, BluetoothAdapterState.unauthorized);
    });
  });
}
