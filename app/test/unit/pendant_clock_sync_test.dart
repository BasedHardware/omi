import 'dart:async';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';

/// A pendant whose clock is only as good as the last time write on this boot.
class _Pendant extends DeviceTransport {
  _Pendant(this.firmware);

  final String firmware;
  int failTimeWrites = 0;
  bool clockSet = false;
  Completer<void>? holdTimeWrite;
  final ops = <String>[];
  final _notify = StreamController<List<int>>.broadcast();
  final _state = StreamController<DeviceTransportState>.broadcast();

  int get timeWrites => ops.where((op) => op.startsWith('time')).length;

  /// The operating system restored the link on its own: no Dart connect() ran.
  void linkReturns({bool restarted = true}) {
    if (restarted) clockSet = false;
    _state.add(DeviceTransportState.connected);
  }

  void linkDrops() => _state.add(DeviceTransportState.disconnected);

  @override
  String get deviceId => 'pendant-1';
  @override
  Future<void> connect() async {
    _state.add(DeviceTransportState.connected);
    await Future<void>.delayed(Duration.zero);
  }

  @override
  Future<void> disconnect() async => linkDrops();
  @override
  Future<bool> isConnected() async => true;
  @override
  Future<bool> ping() async => true;
  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => _notify.stream;
  @override
  Stream<DeviceTransportState> get connectionStateStream => _state.stream;

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (characteristicUuid == firmwareRevisionCharacteristicUuid) return firmware.codeUnits;
    if (characteristicUuid != storageReadControlCharacteristicUuid) return const [];
    ops.add('status');
    final status = ByteData(16)..setUint32(12, clockSet ? 1 : 0, Endian.little);
    return status.buffer.asUint8List();
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (characteristicUuid == timeSyncWriteCharacteristicUuid) {
      await holdTimeWrite?.future;
      if (failTimeWrites > 0) {
        failTimeWrites--;
        ops.add('time failed');
        throw Exception('write failed');
      }
      ops.add('time');
      clockSet = true;
    } else if (characteristicUuid == storageDataStreamCharacteristicUuid && data.first == RingProtocol.cmdInfo) {
      final info = ByteData(41)
        ..setUint8(0, RingProtocol.notifyInfo)
        ..setUint32(17, 1024, Endian.big)
        ..setUint16(29, 444, Endian.big)
        ..setUint8(32, RingProtocol.custodyContractVersion)
        ..setUint64(33, 7, Endian.big);
      _notify.add(info.buffer.asUint8List());
    }
  }

  @override
  Future<void> dispose() async {
    await _notify.close();
    await _state.close();
  }
}

Future<void> _settle([int ms = 50]) => Future<void>.delayed(Duration(milliseconds: ms));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late _Pendant pendant;
  late OmiDeviceConnection connection;

  Future<void> start(String firmware, {int failTimeWrites = 0}) async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    pendant = _Pendant(firmware)..failTimeWrites = failTimeWrites;
    connection = OmiDeviceConnection(
      BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -45, firmwareRevision: 'Unknown'),
      pendant,
      clockRetryDelay: const Duration(milliseconds: 5),
    );
    addTearDown(() async {
      await connection.disconnect();
      await PendantRingCustody.shared.flush();
    });
    await connection.connect();
    await _settle();
  }

  for (final firmware in ['3.0.15', '3.0.18', '3.0.26']) {
    test('$firmware gets the time again when the link returns by itself', () async {
      await start(firmware);
      expect(pendant.timeWrites, 1, reason: 'connect() sends the time once');

      pendant.linkDrops();
      await _settle();
      pendant.linkReturns();
      await _settle();

      expect(pendant.timeWrites, 2);
      expect(pendant.clockSet, isTrue);
    });
  }

  test('the restarted clock is noted before the phone sets it', () async {
    await start('3.0.26');
    pendant.linkDrops();
    await _settle();
    pendant.ops.clear();
    pendant.linkReturns();
    await _settle();

    expect(pendant.ops, ['status', 'time']);
    expect(connection.rtcValidAtConnect, isFalse);
  });

  test('a stored-audio read waits for the time', () async {
    await start('3.0.26');
    pendant.linkDrops();
    await _settle();
    pendant.holdTimeWrite = Completer<void>();
    pendant.linkReturns();
    await _settle();

    var ready = false;
    unawaited(connection.ringCustodyReady.then((_) => ready = true));
    await _settle();
    expect(ready, isFalse);
    pendant.holdTimeWrite!.complete();
    await _settle();
    expect(ready, isTrue);
    expect(pendant.clockSet, isTrue);
  });

  test('a failed time write is tried again', () async {
    await start('3.0.26', failTimeWrites: 1);
    expect(pendant.ops.where((op) => op.startsWith('time')), ['time failed', 'time']);
  });

  test('a pendant that keeps refusing the time is not asked forever', () async {
    await start('3.0.26', failTimeWrites: 100);
    await _settle();
    expect(pendant.timeWrites, 3);
    await connection.ringCustodyReady;
  });

  test('retries stop when the link drops', () async {
    await start('3.0.26');
    pendant.linkDrops();
    await _settle();
    pendant.holdTimeWrite = Completer<void>();
    pendant.failTimeWrites = 1;
    pendant.linkReturns();
    await _settle();
    pendant.linkDrops();
    await _settle();
    pendant.holdTimeWrite!.complete();
    await _settle();
    expect(pendant.ops.where((op) => op.startsWith('time')), ['time', 'time failed']);
  });
}
