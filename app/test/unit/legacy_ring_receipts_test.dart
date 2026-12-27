// Content-fingerprinted dedup receipts for CV1 3.0.20/3.0.21 ring reads: a
// record the phone already stored is skipped only while the WAL that holds it
// validates, and a reset ring is detected by content.
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/experiments/legacy_ring_fix_gates.dart';
import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/wals/legacy_ring_receipts.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/wal.dart';

import '../support/legacy_ring_model.dart';

/// The raw 444-byte record the pendant sends for [seq] (no opcode byte).
List<int> _raw(int seq, {int? timestamp}) => legacyTestRecord(seq, timestamp: timestamp).sublist(1);

RingInfo _info(int readSeq, int writeSeq) => RingInfo(
    readSeq: readSeq, writeSeq: writeSeq, capacityPackets: 1 << 20, droppedPackets: 0, packetSize: 444, infoBytes: 31);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  late LegacyRingFakeLocalSync local;
  var revision = 0;
  var uid = 'owner-1';
  var now = DateTime.utc(2026, 12, 9, 12);

  LegacyRingReceipts store({int Function()? indexRevision}) => LegacyRingReceipts(
        loadIndex: () async => (revision: revision, index: CustodyIndex(List.of(local.added))),
        indexRevision: indexRevision ?? () => revision,
        uid: () => uid,
        clock: () => now,
      );

  /// A durable, indexed WAL holding [start, end) with a receipt for it.
  Future<Wal> seedWal(int start, int end, {String? owner}) async {
    final data = Uint8List.fromList([for (var s = start; s < end; s++) ...List.filled(400, s & 0xFF)]);
    final name = 'seed_${start}_$end.bin';
    await File('${tempDir.path}/$name').writeAsBytes(data, flush: true);
    final wal = Wal(
        timerStart: 1000 + start,
        codec: BleAudioCodec.opus,
        seconds: end - start,
        filePath: name,
        storage: WalStorage.disk,
        status: WalStatus.miss,
        device: 'cv1',
        totalFrames: (end - start) * legacyTestFramesPerRecord,
        ownerUid: owner ?? 'owner-1',
        fileSha256: sha256.convert(data).toString());
    local.added.add(wal);
    return wal;
  }

  Future<void> receiptFor(LegacyRingReceipts receipts, Wal wal, int start, int end, {int Function(int)? timestamp}) =>
      receipts.add(
          wal: wal,
          fileName: wal.filePath!,
          bytes: File('${tempDir.path}/${wal.filePath}').lengthSync(),
          startSeq: start,
          fps: [
            for (var s = start; s < end; s++) LegacyRingReceipts.fingerprint(_raw(s, timestamp: timestamp?.call(s)))
          ]);

  setUp(() async {
    tempDir = await Directory.systemTemp.createTemp('legacy_ring_receipts_test_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall methodCall) async => methodCall.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    SharedPreferences.setMockInitialValues({'uid': 'owner-1'});
    await SharedPreferencesUtil.init();
    LegacyRingFixGates.readFlag = (_) => false;
    local = LegacyRingFakeLocalSync();
    revision = 0;
    uid = 'owner-1';
    now = DateTime.utc(2026, 12, 9, 12);
  });

  tearDown(() {
    LegacyRingFixGates.readFlag = null;
    LegacyRingReceipts.testFactory = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  group('LegacyRingReceipts', () {
    test('truncated receipts are quarantined before rebuilding with no skip authority', () async {
      final dir = await Directory('${tempDir.path}/pendant_ring_custody').create();
      final file = File('${dir.path}/legacy_receipts_cv1.json');
      const torn = '{"version":1,"device":"cv1","owner":"owner-1","receipts":[';
      await file.writeAsString(torn);
      final receipts = store();
      await receipts.open('cv1');
      expect(receipts.receipts, isEmpty);
      expect(jsonDecode(await file.readAsString()), {
        'version': 1,
        'device': 'cv1',
        'owner': 'owner-1',
        'receipts': [],
      });
      final backup = await Directory('${dir.path}.quarantine').list().single;
      expect(await (backup as File).readAsString(), torn);
      final wal = await seedWal(0, 20);
      await receiptFor(receipts, wal, 0, 20);
      final reopened = store();
      await reopened.open('cv1');
      expect(reopened.receipts.single.count, 20);
    });

    test('round trip through an atomic per-device file', () async {
      final receipts = store();
      await receipts.open('cv1');
      final wal = await seedWal(0, 20);
      await receiptFor(receipts, wal, 0, 20);

      final dir = Directory('${tempDir.path}/pendant_ring_custody');
      expect(dir.listSync().map((e) => e.path.split('/').last), ['legacy_receipts_cv1.json'],
          reason: 'written through a temporary file renamed into place');

      final reopened = store();
      await reopened.open('cv1');
      expect(reopened.receipts.single.start, 0);
      expect(reopened.receipts.single.count, 20);
      final proven = await reopened.validated(5, 25);
      expect(proven.keys, List.generate(15, (i) => 5 + i));
      expect(proven[7], LegacyRingReceipts.fingerprint(_raw(7)));
    });

    test('a store from another owner is dropped on open', () async {
      final receipts = store();
      await receipts.open('cv1');
      await receiptFor(receipts, await seedWal(0, 10), 0, 10);
      uid = 'owner-2';
      final other = store();
      await other.open('cv1');
      expect(other.receipts, isEmpty);
    });

    test('no receipt overlaps: empty answer without loading the index', () async {
      var loads = 0;
      final receipts = LegacyRingReceipts(
          loadIndex: () async {
            loads++;
            return (revision: 0, index: CustodyIndex(local.added));
          },
          indexRevision: () => 0,
          uid: () => uid,
          clock: () => now);
      await receipts.open('cv1');
      await receiptFor(receipts, await seedWal(0, 10), 0, 10);
      expect(await receipts.validated(10, 40), isEmpty);
      expect(loads, 0);
    });

    final failures = <String, Future<void> Function(Wal wal)>{
      'wrong owner': (wal) async => wal.ownerUid = 'owner-2',
      'missing index row': (wal) async => local.added.remove(wal),
      'changed file bytes': (wal) async {
        final f = File('${tempDir.path}/${wal.filePath}');
        final bytes = f.readAsBytesSync()..[0] ^= 0xFF;
        f.writeAsBytesSync(bytes, flush: true);
      },
      'frame mismatch': (wal) async => wal.totalFrames += 1,
      'file deleted': (wal) async => File('${tempDir.path}/${wal.filePath}').deleteSync(),
      'ring-id row': (wal) async => wal.downloadRingId = 9,
    };
    for (final MapEntry(key: name, value: corrupt) in failures.entries) {
      test('validation fails on $name and drops the dead receipt', () async {
        final receipts = store();
        await receipts.open('cv1');
        final wal = await seedWal(0, 10);
        await receiptFor(receipts, wal, 0, 10);
        await corrupt(wal);
        expect(await receipts.validated(0, 10), isEmpty);
        expect(receipts.receipts, isEmpty);
      });
    }

    test('an index revision bump during validation proves nothing but keeps the receipt', () async {
      var calls = 0;
      final receipts = store(indexRevision: () => calls++ == 0 ? 0 : 1);
      await receipts.open('cv1');
      await receiptFor(receipts, await seedWal(0, 10), 0, 10);
      expect(await receipts.validated(0, 10), isEmpty);
      expect(receipts.receipts, hasLength(1));
    });

    test('reconcile purges every receipt when the write head regresses, and drops released runs', () async {
      final receipts = store();
      await receipts.open('cv1');
      await receiptFor(receipts, await seedWal(0, 10), 0, 10);
      await receiptFor(receipts, await seedWal(10, 30), 10, 30);
      await receipts.reconcile(_info(10, 50));
      expect(receipts.receipts.map((r) => r.start), [10], reason: 'the run below the read pointer is spent');
      await receipts.reconcile(_info(0, 20));
      expect(receipts.receipts, isEmpty, reason: 'a write head below a receipt means the ring was cleared');
      expect(File('${tempDir.path}/pendant_ring_custody/legacy_receipts_cv1.json').existsSync(), isFalse);
    });

    test('caps at 4096 records oldest first, and expires after 14 days', () async {
      final receipts = store();
      await receipts.open('cv1');
      for (var i = 0; i < 9; i++) {
        now = now.add(const Duration(minutes: 1));
        await receiptFor(receipts, await seedWal(i * 500, (i + 1) * 500), i * 500, (i + 1) * 500);
      }
      expect(receipts.receipts.fold<int>(0, (sum, r) => sum + r.count), lessThanOrEqualTo(4096));
      expect(receipts.receipts.first.start, 500, reason: 'the oldest receipt was dropped');

      now = now.add(const Duration(days: 15));
      final later = store();
      await later.open('cv1');
      expect(later.receipts, isEmpty);
    });

    test('revalidate fails once a referenced WAL is gone', () async {
      final receipts = store();
      await receipts.open('cv1');
      final wal = await seedWal(0, 10);
      await receiptFor(receipts, wal, 0, 10);
      expect(await receipts.revalidate([(2, 6)]), isTrue);
      File('${tempDir.path}/${wal.filePath}').deleteSync();
      expect(await receipts.revalidate([(2, 6)]), isFalse);
    });
  });

  group('LegacyReceiptRead', () {
    test('no matching or recording after a guard resync', () async {
      final receipts = store();
      await receipts.open('cv1');
      await receiptFor(receipts, await seedWal(0, 10), 0, 10);
      final read = LegacyReceiptRead(receipts);
      await read.beginBatch(0, 10);
      final fp0 = read.fingerprint(_raw(0), clean: true);
      expect(await read.isDuplicate(0, fp0), isTrue);
      expect(read.fingerprint(_raw(1), clean: false), isNull);
      expect(read.fingerprint(_raw(2), clean: true), isNull, reason: 'clean is monotonic for the rest of the read');
      expect(await read.isDuplicate(2, null), isFalse);
      await read.beginBatch(2, 10);
      expect(read.deduped, [(0, 1)]);
    });

    test('the proven frontier crosses skipped ranges it reaches', () {
      final read = LegacyReceiptRead(store())..deduped.addAll([(10, 20), (20, 25), (40, 50)]);
      expect(read.advanceProven(5), 5);
      expect(read.advanceProven(10), 25);
      expect(read.advanceProven(40), 50);
    });
  });

  group('ring sync with receipts', () {
    Future<({LegacyRingModel ring, LegacyRingReceipts? receipts, List<Wal> stored})> pass(
        {required int readSeq,
        required int writeSeq,
        required Future<void> Function(LegacyRingReceipts) seed,
        String firmware = '3.0.20'}) async {
      final seeded = store();
      await seeded.open('cv1');
      await seed(seeded);
      final before = local.added.length;
      LegacyRingReceipts? used;
      LegacyRingReceipts.testFactory = () => used = store();
      final ring = LegacyRingModel(readSeq: readSeq, writeSeq: writeSeq, firmware: firmware);
      final wal = Wal(
          timerStart: 1000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          totalFrames: (writeSeq - readSeq) * legacyTestFramesPerRecord,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: 'cv1',
          storageTotalBytes: (writeSeq - readSeq) * 444);
      final sync = RingStorageSyncImpl(LegacyRingTestListener())
        ..testConnection = ring
        ..testCustody = PendantRingCustody(walValidator: (_) async => false)
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(BtDevice(id: 'cv1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: firmware));
      sync.testWals = [wal];
      await sync.syncAll();
      return (ring: ring, receipts: used, stored: local.added.sublist(before));
    }

    /// The seqs a WAL written by the sync holds: each test frame is one byte, seq & 0xFF.
    List<int> seqsIn(Wal wal) {
      final bytes = File('${tempDir.path}/${wal.filePath}').readAsBytesSync();
      final bd = ByteData.sublistView(bytes);
      final seqs = <int>[];
      for (var o = 0; o < bytes.length;) {
        final len = bd.getUint32(o, Endian.little);
        if (seqs.isEmpty || seqs.last != bytes[o + 4]) seqs.add(bytes[o + 4]);
        o += 4 + len;
      }
      return seqs;
    }

    test('superset re-read: covered records are skipped and the rest stored once, then advanced', () async {
      final r = await pass(readSeq: 0, writeSeq: 36, seed: (s) async => receiptFor(s, await seedWal(0, 20), 0, 20));
      expect(r.ring.reads, [(0, 36)]);
      expect(r.stored.map(seqsIn), [List.generate(16, (i) => 20 + i)]);
      expect(r.stored.single.fileSha256, matches(RegExp(r'^[a-f0-9]{64}$')), reason: 'legacy chunks are digested');
      expect(r.ring.advances, [36]);
      expect(r.receipts!.receipts, isEmpty, reason: 'receipts below the advanced seq are spent');
    });

    test('prefix re-read: every record is known, nothing is stored, each window advances', () async {
      final r = await pass(readSeq: 0, writeSeq: 50, seed: (s) async => receiptFor(s, await seedWal(0, 50), 0, 50));
      expect(r.ring.reads, [(0, 36), (36, 14)], reason: 'the first window re-reads a prefix of the receipt');
      expect(r.stored, isEmpty);
      expect(r.ring.advances, [36, 50]);
      expect(r.receipts!.receipts, isEmpty);
    });

    test('middle duplicate: two WALs around the skipped run and the proven seq reaches DONE', () async {
      final r = await pass(readSeq: 0, writeSeq: 36, seed: (s) async => receiptFor(s, await seedWal(10, 20), 10, 20));
      expect(r.stored.map(seqsIn), [List.generate(10, (i) => i), List.generate(16, (i) => 20 + i)]);
      expect(r.ring.advances, [36], reason: 'deduped records fold into the proven sequence');
    });

    test('same seq with different content purges every receipt and stores the record', () async {
      final r = await pass(
          readSeq: 0,
          writeSeq: 36,
          seed: (s) async => receiptFor(s, await seedWal(0, 20), 0, 20, timestamp: (seq) => 1600000000 + seq));
      expect(r.stored.expand(seqsIn).toList(), List.generate(36, (i) => i));
      expect(r.ring.advances, [36]);
      expect(r.receipts!.receipts, isEmpty);
    });

    test('a link drop records receipts for what was stored, and the next pass skips them', () async {
      LegacyRingReceipts.testFactory = store;
      // Records arrive one at a time, so the reader has handled each before the link drops.
      final ring = LegacyRingModel(readSeq: 0, writeSeq: 36, firmware: '3.0.21')
        ..dropAfterRecords = 20
        ..recordDelay = const Duration(milliseconds: 1);
      Wal wal() => Wal(
          timerStart: 1000,
          codec: BleAudioCodec.opus,
          seconds: 60,
          totalFrames: 36 * legacyTestFramesPerRecord,
          status: WalStatus.miss,
          storage: WalStorage.sdcard,
          device: 'cv1',
          storageTotalBytes: 36 * 444);
      final sync = RingStorageSyncImpl(LegacyRingTestListener())
        ..testConnection = ring
        ..testCustody = PendantRingCustody(walValidator: (_) async => false)
        ..testLiveMarkSettle = Duration.zero;
      sync.setLocalSync(local);
      sync.setDevice(BtDevice(id: 'cv1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.21'));
      sync.testWals = [wal()];
      await sync.syncAll();
      expect(local.added.map(seqsIn), [List.generate(20, (i) => i)]);

      await sync.syncAll();
      expect(ring.reads, [(0, 36), (0, 36)]);
      expect(local.added.map(seqsIn), [List.generate(20, (i) => i), List.generate(16, (i) => 20 + i)],
          reason: 'the re-read prefix is not stored a second time');
      expect(ring.readSeq, 36);
    });

    test('the dedup kill switch stores the re-read records again', () async {
      LegacyRingFixGates.readFlag = (key) => key == LegacyRingFixGates.dedupKillSwitch;
      final r = await pass(readSeq: 0, writeSeq: 36, seed: (s) async => receiptFor(s, await seedWal(0, 20), 0, 20));
      expect(r.stored.expand(seqsIn).toList(), List.generate(36, (i) => i));
      expect(r.stored.single.fileSha256, isNull);
    });
  });
}
