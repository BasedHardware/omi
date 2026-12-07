import 'dart:convert';
import 'dart:io';
import 'dart:math';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_worker.dart';

int _referenceChunkHash(Uint8List bytes) {
  final words = ByteData.sublistView(bytes);
  var h = 0xcbf29ce484222325 ^ bytes.length;
  final aligned = bytes.length & ~7;
  for (var i = 0; i < aligned; i += 8) {
    h = (h ^ words.getUint64(i, Endian.little)) * 0x100000001b3;
    h ^= h >>> 29;
  }
  for (var i = aligned; i < bytes.length; i++) {
    h = (h ^ bytes[i]) * 0x100000001b3;
  }
  return h;
}

int _referenceFingerprint(Uint8List bytes) {
  var hash = 0;
  for (var at = 0; at < bytes.length; at += walSnapshotChunkBytes) {
    final chunk = Uint8List.sublistView(bytes, at, min(at + walSnapshotChunkBytes, bytes.length));
    hash = (hash ^ _referenceChunkHash(chunk)) * 0x100000001b3;
  }
  return hash;
}

int _chunkCount(int byteLength) => (byteLength + walSnapshotChunkBytes - 1) ~/ walSnapshotChunkBytes;

Map<String, dynamic> _managedRow(
  int n, {
  int retry = 0,
  WalStatus status = WalStatus.synced,
  String? device,
  String? pad,
}) {
  final id = n.toRadixString(16).padLeft(32, '0');
  final name = LiveWalReceipt.uniqueName(
    'audio_0af2438300000000000000000000_opus_16000_1_fs160_$n.bin',
    id,
  );
  return (Wal(
    timerStart: 1700000000 + n * 15,
    codec: BleAudioCodec.opus,
    seconds: 15,
    totalFrames: 750,
    status: status,
    storage: WalStorage.disk,
    device: device ?? '0AF24383-0000-0000-0000-${n.toRadixString(16).padLeft(12, '0')}',
    deviceModel: 'Omi DevKit 2',
    ownerUid: 'owner-${'u' * 22}',
    conversationId: 'conversation-${'c' * 24}',
    recordingSessionId: 'session-${'s' * 28}',
    jobId: pad ?? 'job-${'j' * 32}',
    filePath: name,
    liveFileWriteId: id,
    liveDeviceId: 'device',
    liveRingId: 7,
    liveOrdinalStart: n * 10,
    liveOrdinalEnd: n * 10 + 10,
    capturedOnDeviceOnly: false,
  )
        ..fileSha256 = (n.toRadixString(16).padLeft(64, 'a'))
        ..captureRoot = 'root-${'r' * 40}'
        ..retryCount = retry
        ..syncedAt = 1700000000 + n)
      .toJson();
}

void main() {
  group('walSnapshotChunkHash & walSnapshotFingerprint parity', () {
    test('aligned and unaligned slices match reference ByteData implementation bit-for-bit', () {
      final rng = Random(20261206);
      final backing = Uint8List(512 * 1024 + 64);
      for (var i = 0; i < backing.length; i++) {
        // Exercise high-bit bytes (0x80..0xFF) as well as ASCII and zeroes.
        backing[i] = i < 256 ? i : rng.nextInt(256);
      }

      const lengths = [
        0,
        1,
        7,
        8,
        9,
        15,
        16,
        31,
        255,
        walSnapshotChunkBytes - 1,
        walSnapshotChunkBytes,
        walSnapshotChunkBytes + 1,
        2 * walSnapshotChunkBytes + 17,
      ];

      for (final offset in [0, 1, 2, 3, 4, 5, 6, 7]) {
        for (final len in lengths) {
          final slice = Uint8List.sublistView(backing, offset, offset + len);
          expect(
            walSnapshotChunkHash(slice),
            _referenceChunkHash(slice),
            reason: 'chunkHash mismatch at offset=$offset len=$len',
          );
          expect(
            walSnapshotFingerprint(slice),
            _referenceFingerprint(slice),
            reason: 'fingerprint mismatch at offset=$offset len=$len',
          );
        }
      }
    });
  });

  group('WalIndexWorker incremental chunkHash cache', () {
    late Directory dir;
    late String path;

    setUp(() async {
      dir = await Directory.systemTemp.createTemp('wal_chunk_hash_cache_');
      path = '${dir.path}/wals.json';
    });

    tearDown(() async {
      await dir.delete(recursive: true);
    });

    Future<Uint8List> expectSnapshotExact(
      WalIndexWorker worker,
      Map<int, Map<String, dynamic>> model,
    ) async {
      final diskBytes = await File(path).readAsBytes();
      final decoded = jsonDecode(utf8.decode(diskBytes)) as Map<String, dynamic>;
      final expectedBytes = utf8.encode(jsonEncode({
        'version': 1,
        'timestamp': decoded['timestamp'],
        'wals': [for (final token in model.keys.toList()..sort()) model[token]],
      }));
      expect(diskBytes, expectedBytes, reason: 'snapshot bytes must be 100% identical to canonical jsonEncode');
      final fullFingerprint = _referenceFingerprint(diskBytes);
      expect(
        worker.lastSnapshotHashForTesting,
        fullFingerprint,
        reason: 'incremental chunk-hash fingerprint must match full uncached fingerprint bit-for-bit',
      );
      expect(
        worker.lastSnapshotHashedChunksForTesting + worker.lastSnapshotReusedChunksForTesting,
        _chunkCount(diskBytes.length),
      );
      return diskBytes;
    }

    test('head, middle, tail mutations, inserts, deletes, and force-writes stay byte-identical and reuse chunks',
        () async {
      final worker = await WalIndexWorker.start(path);
      addTearDown(worker.close);

      // Build a ~1.3 MiB (5+ chunks) non-compact index with even token spacing so middle inserts are easy.
      const rowCount = 1000;
      final model = <int, Map<String, dynamic>>{
        for (var i = 0; i < rowCount; i++) i * 10: _managedRow(i),
      };

      // 1. Cold first save: all chunks hashed, 0 reused.
      await worker.apply(Map.of(model), const []);
      final initialBytes = await expectSnapshotExact(worker, model);
      final totalChunks = _chunkCount(initialBytes.length);
      expect(totalChunks, greaterThanOrEqualTo(5));
      expect(worker.lastSnapshotReusedChunksForTesting, 0);
      expect(worker.lastSnapshotHashedChunksForTesting, totalChunks);

      // 2. Empty force-write: only chunk 0 (timestamp header) is hashed; all other chunks reused.
      await worker.apply(const {}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotHashedChunksForTesting, 1);
      expect(worker.lastSnapshotReusedChunksForTesting, totalChunks - 1);

      // 3. Tail append: chunk 0 + tail chunk(s) hashed; prefix chunks 1..N-2 reused.
      const tailToken = rowCount * 10;
      final tailRow = _managedRow(rowCount);
      model[tailToken] = tailRow;
      await worker.apply({tailToken: tailRow}, const []);
      final afterAppend = await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(_chunkCount(afterAppend.length) - 2));
      expect(worker.lastSnapshotHashedChunksForTesting, lessThanOrEqualTo(2));

      // 4. Tail update (different length): prefix chunks still reused.
      final updatedTail = _managedRow(rowCount, retry: 123456, status: WalStatus.miss);
      model[tailToken] = updatedTail;
      await worker.apply({tailToken: updatedTail}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(_chunkCount(afterAppend.length) - 2));

      // 5. Head update with SAME byte length (retry 0 -> 5 on token 0):
      // only chunk 0 changes; chunks 1..N-1 keep exact offsets and are all reused!
      final headSameLen = _managedRow(0, retry: 5);
      model[0] = headSameLen;
      await worker.apply({0: headSameLen}, const []);
      final afterHeadSame = await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotHashedChunksForTesting, 1);
      expect(worker.lastSnapshotReusedChunksForTesting, _chunkCount(afterHeadSame.length) - 1);

      // 6. Middle update with SAME byte length (token 5000):
      // chunk 0 + chunk(s) overlapping token 5000 hashed; chunks both before AND after reused.
      const midToken = 500 * 10;
      final midSameLen = _managedRow(500, retry: 7);
      model[midToken] = midSameLen;
      await worker.apply({midToken: midSameLen}, const []);
      final afterMidSame = await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotHashedChunksForTesting, lessThanOrEqualTo(3));
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(_chunkCount(afterMidSame.length) - 3));

      // 7. Middle update with DIFFERENT byte length: prefix chunks before midToken (except chunk 0) reused,
      // shifted chunks from midToken onward rehashed.
      final midDiffLen = _managedRow(500, retry: 777777, status: WalStatus.miss);
      model[midToken] = midDiffLen;
      await worker.apply({midToken: midDiffLen}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(1));

      // 8. Middle insert (token 5005): prefix chunks before insertion reused, tail rehashed.
      final insertedMid = _managedRow(99999);
      model[5005] = insertedMid;
      await worker.apply({5005: insertedMid}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(1));

      // 9. Head update with DIFFERENT byte length: shifts entire file -> 0 chunks reused.
      final headDiffLen = _managedRow(0, retry: 999999, status: WalStatus.corrupted);
      model[0] = headDiffLen;
      await worker.apply({0: headDiffLen}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0);

      // 10. Head insert (new lowest token -1): shifts entire file -> 0 chunks reused.
      final headInsert = _managedRow(88888, device: 'téléphone-日本語-🎙️');
      model[-1] = headInsert;
      await worker.apply({-1: headInsert}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0);

      // 11. Tail delete: prefix chunks 1..N-2 reused.
      model.remove(tailToken);
      await worker.apply(const {}, [tailToken]);
      final afterTailDelete = await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(_chunkCount(afterTailDelete.length) - 2));

      // 12. Middle delete: prefix chunks before deleted token reused.
      model.remove(5005);
      await worker.apply(const {}, [5005]);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(1));

      // 13. Head delete: shifts entire file -> 0 chunks reused.
      model.remove(-1);
      await worker.apply(const {}, [-1]);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0);
    });

    test('comma / closing-bracket straddling an exact 256 KiB chunk boundary marks both chunks dirty', () async {
      final worker = await WalIndexWorker.start(path);
      addTearDown(worker.close);

      // Build rows until the snapshot ends just short of 2 * 256 KiB (524,288),
      // then pad the last row so `]` lands at byte 524,287 (last byte of chunk 1)
      // and `}` lands at byte 524,288 (first byte of chunk 2).
      const targetClosingStart = 2 * walSnapshotChunkBytes - 1; // 524,287
      final model = <int, Map<String, dynamic>>{};
      // 47-byte header + rows + 2-byte `]}`
      var estimatedLen = 47;
      var i = 0;
      while (estimatedLen < targetClosingStart - 2500) {
        final row = _managedRow(i);
        model[i] = row;
        estimatedLen += (i > 0 ? 1 : 0) + utf8.encode(jsonEncode(row)).length;
        i++;
      }
      await worker.apply(Map.of(model), const []);
      final baseBytes = await File(path).readAsBytes();
      final currentClosingStart = baseBytes.length - 2;
      final neededForLastRow = targetClosingStart - currentClosingStart - 1; // -1 for comma
      final probeRow = _managedRow(i, pad: '');
      final probeLen = utf8.encode(jsonEncode(probeRow)).length;
      final padLen = neededForLastRow - probeLen;
      expect(padLen, greaterThan(0));
      final boundaryRow = _managedRow(i, pad: 'p' * padLen);
      model[i] = boundaryRow;
      await worker.apply({i: boundaryRow}, const []);

      final alignedBytes = await expectSnapshotExact(worker, model);
      // Byte 524,287 is `]`, byte 524,288 is `}`.
      expect(alignedBytes.length, 2 * walSnapshotChunkBytes + 1);
      expect(alignedBytes[targetClosingStart], 0x5d); // ']'
      expect(alignedBytes[targetClosingStart + 1], 0x7d); // '}'

      // Appending row i+1 replaces byte 524,287 (`]`) with `,` (0x2c) inside chunk 1,
      // while row i+1 itself starts at byte 524,288 (chunk 2). Chunk 1 MUST be rehashed!
      final nextRow = _managedRow(i + 1);
      model[i + 1] = nextRow;
      await worker.apply({i + 1: nextRow}, const []);
      final appendedBytes = await expectSnapshotExact(worker, model);
      expect(appendedBytes[targetClosingStart], 0x2c); // ','
      // Chunk 0 (header), Chunk 1 (comma at last byte), Chunk 2 (new row) all hashed -> 0 reused.
      expect(worker.lastSnapshotReusedChunksForTesting, 0);
      expect(worker.lastSnapshotHashedChunksForTesting, 3);
    });

    test('empty index round-trip and multi-byte UTF-8 rows across chunk boundaries stay exact', () async {
      final worker = await WalIndexWorker.start(path);
      addTearDown(worker.close);

      await worker.apply(const {}, const []);
      await expectSnapshotExact(worker, const {});

      final model = <int, Map<String, dynamic>>{
        for (var i = 0; i < 450; i++) i: _managedRow(i, device: '🎙️-日本語-é-$i'),
      };
      await worker.apply(Map.of(model), const []);
      await expectSnapshotExact(worker, model);

      // Update tail multi-byte row.
      model[449] = _managedRow(449, device: '🎧-中文-ß-449', retry: 3);
      await worker.apply({449: model[449]!}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(1));

      // Remove all rows back to empty.
      final allTokens = model.keys.toList();
      model.clear();
      await worker.apply(const {}, allTokens);
      await expectSnapshotExact(worker, model);
    });

    test('invalidates chunk-hash cache on foreign edits, failed writes, and cold restart', () async {
      final worker = await WalIndexWorker.start(path);
      addTearDown(worker.close);

      final model = <int, Map<String, dynamic>>{
        for (var i = 0; i < 600; i++) i: _managedRow(i),
      };
      await worker.apply(Map.of(model), const []);
      await expectSnapshotExact(worker, model);

      // Warm cache hit on tail append.
      model[600] = _managedRow(600);
      await worker.apply({600: model[600]!}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThan(0));

      // 1. Same-length foreign edit to wals.json WITHOUT advancing .writer:
      // backup validation detects !ours and invalidates the chunk-hash cache.
      final raw = await File(path).readAsString();
      final foreign = raw.replaceFirst('"Omi DevKit 2"', '"Omi DevKit 9"');
      expect(foreign.length, raw.length);
      await File(path).writeAsString(foreign, flush: true);

      model[601] = _managedRow(601);
      await worker.apply({601: model[601]!}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0, reason: 'foreign main must invalidate chunk-hash cache');

      // Re-warm cache.
      model[602] = _managedRow(602);
      await worker.apply({602: model[602]!}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThan(0));

      // 2. Foreign writer advancing .writer (second worker): reloads and resets state.
      final peer = await WalIndexWorker.start(path, seedFromDisk: true);
      addTearDown(peer.close);
      final peerRow = _managedRow(602, retry: 4);
      model[602] = peerRow;
      await peer.apply({602: peerRow}, const []);

      final nextRow = _managedRow(603);
      model[603] = nextRow;
      await worker.apply({603: nextRow}, const [], original: {603: null});
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0, reason: 'foreign reload must reset chunk-hash cache');

      // 3. Failed write (rename blocked): invalidates cache; recovery save hashes all chunks.
      model[604] = _managedRow(604);
      await worker.apply({604: model[604]!}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, greaterThan(0));

      await File(path).delete();
      await Directory(path).create();
      final failedRow = _managedRow(605);
      model[605] = failedRow;
      await expectLater(worker.apply({605: failedRow}, const []), throwsA(isA<FileSystemException>()));
      await Directory(path).delete();

      await worker.apply(const {}, const []);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0, reason: 'failed write must invalidate chunk-hash cache');

      // 4. Cold worker restart: starts with empty cache -> first save hashes all chunks.
      final restarted = await WalIndexWorker.start(path, seedFromDisk: true);
      addTearDown(restarted.close);
      model[606] = _managedRow(606);
      await restarted.apply({606: model[606]!}, const []);
      await expectSnapshotExact(restarted, model);
      expect(restarted.lastSnapshotReusedChunksForTesting, 0, reason: 'cold worker starts with unpopulated cache');
    });

    test('journal checkpoints reuse cached chunk hashes across tail appends', () async {
      // Trigger checkpoints every 5 journal records.
      final worker = await WalIndexWorker.start(path, journalMaxRecords: 5);
      addTearDown(worker.close);

      final model = <int, Map<String, dynamic>>{
        for (var i = 0; i < 650; i++) i: _managedRow(i),
      };
      // First write in journal mode on empty disk runs a cold checkpoint.
      await worker.apply(Map.of(model), const [], journal: true);
      await expectSnapshotExact(worker, model);
      expect(worker.lastSnapshotReusedChunksForTesting, 0);

      // 5 tail appends cross journalMaxRecords=5 and trigger a second checkpoint.
      for (var i = 0; i < 5; i++) {
        final token = 650 + i;
        final row = _managedRow(token);
        model[token] = row;
        await worker.apply({token: row}, const [], journal: true);
      }
      // Wait for the background checkpoint to finish by sending a barrier request.
      await worker.project();
      final diskBytes = await expectSnapshotExact(worker, model);
      expect(
        worker.lastSnapshotReusedChunksForTesting,
        greaterThanOrEqualTo(_chunkCount(diskBytes.length) - 2),
        reason: 'journal checkpoint should reuse unchanged prefix chunk hashes',
      );
    });

    test('randomized multi-chunk inserts, updates, deletes, and foreign edits match full fingerprint every step',
        () async {
      final rng = Random(20261206);
      final worker = await WalIndexWorker.start(path);
      addTearDown(worker.close);

      final model = <int, Map<String, dynamic>>{
        for (var i = 0; i < 600; i++) i * 4: _managedRow(i),
      };
      await worker.apply(Map.of(model), const []);
      await expectSnapshotExact(worker, model);

      var nextTail = 600 * 4;
      for (var step = 0; step < 40; step++) {
        final changed = <int, Map<String, dynamic>>{};
        final removed = <int>[];
        final mode = rng.nextInt(7);
        if (mode == 0) {
          // Tail append
          nextTail += 4;
          final row = _managedRow(step + 1000);
          model[nextTail] = changed[nextTail] = row;
        } else if (mode == 1 && model.isNotEmpty) {
          // Same-length update at random token
          final keys = model.keys.toList();
          final token = keys[rng.nextInt(keys.length)];
          final updated = Map<String, dynamic>.from(model[token]!)..['retry_count'] = rng.nextInt(9);
          model[token] = changed[token] = updated;
        } else if (mode == 2 && model.isNotEmpty) {
          // Variable-length update at random token
          final keys = model.keys.toList();
          final token = keys[rng.nextInt(keys.length)];
          final updated = Map<String, dynamic>.from(model[token]!)
            ..['retry_count'] = rng.nextInt(999999)
            ..['status'] = rng.nextBool() ? 'miss' : 'synced';
          model[token] = changed[token] = updated;
        } else if (mode == 3) {
          // Middle insert
          final token = rng.nextInt(nextTail);
          final row = _managedRow(step + 5000);
          model[token] = changed[token] = row;
        } else if (mode == 4 && model.length > 50) {
          // Delete at random token
          final keys = model.keys.toList();
          final token = keys[rng.nextInt(keys.length)];
          model.remove(token);
          removed.add(token);
        } else if (mode == 5) {
          // Empty force-write
        } else {
          // Foreign edit without advancing .writer followed by tail append
          final raw = await File(path).readAsString();
          if (raw.contains('"Omi DevKit 2"')) {
            await File(path).writeAsString(raw.replaceFirst('"Omi DevKit 2"', '"Omi DevKit 8"'), flush: true);
          }
          nextTail += 4;
          final row = _managedRow(step + 9000);
          model[nextTail] = changed[nextTail] = row;
        }

        await worker.apply(changed, removed);
        await expectSnapshotExact(worker, model);
      }
    });

    test('3,500-row compact index (>4 MiB) tail mutations skip >= 80% of chunkHash work with exact parity', () async {
      const count = 3500;
      final initial = List.generate(count, (i) => _managedRow(i));
      await File(path).writeAsString(
        jsonEncode({'version': 1, 'timestamp': 1, 'wals': initial}),
        flush: true,
      );
      final initialSize = await File(path).length();
      expect(initialSize, greaterThan(WalIndexWorker.defaultJournalMaxBytes));

      final worker = await WalIndexWorker.start(path, seedFromDisk: true);
      addTearDown(worker.close);

      // Warm-up save populates the chunk-hash cache (cold cache: 0 reused).
      await worker.apply({count - 1: _managedRow(count - 1, retry: 1)}, const []);
      expect(worker.lastSnapshotReusedChunksForTesting, 0);
      final totalChunks = worker.lastSnapshotHashedChunksForTesting;
      expect(totalChunks, greaterThanOrEqualTo(16));

      var totalHashed = 0;
      var totalReused = 0;
      const rounds = 10;
      final sw = Stopwatch()..start();
      for (var i = 0; i < rounds; i++) {
        await worker.apply({
          count - 1 + i: _managedRow(count - 1 + i, retry: 2),
          count + i: _managedRow(count + i),
        }, const []);
        final diskBytes = await File(path).readAsBytes();
        expect(worker.lastSnapshotHashForTesting, _referenceFingerprint(diskBytes));
        expect(worker.lastSnapshotHashedChunksForTesting, lessThanOrEqualTo(3));
        expect(worker.lastSnapshotReusedChunksForTesting, greaterThanOrEqualTo(totalChunks - 2));
        totalHashed += worker.lastSnapshotHashedChunksForTesting;
        totalReused += worker.lastSnapshotReusedChunksForTesting;
      }
      sw.stop();

      final reuseRatio = totalReused / (totalHashed + totalReused);
      expect(reuseRatio, greaterThanOrEqualTo(0.80));
      // ignore: avoid_print
      print('3,500-row compact tail mutations ($rounds saves): '
          'hashed=$totalHashed, reused=$totalReused (${(reuseRatio * 100).toStringAsFixed(1)}% skipped), '
          'avg=${(sw.elapsedMilliseconds / rounds).toStringAsFixed(1)}ms/save');
    });
  });
}
