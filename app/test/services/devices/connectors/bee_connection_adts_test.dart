import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

const _controlUuid = '05e1f93c-d8d0-5ed8-dd88-379e4c1a3e3e';

/// Hands out one broadcast stream per characteristic and acks every Bee
/// control command, so the real connector runs end to end.
class _BeeTransport extends DeviceTransport {
  final _streams = <String, StreamController<List<int>>>{};
  final _state = StreamController<DeviceTransportState>.broadcast(sync: true);

  StreamController<List<int>> _stream(String c) =>
      _streams.putIfAbsent(c.toLowerCase(), () => StreamController<List<int>>.broadcast());

  void notifyAudio(List<int> data) => _stream(beeAudioCharacteristicUuid).add(data);

  @override
  String get deviceId => 'bee-adts-test';

  @override
  Future<void> connect() async => _state.add(DeviceTransportState.connected);

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) => _stream(c).stream;

  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];

  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {
    if (c.toLowerCase() == _controlUuid) {
      // GetFirmwareVersion: answer with a plain (pre-0.6.1) version so the
      // connector runs its unencrypted audio path, the one this test exercises.
      // With no version the connector can't tell, treats the stream as encrypted
      // and holds all audio waiting for a key (correct for a real bracelet), which
      // would starve this plain-ADTS test. Payload is [patch, minor, major] = 0.6.0.
      if (d.length >= 2 && (d[0] | (d[1] << 8)) == beeCmdGetFirmwareVersion) {
        _stream(_controlUuid).add([0x00, 0x80, d[0], d[1], 0x00, 0x06, 0x00]);
        return;
      }
      // Bee ack: response code 0x8000 echoing the command id.
      _stream(_controlUuid).add([0x00, 0x80, d[0], d[1]]);
    }
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;

  @override
  Future<void> dispose() async => _state.close();
}

List<int> _adtsFrame(int length, int fill) {
  final frame = List<int>.filled(length, fill);
  frame[0] = 0xFF;
  frame[1] = 0xF1;
  frame[2] = 0x50;
  frame[3] = 0x80 | ((length >> 11) & 0x03);
  frame[4] = (length >> 3) & 0xFF;
  frame[5] = ((length & 0x07) << 5) | 0x1F;
  frame[6] = 0xFC;
  return frame;
}

/// A Bee audio notify: two header bytes, then ADTS bytes.
List<int> _notify(List<int> body) => [0x00, 0x00, ...body];

BeeDeviceConnection _connection(DeviceTransport transport) =>
    BeeDeviceConnection(BtDevice(id: 'bee', name: 'Bee', type: DeviceType.bee, rssi: -40), transport);

void main() {
  final a = _adtsFrame(20, 0x11);
  final b = _adtsFrame(33, 0x22);
  final c = _adtsFrame(15, 0x33);

  test('one notify carrying two complete ADTS frames yields both in order', () {
    final connection = _connection(_BeeTransport());

    expect(connection.processAudioPackets(_notify([...a, ...b])), [a, b]);
    expect(connection.processAudioPackets(_notify([])), isEmpty);
  });

  test('a frame split across notifies is emitted once complete', () {
    final connection = _connection(_BeeTransport());

    expect(connection.processAudioPackets(_notify(a.sublist(0, 10))), isEmpty);
    expect(connection.processAudioPackets(_notify([...a.sublist(10), ...b])), [a, b]);
  });

  test('a zero-length ADTS header is skipped instead of silencing the stream', () {
    final connection = _connection(_BeeTransport());
    const bogus = [0xFF, 0xF0, 0x00, 0x00, 0x00, 0x00, 0x00];

    expect(connection.processAudioPackets(_notify([...bogus, ...a])), [a]);
    // Nothing is left behind: the next frame comes out alone.
    expect(connection.processAudioPackets(_notify(c)), [c]);
  });

  test('processAudioPacket still returns one frame per call and keeps the rest', () {
    final connection = _connection(_BeeTransport());

    expect(connection.processAudioPacket(_notify([...a, ...b])), a);
    expect(connection.processAudioPacket(_notify([])), b);
    expect(connection.processAudioPacket(_notify([])), isNull);
  });

  test('connect() drops a stale partial header and the listener emits every frame', () async {
    final transport = _BeeTransport();
    final connection = _connection(transport);

    // Leftover from the previous link: an ADTS sync and part of a header.
    expect(connection.processAudioPacket(_notify([0xFF, 0xF1, 0x50])), isNull);

    await connection.connect();
    final received = <List<int>>[];
    final sub = await connection.performGetBleAudioBytesListener(onAudioBytesReceived: received.add);
    addTearDown(() => sub?.cancel());

    transport.notifyAudio(_notify([...a, ...b]));
    await pumpEventQueue();

    expect(received, [a, b]);
  }, timeout: const Timeout(Duration(seconds: 30)));
}
