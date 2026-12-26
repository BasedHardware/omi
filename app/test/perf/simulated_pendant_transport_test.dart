import 'dart:async';
import 'dart:typed_data';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';

import '../../integration_test/perf/simulated_pendant_transport.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('factory override exercises real Omi codec and battery GATT reads', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init(mirrorNativeAuthToken: false);
    final device = virtualPendant();
    final transport = SimulatedPendantTransport(device.id);
    DeviceConnectionFactory.debugTransportOverride = (_) => transport;
    addTearDown(() => DeviceConnectionFactory.debugTransportOverride = null);
    final connection = DeviceConnectionFactory.create(device)!;
    try {
      expect(connection, isA<OmiDeviceConnection>());
      expect(connection.transport, same(transport));
      await connection.connect();
      expect(await transport.readCharacteristic(omiServiceUuid, audioCodecCharacteristicUuid), [20]);
      expect(await connection.getAudioCodec(), BleAudioCodec.opus);
      expect(await connection.retrieveBatteryLevel(), 85);
      expect(await connection.hasPhotoStreamingCharacteristic(), isFalse);
    } finally {
      await connection.disconnect();
      await transport.dispose();
    }
    DeviceConnectionFactory.debugTransportOverride = null;
    expect(DeviceConnectionFactory.create(BtDevice.empty()), isNull);
  });

  test('a delayed callback delivers its due packets in sequence', () async {
    final timer = _TestTick();
    late void Function(Timer) onTick;
    final transport = SimulatedPendantTransport('virtual', packetsPerSecond: 100, periodic: (interval, callback) {
      expect(interval, const Duration(milliseconds: 10));
      onTick = callback;
      return timer;
    });
    final packets = <List<int>>[];
    transport.getCharacteristicStream(omiServiceUuid, audioDataStreamCharacteristicUuid).listen(packets.add);
    await transport.connect();
    timer.tick = 5;
    onTick(timer);
    timer.tick = 8;
    onTick(timer);
    expect(packets.map((packet) => packet[0]), orderedEquals(List.generate(8, (index) => index)));
    timer.tick = 300;
    onTick(timer);
    expect(packets, hasLength(108), reason: 'one second of bridge backlog is the maximum');
    await transport.dispose();
    expect(timer.isActive, isFalse);
  });

  for (final rate in [50, 100]) {
    test('delivers $rate packets per second and releases all timers', () {
      fakeAsync((clock) {
        final transport = SimulatedPendantTransport('virtual', packetsPerSecond: rate, active: false);
        final packets = <List<int>>[];
        final subscription =
            transport.getCharacteristicStream(omiServiceUuid, audioDataStreamCharacteristicUuid).listen(packets.add);
        transport.connect();
        clock.elapse(const Duration(seconds: 1));
        expect(packets, isEmpty);
        expect(clock.periodicTimerCount, 0);
        transport.setActive(true);
        clock.elapse(const Duration(seconds: 1));
        expect(packets, hasLength(rate));
        for (var n = 0; n < rate; n++) {
          expect(ByteData.sublistView(packets[n] as Uint8List).getUint16(0, Endian.little), n);
          expect(packets[n][2], 0);
          expect(packets[n].sublist(3), hasLength(60));
        }
        transport.disconnect();
        clock.elapse(const Duration(seconds: 1));
        expect(packets, hasLength(rate));
        expect(clock.periodicTimerCount, 0);
        transport.connect();
        clock.flushMicrotasks();
        expect(clock.periodicTimerCount, 1);
        subscription.cancel();
        clock.flushMicrotasks();
        expect(clock.periodicTimerCount, 0);
        var streamClosed = false;
        transport.getCharacteristicStream(omiServiceUuid, audioDataStreamCharacteristicUuid).listen(
              packets.add,
              onDone: () => streamClosed = true,
            );
        expect(clock.periodicTimerCount, 1);
        transport.dispose();
        clock.flushMicrotasks();
        expect(streamClosed, isTrue);
        expect(clock.pendingTimers, isEmpty);
      });
    });
  }
}

class _TestTick implements Timer {
  @override
  int tick = 0;

  @override
  bool isActive = true;

  @override
  void cancel() => isActive = false;
}
