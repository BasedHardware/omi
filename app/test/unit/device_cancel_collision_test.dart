import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

void main() {
  for (final collision in [false, true]) {
    for (final reply in [SyncJobCancelOutcome.cancelled, SyncJobCancelOutcome.erasurePending]) {
      test('deleting one device chunk preserves every unselected file, collision=$collision (${reply.name})', () async {
        final dir = await custodyDirectory();
        debugDefaultTargetPlatformOverride =
            const bool.fromEnvironment('ANDROID') ? TargetPlatform.android : TargetPlatform.iOS;
        final oldMode = walSqliteStoreOverride;
        walSqliteStoreOverride = true;
        await WalFileManager.resetIndexStoreForTesting();
        await WalFileManager.init();
        addTearDown(() async {
          debugDefaultTargetPlatformOverride = null;
          await WalFileManager.resetIndexStoreForTesting();
          walSqliteStoreOverride = oldMode;
          await dir.delete(recursive: true);
        });

        var now = DateTime.utc(2026, 12, 26, 10);
        final uploads = <List<String>>[];
        final payloads = <List<int>>[];
        final cancellations = <String>[];
        final ledger = LocalWalSyncImpl(
          CustodyListener(),
          now: () => now,
          freeDiskBytes: () async => 4 * 1024 * 1024 * 1024,
          uploadGate: SyncUploadGate(
            limiter: SyncRateLimiter.instance,
            fairUseStatusLoader: () async => null,
            clock: () => now,
            uploader: (
              files, {
              onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation,
            }) async {
              uploads.add([for (final f in files) f.uri.pathSegments.last]);
              payloads.add([for (final f in files) (await f.readAsBytes())[4]]);
              debugPrint('POST bp_${uploads.length} paths=${uploads.last} markers=${payloads.last}');
              return UploadFilesResult.queued('bp_${uploads.length}');
            },
          ),
          serverCancel: (job) async {
            cancellations.add(job);
            debugPrint('DELETE job=$job reply=${reply.name}');
            return SyncJobCancelResult(reply);
          },
          jobStatusFetcher: (_) async => const SyncJobFetch(SyncJobFetchOutcome.transient),
        );
        await ledger.loadForOnDeviceWorker();
        addTearDown(ledger.stop);

        final start = now.millisecondsSinceEpoch ~/ 1000 - 3600;
        final source = Wal(timerStart: start, codec: BleAudioCodec.opus, seconds: 1, device: 'synthetic');
        var nonce = 0;
        Future<Wal> record(int at, int marker) => ledger.persistDeviceChunk(
              source: source,
              frames: List.generate(100, (_) => [marker]),
              timerStart: at,
              admittedGeneration: ledger.sessionGeneration,
              nextCollisionSequence: () => ++nonce,
            );
        final first = await record(start, 11);
        final second = await record(collision ? start : start + 1, 22);
        final control = await record(start + 2, 33);
        final originals = [first, second, control];
        File file(Wal w) => File('${dir.path}/${w.filePath}');
        final bytes = {for (final w in originals) w: await file(w).readAsBytes()};
        Future<List<Wal>> snapshot(String stage) async {
          final rows = await ledger.getAllWals();
          final disk = <String>[];
          for (final w in originals) {
            final exists = await file(w).exists();
            if (exists) expect(await file(w).readAsBytes(), bytes[w]);
            disk.add('${w.filePath}=${exists ? "${bytes[w]!.length}B#${bytes[w]![4]}" : "absent"}');
          }
          debugPrint(
              '$stage disk=$disk ledger=${rows.map((w) => "${w.filePath}:${w.id}:${w.status.name}:${w.jobId}").toList()}');
          return rows;
        }

        expect(first.id == second.id, collision);
        expect(first.id, isNot(control.id));
        expect(originals.map((w) => w.filePath).toSet(), hasLength(3));
        expect(originals.map((w) => w.ownerUid), everyElement('owner'));
        expect(bytes.values.map((b) => b[4]), [11, 22, 33]);
        await snapshot('WRITTEN');
        await ledger.syncAll();
        final sent = await snapshot('UPLOADED');
        expect(uploads.single, unorderedEquals(originals.map((w) => w.filePath)));
        expect(payloads.single, unorderedEquals([11, 22, 33]));
        expect(sent, hasLength(3));
        expect(sent.map((w) => w.status), everyElement(WalStatus.uploaded));
        expect(sent.map((w) => w.jobId), everyElement('bp_1'));

        final result = await ledger.deleteWal(sent.singleWhere((w) => w.filePath == first.filePath));
        final after = await snapshot('AFTER_DELETE');
        expect(cancellations, ['bp_1']);
        expect(result?.outcome, reply);
        expect(await file(first).exists(), isFalse);
        expect(after.map((w) => w.filePath), isNot(contains(first.filePath)));
        final unselected = after.singleWhere((w) => w.filePath == control.filePath);
        expect(unselected.status, WalStatus.miss);
        expect(unselected.jobId, isNull);
        expect(await file(control).readAsBytes(), bytes[control]);
        final secondPreserved = await file(second).exists();
        final secondRequeued =
            after.any((w) => w.filePath == second.filePath && w.status == WalStatus.miss && w.jobId == null);

        now = now.add(const Duration(minutes: 30));
        await ledger.syncAll();
        final retried = await snapshot('NEXT_SYNC');
        expect(payloads, hasLength(2));
        expect(payloads.last, contains(33));
        expect(payloads.last, isNot(contains(11)));
        expect(retried.singleWhere((w) => w.filePath == control.filePath).jobId, 'bp_2');
        expect(secondPreserved, isTrue, reason: 'same Wal.id must not erase the second device file');
        expect(secondRequeued, isTrue);
        expect(payloads.last, unorderedEquals([22, 33]));
        expect(retried.singleWhere((w) => w.filePath == second.filePath).jobId, 'bp_2');
      });
    }
  }
}
