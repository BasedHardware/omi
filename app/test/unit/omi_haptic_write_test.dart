import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';

class _Host extends BleHostApi {
  final attempts = <int>[];
  final accepted = <int>[];
  final errors = <Object>[];
  Completer<void>? reply;
  Future<bool> Function() connected = () async => true;

  @override
  Future<bool> isPeripheralConnected(String uuid) => connected();

  @override
  Future<void> writeCharacteristic(String uuid, String serviceUuid, String characteristicUuid, Uint8List data) async {
    expectSync(serviceUuid, speakerDataStreamServiceUuid);
    expectSync(characteristicUuid, speakerDataStreamCharacteristicUuid);
    attempts.add(data.single);
    if (reply != null) await reply!.future;
    if (errors.isNotEmpty) throw errors.removeAt(0);
    accepted.add(data.single);
  }
}

void main() {
  const uuid = 'AA:BB:CC:DD:EE:FF';
  final missing = PlatformException(code: 'NOT_FOUND', message: 'Characteristic not found');
  late _Host host;
  late NativeBleTransport transport;
  late OmiDeviceConnection connection;

  void ready({bool speaker = true}) {
    BleBridge.instance.onDeviceReady(uuid, [
      BleService(uuid: buttonServiceUuid, characteristicUuids: [buttonTriggerCharacteristicUuid]),
      if (speaker)
        BleService(uuid: speakerDataStreamServiceUuid, characteristicUuids: [speakerDataStreamCharacteristicUuid]),
    ]);
  }

  setUp(() {
    host = _Host();
    transport = NativeBleTransport(uuid, hostApi: host);
    connection = OmiDeviceConnection(BtDevice(id: uuid, name: 'Omi', type: DeviceType.omi, rssi: -40), transport);
  });

  tearDown(() => transport.dispose());

  test('a button does not prove the speaker exists', () async {
    ready(speaker: false);
    expect(await connection.performPlayToSpeakerHaptic(1), isFalse);
    expect(host.attempts, isEmpty);
  });

  test('two quick successes write immediately and exactly once each', () async {
    ready();
    final one = connection.performPlayToSpeakerHaptic(1);
    final two = connection.performPlayToSpeakerHaptic(1);
    expect(host.accepted, [1, 1]);
    expect(await one, isTrue);
    expect(await two, isTrue);
  });

  for (final refusal in [
    missing,
    PlatformException(code: 'Exception', message: 'java.lang.Exception: Characteristic not found'),
    PlatformException(code: 'Exception', message: 'java.lang.Exception: Write request rejected'),
  ]) {
    testWidgets('one pulse after native refusal ${refusal.message}', (tester) async {
      ready();
      host.errors.add(refusal);
      final sent = connection.performPlayToSpeakerHaptic(1);
      await tester.pump();
      expect(host.attempts, [1]);
      await tester.pump(const Duration(milliseconds: 60));
      expect(await sent, isTrue);
      expect(host.accepted, [1]);
      expect(host.attempts, [1, 1]);
    });
  }

  testWidgets('two refusals stop without a third write', (tester) async {
    ready();
    host.errors.addAll([missing, missing]);
    final sent = connection.performPlayToSpeakerHaptic(1);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 60));
    expect(await sent, isFalse);
    expect(host.attempts, [1, 1]);
    expect(host.accepted, isEmpty);
  });

  test('ambiguous results never repeat a possibly delivered pulse', () async {
    ready();
    for (final error in [
      TimeoutException('lost reply'),
      PlatformException(code: 'TIMEOUT'),
      PlatformException(code: 'channel-error'),
      PlatformException(code: 'NOT_FOUND', message: 'Unknown reply'),
      PlatformException(code: 'WRITE_ERROR', message: 'java.lang.Exception: Write request rejected'),
    ]) {
      host.errors.add(error);
      expect(await connection.performPlayToSpeakerHaptic(1), isFalse);
      expect(host.attempts, [1]);
      host.attempts.clear();
    }
  });

  testWidgets('a long pause does not replay an old gesture', (tester) async {
    ready();
    final delayed = host.reply = Completer<void>();
    final sent = connection.performPlayToSpeakerHaptic(1);
    await tester.pump(const Duration(seconds: 1));
    delayed.completeError(missing);
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 60));
    expect(await sent, isFalse);
    expect(host.attempts, [1]);
  });

  testWidgets('a newer pulse cancels a pending retry', (tester) async {
    ready();
    host.errors.add(missing);
    final first = connection.performPlayToSpeakerHaptic(1);
    await tester.pump();
    expect(await connection.performPlayToSpeakerHaptic(2), isTrue);
    await tester.pump(const Duration(seconds: 1));
    expect(await first, isFalse);
    expect(host.accepted, [2]);
  });

  for (final scenario in ['offline', 'stalled', 'same UUID reconnect', 'reconnect during check', 'link replacement']) {
    testWidgets('no stale retry after $scenario', (tester) async {
      ready();
      host.errors.add(missing);
      final check = Completer<bool>();
      host.connected = () => check.future;
      final sent = connection.performPlayToSpeakerHaptic(1);
      await tester.pump();
      if (scenario == 'same UUID reconnect') ready();
      await tester.pump(const Duration(milliseconds: 60));
      if (scenario == 'reconnect during check') ready();
      if (scenario == 'link replacement') {
        final replacement = NativeBleTransport('BB:CC:DD:EE:FF:00', hostApi: host);
        connection.transport = replacement;
        addTearDown(replacement.dispose);
      }
      if (scenario != 'stalled') check.complete(scenario != 'offline');
      await tester.pump(const Duration(seconds: 1));
      expect(await sent, isFalse);
      expect(host.attempts, [1]);
    });
  }
}
