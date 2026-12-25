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
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/sdcard_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

const _framesPerPacket = 5;

/// The storage thread of firmware before 3.0.16 (storage.c of the CV1 and the
/// devkit): the offset counts what was sent, is saved when the link drops, and
/// is what the next listing reports as already read.
class _Pendant implements DeviceConnection {
  _Pendant(this.packets);

  int packets;
  int offset = 0;
  int? dropAfter; // packets sent before the link drops
  int inFlight = 0; // of those, how many never reach the phone
  void Function(List<int>)? _onBytes;

  @override
  Future<List<int>> getStorageList() async => [packets * 440, offset];

  @override
  Future<BleAudioCodec> getAudioCodec() async => BleAudioCodec.opus;

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    _onBytes = onStorageBytesReceived;
    return null;
  }

  @override
  Future<bool> writeToStorage(int numFile, int command, int from) async {
    if (command == 1) {
      packets = 0;
      offset = 0;
      return true;
    }
    // The firmware waits before it sends, so the write returns first.
    Timer(const Duration(milliseconds: 5), () {
      final first = from ~/ 440;
      final last = math.min(packets, first + (dropAfter ?? packets));
      for (var i = first; i < last - (dropAfter == null ? 0 : inFlight); i++) {
        _onBytes!(_packet(i));
      }
      offset = last * 440;
      if (dropAfter == null) _onBytes!([100]);
    });
    return true;
  }

  // Each frame carries its packet number, so a test can see what is missing.
  static List<int> _packet(int i) {
    final value = List<int>.filled(440, 0);
    for (var f = 0; f < _framesPerPacket; f++) {
      value.setAll(f * 81, [80, i >> 8, i & 0xFF]);
    }
    return value;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Phone implements LocalWalSync {
  final saved = <int>[]; // packet numbers, once per frame
  final wals = <Wal>[];
  bool full = false;

  @override
  int get sessionGeneration => 1;

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async => !full;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    wals.add(wal);
    final bytes = await File((await Wal.getFilePath(wal.filePath))!).readAsBytes();
    for (var i = 0; i < bytes.length;) {
      final length = ByteData.sublistView(bytes, i, i + 4).getUint32(0, Endian.little);
      saved.add(bytes[i + 4] << 8 | bytes[i + 5]);
      i += 4 + length;
    }
  }

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => wals.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

/// Runs [body] with the reader's 15 s stall timer shortened.
Future<T> _fastStall<T>(Future<T> Function() body) => runZoned(body,
    zoneSpecification: ZoneSpecification(
      createTimer: (self, parent, zone, duration, f) =>
          parent.createTimer(zone, duration.inSeconds >= 5 ? const Duration(milliseconds: 100) : duration, f),
    ));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late _Pendant pendant;
  late _Phone phone;
  final device = BtDevice(id: 'p1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.15');

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('sdcard_interrupted_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => dir.path,
    );
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    pendant = _Pendant(600); // 3000 frames
    phone = _Phone();
  });
  tearDown(() => dir.deleteSync(recursive: true));

  SDCardWalSyncImpl launchApp() => SDCardWalSyncImpl(_Listener())
    ..testConnection = pendant
    ..setLocalSync(phone);

  Future<void> expectEverythingOnce() async {
    expect(phone.saved, [
      for (var i = 0; i < 600; i++)
        for (var f = 0; f < _framesPerPacket; f++) i
    ]);
    expect(pendant.packets, 0);
  }

  test('audio sent before a dropped link is kept, once', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant
      ..dropAfter = 300
      ..inFlight = 4;
    await _fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    pendant.dropAfter = null;
    sync.setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('a reconnect that lists the card before the old read gives up does not repeat audio', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    final read = _fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));
    await Future<void>.delayed(const Duration(milliseconds: 50));
    sync.setDevice(device);
    await sync.getMissingWals();
    await read;

    pendant.dropAfter = null;
    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('an app killed in the middle of a transfer reads that audio again', () async {
    final killed = launchApp()..setDevice(device);
    await killed.getMissingWals();
    pendant.dropAfter = 300;
    unawaited(killed.syncAll().then((_) {}, onError: (_) {}));
    await Future<void>.delayed(const Duration(milliseconds: 50));
    expect(phone.saved, isEmpty);

    pendant.dropAfter = null;
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('a phone with no room keeps the audio on the card', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    pendant.dropAfter = 300;
    phone.full = true;
    await _fastStall(() => expectLater(sync.syncAll(), throwsA(anything)));

    phone.full = false;
    pendant.dropAfter = null;
    sync.setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    await expectEverythingOnce();
  });

  test('a recording made after the card was cleared starts at its own beginning', () async {
    final sync = launchApp()..setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    phone.saved.clear();

    pendant.packets = 600;
    sync.setDevice(device);
    await sync.getMissingWals();
    await sync.syncAll();
    await expectEverythingOnce();
  });
}
