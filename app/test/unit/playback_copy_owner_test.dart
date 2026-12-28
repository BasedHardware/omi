import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/audio_player_utils.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/custody_test_helpers.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  const share = MethodChannel('dev.fluttercommunity.plus/share');
  final audio = AudioPlayerUtils.instance;
  late Directory dir;
  late List<List<int>> shares;
  late int uploads;
  final ledgers = <LocalWalSyncImpl>[];
  const samples = [4, 0, 0, 0, 1, 2, 3, 4];

  setUp(() async {
    dir = await custodyDirectory();
    shares = [];
    uploads = 0;
    messenger.setMockMethodCallHandler(share, (call) async {
      for (final path in ((call.arguments as Map)['paths'] as List).cast<String>()) {
        shares.add((await File(path).readAsBytes()).sublist(44));
      }
      return '';
    });
  });
  tearDown(() async {
    messenger.setMockMethodCallHandler(share, null);
    for (final ledger in ledgers) {
      (await ledger.indexWorkerForTesting)?.close();
    }
    ledgers.clear();
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await WalFileManager.resetIndexStoreForTesting();
    walSqliteStoreOverride = false;
    await dir.delete(recursive: true);
  });

  Wal row(String name, String? owner, {bool copy = true, bool pending = false, int offset = 0}) => Wal(
        filePath: name,
        ownerUid: owner,
        device: 'pendant',
        storage: WalStorage.disk,
        seconds: 1,
        timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - 86400 + offset,
        status: pending ? WalStatus.miss : WalStatus.synced,
        codec: BleAudioCodec.pcm16,
        playbackCopy: copy,
        holdForUser: pending,
        totalFrames: 1,
      );

  Future<LocalWalSyncImpl> open(String uid) async {
    SharedPreferencesUtil().uid = uid;
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    final ledger = LocalWalSyncImpl(CustodyListener(),
        freeDiskBytes: () async => 1,
        uploadGate: SyncUploadGate(
            limiter: SyncRateLimiter.instance,
            fairUseStatusLoader: () async => {'stage': 'none'},
            uploader: (files,
                {onUploadProgress,
                conversationId,
                captureEvidence,
                recordingSessionId,
                audioStartSeconds,
                audioEndSeconds,
                claimLiveCapture = false,
                geolocation}) async {
              uploads++;
              return UploadFilesResult.done(
                  SyncLocalFilesResponse(newConversationIds: const [], updatedConversationIds: const []));
            }));
    ledgers.add(ledger);
    await ledger.loadForOnDeviceWorker();
    expect(WalFileManager.sqliteIndexActive, walSqliteStoreOverride);
    return ledger;
  }

  Future<void> leave(LocalWalSyncImpl ledger) async {
    ledger.clearUserData();
    await ledger.playbackCopyIdle;
    await pumpEventQueue();
    expect(await ledger.getAllWals(), isEmpty);
    SharedPreferencesUtil().uid = '';
  }

  for (final sqlite in [false, true]) {
    for (final owner in <String?>['owner', null, 'legacy', '', 'third']) {
      test('playback outside cache stays private through sign-out and restart (sqlite=$sqlite, owner=$owner)',
          () async {
        walSqliteStoreOverride = sqlite;
        await WalFileManager.init();
        final wal = row('audio_stale.bin', owner);
        final pending = row('audio_pending.bin', owner, pending: true, offset: 1);
        final file = File('${dir.path}/${wal.filePath}')..writeAsBytesSync(samples);
        final other = File('${dir.path}/${pending.filePath}')..writeAsBytesSync(samples);
        final link = LocalRecording.fromWal(wal, filePath: file.path, sizeBytes: samples.length);
        expect(await WalFileManager.saveWals([wal, pending]), true);

        final a = await open('owner');
        if (owner == 'owner') {
          expect(await audio.ensureAudioFileExists(wal), isNotNull);
          await audio.shareAsAudio(wal);
          expect(shares.single, samples.sublist(4));
          shares.clear();
        }
        await leave(a);

        for (final uid in ['another', 'owner']) {
          final ledger = await open(uid);
          final allowed = uid == owner;
          final provider = LocalRecordingsProvider(ledger: ledger, initialize: false);
          await provider.refresh();
          expect((await ledger.getAllWals()).map((w) => w.filePath),
              allowed ? unorderedEquals([wal.filePath, pending.filePath]) : isEmpty);
          expect(provider.recordings.length, allowed ? 1 : 0);
          expect(provider.canPlay(link), allowed);
          expect(audio.canPlayOrShare(wal), allowed);
          if (!allowed) {
            await provider.togglePlayback(link);
            await provider.share(link);
            await audio.togglePlayback(wal);
            expect(audio.currentPlayingId, isNull);
            expect(await audio.ensureAudioFileExists(wal), isNull);
            await expectLater(audio.shareAsAudio(wal), throwsException);
            expect(await audio.writeRecordingWav([wal], outputPath: '${dir.path}/blocked.wav'), isNull);
            expect(shares, isEmpty);
            await ledger.syncWal(wal: pending);
            await ledger.syncAll();
            expect(uploads, 0);
          } else {
            await provider.share(link);
            expect(shares.single, samples.sublist(4));
          }
          provider.dispose();
          expect(await file.readAsBytes(), samples);
          expect(await other.readAsBytes(), samples);
          expect((await WalFileManager.loadWals()).map((w) => w.ownerUid), [owner, owner]);
          await leave(ledger);
        }
      });
    }
    test('existing recordings remain visible after upgrade (sqlite=$sqlite)', () async {
      walSqliteStoreOverride = sqlite;
      await WalFileManager.init();
      final ordinary = [
        for (final (n, owner) in <String?>['owner', null, 'legacy'].indexed)
          row('audio_existing_$n.bin', owner, copy: false, pending: true, offset: n)
      ];
      for (final wal in ordinary) {
        await File('${dir.path}/${wal.filePath}').writeAsBytes(samples);
      }
      expect(await WalFileManager.saveWals(ordinary), true);
      final a = await open('owner');
      final provider = LocalRecordingsProvider(ledger: a, initialize: false);
      await provider.refresh();
      expect(provider.recordings.map((r) => r.fileName), unorderedEquals(ordinary.map((w) => w.filePath)));
      expect(provider.recordings.every(provider.canPlay), true);
      provider.dispose();
    });
  }
}
