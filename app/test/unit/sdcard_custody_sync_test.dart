import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/sdcard_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _FakeLocalSync implements LocalWalSync {
  _FakeLocalSync();

  bool admit = true;
  int? failOnChunk;
  final added = <Wal>[];
  int admissionCalls = 0;
  int admissionCallOrder = -1;
  int releasedBytes = 0;

  static int eventSeq = 0;
  static int nextEvent() => ++eventSeq;

  @override
  int get sessionGeneration => 1;

  @override
  Future<void> addExternalWal(Wal wal, {required int admittedGeneration}) async {
    if (failOnChunk == added.length + 1) throw const FileSystemException('index write failed');
    added.add(wal);
  }

  @override
  Future<bool> ensureStorageAdmission({required int bytes, required int admittedGeneration}) async {
    admissionCalls++;
    if (admissionCallOrder < 0) admissionCallOrder = nextEvent();
    return admit;
  }

  @override
  Future<bool> hasDurableWal(Wal wal, {required int admittedGeneration}) async => added.contains(wal);

  @override
  void releaseStorageAdmission(int bytes) {
    releasedBytes += bytes;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _FakeSdCard implements DeviceConnection {
  _FakeSdCard({required this.packets, this.clearAccepted = true, this.onCancel, this.onRead, this.listStorage});

  final List<List<int>> packets;
  final bool clearAccepted;
  final Future<void> Function()? onCancel;
  final void Function()? onRead;
  final Future<List<int>> Function()? listStorage;
  final writes = <List<int>>[];
  void Function(List<int>)? _onBytes;
  int firstWriteEvent = -1;

  @override
  int get connectionEpoch => 0;

  bool get cleared => writes.any((write) => write[1] == 1 && _clearOk);

  bool _clearOk = false;

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    _onBytes = onStorageBytesReceived;
    return onCancel == null
        ? null
        : StreamController<List<int>>(onCancel: onCancel).stream.listen(onStorageBytesReceived);
  }

  @override
  Future<bool> writeToStorage(int numFile, int command, int offset) async {
    if (firstWriteEvent < 0) firstWriteEvent = _FakeLocalSync.nextEvent();
    writes.add([numFile, command, offset]);
    if (command == 0) {
      scheduleMicrotask(() {
        onRead?.call();
        for (final (i, p) in packets.indexed) {
          _onBytes!(switch (p.length) {
            83 => [i & 0xff, i >> 8, ...p.skip(2)],
            // Real audio never repeats a whole block; the last byte is padding here.
            440 => [...p.take(439), i],
            _ => p,
          });
        }
      });
    }
    if (command == 1) {
      _clearOk = clearAccepted;
      if (clearAccepted) scheduleMicrotask(() => _onBytes!([200]));
      return clearAccepted;
    }
    return true;
  }

  @override
  Future<List<int>> getStorageList() async => await listStorage?.call() ?? [_cardBytes];

  int get _cardBytes => packets.fold(0, (sum, packet) => sum + switch (packet.length) { 83 => 80, 440 => 440, _ => 0 });

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<int> _legacyPacket(int frameLen) {
  return List<int>.filled(83, 0)..[3] = frameLen;
}

List<int> _packed440(List<int> frameSizes, {int? trailingSizeByte, int? markerEpoch, int markerAt = -1}) {
  final buf = <int>[];
  int i = 0;
  for (final size in frameSizes) {
    if (i == markerAt && markerEpoch != null) {
      buf.add(0xFF);
      buf.add(markerEpoch & 0xFF);
      buf.add((markerEpoch >> 8) & 0xFF);
      buf.add((markerEpoch >> 16) & 0xFF);
      buf.add((markerEpoch >> 24) & 0xFF);
    }
    buf.add(size);
    buf.addAll(List<int>.filled(size, 0xAB));
    i++;
  }
  if (trailingSizeByte != null) buf.add(trailingSizeByte);
  return List<int>.from(buf)..addAll(List<int>.filled(440 - buf.length, 0));
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;

  setUp(() async {
    _FakeLocalSync.eventSeq = 0;
    tempDir = await Directory.systemTemp.createTemp('sdcard_custody_test_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall methodCall) async {
        if (methodCall.method == 'getApplicationDocumentsDirectory') return tempDir.path;
        return null;
      },
    );
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Wal makeWal({required int totalBytes, int seconds = 5}) => Wal(
        timerStart: 1000,
        codec: BleAudioCodec.opus,
        seconds: seconds,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: 'devkit-1',
        fileNum: 1,
        storageOffset: 0,
        storageTotalBytes: totalBytes,
      );

  SDCardWalSyncImpl syncWith(_FakeLocalSync local, _FakeSdCard card, Wal wal, {String firmware = '3.0.10'}) {
    final sync = SDCardWalSyncImpl(_Listener())
      ..testDevice = BtDevice(
        id: 'devkit-1',
        name: 'Omi DevKit',
        type: DeviceType.omi,
        rssi: -40,
        firmwareRevision: firmware,
      )
      ..testConnection = card
      ..testWals = [wal];
    sync.setLocalSync(local);
    return sync;
  }

  for (final firmware in ['3.0.10', '3.0.16']) {
    for (final ack in [
      [1, 6],
      [3],
      [6]
    ]) {
      test('$firmware rejection $ack fails immediately and waits for an explicit retry or reconnect', () async {
        final wal = makeWal(totalBytes: 80);
        final local = _FakeLocalSync();
        final card = _FakeSdCard(packets: [ack]);
        final sync = syncWith(local, card, wal, firmware: firmware);
        final rejected = throwsA(isA<StateError>().having(
          (e) => e.message,
          'reason',
          contains('SD read rejected by device: status=0x'),
        ));

        await expectLater(sync.syncWal(wal: wal).timeout(const Duration(seconds: 5)), rejected);
        expect(wal.status, WalStatus.miss);
        expect(wal.isSyncing, isFalse);
        expect(sync.isSyncing, isFalse);
        expect(local.added, isEmpty);
        expect(card.cleared, isFalse);
        expect(card.writes, [
          [1, 0, 0]
        ]);

        await expectLater(sync.syncAll().timeout(const Duration(seconds: 5)), rejected);
        await expectLater(sync.syncWal(wal: wal).timeout(const Duration(seconds: 5)), rejected);
        expect(card.writes, hasLength(1), reason: 'automatic retry sends no new command');

        sync.prepareManualRetry();
        await expectLater(sync.syncAll().timeout(const Duration(seconds: 5)), rejected);
        expect(card.writes, hasLength(2), reason: 'manual retry sends a fresh read');
        expect(wal.status, WalStatus.miss);
        expect(card.cleared, isFalse);

        sync.setDevice(null);
        sync.testDevice = BtDevice(
          id: 'devkit-1',
          name: 'Omi',
          type: DeviceType.omi,
          rssi: -40,
          firmwareRevision: firmware,
        );
        sync.testWals = [wal];
        await expectLater(sync.syncWal(wal: wal).timeout(const Duration(seconds: 5)), rejected);
        expect(card.writes, hasLength(3), reason: 'disconnect clears the rejection latch');
      });
    }
  }

  for (final firmware in ['3.0.10', '3.0.16']) {
    for (final ack in [
      [1, 6],
      [6]
    ]) {
      test('$firmware rejection $ack survives disconnect during stream cancellation', () async {
        final cancelling = Completer<void>();
        final cancelled = Completer<void>();
        final wal = makeWal(totalBytes: 80);
        final local = _FakeLocalSync();
        late final _FakeSdCard card;
        card = _FakeSdCard(
            packets: [ack],
            onCancel: () {
              if (card.writes.isEmpty) return Future.value();
              cancelling.complete();
              return cancelled.future;
            });
        final sync = syncWith(local, card, wal, firmware: firmware);
        final result = expectLater(
          sync.syncWal(wal: wal).timeout(const Duration(seconds: 5)),
          throwsA(isA<StateError>().having((e) => e.message, 'reason', contains('status=0x06'))),
        );

        await cancelling.future.timeout(const Duration(seconds: 5));
        sync.setDevice(null);
        cancelled.complete();
        await result;

        expect(wal.status, WalStatus.miss);
        expect(wal.isSyncing, isFalse);
        expect(sync.isSyncing, isFalse);
        expect(local.added, isEmpty);
        expect(
            card.writes,
            [
              [1, 0, 0]
            ],
            reason: 'never clear a rejected recording');
      });
    }

    test('$firmware accepts a zero ACK and still completes a normal legacy read', () async {
      final wal = makeWal(totalBytes: 80, seconds: 1);
      final local = _FakeLocalSync();
      final card = _FakeSdCard(packets: [
        [1, 0],
        _legacyPacket(10),
        [100]
      ]);
      final sync = syncWith(local, card, wal, firmware: firmware);
      await sync.syncWal(wal: wal);
      expect(wal.status, WalStatus.synced);
      expect(local.added, hasLength(1));
      expect(card.cleared, isTrue);
    });
  }

  for (final firmware in ['3.0.17', '3.0.18', '3.0.19', '3.0.20', 'Unknown', '3.0.bad']) {
    test('$firmware cannot list, read or delete from the legacy SD reader', () async {
      final wal = makeWal(totalBytes: 80);
      final card = _FakeSdCard(packets: []);
      final sync = syncWith(_FakeLocalSync(), card, wal, firmware: firmware);
      await sync.start();
      expect(await sync.getMissingWals(), isEmpty);
      await expectLater(sync.syncWal(wal: wal), throwsStateError);
      await sync.deleteWal(wal);
      expect(card.writes, isEmpty);
    });
  }

  test('a pending attachment listing settles before inventory is read', () async {
    final response = Completer<List<int>>();
    final card = _FakeSdCard(packets: [], listStorage: () => response.future);
    final sync = SDCardWalSyncImpl(_Listener())..testConnection = card;
    sync.setDevice(BtDevice(
      id: 'devkit-1',
      name: 'Omi',
      type: DeviceType.omi,
      rssi: -40,
      firmwareRevision: '3.0.16',
    ));
    var settled = false;
    final inventory = sync.getMissingWals().then((wals) {
      settled = true;
      return wals;
    });
    await pumpEventQueue();
    expect(settled, isFalse);
    response.complete([0]);
    expect(await inventory, isEmpty);
  });

  test('switching firmware during a legacy read keeps the pendant audio and hides old inventory', () async {
    final wal = makeWal(totalBytes: 80);
    final local = _FakeLocalSync();
    late final SDCardWalSyncImpl sync;
    final card = _FakeSdCard(
      packets: [
        _legacyPacket(10),
        [100]
      ],
      onRead: () => sync.setDevice(BtDevice(
        id: wal.device,
        name: 'Omi',
        type: DeviceType.omi,
        rssi: -40,
        firmwareRevision: '3.0.18',
      )),
    );
    sync = syncWith(local, card, wal);

    await expectLater(sync.syncAll(), throwsStateError);
    expect(wal.status, WalStatus.miss);
    expect(local.added, isEmpty);
    expect(card.writes, [
      [1, 0, 0]
    ]);
    expect(await sync.getMissingWals(), isEmpty);
  });

  test('explicit retry transfers and clears audio when the device accepts the fresh read', () async {
    final wal = makeWal(totalBytes: 80);
    final local = _FakeLocalSync();
    final card = _FakeSdCard(packets: [
      [6]
    ]);
    final sync = syncWith(local, card, wal);

    await expectLater(sync.syncAll(), throwsStateError);
    expect(sync.hasReadRejection, isTrue);
    expect(card.cleared, isFalse);

    card.packets
      ..clear()
      ..addAll([
        _legacyPacket(10),
        [100]
      ]);
    sync.prepareManualRetry();
    await sync.syncAll();
    expect(sync.hasReadRejection, isFalse);
    expect(card.writes, [
      [1, 0, 0],
      [1, 0, 0],
      [1, 1, 0]
    ]);
    expect(wal.status, WalStatus.synced);
    expect(local.added, hasLength(1));
  });

  test('admission is consulted before any chunk file is written; refusal writes nothing and keeps the card', () async {
    const packets = 5; // 5 * 80 bytes of legacy packets
    final wal = makeWal(totalBytes: packets * 80, seconds: 1);
    final local = _FakeLocalSync()..admit = false;
    final card = _FakeSdCard(
      packets: [
        for (var i = 0; i < packets; i++) _legacyPacket(10),
        [100],
      ],
    );
    final sync = syncWith(local, card, wal);

    await expectLater(sync.syncWal(wal: wal), throwsA(anything));

    expect(local.admissionCalls, greaterThan(0));
    expect(local.added, isEmpty);
    expect(tempDir.listSync().whereType<File>(), isEmpty);
    expect(card.cleared, isFalse);
    expect(wal.status, isNot(WalStatus.synced));
  });

  test('a rejected CLEAR keeps the wal as miss and reports failure', () async {
    const packets = 3;
    final wal = makeWal(totalBytes: packets * 80, seconds: 1);
    final local = _FakeLocalSync();
    final card = _FakeSdCard(
      packets: [
        for (var i = 0; i < packets; i++) _legacyPacket(10),
        [100],
      ],
      clearAccepted: false,
    );
    final sync = syncWith(local, card, wal);

    await expectLater(sync.syncWal(wal: wal), throwsA(anything));

    expect(local.added, isNotEmpty);
    expect(wal.status, isNot(WalStatus.synced));
  });

  test('packed packets ending in an orphan trailing size byte still complete cleanly', () async {
    const frameLen = 40; // [1 + 40] * 10 = 410 bytes, +1 trailing size byte
    final packet = _packed440(List.filled(10, frameLen), trailingSizeByte: 80);
    final wal = makeWal(totalBytes: 440, seconds: 1);
    final local = _FakeLocalSync();
    final card = _FakeSdCard(
      packets: [
        packet,
        [100],
      ],
    );
    final sync = syncWith(local, card, wal);

    await sync.syncWal(wal: wal);

    expect(local.added, hasLength(1));
    expect(local.added.first.totalFrames, 10);
    expect(card.cleared, isTrue);
    expect(wal.status, WalStatus.synced);
  });

  test('a failed chunk keeps the restart cursor at the original offset and the card intact', () async {
    const frameLen = 40;
    const epochMarker = 1767225600; // 2026-01-02T00:00:00Z — inside the plausibility window
    final wal = makeWal(totalBytes: 3 * 440, seconds: 1);
    final local = _FakeLocalSync()..failOnChunk = 2;
    final card = _FakeSdCard(
      packets: [
        _packed440(List.filled(2, frameLen)),
        _packed440(List.filled(2, frameLen)),
        _packed440(List.filled(3, frameLen), markerEpoch: epochMarker, markerAt: 0),
        [100],
      ],
    );
    final sync = syncWith(local, card, wal, firmware: '3.0.16');

    await expectLater(sync.syncWal(wal: wal), throwsA(anything));

    expect(local.added, hasLength(1), reason: 'the first chunk was durable before the failure');
    expect(wal.storageOffset, 0, reason: 'partial progress must never become the restart cursor');
    expect(card.cleared, isFalse);
    expect(wal.status, isNot(WalStatus.synced));
  });

  test('a short transfer that ends before the expected offset is not cleared', () async {
    final wal = makeWal(totalBytes: 3 * 80, seconds: 1);
    final local = _FakeLocalSync();
    final card = _FakeSdCard(
      packets: [
        _legacyPacket(10),
        [100],
      ],
    );
    final sync = syncWith(local, card, wal);

    await expectLater(sync.syncWal(wal: wal), throwsA(anything));

    expect(card.cleared, isFalse);
    expect(wal.status, isNot(WalStatus.synced));
  });

  test('marker path: timestamp marker splits chunks and applies its epoch to the next segment', () async {
    const frameLen = 40;
    const epochMarker = 1767225600; // 2026-01-02T00:00:00Z — inside the plausibility window
    final packets = <List<int>>[
      _packed440(List.filled(2, frameLen)),
      _packed440(List.filled(2, frameLen)),
      _packed440(List.filled(3, frameLen), markerEpoch: epochMarker, markerAt: 0),
      [100],
    ];
    final wal = makeWal(totalBytes: 3 * 440, seconds: 1);
    wal.timerStart = 1111;
    final local = _FakeLocalSync();
    final card = _FakeSdCard(packets: packets);
    final sync = syncWith(local, card, wal, firmware: '3.0.16');

    await sync.syncWal(wal: wal);

    expect(local.added, hasLength(2));
    expect(local.added[0].totalFrames, 4);
    expect(local.added[0].timerStart, 1111);
    expect(local.added[1].totalFrames, 3);
    expect(local.added[1].timerStart, epochMarker);
    expect(card.cleared, isTrue);
    expect(wal.status, WalStatus.synced);
  });

  test('marker path: a years-in-the-future marker is ignored and the recording is not split', () async {
    const frameLen = 40;
    const bogusFutureEpoch = 2051222400; // 2035-01-01 — audio bytes, not a clock
    final packets = <List<int>>[
      _packed440(List.filled(2, frameLen)),
      _packed440(List.filled(2, frameLen)),
      _packed440(List.filled(3, frameLen), markerEpoch: bogusFutureEpoch, markerAt: 0),
      [100],
    ];
    final wal = makeWal(totalBytes: 3 * 440, seconds: 1);
    wal.timerStart = 1111;
    final local = _FakeLocalSync();
    final card = _FakeSdCard(packets: packets);
    final sync = syncWith(local, card, wal, firmware: '3.0.16');

    await sync.syncWal(wal: wal);

    expect(local.added, hasLength(1), reason: 'a garbage marker must not split the recording');
    expect(local.added.first.totalFrames, 7);
    expect(local.added.first.timerStart, 1111, reason: 'the estimated clock stays');
    expect(card.cleared, isTrue);
    expect(wal.status, WalStatus.synced);
  });

  test('marker path: a pre-2024 marker is ignored and the recording is not split', () async {
    const frameLen = 40;
    const bogusPastEpoch = 1700000000; // 2023-11-14 — before the plausibility floor
    final packets = <List<int>>[
      _packed440(List.filled(2, frameLen)),
      _packed440(List.filled(2, frameLen)),
      _packed440(List.filled(3, frameLen), markerEpoch: bogusPastEpoch, markerAt: 0),
      [100],
    ];
    final wal = makeWal(totalBytes: 3 * 440, seconds: 1);
    wal.timerStart = 1111;
    final local = _FakeLocalSync();
    final card = _FakeSdCard(packets: packets);
    final sync = syncWith(local, card, wal, firmware: '3.0.16');

    await sync.syncWal(wal: wal);

    expect(local.added, hasLength(1), reason: 'a garbage past marker must not split the recording either');
    expect(local.added.first.totalFrames, 7);
    expect(local.added.first.timerStart, 1111);
    expect(card.cleared, isTrue);
    expect(wal.status, WalStatus.synced);
  });

  test('markerEpochPlausible accepts the floor and rejects garbage on both sides', () {
    final now = DateTime.utc(2026, 10, 27);
    expect(SDCardWalSyncImpl.markerEpochPlausible(1704067200, now: now), isTrue, reason: '2024-01-01 is the floor');
    expect(SDCardWalSyncImpl.markerEpochPlausible(1704067199, now: now), isFalse);
    expect(SDCardWalSyncImpl.markerEpochPlausible(0, now: now), isFalse);
    expect(SDCardWalSyncImpl.markerEpochPlausible(-1, now: now), isFalse);
    // now + 1 day is the ceiling; beyond it a value cannot be a real clock.
    final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
    expect(SDCardWalSyncImpl.markerEpochPlausible(nowSeconds + 24 * 60 * 60, now: now), isTrue);
    expect(SDCardWalSyncImpl.markerEpochPlausible(nowSeconds + 24 * 60 * 60 + 1, now: now), isFalse);
    expect(SDCardWalSyncImpl.markerEpochPlausible(2051222400, now: now), isFalse, reason: '2035 is not a clock');
  });

  test('a recording opened before a reconnect still transfers the relisted recording', () async {
    const packets = 3;
    final opened = makeWal(totalBytes: packets * 80, seconds: 1);
    final local = _FakeLocalSync();
    final card = _FakeSdCard(
      packets: [
        for (var i = 0; i < packets; i++) _legacyPacket(10),
        [100],
      ],
    );
    final sync = syncWith(local, card, opened);
    // The reconnect's setDevice() lists the same recording again as a new Wal.
    final relisted = makeWal(totalBytes: packets * 80, seconds: 1);
    sync.testWals = [relisted];

    await sync.syncWal(wal: opened);

    expect(local.added, hasLength(1));
    expect(card.cleared, isTrue);
    expect(relisted.status, WalStatus.synced);
    expect(relisted.isSyncing, isFalse);
  });

  test('a recording the sync does not list fails the transfer and leaves the card untouched', () async {
    final listed = makeWal(totalBytes: 3 * 80, seconds: 1);
    final local = _FakeLocalSync();
    final card = _FakeSdCard(
      packets: [
        _legacyPacket(10),
        [100],
      ],
    );
    final sync = syncWith(local, card, listed);
    final unlisted = makeWal(totalBytes: 3 * 80, seconds: 1)..timerStart = 2000;
    // The phone copy of the listed recording shares its id.
    final phoneCopy = makeWal(totalBytes: 3 * 80, seconds: 1)..storage = WalStorage.disk;

    await expectLater(sync.syncWal(wal: unlisted), throwsA(isA<Exception>()));
    await expectLater(sync.syncWal(wal: phoneCopy), throwsA(isA<Exception>()));

    expect(card.writes, isEmpty);
    expect(local.added, isEmpty);
    expect(listed.status, WalStatus.miss);
  });
}
