import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/wals/flash_page_wal_sync.dart';
import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/storage_packet_spool.dart';
import 'package:omi/services/wals/storage_sync.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_syncs.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _ManualTimer implements Timer {
  _ManualTimer(this.delay, this.callback);
  final Duration delay;
  final void Function() callback;
  Duration elapsed = Duration.zero;
  @override
  bool isActive = true;
  @override
  int tick = 0;
  @override
  void cancel() => isActive = false;
  void elapse(Duration duration) {
    if (!isActive) return;
    elapsed += duration;
    if (elapsed >= delay) fire();
  }

  void fire() {
    if (!isActive) return;
    isActive = false;
    tick++;
    callback();
  }
}

class _FakeLocalSync implements LocalWalSync {
  _FakeLocalSync({this.failOnChunk});

  final int? failOnChunk;
  Future<void>? addGate;
  Completer<void>? addEntered;
  int? refuseAfter;
  int? spoolLimit;
  int spoolReservation = 0;
  Future<void> Function(Wal)? onRegistered;
  final added = <Wal>[];
  final events = <String>[];

  @override
  int get sessionGeneration => 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    addEntered?.complete();
    addEntered = null;
    final gate = addGate;
    if (gate != null) await gate;
    if (failOnChunk == added.length + 1) {
      events.add('addExternalWal:FAIL');
      throw const FileSystemException('index write failed');
    }
    wal.ownerUid ??= SharedPreferencesUtil().uid;
    added.add(wal);
    events.add('addExternalWal:${wal.filePath}');
    await onRegistered?.call(wal);
  }

  @override
  Future<List<Wal>> getAllWals() async => added;

  @override
  Future<void Function()?> reserveStorageSpool(int bytes, {required int admittedGeneration}) async {
    if (spoolLimit != null && bytes > spoolLimit!) return null;
    spoolReservation += bytes;
    return () => spoolReservation -= bytes;
  }

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async =>
      added.length != refuseAfter;

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {}

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeStorageDevice implements DeviceConnection {
  _FakeStorageDevice({required this.script});

  final Iterable<List<int>> script;
  bool deleteConfirmed = true;

  /// What LIST answers. These files are never deleted by the pendant itself, as
  /// the one it is recording to is not.
  List<StorageFileInfo> files = [];

  void holds(Iterable<Wal> wals) => files = [
        for (final wal in wals)
          StorageFileInfo(index: wal.fileNum, timestamp: wal.timerStart, sizeBytes: wal.storageTotalBytes)
      ];

  @override
  Future<List<StorageFileInfo>> listStorageFiles() async => files;

  @override
  Future<StorageStatus?> getStorageFileStats() async =>
      StorageStatus(totalUsedBytes: 0, fileCount: files.length, freeBytes: 0, statusFlags: 0);

  final writes = <List<int>>[];
  final deletes = <int>[];
  void Function(List<int>)? onBytes;
  final controller = StreamController<List<int>>.broadcast();

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    onBytes = onStorageBytesReceived;
    return controller.stream.listen((_) {});
  }

  @override
  Future<bool> writeToStorage(int numFile, int command, int offset) async {
    writes.add([numFile, command, offset]);
    if (command == 0x11) {
      scheduleMicrotask(() {
        for (final p in script) {
          onBytes!(p);
        }
      });
    }
    return true;
  }

  @override
  Future<bool> deleteStorageFile(int fileIndex) async {
    deletes.add(fileIndex);
    if (deleteConfirmed) {
      files = [
        for (final file in files)
          if (file.index != fileIndex)
            StorageFileInfo(
                index: file.index > fileIndex ? file.index - 1 : file.index,
                timestamp: file.timestamp,
                sizeBytes: file.sizeBytes)
      ];
    }
    return deleteConfirmed;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

/// Delivers [script] through the subscription it returns, as the BLE transports
/// do: once that subscription is cancelled, no later packet reaches the sync.
class _SubscribedStorageDevice extends _FakeStorageDevice {
  _SubscribedStorageDevice({required super.script});

  final firstPacketHandled = Completer<void>();
  int stops = 0;

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    return controller.stream.listen((value) {
      onStorageBytesReceived(value);
      if (!firstPacketHandled.isCompleted) firstPacketHandled.complete();
    });
  }

  @override
  Future<bool> writeToStorage(int numFile, int command, int offset) async {
    writes.add([numFile, command, offset]);
    if (command == 0x11) {
      for (final p in script) {
        controller.add(p);
      }
    }
    return true;
  }

  @override
  Future<bool> stopStorageSync() async {
    stops++;
    return true;
  }
}

class _FakeLimitless implements LimitlessDeviceConnection {
  _FakeLimitless({required this.pages});

  final List<Map<String, Object?>?> pages;
  int _extractIdx = 0;
  final acks = <int>[];
  bool failAck = false;
  bool batchMode = false;
  bool realTimeMode = false;

  @override
  void clearBuffer() {}

  @override
  Future<void> enableBatchMode() async {
    batchMode = true;
  }

  @override
  Future<void> enableRealTimeMode() async {
    realTimeMode = true;
  }

  @override
  int? get clockDriftOffsetMs => null;

  @override
  Future<Map<String, int>?> getStorageStatus() async => null;

  @override
  Map<String, Object?>? extractFramesWithSessionInfo() {
    if (_extractIdx >= pages.length) return null;
    final page = pages[_extractIdx++];
    return page == null ? null : {'first_index': page['max_index'], ...page};
  }

  @override
  Future<void> acknowledgeProcessedData(int index) async {
    if (failAck) throw StateError('write failed');
    acks.add(index);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<int> _dataPacket(List<int> frameSizes, {int sample = 0xAB, int start = 1700000000}) {
  final audio = <int>[];
  for (final s in frameSizes) {
    audio.add(s);
    audio.addAll(List<int>.filled(s, sample));
  }
  audio.addAll(List<int>.filled(440 - audio.length, 0));
  final ts = ByteData(4)..setUint32(0, start, Endian.big);
  return [...ts.buffer.asUint8List(), ...audio];
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;

  setUp(() async {
    tempDir = await Directory.systemTemp.createTemp('legacy_seam_test_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory' || call.method == 'getTemporaryDirectory') {
          return tempDir.path;
        }
        return null;
      },
    );
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await SharedPreferencesUtil.rawPreferences?.remove('uid');
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Wal storageWal({int totalBytes = 440, int fileNum = 1, int timerStart = 1700000000}) => Wal(
        timerStart: timerStart,
        codec: BleAudioCodec.opus,
        seconds: 5,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: 'devkit-1',
        fileNum: fileNum,
        storageOffset: 0,
        storageTotalBytes: totalBytes,
      );

  StorageSyncImpl storageSyncWith(_FakeLocalSync local, _FakeStorageDevice card, Wal wal,
      {Timer Function(Duration, void Function())? transferTimer, DateTime Function()? clock}) {
    card.holds([wal]);
    final sync = StorageSyncImpl(_Listener(), transferTimer: transferTimer, clock: clock)
      ..testDevice = BtDevice(id: 'devkit-1', name: 'Omi DevKit', type: DeviceType.omi, rssi: -40)
      ..testConnection = card
      ..testWals = [wal];
    sync.setLocalSync(local);
    return sync;
  }

  WalSyncs walSyncsWith(_FakeLocalSync local, _FakeStorageDevice card, List<Wal> wals) {
    card.holds(wals);
    final syncs = WalSyncs(_Listener())
      ..setDevice(
        BtDevice(id: 'devkit-1', name: 'Omi DevKit', type: DeviceType.omi, rssi: -40),
        firmwareVersion: '3.0.18',
      );
    syncs.storage
      ..testConnection = card
      ..testWals = wals
      ..setLocalSync(local);
    return syncs;
  }

  for (final chatter in [
    <int>[0], // ACK
    <int>[0x65, 0x53, 0xf1, 0, ...List.filled(440, 0)], // Padding without an audio frame
  ]) {
    test('StorageSync: ${chatter.length}-byte non-audio cannot cancel the 60s first-DATA deadline', () async {
      final card = _SubscribedStorageDevice(script: [chatter]);
      final local = _FakeLocalSync();
      final head = storageWal(totalBytes: 4 * 440);
      final timers = <_ManualTimer>[];
      final sync = storageSyncWith(local, card, head, transferTimer: (delay, callback) {
        final timer = _ManualTimer(delay, callback);
        timers.add(timer);
        return timer;
      });
      final failure = expectLater(sync.syncAll(), throwsException);
      await card.firstPacketHandled.future;
      expect(timers, hasLength(1));
      expect(timers.single.delay, const Duration(seconds: 60));
      card.controller.add([0]); // More ACKs still prove no audio.
      await Future<void>.delayed(Duration.zero);
      expect(timers.single.isActive, isTrue);
      timers.single.elapse(const Duration(seconds: 59));
      expect(card.stops, 0);
      card.controller.add([0]);
      await Future<void>.delayed(Duration.zero);
      timers.single.elapse(const Duration(seconds: 1));
      await failure;
      expect(card.stops, 1);
      expect(card.deletes, isEmpty);
      expect(card.writes, [
        [1, 0x11, 0]
      ]);
      expect(local.added, isEmpty);
      expect(head.storageOffset, 0);
      expect(head.status, WalStatus.miss);
      expect(await sync.getMissingWals(), [head]);
      expect(timers.every((timer) => !timer.isActive), isTrue);
      await card.controller.close();
      await sync.stop();
    });
  }

  final clockNow = DateTime.utc(2026, 11, 15, 11);
  final phoneSeconds = clockNow.millisecondsSinceEpoch ~/ 1000;
  for (final raw in [1704067200, phoneSeconds + 86400, phoneSeconds + 86401, 1967677260, 0x7fffffff, 0, -1]) {
    test('LittleFS clock $raw preserves file index and waits for durable bytes before DELETE', () async {
      final card = _FakeStorageDevice(script: [
        _dataPacket([40], start: raw),
        [100]
      ]);
      final local = _FakeLocalSync();
      final wal = storageWal(timerStart: raw);
      final sync = storageSyncWith(local, card, wal, clock: () => clockNow);
      addTearDown(sync.stop);
      addTearDown(card.controller.close);
      await sync.syncWal(wal: wal);
      final persisted = local.added.single;
      final timed = useDeviceCaptureTime(raw, phoneSeconds);
      expect(persisted.timerStart, timed ? raw : phoneSeconds);
      expect(persisted.clockRun, timed ? isNull : isNotNull);
      expect(wal.timerStart, raw);
      expect(card.writes, [
        [1, 0x11, 0]
      ]);
      expect(card.deletes, [1]);
      expect(local.events.single, startsWith('addExternalWal:'));
    });
  }

  test('an estimated chunk collision keeps its run adjacent to the timestamp', () async {
    final local = _FakeLocalSync();
    final source = storageWal();
    var nonce = 0;
    final one = await local.persistDeviceChunk(
        source: source,
        frames: [
          [1, 2]
        ],
        timerStart: phoneSeconds,
        admittedGeneration: 1,
        nextCollisionSequence: () => nonce++,
        clockRun: 'run12');
    final two = await local.persistDeviceChunk(
        source: source,
        frames: [
          [3, 4]
        ],
        timerStart: phoneSeconds,
        admittedGeneration: 1,
        nextCollisionSequence: () => nonce++,
        clockRun: 'run12');
    expect(two.filePath, isNot(one.filePath));
    expect(two.filePath,
        endsWith(deviceCaptureClockRepairOff ? '_clkerun12_u0_$phoneSeconds.bin' : '_u0_clkerun12_$phoneSeconds.bin'));
    expect(await File((await Wal.getFilePath(one.filePath))!).readAsBytes(), [2, 0, 0, 0, 1, 2]);
    expect(await File((await Wal.getFilePath(two.filePath))!).readAsBytes(), [2, 0, 0, 0, 3, 4]);
  });

  test('LittleFS never invents a date from an implausible phone clock', () async {
    if (deviceCaptureClockRepairOff) return;
    final card = _FakeStorageDevice(script: [
      _dataPacket([40]),
      [100]
    ]);
    final local = _FakeLocalSync();
    final wal = storageWal(timerStart: 0);
    final sync = storageSyncWith(local, card, wal, clock: () => DateTime.utc(1970));
    addTearDown(sync.stop);
    addTearDown(card.controller.close);
    await expectLater(sync.syncWal(wal: wal), throwsStateError);
    expect(local.added, isEmpty);
    expect(card.writes, isEmpty, reason: 'the pendant deletes what it has sent, so it is not even read');
    expect(card.deletes, isEmpty);
    expect(wal.status, WalStatus.miss);
  });

  test('StorageSync: first real DATA delayed 20 seconds after ACK completes successfully', () async {
    final card = _SubscribedStorageDevice(script: [
      <int>[0]
    ]);
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 440);
    final timers = <_ManualTimer>[];
    final sync = storageSyncWith(local, card, wal, transferTimer: (delay, callback) {
      final timer = _ManualTimer(delay, callback);
      timers.add(timer);
      return timer;
    });
    final transfer = sync.syncAll();
    await card.firstPacketHandled.future;
    timers.single.elapse(const Duration(seconds: 20));
    await Future<void>.delayed(Duration.zero);
    expect(timers.single.isActive, isTrue, reason: 'ACK is not DATA, but a 20s SD/BLE read is healthy');
    expect(card.stops, 0);
    expect(local.added, isEmpty);
    card.controller.add(_dataPacket([40]));
    card.controller.add([100]);
    await transfer;
    expect(wal.status, WalStatus.synced);
    expect(local.added.single.totalFrames, 1);
    expect(card.deletes, [1]);
    expect(timers.every((timer) => !timer.isActive), isTrue);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: DATA renews the 60s idle deadline; ACKs do not; incomplete audio is retained', () async {
    final card = _SubscribedStorageDevice(script: [
      _dataPacket([40])
    ]);
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 4 * 440);
    final timers = <_ManualTimer>[];
    final sync = storageSyncWith(local, card, wal, transferTimer: (delay, callback) {
      final timer = _ManualTimer(delay, callback);
      timers.add(timer);
      return timer;
    });
    final failure = expectLater(sync.syncWal(wal: wal), throwsException);
    await card.firstPacketHandled.future;
    expect(timers.map((timer) => timer.delay), [const Duration(seconds: 60), const Duration(seconds: 60)]);
    expect(timers.first.isActive, isFalse);
    card.controller.add(_dataPacket([40]));
    await Future<void>.delayed(Duration.zero);
    expect(timers, hasLength(3));
    expect(timers[1].isActive, isFalse);
    card.controller.add([0]);
    card.controller.add([0x65, 0x53, 0xf1, 0, ...List.filled(440, 0)]);
    await Future<void>.delayed(Duration.zero);
    expect(timers, hasLength(3));
    timers[1].fire(); // A cancelled old deadline cannot stop new data.
    expect(card.stops, 0);
    timers.last.fire();
    await failure;
    expect(card.stops, 1);
    expect(card.deletes, isEmpty);
    expect(local.added.single.totalFrames, 2, reason: 'keep every parsed frame even on timeout');
    expect(wal.status, WalStatus.miss);
    expect(wal.storageOffset, 0);
    expect(wal.deviceDownloadFraction, isNull);
    expect(timers.every((timer) => !timer.isActive), isTrue);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: healthy DATA after a 45s flash/BLE gap completes without an early idle abort', () async {
    final card = _SubscribedStorageDevice(script: [
      _dataPacket([40])
    ]);
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 2 * 440);
    final timers = <_ManualTimer>[];
    final sync = storageSyncWith(local, card, wal, transferTimer: (delay, callback) {
      final timer = _ManualTimer(delay, callback);
      timers.add(timer);
      return timer;
    });
    final transfer = sync.syncAll();
    await card.firstPacketHandled.future;
    for (final timer in timers.toList()) {
      timer.elapse(const Duration(seconds: 45));
    }
    await Future<void>.delayed(Duration.zero);
    expect(card.stops, 0);
    expect(sync.isSyncing, isTrue);
    card.controller.add(_dataPacket([40], sample: 1));
    card.controller.add([100]);
    await transfer;
    expect(wal.status, WalStatus.synced);
    expect(local.added.single.totalFrames, 2);
    expect(card.deletes, [1]);
    expect(timers.every((timer) => !timer.isActive), isTrue);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: complete audio cancels both deadlines before durable registration', () async {
    final card = _SubscribedStorageDevice(script: [
      _dataPacket([40]),
      [100]
    ]);
    final gate = Completer<void>();
    final local = _FakeLocalSync()..addGate = gate.future;
    final wal = storageWal();
    final timers = <_ManualTimer>[];
    final sync = storageSyncWith(local, card, wal, transferTimer: (delay, callback) {
      final timer = _ManualTimer(delay, callback);
      timers.add(timer);
      return timer;
    });
    final transfer = sync.syncAll();
    await card.firstPacketHandled.future;
    await Future<void>.delayed(Duration.zero);
    expect(timers, hasLength(2));
    expect(timers.every((timer) => !timer.isActive), isTrue);
    for (final timer in timers) {
      timer.fire();
    }
    expect(card.deletes, isEmpty, reason: 'no device ACK before the index is durable');
    gate.complete();
    await transfer;
    expect(wal.status, WalStatus.synced);
    expect(card.deletes, [1]);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: durable write failure means the file is never deleted and never marked synced', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final local = _FakeLocalSync(failOnChunk: 1);
    final wal = storageWal();
    final sync = storageSyncWith(local, card, wal);

    await expectLater(sync.syncAll(), throwsException);

    expect(card.deletes, isEmpty);
    expect(wal.status, isNot(WalStatus.synced));
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: delete only happens after the chunk is durably registered', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final local = _FakeLocalSync();
    final wal = storageWal();
    final sync = storageSyncWith(local, card, wal);

    await sync.syncAll();

    expect(local.added, hasLength(1));
    expect(card.deletes, [1]);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: a packet cut short ends the read instead of leaving a gap', () async {
    final card = _SubscribedStorageDevice(script: [
      _dataPacket([40]),
      [0x65, 0x53, 0xf1, 0],
      _dataPacket([40]),
      [100]
    ]);
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 3 * 440);
    final sync = storageSyncWith(local, card, wal);
    await expectLater(sync.syncWal(wal: wal), throwsException);
    expect(card.stops, 1);
    expect(card.deletes, isEmpty);
    expect(local.added.single.totalFrames, 1);
    await card.controller.close();
    await sync.stop();
  });

  test('FlashPage: pending cleanup retains the recording and reports unsupported deletion', () async {
    final pending = Wal(
        timerStart: 123,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.flashPage,
        device: 'limitless-1');
    final sync = FlashPageWalSyncImpl(_Listener())..testWals = [pending];
    await expectLater(sync.deleteWal(pending), throwsStateError);
    expect(await sync.getMissingWals(), contains(pending));
    await expectLater(sync.deleteAllPendingWals(), throwsStateError);
    expect(await sync.getMissingWals(), contains(pending));
  });

  test('StorageSync: rejected delete reports failure while invalidating unsafe positional indexes', () async {
    final card = _FakeStorageDevice(script: [])..deleteConfirmed = false;
    final target = storageWal();
    final sync = storageSyncWith(_FakeLocalSync(), card, target);
    await expectLater(sync.deleteWal(target), throwsStateError);
    expect(card.deletes, [target.fileNum]);
    expect(await sync.getMissingWals(), isEmpty);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: clearing synced recordings never deletes by the index of a file the sync deleted', () async {
    // Every read gets the same packets: device file 0 arrives whole, while file 1
    // is twice as large, so its transfer is cut short and it stays pending.
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final local = _FakeLocalSync();
    final transferred = storageWal()..fileNum = 0;
    final pending = storageWal(totalBytes: 2 * 440)
      ..fileNum = 1
      ..timerStart = 1700000600;
    final sync = storageSyncWith(local, card, transferred)..testWals = [transferred, pending];
    card.holds([transferred, pending]);

    await expectLater(sync.syncAll(), throwsException);

    expect(transferred.status, WalStatus.synced);
    expect(card.deletes, [0]);
    // The firmware re-indexed after that delete: the pending recording is file 0 now.
    expect(card.writes, [
      [0, 0x11, 0],
      [0, 0x11, 0],
    ]);
    expect(pending.status, WalStatus.miss);
    expect(pending.fileNum, 0);

    // File 0 is the pending recording, so clearing synced recordings must not send a
    // delete. A device delete goes through ServiceManager, which unit tests never
    // start, so reaching the device would throw here.
    await expectLater(sync.deleteAllSyncedWals(), completes);
    expect(await sync.getMissingWals(), [pending]);

    // Control: deleting the pending recording itself still reaches the device.
    await sync.deleteWal(pending);
    expect(card.deletes, hasLength(2));
    expect(await sync.getMissingWals(), isEmpty);
    await card.controller.close();
    await sync.stop();
  });

  const framesPerPacket = 11;
  const frameBytes = 38;
  final framesPerChunk = sdcardChunkSizeSecs * BleAudioCodec.opus.getFramesPerSecond();
  final packetsPerFirstChunk = (framesPerChunk + framesPerPacket - 1) ~/ framesPerPacket;

  // All of these belong to the recording that starts at 1704067200.
  List<int> packetAt(int index) =>
      _dataPacket(List.filled(framesPerPacket, frameBytes), sample: index & 0xff, start: 1704067200);

  Iterable<List<int>> packets(int start, int end) sync* {
    for (var i = start; i < end; i++) {
      yield packetAt(i);
    }
    yield [100];
  }

  Future<List<FileSystemEntity>> spools() async =>
      (await tempDir.list(recursive: true).toList()).where((entry) => entry.path.contains('.spool')).toList();

  Future<void> expectFullBufferBytes(List<Wal> chunks, int packetCount) async {
    final referenceFrames = [
      for (var i = 0; i < packetCount; i++)
        for (var frame = 0; frame < framesPerPacket; frame++) List<int>.filled(frameBytes, i & 0xff),
    ];
    final actual = BytesBuilder();
    for (final chunk in chunks) {
      actual.add(await File('${tempDir.path}/${chunk.filePath}').readAsBytes());
    }
    expect(actual.takeBytes(), encodeWalFrames(referenceFrames));
  }

  test('StorageSync refuses the read when temporary disk admission is denied', () async {
    final card = _FakeStorageDevice(script: [packetAt(0)]);
    addTearDown(card.controller.close);
    final local = _FakeLocalSync()..spoolLimit = 0;
    final wal = storageWal(timerStart: 1704067200);
    await expectLater(storageSyncWith(local, card, wal).syncWal(wal: wal), throwsException);
    expect(card.writes, isEmpty);
    expect(card.deletes, isEmpty);
    expect(local.spoolReservation, 0);
    expect(await spools(), isEmpty);
  });

  test('StorageSync spool refuses an excess packet before writing any of its bytes', () async {
    final file = File('${tempDir.path}/spool');
    final space = StoragePacketSpool.spaceFor(440);
    final spool = await StoragePacketSpool.open(file, bytes: 440);
    addTearDown(spool.close);
    expect(await file.length(), space, reason: 'the space is taken before the pendant is asked for a byte');
    expect(() {
      for (var i = 0;; i++) {
        spool.addPacket(packetAt(i & 0xff));
      }
    }, throwsStateError);
    expect(await file.length(), space);
  });

  for (final minutes in [2, 5]) {
    test('StorageSync: ${minutes}min backlog stays within one chunk plus one packet', () async {
      final packetCount = (minutes * framesPerChunk) ~/ framesPerPacket + 1;
      final card = _FakeStorageDevice(script: packets(0, packetsPerFirstChunk).where((packet) => packet.length > 1));
      final gate = Completer<void>();
      final entered = Completer<void>();
      final local = _FakeLocalSync()
        ..addGate = gate.future
        ..addEntered = entered;
      final wal = storageWal(totalBytes: packetCount * 440, timerStart: 1704067200);
      final sync = storageSyncWith(local, card, wal);
      addTearDown(card.controller.close);
      final transfer = sync.syncWal(wal: wal);
      await entered.future;
      expect(card.deletes, isEmpty, reason: 'the first chunk is being registered before the transfer ends');
      for (final packet in packets(packetsPerFirstChunk, packetCount)) {
        card.onBytes!(packet);
      }
      expect(card.deletes, isEmpty, reason: 'the entire backlog arrived while registration was stalled');
      final spool = (await spools()).singleWhere((entry) => entry.path.endsWith('.spool')) as File;
      expect(await spool.length(), StoragePacketSpool.spaceFor(packetCount * 440),
          reason: 'the space on disk covers the entire backlog while registration is stalled');
      expect(local.spoolReservation, 0, reason: 'space already taken is not counted twice');
      gate.complete();
      await transfer;

      expect(card.deletes, [wal.fileNum]);
      expect(local.spoolReservation, 0);
      expect(await spools(), isEmpty);
      expect(local.added.map((chunk) => chunk.totalFrames).take(minutes), List.filled(minutes, framesPerChunk));
      expect(sync.testPeakRetainedFrameBytes,
          inInclusiveRange(framesPerChunk * frameBytes, framesPerChunk * frameBytes + 444));
      await expectFullBufferBytes(local.added, packetCount);
    });
  }

  test('StorageSync: a new instance resumes at the durable packet cursor after a later write fails', () async {
    SharedPreferences.setMockInitialValues({'uid': 'littlefs-owner'});
    await SharedPreferencesUtil.init();

    final packetCount = 2 * packetsPerFirstChunk;
    final first = _FakeStorageDevice(script: packets(0, packetCount));
    final local = _FakeLocalSync()..refuseAfter = 1;
    final wal = storageWal(totalBytes: packetCount * 440, timerStart: 1704067200);
    addTearDown(first.controller.close);
    await expectLater(storageSyncWith(local, first, wal).syncWal(wal: wal), throwsException);
    expect(local.added.single.totalFrames, framesPerChunk);
    expect(first.deletes, isEmpty);
    final resumePacket = packetsPerFirstChunk - 1;
    expect(wal.storageOffset, resumePacket * 440);
    // What arrived after it is still here, but this restart is without it.
    for (final left in await spools()) {
      await left.delete();
    }

    // Both the listing object and the sync instance are recreated after restart.
    final listedAgain = storageWal(totalBytes: wal.storageTotalBytes, fileNum: 0, timerStart: wal.timerStart);
    final retry = _FakeStorageDevice(script: packets(resumePacket, packetCount));
    addTearDown(retry.controller.close);
    local.refuseAfter = null;
    await storageSyncWith(local, retry, listedAgain).syncWal(wal: listedAgain);
    expect(retry.writes.single, [0, 0x11, resumePacket * 440]);
    expect(retry.deletes, [0]);
    expect(local.added[1].timerStart, wal.timerStart + sdcardChunkSizeSecs);
    await expectFullBufferBytes(local.added, packetCount);
  });

  for (final recoverOnBoot in [false, true]) {
    test('StorageSync recovers a registered WAL before checkpoint replacement (boot=$recoverOnBoot)', () async {
      SharedPreferences.setMockInitialValues({'uid': 'littlefs-owner'});
      await SharedPreferencesUtil.init();

      final registeredCount = recoverOnBoot ? 2 : 1;
      final packetCount = (registeredCount * framesPerChunk) ~/ framesPerPacket + 1;
      final wal = storageWal(totalBytes: packetCount * 440, timerStart: 1704067200);
      final cursor = (await StorageDownloadCheckpoint.forWal(wal))!;
      final backup = File('${cursor.path}.prior-test');
      final blockedCheckpoint = Directory(cursor.path);
      final first = _FakeStorageDevice(script: packets(0, packetCount));
      addTearDown(first.controller.close);
      final local = _FakeLocalSync();
      local.onRegistered = (_) async {
        if (local.added.length != registeredCount) return;
        // The WAL is durable and the pending proof is flushed. Fail the atomic
        // checkpoint rename at exactly the boundary a process kill can cut.
        if (await cursor.exists()) await cursor.rename(backup.path);
        await blockedCheckpoint.create();
      };

      await expectLater(storageSyncWith(local, first, wal).syncWal(wal: wal), throwsException);
      expect(first.deletes, isEmpty);
      expect(local.added, hasLength(registeredCount));
      expect(await File('${cursor.path}.pending').exists(), isTrue);
      await blockedCheckpoint.delete();
      for (final left in await spools()) {
        await left.delete();
      }
      if (await backup.exists()) await backup.rename(cursor.path);

      final restored = _FakeLocalSync()..added.addAll(local.added.map((chunk) => Wal.fromJson(chunk.toJson())));
      if (recoverOnBoot) {
        final oldPosition = await StorageDownloadCheckpoint.read(cursor, wal.storageTotalBytes);
        expect(oldPosition?.frames, framesPerChunk);
        await StorageDownloadCheckpoint.recoverAtStartup([]);
        expect(await StorageDownloadCheckpoint.read(cursor, wal.storageTotalBytes), oldPosition,
            reason: 'WAL bytes alone do not prove registration');
        await StorageDownloadCheckpoint.recoverAtStartup(restored.added);
        expect((await StorageDownloadCheckpoint.read(cursor, wal.storageTotalBytes))?.frames, 2 * framesPerChunk);
        expect(await File('${cursor.path}.pending').exists(), isFalse);
      }

      final resumePacket = packetCount - 1;
      final retry = _FakeStorageDevice(script: packets(resumePacket, packetCount));
      addTearDown(retry.controller.close);
      final listedAgain = storageWal(totalBytes: wal.storageTotalBytes, timerStart: wal.timerStart);
      await storageSyncWith(restored, retry, listedAgain).syncWal(wal: listedAgain);

      expect(retry.writes.single, [1, 0x11, resumePacket * 440]);
      expect(retry.deletes, [1]);
      expect(restored.added.where((chunk) => chunk.totalFrames == framesPerChunk), hasLength(registeredCount));
      expect(restored.added, hasLength(registeredCount + 1), reason: 'the replay registers only the unwritten tail');
      await expectFullBufferBytes(restored.added, packetCount);
    });
  }

  test('StorageSync: a device switch during persistence never issues DELETE on either connection', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final gate = Completer<void>();
    final entered = Completer<void>();
    final local = _FakeLocalSync()
      ..addGate = gate.future
      ..addEntered = entered;
    final wal = storageWal();
    final sync = storageSyncWith(local, card, wal);

    final future = sync.syncAll();
    await entered.future;
    sync.setDevice(BtDevice(id: 'devkit-2', name: 'Other', type: DeviceType.omi, rssi: -40));
    gate.complete();
    await future;

    expect(local.added, hasLength(1), reason: 'A-side audio persists independently of the device switch');
    expect(card.deletes, isEmpty, reason: 'the source connection must not delete after a device switch');
    expect(await sync.getMissingWals(), isEmpty, reason: 'the previous attachment no longer owns the inventory');
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: cancelling mid-file ends the sync without waiting for the transfer timeout', () async {
    // Only the first of four packets arrives before the user cancels.
    final card = _SubscribedStorageDevice(
      script: [
        _dataPacket([40]),
      ],
    );
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 4 * 440);
    final sync = storageSyncWith(local, card, wal);

    final syncing = sync.syncAll();
    await card.firstPacketHandled.future;
    sync.cancelSync();
    // The transfer timeout is 10 minutes; a cancel must not wait for it.
    await syncing.timeout(const Duration(seconds: 5));

    expect(sync.isSyncing, isFalse);
    expect(card.stops, greaterThan(0), reason: 'the device is told to stop sending');
    expect(local.added, hasLength(1), reason: 'audio already downloaded is kept on the phone');
    expect(card.deletes, isEmpty, reason: 'a cancelled file stays on the device');
    expect(wal.status, WalStatus.miss);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: a packet ending in an orphan trailing size byte still completes', () async {
    final audio = <int>[];
    for (var i = 0; i < 10; i++) {
      audio.add(40);
      audio.addAll(List<int>.filled(40, 0xAB));
    }
    audio.add(80); // orphan size byte at the boundary
    audio.addAll(List<int>.filled(440 - audio.length, 0));
    final ts = ByteData(4)..setUint32(0, 1700000000, Endian.big);
    final packet = [...ts.buffer.asUint8List(), ...audio];

    final card = _FakeStorageDevice(
      script: [
        packet,
        [100],
      ],
    );
    final local = _FakeLocalSync();
    final wal = storageWal();
    final sync = storageSyncWith(local, card, wal);

    await sync.syncAll();

    expect(local.added, hasLength(1));
    expect(local.added.first.totalFrames, 10);
    expect(card.deletes, [1]);
    await card.controller.close();
    await sync.stop();
  });

  test('StorageSync: a short transfer (end marker before all bytes) is not deleted or synced', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 2 * 440); // only half the bytes arrive
    final sync = storageSyncWith(local, card, wal);

    await expectLater(sync.syncAll(), throwsException);

    expect(card.deletes, isEmpty);
    expect(wal.status, isNot(WalStatus.synced));
    await card.controller.close();
    await sync.stop();
  });

  test('WalSyncs.syncWal transfers a listed multi-file recording and then deletes it on the device', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final local = _FakeLocalSync();
    final wal = storageWal();
    final later = storageWal(fileNum: 2, timerStart: 1700000600);
    final syncs = walSyncsWith(local, card, [wal, later]);

    await syncs.syncWal(wal: wal);

    expect(card.writes, [
      [1, 0x11, 0],
    ]);
    expect(local.added, hasLength(1));
    expect(wal.status, WalStatus.synced);
    expect(wal.isSyncing, isFalse);
    expect(card.deletes, [1]);

    // File 1 now holds the later recording, so clearing synced files must not delete it.
    expect(syncs.storage.owns(wal), isFalse);
    await syncs.storage.deleteAllSyncedWals();
    expect(card.deletes, [1]);
    expect(await syncs.storage.getMissingWals(), [later]);
    await card.controller.close();
    await syncs.storage.stop();
  });

  test('WalSyncs.syncWal fails an incomplete multi-file transfer and keeps the file on the device', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final local = _FakeLocalSync();
    final wal = storageWal(totalBytes: 2 * 440); // only half the bytes arrive
    final syncs = walSyncsWith(local, card, [wal]);

    await expectLater(syncs.syncWal(wal: wal), throwsException);

    expect(card.writes, hasLength(1));
    expect(card.deletes, isEmpty);
    expect(wal.status, WalStatus.miss);
    expect(wal.isSyncing, isFalse);
    await card.controller.close();
    await syncs.storage.stop();
  });

  test('WalSyncs.syncWal refuses a multi-file recording while a device drain is running', () async {
    final card = _FakeStorageDevice(
      script: [
        _dataPacket([40]),
        [100],
      ],
    );
    final gate = Completer<void>();
    final entered = Completer<void>();
    final local = _FakeLocalSync()
      ..addGate = gate.future
      ..addEntered = entered;
    final wal = storageWal();
    final syncs = walSyncsWith(local, card, [wal]);

    final drain = syncs.storage.syncAll();
    await entered.future;
    final refused = expectLater(syncs.syncWal(wal: wal), throwsException);
    gate.complete();
    await drain;
    await refused;

    expect(card.writes, hasLength(1), reason: 'the running drain keeps the only read');
    expect(wal.status, WalStatus.synced);
    expect(card.deletes, [1]);
    await card.controller.close();
    await syncs.storage.stop();
  });

  for (final raw in [1704067200, phoneSeconds + 86400, phoneSeconds + 86401, 1967677260, 0x7fffffff, 0, -1]) {
    test('Limitless clock $raw guards final batch filename and retains page ACK coordinates', () async {
      final card = _FakeLimitless(pages: [
        {
          'opus_frames': [
            [1, 2, 3]
          ],
          'timestamp_ms': raw * 1000,
          'max_index': 0
        },
        {
          'opus_frames': [
            [4, 5]
          ],
          'timestamp_ms': raw * 1000,
          'max_index': 1
        },
      ]);
      final local = _FakeLocalSync();
      final wal = Wal(
          timerStart: raw,
          codec: BleAudioCodec.opus,
          seconds: 2,
          status: WalStatus.miss,
          storage: WalStorage.flashPage,
          device: 'limitless-1',
          fileNum: 0,
          storageOffset: 0,
          storageTotalBytes: 1);
      final sync = FlashPageWalSyncImpl(_Listener(), clock: () => clockNow)
        ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
        ..testConnection = card
        ..testWals = [wal];
      sync.setLocalSync(local);
      addTearDown(sync.stop);
      await sync.syncWal(wal: wal);
      final persisted = local.added.single;
      final legacyFallback = deviceCaptureClockRepairOff && raw <= 0;
      final timed = legacyFallback || useDeviceCaptureTime(raw, phoneSeconds);
      final expected = legacyFallback ? phoneSeconds : (timed ? raw : phoneSeconds - 1);
      expect(persisted.timerStart, expected);
      expect(persisted.clockRun, timed ? isNull : isNotNull);
      expect(persisted.filePath, endsWith('_${expected * 1000}.bin'));
      if (!timed) expect(persisted.filePath, contains('_clke${persisted.clockRun}_'));
      expect(card.acks.last, 1);
      expect(wal.timerStart, raw);
    });
  }

  for (final mode in ['complete', 'partial', 'retry', 'replay']) {
    test('Limitless keeps the saved prefix and resumes from the first outstanding page ($mode)', () async {
      final complete = mode == 'complete';
      final card = _FakeLimitless(pages: [
        for (final index in [10, if (complete) 11, 12])
          {
            'max_index': index,
            'timestamp_ms': 1794740000000,
            'opus_frames': <List<int>>[
              if (index != 11) [index]
            ],
          },
      ]);
      final wal = Wal(
        timerStart: 1794740000,
        codec: BleAudioCodec.opus,
        seconds: 5,
        status: WalStatus.miss,
        storage: WalStorage.flashPage,
        device: 'limitless-1',
        fileNum: 0,
        storageOffset: 10,
        storageTotalBytes: 12,
      );
      final local = _FakeLocalSync();
      final sync = FlashPageWalSyncImpl(_Listener())
        ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
        ..testConnection = card
        ..testWals = [wal]
        ..setLocalSync(local);
      addTearDown(sync.stop);
      card.failAck = mode == 'retry';
      if (complete) {
        await sync.syncWal(wal: wal);
        expect(wal.status, WalStatus.synced);
        expect(card.acks.last, 12);
      } else {
        await expectLater(sync.syncWal(wal: wal), throwsException);
        expect(wal.status, WalStatus.miss);
        expect(wal.storageOffset, card.failAck ? 10 : 11);
        expect(card.acks, card.failAck ? isEmpty : isNotEmpty);
        expect(card.acks, everyElement(10));
        card.failAck = false;
        expect(local.added.single.totalFrames, 1);
        card.pages.addAll([
          for (final index in [if (mode != 'partial') 10, 11, 12])
            {
              'max_index': index,
              'timestamp_ms': 1794740000000,
              'opus_frames': <List<int>>[
                if (index != 11) [index]
              ],
            },
        ]);
        await sync.syncWal(wal: wal);
        expect(wal.status, WalStatus.synced);
        expect(card.acks.last, 12);
      }
      expect(local.added.last.totalFrames, mode == 'partial' ? 1 : 2);
    });
  }

  test('Limitless: a session gap ACKs only the saved batch max, never the pending page', () async {
    const ts1 = 1794740000000;
    const ts2 = ts1 + 200000; // >120s gap
    final card = _FakeLimitless(
      pages: [
        {
          'opus_frames': [
            [1, 2, 3],
          ],
          'timestamp_ms': ts1,
          'max_index': 0,
        },
        {
          'opus_frames': [
            [4, 5],
          ],
          'timestamp_ms': ts1,
          'max_index': 1,
        },
        {
          'opus_frames': [
            [6, 7],
          ],
          'timestamp_ms': ts2,
          'max_index': 2,
        },
        {
          'opus_frames': [
            [8],
          ],
          'timestamp_ms': ts2,
          'max_index': 2,
        },
      ],
    );
    final local = _FakeLocalSync();
    final wal = Wal(
      timerStart: ts1 ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: 5,
      status: WalStatus.miss,
      storage: WalStorage.flashPage,
      device: 'limitless-1',
      fileNum: 0,
      storageOffset: 0,
      storageTotalBytes: 2, // endPage = 2
    );
    final sync = FlashPageWalSyncImpl(_Listener())
      ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
      ..testConnection = card
      ..testWals = [wal];
    sync.setLocalSync(local);

    await sync.syncWal(wal: wal);

    expect(wal.status, WalStatus.synced);
    expect(card.acks.first, 1);
    expect(card.acks.last, 2);
    await sync.stop();
  });

  test('Limitless: a failed durable save fails the transfer — no ACK, wal stays miss', () async {
    const ts1 = 1700000000000;
    final card = _FakeLimitless(
      pages: [
        {
          'opus_frames': [
            [1, 2, 3],
          ],
          'timestamp_ms': ts1,
          'max_index': 0,
        },
      ],
    );
    final local = _FakeLocalSync(failOnChunk: 1);
    final wal = Wal(
      timerStart: ts1 ~/ 1000,
      codec: BleAudioCodec.opus,
      seconds: 5,
      status: WalStatus.miss,
      storage: WalStorage.flashPage,
      device: 'limitless-1',
      fileNum: 0,
      storageOffset: 0,
      storageTotalBytes: 0,
    );
    final sync = FlashPageWalSyncImpl(_Listener())
      ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
      ..testConnection = card
      ..testWals = [wal];
    sync.setLocalSync(local);

    // Transfer to Phone shows "Transfer complete" whenever syncWal returns normally.
    await expectLater(sync.syncWal(wal: wal), throwsException);

    expect(card.acks, isEmpty);
    expect(wal.status, isNot(WalStatus.synced));
    expect(wal.isSyncing, isFalse);
    await sync.stop();
  });

  test('Limitless: a cancelled transfer returns quietly and keeps the wal pending', () async {
    final card = _FakeLimitless(pages: const []);
    final wal = Wal(
      timerStart: 1700000000,
      codec: BleAudioCodec.opus,
      seconds: 5,
      status: WalStatus.miss,
      storage: WalStorage.flashPage,
      device: 'limitless-1',
      fileNum: 0,
      storageOffset: 0,
      storageTotalBytes: 2,
    );
    final sync = FlashPageWalSyncImpl(_Listener())
      ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
      ..testConnection = card
      ..testWals = [wal];
    sync.setLocalSync(_FakeLocalSync());

    final transfer = sync.syncWal(wal: wal);
    sync.cancelSync();

    expect(await transfer, isNull, reason: 'the page already reported the cancel');
    expect(wal.status, WalStatus.miss);
    expect(wal.isSyncing, isFalse);
    expect(card.realTimeMode, isTrue);
    await sync.stop();
  });

  test('Limitless: Transfer to Phone moves a recording opened before the pendant was listed again', () async {
    const ts1 = 1700000000000;
    Wal pendantWal() => Wal(
          timerStart: ts1 ~/ 1000,
          codec: BleAudioCodec.opus,
          seconds: 5,
          status: WalStatus.miss,
          storage: WalStorage.flashPage,
          device: 'limitless-1',
          fileNum: 0,
          storageOffset: 0,
          storageTotalBytes: 0,
        );
    final card = _FakeLimitless(
      pages: [
        {
          'opus_frames': [
            [1, 2, 3],
          ],
          'timestamp_ms': ts1,
          'max_index': 0,
        },
      ],
    );
    // The recording page keeps the Wal it was opened with. Every discovery wake
    // and sync pass relists the pendant as a new Wal with the same id.
    final opened = pendantWal();
    final listed = pendantWal();
    final sync = FlashPageWalSyncImpl(_Listener())
      ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
      ..testConnection = card
      ..testWals = [listed];
    sync.setLocalSync(_FakeLocalSync());

    await sync.syncWal(wal: opened);

    expect(listed.status, WalStatus.synced, reason: 'the sync pages read the listed entry');
    expect(listed.isSyncing, isFalse);
    expect(card.acks.last, 0, reason: 'the pendant frees the transferred pages');
    await sync.stop();
  });

  test('Limitless: Transfer to Phone fails for a recording that is no longer listed', () async {
    final card = _FakeLimitless(pages: const []);
    Wal pendantWal(int timerStart) => Wal(
          timerStart: timerStart,
          codec: BleAudioCodec.opus,
          seconds: 5,
          status: WalStatus.miss,
          storage: WalStorage.flashPage,
          device: 'limitless-1',
          fileNum: 0,
          storageOffset: 0,
          storageTotalBytes: 2,
        );
    final listed = pendantWal(1700000100);
    final sync = FlashPageWalSyncImpl(_Listener())
      ..testDevice = BtDevice(id: 'limitless-1', name: 'Limitless', type: DeviceType.limitless, rssi: -40)
      ..testConnection = card
      ..testWals = [listed];
    sync.setLocalSync(_FakeLocalSync());

    await expectLater(sync.syncWal(wal: pendantWal(1700000000)), throwsException);

    expect(card.batchMode, isFalse, reason: 'the pendant is never asked for audio');
    expect(listed.isSyncing, isFalse);
    await sync.stop();
  });
}
