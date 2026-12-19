import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/custody_index.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_row.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:omi/utils/wal_index_worker.dart';
import 'package:shared_preferences/shared_preferences.dart';

Wal _managedWal(
  int n, {
  String? fileName,
  WalStatus status = WalStatus.synced,
  int retry = 0,
  String? writeId,
}) {
  final id = writeId ?? n.toRadixString(16).padLeft(32, '0');
  final name =
      fileName ?? LiveWalReceipt.uniqueName('audio_0af2438300000000000000000000_opus_16000_1_fs160_$n.bin', id);
  return Wal(
    timerStart: 1700000000 + n * 15,
    codec: BleAudioCodec.opus,
    seconds: 15,
    totalFrames: 750,
    status: status,
    storage: WalStorage.disk,
    device: '0AF24383-0000-0000-0000-${n.toRadixString(16).padLeft(12, '0')}',
    deviceModel: 'Omi DevKit 2',
    ownerUid: 'owner-${'u' * 22}',
    conversationId: 'conversation-${'c' * 24}',
    recordingSessionId: 'session-${'s' * 28}',
    jobId: 'job-${'j' * 32}',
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
    ..syncedAt = 1700000000 + n;
}

WalRowProjection _project(Map<String, dynamic> row) {
  CustodyIndexRow? custody;
  try {
    custody = CustodyIndexRow.project(decodeWalIndexRow(row));
  } catch (_) {}
  return (custody: custody, receipt: LiveWalReceipt.retirementCandidate(row, readable: custody != null));
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('WalProjectionMirror parity & snapshot isolation', () {
    test('randomized updates, duplicates, unreadable rows, removals and resets match full rebuilds', () {
      final rng = Random(20261206);
      final mirror = WalProjectionMirror();
      final model = <int, Map<String, dynamic>>{};
      final retained = <({
        CustodyIndex? custody,
        RetirementBindings bindings,
        CustodyIndex? refCustody,
        RetirementBindings refBindings,
        Set<String> names,
      })>[];

      ({CustodyIndex? custody, RetirementBindings bindings}) buildReference() {
        final ordered = model.keys.toList()..sort();
        final projected = [for (final t in ordered) _project(model[t]!)];
        final bindings = LiveWalReceipt.retirementBindings(projected.map((p) => p.receipt));
        final custody =
            projected.any((p) => p.custody == null) ? null : CustodyIndex.fromRows(projected.map((p) => p.custody!));
        return (custody: custody, bindings: bindings);
      }

      void verifySnapshot(
        CustodyIndex? actualCustody,
        RetirementBindings actualBindings,
        CustodyIndex? refCustody,
        RetirementBindings refBindings,
        Iterable<String> probeNames,
      ) {
        expect(actualBindings.length, refBindings.length);
        expect(actualBindings.isEmpty, refBindings.isEmpty);
        expect(actualBindings.keys.toSet(), refBindings.keys.toSet());
        for (final name in {...refBindings.keys, ...probeNames}) {
          expect(actualBindings.containsKey(name), refBindings.containsKey(name), reason: 'containsKey($name)');
          expect(actualBindings[name], refBindings[name], reason: 'bindings[$name]');
        }
        if (refCustody == null) {
          expect(actualCustody, isNull);
        } else {
          expect(actualCustody, isNotNull);
          final actualRows = actualCustody!.rows.toList();
          final refRows = refCustody.rows.toList();
          expect(actualRows.length, refRows.length);
          for (var i = 0; i < refRows.length; i++) {
            expect(actualRows[i].custodyPath, refRows[i].custodyPath);
            expect(actualRows[i].status, refRows[i].status);
            expect(actualRows[i].fileSha256, refRows[i].fileSha256);
          }
          for (final name in probeNames) {
            expect(actualCustody.first(name)?.custodyPath, refCustody.first(name)?.custodyPath);
            expect(actualCustody.first(name)?.status, refCustody.first(name)?.status);
            expect(actualCustody.last(name)?.custodyPath, refCustody.last(name)?.custodyPath);
            expect(actualCustody.last(name)?.status, refCustody.last(name)?.status);
          }
        }
      }

      final sharedNames = [
        for (var i = 0; i < 6; i++)
          LiveWalReceipt.uniqueName(
            'audio_0af2438300000000000000000000_opus_16000_1_fs160_dup$i.bin',
            i.toRadixString(16).padLeft(32, '0'),
          ),
      ];
      final allNames = <String>{...sharedNames};

      // Initial seed with out-of-gap tokens.
      for (final token in [0, 3, 7, 12, 15]) {
        final row = _managedWal(token).toJson();
        model[token] = row;
        allNames.add((row['file_path'] as String).split('/').last);
      }
      final seedTokens = model.keys.toList()..sort();
      mirror.reset(seedTokens, [for (final t in seedTokens) _project(model[t]!)]);

      for (var step = 0; step < 200; step++) {
        if (step == 100) {
          // Full reset mid-run must keep all previously retained snapshots frozen.
          final ordered = model.keys.toList()..sort();
          mirror.reset(ordered, [for (final t in ordered) _project(model[t]!)]);
        } else {
          final upserted = <int, WalRowProjection>{};
          final removed = <int>[];
          final opCount = 1 + rng.nextInt(3);
          for (var op = 0; op < opCount; op++) {
            final kind = rng.nextInt(10);
            if (kind < 3 && model.isNotEmpty) {
              final token = model.keys.elementAt(rng.nextInt(model.length));
              model.remove(token);
              upserted.remove(token);
              if (!removed.contains(token)) removed.add(token);
            } else {
              final token = rng.nextInt(25);
              removed.remove(token);
              Map<String, dynamic> row;
              if (kind == 3) {
                // Unreadable managed row (invalid scalar type for total_frames).
                final w = _managedWal(token + step * 31, fileName: sharedNames[rng.nextInt(sharedNames.length)]);
                row = {...w.toJson(), 'total_frames': 'bad'};
              } else if (kind == 4) {
                // Non-managed row (no _wr receipt candidate).
                row = Wal(
                  timerStart: 1700000000 + token,
                  codec: BleAudioCodec.opus,
                  seconds: 10,
                  storage: WalStorage.disk,
                  device: 'phone',
                  filePath: 'sub/plain_${token % 5}.bin',
                ).toJson();
              } else {
                // Managed row, frequently colliding on sharedNames.
                final dupIdx = rng.nextBool() ? rng.nextInt(sharedNames.length) : null;
                final w = _managedWal(
                  token + step * 31,
                  fileName: dupIdx == null ? null : sharedNames[dupIdx],
                  writeId: dupIdx?.toRadixString(16).padLeft(32, '0'),
                  status: rng.nextBool() ? WalStatus.synced : WalStatus.corrupted,
                );
                row = w.toJson();
              }
              model[token] = row;
              upserted[token] = _project(row);
              final fp = row['file_path'] as String?;
              if (fp != null) allNames.add(fp.split('/').last);
            }
          }
          mirror.applyDelta(upserted, removed);
        }

        final actualCustody = mirror.custodySnapshot();
        final actualBindings = mirror.bindingsSnapshot();
        final ref = buildReference();
        verifySnapshot(actualCustody, actualBindings, ref.custody, ref.bindings, allNames);

        if (step % 15 == 0) {
          retained.add((
            custody: actualCustody,
            bindings: actualBindings,
            refCustody: ref.custody,
            refBindings: ref.bindings,
            names: Set<String>.of(allNames),
          ));
        }
      }

      // Every historical snapshot captured earlier (including before reset at step 100)
      // must remain 100% immutable and match its original reference.
      for (final snap in retained) {
        verifySnapshot(snap.custody, snap.bindings, snap.refCustody, snap.refBindings, snap.names);
      }
    });
  });

  group('WalIndexWorker scale & parity', () {
    late Directory dir;
    File file(String name) => File('${dir.path}/$name');

    setUp(() async {
      dir = await Directory.systemTemp.createTemp('wal_worker_scale_');
      SharedPreferences.setMockInitialValues({'uid': 'owner-${'u' * 22}'});
      await SharedPreferencesUtil.init();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
      await WalFileManager.init();
      WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    });

    tearDown(() async {
      WalIndexSaveMeter.sinkForTesting = null;
      custodyLookupOverride = null;
      WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
      await dir.delete(recursive: true);
    });

    test('out-of-order token inserts, removals, and journal projection stay exact', () async {
      final worker = await WalFileManager.createIndexWorker();
      addTearDown(worker.close);
      final w10 = _managedWal(10);
      final w2 = _managedWal(2);
      final w5 = _managedWal(5);
      final w20 = _managedWal(20);
      await worker.apply({10: w10.toJson(), 2: w2.toJson()}, []);
      await worker.apply({5: w5.toJson(), 20: w20.toJson()}, [10]);

      final saved = (jsonDecode(await file('wals.json').readAsString()) as Map<String, dynamic>)['wals'] as List;
      expect(saved.map((r) => (r as Map)['timer_start']).toList(), [w2.timerStart, w5.timerStart, w20.timerStart]);

      // Switch to journal mode, append a new row + delete w2, then query custody via project().
      final w7 = _managedWal(7);
      await worker.apply({7: w7.toJson()}, [2], journal: true);
      final readsBefore = WalFileManager.indexReadsForTesting;
      final loaded = await WalFileManager.loadCustodyIndex();
      expect(WalFileManager.indexReadsForTesting, readsBefore, reason: 'served from worker projection');
      expect(
        loaded.index.rows.map((r) => r.custodyPath).toList(),
        [w5.custodyPath, w7.custodyPath, w20.custodyPath],
      );
      expect(loaded.index.first(w2.custodyPath), isNull);
      expect(loaded.index.first(w7.custodyPath)?.fileSha256, w7.fileSha256);
    });

    test('3,500-row compact index (>4 MiB) incremental snapshot saves preserve parity and zero-read projections',
        () async {
      const count = 3500;
      final initial = List.generate(count, (i) => _managedWal(i).toJson());
      await file('wals.json').writeAsString(
        jsonEncode({'version': 1, 'timestamp': 1, 'wals': initial}),
        flush: true,
      );
      final sizeBytes = await file('wals.json').length();
      expect(sizeBytes, greaterThan(WalIndexWorker.defaultJournalMaxBytes));

      final writes = <Map<String, Object?>>[];
      WalIndexSaveMeter.sinkForTesting = (type, fields) {
        if (type == 'wal_index_save') writes.add(fields);
      };

      final worker = await WalFileManager.createIndexWorker(seedFromDisk: true);
      addTearDown(worker.close);

      // Warm-up save establishes full mirror baseline once.
      await worker.apply({0: _managedWal(0, retry: 1).toJson()}, []);
      writes.clear();

      // 10 incremental 1-row-update + 1-row-append snapshot saves.
      const rounds = 10;
      for (var i = 0; i < rounds; i++) {
        await worker.apply({
          i + 1: _managedWal(i + 1, retry: 2).toJson(),
          count + i: _managedWal(count + i).toJson(),
        }, []);
      }

      final snapshotWrites = writes.where((w) => w['kind'] == 'snapshot').toList();
      expect(snapshotWrites, hasLength(rounds));

      // Custody lookup must hit the delta-synced worker projection with 0 disk reads.
      final readsBefore = WalFileManager.indexReadsForTesting;
      final custody = await WalFileManager.loadCustodyIndex();
      expect(WalFileManager.indexReadsForTesting, readsBefore);
      final rows = custody.index.rows.toList();
      expect(rows, hasLength(count + rounds));
      final lastWal = _managedWal(count + rounds - 1);
      expect(custody.index.first(lastWal.custodyPath)?.fileSha256, lastWal.fileSha256);
      expect(custody.index.last(lastWal.custodyPath)?.fileSha256, lastWal.fileSha256);

      // Verify on-disk snapshot matches exact count and order.
      final diskWals = (jsonDecode(await file('wals.json').readAsString()) as Map<String, dynamic>)['wals'] as List;
      expect(diskWals, hasLength(count + rounds));
      expect((diskWals[1] as Map)['retry_count'], 2);
      expect((diskWals.last as Map)['file_path'], lastWal.filePath);

      // Identical delta hits unchanged shortcut.
      await worker.apply({count + rounds - 1: lastWal.toJson()}, []);
      expect(writes.last['kind'], 'unchanged');

      // Same-length foreign edit on a compact (>4 MiB) snapshot must still bypass unchanged shortcut.
      final raw = await file('wals.json').readAsString();
      final mutated = raw.replaceFirst('"Omi DevKit 2"', '"Omi DevKit 9"');
      expect(mutated.length, raw.length);
      await file('wals.json').writeAsString(mutated, flush: true);
      await worker.apply({count + rounds - 1: lastWal.toJson()}, []);
      expect(writes.last['kind'], 'snapshot', reason: 'same-length foreign edit must not hit unchanged shortcut');

      final waitMs = [for (final w in snapshotWrites) w['wait_ms'] as num]..sort();
      final writeMs = [for (final w in snapshotWrites) w['write_ms'] as num]..sort();
      // ignore: avoid_print
      print('3,500-row compact snapshot (${(sizeBytes / 1e6).toStringAsFixed(2)} MB): '
          'median wait=${waitMs[waitMs.length ~/ 2]}ms, median write=${writeMs[writeMs.length ~/ 2]}ms');
    });
  });
}
