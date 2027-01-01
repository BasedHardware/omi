// Wave 6B: during an active ring drain every credited range, live proof and
// post-ACK drop used to re-encode and fsync the whole checkpoint. Non-terminal
// progress now coalesces; every ADVANCE, invalidation and session boundary
// still writes durably first.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';

const _ringId = 0x1122334455667788;

RingInfo _ringInfo({int ringId = _ringId, int readSeq = 0, int writeSeq = 100000}) => RingInfo(
      readSeq: readSeq,
      writeSeq: writeSeq,
      capacityPackets: 1 << 20,
      droppedPackets: 0,
      packetSize: 444,
      advertisedCaps: 0x0F,
      contractVersion: 1,
      ringId: ringId,
      infoBytes: 41,
    );

class _CountingStore extends PendantCustodyStore {
  _CountingStore(Directory dir) : super(directoryProvider: () async => dir);
  int saves = 0;
  int receipts = 0;

  @override
  Future<void> saveJson(String deviceId, Map<String, dynamic> payload) {
    saves++;
    return super.saveJson(deviceId, payload);
  }

  @override
  Future<List<RingRangeProof>> updateDownloadedRanges(String deviceId, int ringId,
      [void Function(List<RingRangeProof>)? update]) {
    if (update != null) receipts++;
    return super.updateDownloadedRanges(deviceId, ringId, update);
  }
}

void main() {
  late Directory tmp;
  late _CountingStore store;
  final custodies = <PendantRingCustody>[];

  PendantRingCustody make({Duration interval = const Duration(hours: 1)}) {
    final c = PendantRingCustody(store: store, walValidator: (_) async => true, deferredPersistInterval: interval);
    custodies.add(c);
    return c;
  }

  setUp(() async {
    tmp = await Directory.systemTemp.createTemp('custody_coalesce_test');
    store = _CountingStore(tmp);
  });

  tearDown(() async {
    for (final c in custodies) {
      await c.flush();
    }
    custodies.clear();
    if (await tmp.exists()) await tmp.delete(recursive: true);
  });

  Map<String, dynamic> onDisk() =>
      jsonDecode(File('${tmp.path}/custody_omi-1.json').readAsStringSync()) as Map<String, dynamic>;

  CustodyWalRef ref(int i) => CustodyWalRef(fileName: 'chunk_$i.bin', bytes: 100, frames: 60);

  Future<void> credit(PendantRingCustody c, int i) =>
      c.recordDurableRingRange('omi-1', 1, _ringId, i * 10, (i + 1) * 10, [ref(i)]);

  test('a burst of credited ranges collapses into one checkpoint write', () async {
    final c = make();
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    final before = store.saves, receiptsBefore = store.receipts;

    for (var i = 0; i < 50; i++) {
      await credit(c, i);
    }
    expect(store.saves, before, reason: 'non-terminal progress waits for the interval or a boundary');
    expect(c.hasDeferredCheckpoint, isTrue);
    if (ringDrainRecoveryEnabled) {
      expect(store.receipts - receiptsBefore, 50, reason: 'every download receipt stays an immediate atomic write');
    }

    await c.flush();
    expect(store.saves, before + 1);
    expect((onDisk()['ring_ranges'] as List).length, 50, reason: 'latest wins: one write carries every range');
    expect(c.hasDeferredCheckpoint, isFalse);
  });

  test('deferred progress reaches disk within the bounded interval', () async {
    const interval = Duration(milliseconds: 20);
    const tick = Duration(milliseconds: 1);
    final c = make(interval: interval);
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    final before = store.saves;

    final time = FakeAsync();
    // Control timers during credits while letting receipt I/O and its futures run normally.
    await runZoned(() async {
      await credit(c, 0);
      time.elapse(tick);
      for (var i = 1; i < 10; i++) {
        await credit(c, i);
      }
    }, zoneSpecification: ZoneSpecification(createTimer: (_, __, zone, duration, callback) {
      return time.run((_) => Timer(duration, () => zone.run(callback)));
    }));

    time.elapse(interval - time.elapsed - tick);
    await c.pendingCheckpointWritesForTesting;
    expect(store.saves, before);
    expect(c.hasDeferredCheckpoint, isTrue);
    expect(onDisk()['ring_ranges'], isEmpty);
    if (ringDrainRecoveryEnabled) {
      final receipts = await store.updateDownloadedRanges('omi-1', _ringId);
      expect(receipts, hasLength(10));
    }

    time.elapse(tick);
    expect(c.hasDeferredCheckpoint, isFalse);
    await c.pendingCheckpointWritesForTesting;
    expect(store.saves, before + 1);
    expect((onDisk()['ring_ranges'] as List).length, 10);
  });

  test('an advance target is never returned before its proof is durable', () async {
    final c = make();
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    for (var i = 0; i < 5; i++) {
      await credit(c, i);
    }
    final target = await c.validatedAdvanceTarget('omi-1', 1, _ringId);
    expect(target, isNotNull);
    // Read synchronously: the write completed before the target was returned.
    final ranges = onDisk()['ring_ranges'] as List;
    expect(ranges.map((r) => r['end_seq']), contains(50));
    expect(c.hasDeferredCheckpoint, isFalse);
  });

  test('disconnect writes deferred progress at once', () async {
    final c = make();
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    await credit(c, 0);
    c.endConnection('omi-1', 1);
    await store.flush();
    expect((onDisk()['ring_ranges'] as List).length, 1);
  });

  test('flushDeferred (app pause) writes deferred progress at once', () async {
    final c = make();
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    await credit(c, 0);
    await c.flushDeferred();
    expect((onDisk()['ring_ranges'] as List).length, 1);
    expect(c.hasDeferredCheckpoint, isFalse);
  });

  test('a stale deferred snapshot never overwrites a reincarnated checkpoint', () async {
    final c = make(interval: const Duration(milliseconds: 20));
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    await credit(c, 0);
    c.noteInfo('omi-1', 1, _ringInfo(ringId: 0x99));
    await Future<void>.delayed(const Duration(milliseconds: 100));
    await c.flush();
    expect(onDisk()['ring_id'], 0x99);
    expect(onDisk()['ring_ranges'], isEmpty);
  });

  test('a stale deferred snapshot never overwrites a mismatch invalidation', () async {
    final c = make(interval: const Duration(milliseconds: 20));
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    await credit(c, 0);
    c.noteMismatch('omi-1', 1);
    await Future<void>.delayed(const Duration(milliseconds: 100));
    await c.flush();
    expect(onDisk()['ring_ranges'], isEmpty);
    expect(onDisk()['durable_seq'], 0);
  });

  test('a reconnect loads the deferred progress of the session it replaces', () async {
    final c = make();
    await c.beginConnection('omi-1', 1, _ringInfo());
    await c.flush();
    await credit(c, 0);
    // A new epoch without an explicit disconnect.
    await c.beginConnection('omi-1', 2, _ringInfo());
    await c.flush();
    final restored = make();
    await restored.beginConnection('omi-1', 3, _ringInfo());
    expect(restored.diagnosticsByDevice['omi-1']!['durable_frontier'], greaterThanOrEqualTo(10));
  });
}
