import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/wals/storage_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

class _Recording {
  _Recording(this.start, this.packets, this.sample);
  final int start, packets, sample;
  int get size => packets * 440;
}

/// The storage thread of firmware 3.0.17-3.0.19 (lib/core/storage.c at those
/// tags): one job at a time; indexes name an entry of a list refreshed only by
/// LIST and by DELETE; a file read to its end is deleted by the pendant itself,
/// which leaves the list alone and then sends the end byte 100; and deleting a
/// file that is already gone succeeds.
class _MultiFilePendant extends DeviceTransport {
  _MultiFilePendant(this.files);

  List<_Recording> files;
  List<_Recording> _list = [];
  Duration ownDeleteTime = Duration.zero;
  bool loseNextDeleteReply = false;
  void Function()? afterFirstRead;
  int lists = 0;
  Future<void> _thread = Future.value();
  final _data = StreamController<List<int>>.broadcast();

  final _link = StreamController<DeviceTransportState>.broadcast();

  void restart() {
    _list = [];
    _link
      ..add(DeviceTransportState.disconnected)
      ..add(DeviceTransportState.connected);
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (characteristicUuid != storageDataStreamCharacteristicUuid) return;
    final job =
        switch (data[0]) { 0x10 => _sendList, 0x11 => () => _read(data), 0x12 => () => _delete(data[1]), _ => null };
    if (job == null) {
      _data.add([0]);
    } else {
      _thread = _thread.then((_) => job());
    }
  }

  Future<void> _sendList() async {
    lists++;
    _list = [...files];
    final reply = ByteData(1 + 8 * _list.length)..setUint8(0, _list.length);
    for (final (i, file) in _list.indexed) {
      reply
        ..setUint32(1 + 8 * i, file.start, Endian.big)
        ..setUint32(5 + 8 * i, file.size, Endian.big);
    }
    _data.add(reply.buffer.asUint8List());
  }

  Future<void> _read(List<int> command) async {
    if (_list.isEmpty) _list = [...files];
    if (command[1] >= _list.length) return _data.add([5]);
    _data.add([0]);
    final file = _list[command[1]];
    final start = ByteData(4)..setUint32(0, file.start, Endian.big);
    // Ten 39-byte frames; the pendant never uses the last byte of a packet.
    final packet = [
      ...start.buffer.asUint8List(),
      for (var frame = 0; frame < 10; frame++) ...[39, 0xb8, ...List.filled(38, file.sample)],
      ...List.filled(40, 0),
    ];
    final offset = ByteData.sublistView(Uint8List.fromList(command), 2).getUint32(0, Endian.big);
    for (var sent = offset ~/ 440; sent < file.packets; sent++) {
      _data.add(packet);
      if (sent % 50 == 49) await Future<void>.delayed(Duration.zero);
    }
    await Future<void>.delayed(ownDeleteTime);
    files = files.where((f) => !identical(f, file)).toList();
    _data.add([100]);
    afterFirstRead?.call();
    afterFirstRead = null;
  }

  Future<void> _delete(int index) async {
    if (_list.isEmpty) _list = [...files];
    if (index >= _list.length) return _data.add([5]);
    files = files.where((f) => !identical(f, _list[index])).toList();
    _list = [...files];
    if (!loseNextDeleteReply) _data.add([0]);
    loseNextDeleteReply = false;
  }

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (characteristicUuid == audioCodecCharacteristicUuid) return [21];
    if (characteristicUuid == firmwareRevisionCharacteristicUuid) return '3.0.19'.codeUnits;
    if (characteristicUuid != storageReadControlCharacteristicUuid) return const [];
    final status = ByteData(16)
      ..setUint32(0, files.fold(0, (total, file) => total + file.size), Endian.little)
      ..setUint32(4, files.length, Endian.little);
    return status.buffer.asUint8List();
  }

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) => _data.stream;
  @override
  String get deviceId => 'pendant-1';
  @override
  Stream<DeviceTransportState> get connectionStateStream => _link.stream;
  @override
  Future<void> connect() async {}
  @override
  Future<void> disconnect() async {}
  @override
  Future<bool> isConnected() async => true;
  @override
  Future<bool> ping() async => true;
  @override
  Future<void> dispose() async => _data.close();
}

class _Phone implements LocalWalSync, IWalSyncListener {
  final saved = <Wal>[];

  @override
  int get sessionGeneration => 1;
  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async => saved.add(wal);
  @override
  Future<List<Wal>> getAllWals() async => saved;
  @override
  Future<void Function()?> reserveStorageSpool(int bytes, {required int admittedGeneration}) async => () {};
  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => true;
  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => saved.contains(wal);
  @override
  void releaseStorageAdmission(int bytes) {}
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);

  /// Saved audio as recording start -> frames per sample byte.
  Future<Map<int, Map<int, int>>> audio(Iterable<_Recording> recorded) async {
    final result = <int, Map<int, int>>{};
    for (final wal in saved) {
      final start = recorded.map((r) => r.start).where((s) => s <= wal.timerStart).reduce(math.max);
      final frames = result.putIfAbsent(start, () => {});
      final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
      for (var i = 0; i + 39 <= bytes.length;) {
        if (bytes[i] == 0xb8 && bytes.sublist(i + 1, i + 39).every((b) => b == bytes[i + 1])) {
          frames.update(bytes[i + 1], (n) => n + 1, ifAbsent: () => 1);
          i += 39;
        } else {
          i++;
        }
      }
    }
    return result;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const paths = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  late Directory folder;
  late _MultiFilePendant pendant;
  late _Phone phone;
  late StorageSyncImpl sync;
  // Oldest first, as the pendant lists them; the last is the longest.
  final day = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 86400;
  final recorded = [_Recording(day, 200, 1), _Recording(day + 1000, 220, 2), _Recording(day + 2000, 400, 3)];
  final everything = {
    for (final r in recorded) r.start: {r.sample: r.packets * 10}
  };

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    folder = await Directory.systemTemp.createTemp('multi_file_index_');
    messenger.setMockMethodCallHandler(paths, (_) async => folder.path);
    pendant = _MultiFilePendant([...recorded]);
    phone = _Phone();
    final device = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.19');
    sync = StorageSyncImpl(phone)
      ..testDevice = device
      ..testConnection = OmiDeviceConnection(device, pendant)
      ..setLocalSync(phone);
    await sync.refreshWalsFromDevice();
  });

  tearDown(() async {
    messenger.setMockMethodCallHandler(paths, null);
    if (folder.existsSync()) folder.deleteSync(recursive: true);
  });

  test('the end byte that follows the last packet is not the reply to DELETE', () async {
    pendant.ownDeleteTime = const Duration(milliseconds: 300);
    await sync.syncAll();
    expect(await phone.audio(recorded), everything);
    expect(pendant.files, isEmpty);
    expect(pendant.lists, 1, reason: 'a confirmed delete needs no second list');
  });

  test('a DELETE without a reply does not make the next read take another recording', () async {
    pendant.loseNextDeleteReply = true;
    await sync.syncAll();
    expect(await phone.audio(recorded), everything);
    expect(pendant.files, isEmpty);
  });

  test('a pendant that restarts between two recordings is listed again', () async {
    pendant.afterFirstRead = pendant.restart;
    await sync.syncAll();
    expect(await phone.audio(recorded), everything);
    expect(pendant.files, isEmpty);
  });

  test('one recording at a time: the others keep naming their own files', () async {
    pendant.loseNextDeleteReply = true;
    await sync.syncWal(wal: (await sync.getMissingWals()).first);
    for (final wal in await sync.getMissingWals()) {
      await sync.syncWal(wal: wal);
    }
    expect(await phone.audio(recorded), everything);
  });
}
