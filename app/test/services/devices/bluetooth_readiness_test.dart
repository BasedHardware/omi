import 'package:fake_async/fake_async.dart';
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

    test('inline Android recovery distinguishes transitions and unavailability from off', () async {
      for (final entry in {
        'turning_on': BluetoothAdapterState.resetting,
        'resetting': BluetoothAdapterState.resetting,
        'unavailable': BluetoothAdapterState.unknown,
        'unsupported': BluetoothAdapterState.unsupported,
        'off': BluetoothAdapterState.off,
      }.entries) {
        final readiness = BluetoothReadiness(readState: () async => entry.key, observeBridge: false);
        expect(await readiness.ensureReady(BluetoothUse.discovery, showGuidance: false), isFalse);
        expect(readiness.state, entry.value);
        expect(readiness.guidance, isNull);
      }
    });

    test('a new user tap can enable Bluetooth after declining without automatic prompts', () async {
      var taps = 0;
      final readiness = BluetoothReadiness(
        readState: () async => taps == 2 ? 'on' : 'off',
        requestEnable: () async => ++taps == 2,
        observeBridge: false,
      );
      expect(await readiness.requestEnable(BluetoothUse.discovery), isFalse);
      expect(await readiness.ensureReady(BluetoothUse.discovery), isFalse);
      expect(readiness.guidance, isNull);
      expect(await readiness.requestEnable(BluetoothUse.discovery), isTrue);
      expect(taps, 2);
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
          accessoryCentralWait: const Duration(milliseconds: 20),
          accessoryCentralPoll: const Duration(milliseconds: 5),
          observeBridge: false,
        );
        expect(await readiness.ensureReady(BluetoothUse.connection), isFalse, reason: native);
        expect(readiness.guidance, isNull, reason: native);
        expect(readiness.state, BluetoothReadiness.parse(native));
      }
    });

    test('a central still being created at launch is waited for, not failed at once (SCA-6563)', () {
      fakeAsync((async) {
        // The accessory session is activating or migrating: no central yet, so native reads unknown.
        final states = ['unknown', 'unknown', 'unknown', 'on'];
        var reads = 0;
        final readiness = BluetoothReadiness(
          readState: () async => states[reads++],
          accessorySetupActive: () async => true,
          observeBridge: false,
        );
        bool? ready;
        readiness.ensureReady(BluetoothUse.connection).then((value) => ready = value);
        async.elapse(const Duration(milliseconds: 500));
        expect(ready, isNull, reason: 'still waiting for the central');
        async.elapse(const Duration(seconds: 1));
        expect(ready, isTrue);
        expect(reads, 4);
        expect(readiness.guidance, isNull);
      });
    });

    test('the wait for a central is bounded and reads unknown without guidance', () {
      fakeAsync((async) {
        var reads = 0;
        final readiness = BluetoothReadiness(
          readState: () async {
            reads++;
            return 'unknown';
          },
          accessorySetupActive: () async => true,
          observeBridge: false,
        );
        bool? ready;
        readiness.ensureReady(BluetoothUse.connection).then((value) => ready = value);
        async.elapse(const Duration(seconds: 7));
        expect(ready, isNull);
        async.elapse(const Duration(seconds: 2));
        expect(ready, isFalse);
        expect(reads, 1 + 32, reason: '8 s in 250 ms polls');
        expect(readiness.state, BluetoothAdapterState.unknown);
        expect(readiness.guidance, isNull);
      });
    });

    test('without AccessorySetupKit an unknown state is not waited for', () async {
      var reads = 0;
      final readiness = BluetoothReadiness(
        readState: () async {
          reads++;
          return 'unknown';
        },
        permissionState: (_) async => null,
        accessorySetupActive: () async => false,
        observeBridge: false,
      );
      expect(await readiness.ensureReady(BluetoothUse.connection), isFalse);
      expect(reads, 1);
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
