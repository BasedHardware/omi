import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/native_recording_intake.dart';
import 'package:omi/services/wals/orphan_audio_export.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';
import '../support/wal_audio_proof.dart';

void main() {
  test('storage cleanup after sign-out leaves held originals and another account’s capture directory untouched',
      () async {
    final documents = await custodyDirectory();
    final prefs = SharedPreferencesUtil();
    final first = await configureNativeRecordingDirectory();
    var now = DateTime.utc(2027, 3);
    var legacy = true;
    var free = 4 * 1024 * 1024 * 1024;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    final sync = LocalWalSyncImpl(
      CustodyListener(),
      now: () => now,
      freeDiskBytes: () async => free,
      retentionV2Off: () => legacy,
      retentionPayload: () async => null,
      orphanForeground: () => true,
      orphanReclaimOff: () async => false,
      orphanRecoveryOff: () async => true,
      orphanReclaimTelemetry: (_) {},
    );
    addTearDown(() async {
      await sync.stop();
      (await sync.indexWorkerForTesting)?.close();
      WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
      await WalFileManager.resetIndexStoreForTesting();
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
          .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
      await documents.delete(recursive: true);
    });
    sync.start();
    await sync.walReady;
    await sync.intakeNativeRecordings();
    await sync.retentionSweepInFlightForTesting;

    // The writer finished one file and was still writing another when the account left.
    final old = now.millisecondsSinceEpoch ~/ 1000 - 60;
    final held = '${documents.path}/audio_omibatch_pcm16_16000_1_fs160_$old.bin';
    final limitless = '${documents.path}/audio_omibatchlimitless_opus_fs320_16000_1_fs320_$old.bin';
    final sealed = '${first.path}/audio_omibatchphone_pcm16_16000_1_fs160_$old.bin';
    final open = '${first.path}/audio_omibatchoverflow_pcm16_16000_1_fs160_$old.bin';
    final protected = <String, List<int>>{
      held: [1, 0, 0, 0, 7],
      '$held.part': [1, 0, 0, 0, 8],
      '$held.hold': [],
      limitless: [1, 0, 0, 0, 12],
      '$limitless.part': [1, 0, 0, 0, 13],
      sealed: [1, 0, 0, 0, 9],
      '$open.part': [1, 0, 0, 0, 10],
    };
    for (final entry in protected.entries) {
      final file = await File(entry.key).writeAsBytes(entry.value);
      await file.setLastModified(now);
    }
    final receipt = '${first.path}/.owner.json';
    protected[receipt] = await File(receipt).readAsBytes();

    Future<void> verify(String stage, {List<String> exports = const []}) async {
      final offered = await ownerUnknownAudioForExport(sync, now: () => now);
      expect(offered.map((file) => file.path), exports, reason: stage);
      for (final entry in protected.entries) {
        expect(await File(entry.key).readAsBytes(), entry.value, reason: '$stage: ${entry.key}');
      }
      expect(await File('$held.owner.json').exists(), isFalse, reason: stage);
      expect(await File('$limitless.owner.json').exists(), isFalse, reason: stage);
      for (final rows in sync.recordingInventorySnapshot.values) {
        expect(rows.map((row) => row.filePath), everyElement(anyOf(isNull, startsWith('control_'))), reason: stage);
      }
    }

    sync.clearUserData(ownerUid: prefs.uid);
    await sync.playbackCopyIdle;
    await clearPreferencesForSignOut();
    expect(prefs.uid, isEmpty);
    await verify('sign-out');

    now = now.add(const Duration(seconds: orphanReclaimAgeSeconds + 31 * Duration.secondsPerDay));
    prefs.uid = 'other';
    final second = await configureNativeRecordingDirectory();
    expect(second.path, isNot(first.path));
    protected['$open.hold'] = [];
    await sync.intakeNativeRecordings();
    await verify('new account');
    expect(await sync.getAllWals(), isEmpty);

    // Each cleanup must remove its own eligible copy on disk.
    Future<File> confirmed(int days) async {
      final end = now.subtract(Duration(days: days)).millisecondsSinceEpoch ~/ 1000;
      final name = 'control_$end.bin';
      final file = await File('${documents.path}/$name').writeAsBytes([1]);
      await sync.addExternalWal(
        Wal(
          timerStart: end - 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          storage: WalStorage.disk,
          status: WalStatus.synced,
          syncedAt: end,
          audioEvidence: WalAudioEvidence.serverAudio,
          custodyDigest: confirmedDigest([1]),
          filePath: name,
        ),
        admittedGeneration: sync.sessionGeneration,
      );
      return file;
    }

    prefs.localAudioRetention = SharedPreferencesUtil.localAudioRecent;
    final expired = await confirmed(31);
    final fresh = await confirmed(0);
    expect(await sync.applySyncedCopyRetention(), 1);
    expect(await expired.exists(), isFalse);
    await verify('30-day retention');

    expect(await fresh.exists(), isTrue);
    await sync.deleteAllSyncedWals();
    expect(await fresh.exists(), isFalse);
    await verify('Free up space');

    final orphan =
        await File('${documents.path}/audio_pendant_opus_fs320_16000_1_fs320_$old.bin').writeAsBytes([1, 0, 0, 0, 11]);
    await orphan.setLastModified(DateTime.fromMillisecondsSinceEpoch(old * 1000));
    await verify('Save All', exports: [orphan.path]);
    await sync.reclaimOrphanAudio();
    expect(await orphan.exists(), isFalse);
    await sync.intakeNativeRecordings();
    await verify('orphan cleanup and repeat intake');
    expect(await sync.getAllWals(), isEmpty);

    // Check the control first, then block a recording write to trigger low-space cleanup.
    legacy = false;
    final recent = await confirmed(2);
    expect(await sync.applySyncedCopyRetention(), 0);
    expect(await recent.exists(), isTrue);
    free = 0;
    sync.setDeviceInfo('devkit-1', 'Omi DevKit');
    final frame = sync.onFrameCaptured(WalFrame(payload: [42, 0], syncKey: FrameSyncKey([0, 0, 0])));
    await sync.finalizeCurrentSession();
    await sync.retentionSweepInFlightForTesting;
    expect(await recent.exists(), isFalse);
    expect((await sync.getAllWals()).single.data, [frame.payload]);
    await verify('low space');
    free = 4 * 1024 * 1024 * 1024;
  });
}
