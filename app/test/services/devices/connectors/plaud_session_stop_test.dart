import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/plaud_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

const _cmdStartRecord = 20;
const _cmdStopRecord = 23;
const _cmdSyncFileStart = 28;
const _cmdStopSync = 30;

List<int> _le32(int v) => [v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF, (v >> 24) & 0xFF];

/// Answers Plaud commands on the notify characteristic. Each start-record
/// returns the next session id; [failSyncStarts] and [failStopSync] make
/// those writes throw, as a dropped GATT write does.
class _PlaudTransport extends DeviceTransport {
  final _notify = StreamController<List<int>>.broadcast();
  int nextSessionId = 0x1234;
  int failSyncStarts = 0;
  bool failStopSync = false;

  /// Session ids sent with each stop-record command, in order.
  final stoppedSessions = <int>[];

  @override
  String get deviceId => 'plaud-test';

  @override
  Future<void> connect() async {}

  @override
  Future<void> disconnect() async {}

  @override
  Future<bool> isConnected() async => true;

  @override
  Future<bool> ping() async => true;

  @override
  Stream<List<int>> getCharacteristicStream(String s, String c) => _notify.stream;

  @override
  Future<List<int>> readCharacteristic(String s, String c) async => [];

  @override
  Future<void> writeCharacteristic(String s, String c, List<int> d) async {
    final cmd = d[1] | (d[2] << 8);
    final payload = d.sublist(3);
    // Reply on a later turn, as the radio does, after the command awaits it.
    void reply(List<int> body) => Timer.run(() => _notify.add([1, d[1], d[2], ...body]));
    switch (cmd) {
      case _cmdStopRecord:
        stoppedSessions.add(payload[0] | (payload[1] << 8) | (payload[2] << 16) | (payload[3] << 24));
        reply([0]);
      case _cmdStartRecord:
        reply([..._le32(nextSessionId++), ..._le32(1700000000), 0, 0]);
      case _cmdSyncFileStart:
        if (failSyncStarts > 0) {
          failSyncStarts--;
          throw StateError('synthetic sync start failure');
        }
        reply([0]);
      case _cmdStopSync:
        if (failStopSync) throw TimeoutException('synthetic stop sync timeout');
    }
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => const Stream.empty();

  @override
  Future<void> dispose() async {}
}

Future<PlaudDeviceConnection> _connected(_PlaudTransport transport) async {
  final connection =
      PlaudDeviceConnection(BtDevice(id: 'plaud', name: 'NotePin', type: DeviceType.plaud, rssi: -40), transport);
  await connection.connect();
  return connection;
}

void main() {
  test('a failed sync start retries by stopping the real session, not session 0', () async {
    final transport = _PlaudTransport()..failSyncStarts = 1;
    final connection = await _connected(transport);

    final sub = await connection.performGetBleAudioBytesListener(onAudioBytesReceived: (_) {});
    addTearDown(() => sub?.cancel());

    expect(sub, isNotNull);
    expect(transport.stoppedSessions, [0, 0x1234]);
  }, timeout: const Timeout(Duration(seconds: 60)));

  test('a stop-sync failure on disconnect still stops the recording', () async {
    final transport = _PlaudTransport();
    final connection = await _connected(transport);
    final sub = await connection.performGetBleAudioBytesListener(onAudioBytesReceived: (_) {});
    await sub?.cancel();
    expect(transport.stoppedSessions, [0]);

    transport.failStopSync = true;
    await connection.disconnect();

    expect(transport.stoppedSessions, [0, 0x1234]);
  }, timeout: const Timeout(Duration(seconds: 60)));
}
