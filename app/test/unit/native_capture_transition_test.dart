import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart' show listEquals;
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_sign_in.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';
import '../support/on_device_fakes.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  final ledgers = <LocalWalSyncImpl>[];
  late int uploads;
  late int transcripts;
  setUp(() async {
    dir = await custodyDirectory();
    uploads = 0;
    transcripts = 0;
  });
  tearDown(() async {
    for (final x in ledgers) {
      (await x.indexWorkerForTesting)?.close();
    }
    ledgers.clear();
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    walSqliteStoreOverride = false;
    await dir.delete(recursive: true);
  });
  Future<LocalWalSyncImpl> open(String uid) async {
    SharedPreferencesUtil().uid = uid;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    final ledger = LocalWalSyncImpl(
      CustodyListener(),
      freeDiskBytes: () async => 1 << 34,
      uploadGate: SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => {'stage': 'none'},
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
          uploads++;
          return UploadFilesResult.done(
            SyncLocalFilesResponse(
                audioDisposition: 'covered', newConversationIds: const [], updatedConversationIds: const []),
          );
        },
      ),
    );
    ledgers.add(ledger);
    await ledger.loadForOnDeviceWorker();
    expect(WalFileManager.sqliteIndexActive, walSqliteStoreOverride);
    return ledger;
  }

  Future<void> leave(LocalWalSyncImpl x) async {
    x.clearUserData();
    await x.playbackCopyIdle;
    await clearPreferencesForSignOut();
    SharedPreferencesUtil().uid = '';
    expect(await x.getAllWals(), isEmpty);
  }

  Future<void> attempt(LocalWalSyncImpl sync, bool local) async {
    if (local) {
      final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
      controller.debugActivate(settings: const OnDeviceSettings(enabled: true, keepEverythingOnDevice: true));
      final runner = OnDeviceRunner(
        sync: sync,
        controller: controller,
        publish: (_) {},
        emitUsage: (_) {},
        transcribeChunk: (bytes, language) async {
          transcripts++;
          return const OnDeviceBatchResult(engine: 'test', text: 'test', words: [OnDeviceWord('test', 0, 1)]);
        },
      );
      try {
        await runner.run(transcribeNow: true, forceOverflowScan: true);
      } finally {
        runner.dispose();
        controller.dispose();
      }
    } else {
      await sync.syncAll();
    }
  }

  for (final sqlite in [false, true]) {
    for (final local in [false, true]) {
      for (final flow in [
        'direct',
        'same',
        'switch',
        'return',
        'restart',
        'known',
        'unknown',
        'legacy',
        'upgrade',
        'upgradeAfterSwitch'
      ]) {
        test('unindexed capture $flow local=$local sqlite=$sqlite', () async {
          walSqliteStoreOverride = sqlite;
          var sync = await open('owner');
          final marker = local ? 'omibatchoverflow' : 'omibatchphoneauto';
          final name = 'audio_${marker}_pcm16_16000_1_fs160_1760000000.bin';
          final upgrade = flow.startsWith('upgrade');
          final legacy = upgrade || flow == 'known' || flow == 'unknown' || flow == 'legacy';
          final inbox = legacy ? dir : await configureNativeRecordingDirectory();
          final f = File('${inbox.path}/$name');
          final index = File('${dir.path}/omibatch_owners.json');
          if (flow == 'known') await index.writeAsString(jsonEncode({name: 'owner'}), flush: true);
          if (flow == 'unknown') await index.writeAsString(jsonEncode({name: ''}), flush: true);
          final bytes = <int>[
            for (int i = 0; i < 600; i++) ...[64, 1, 0, 0, ...List<int>.filled(320, i % 120)],
          ];
          await f.writeAsBytes(bytes, flush: true);
          expect(sync.nativeWalForFileName(name), isNull);
          if (flow != 'direct' && flow != 'upgrade') {
            if (flow == 'restart') {
              (await sync.indexWorkerForTesting)?.close();
              ledgers.remove(sync);
              SharedPreferencesUtil().uid = '';
            } else {
              await leave(sync);
            }

            sync = await open(flow == 'same' ? 'owner' : 'other');
            await configureNativeRecordingDirectory();
          }
          if (upgrade) {
            const start = 1760000000;
            await f.setLastModified(DateTime.fromMillisecondsSinceEpoch((start + 1) * 1000));
            await configureNativeRecordingDirectory();
            final same = flow == 'upgrade';
            if (!same) {
              // Even when the original directory is known, the newer login cannot adopt it.
              await SharedPreferencesUtil().saveString(originalBatchDirectoryKey, dir.path);
            }
            final owners = LegacyRecordingOwners({}, null,
                signIn: NativeRecordingSignIn(
                  read: (_) async => (auth: same ? start - 1200 : start + 60, issued: start + 300, current: () => true),
                  now: () => DateTime.fromMillisecondsSinceEpoch((start + 300) * 1000),
                  creation: (_) async => start,
                  containerCreation: (_) async => start - 3600,
                ));
            expect(
                await owners.resolve(f, name, SharedPreferencesUtil().uid, timerStart: start), same ? 'owner' : null);
          }

          Future<void> scan() async {
            if (local) {
              await intakeOnDeviceOverflow(sync, force: true);
            } else {
              await sync.intakeNativeRecordings();
            }
          }

          await scan();
          final first = await sync.getAllWals();
          final visible = first.any((w) => w.fileBasename.startsWith('audio_${marker}_'));
          final eligible = first.any(
            (w) =>
                w.fileBasename.startsWith('audio_${marker}_') &&
                (local ? w.processing.canRunLocally(overflowEnabled: true) : isAutoUploadEligible(w)),
          );
          if (flow == 'return') {
            await leave(sync);

            sync = await open('owner');
            await configureNativeRecordingDirectory();
            await scan();
          }
          final admitted =
              (await sync.getAllWals()).where((w) => w.fileBasename.startsWith('audio_${marker}_')).toList();
          if (admitted.isNotEmpty) {
            final copied = File('${dir.path}/${admitted.single.fileBasename}');
            expect(await copied.readAsBytes(), bytes);
          }
          await attempt(sync, local);
          final exists = await f.exists();
          final same = exists && listEquals(await f.readAsBytes(), bytes);
          final firstIsA = flow == 'direct' || flow == 'same' || flow == 'upgrade';
          final finalIsA = firstIsA || flow == 'return';
          if (!finalIsA) expect(same, true);
          expect(uploads, finalIsA && !local ? 1 : 0);
          expect(transcripts, finalIsA && local ? 1 : 0);
          expect(visible, firstIsA);
          expect(eligible, firstIsA);
          expect(admitted.length, finalIsA ? 1 : 0);
          if (finalIsA) expect(admitted.single.ownerUid, 'owner');
        });
      }
    }
  }
}
