import '../support/wal_audio_proof.dart';
import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

/// Pendant playback copies: delivered live frames kept only for local playback, never custody
/// (ruling David 2026-11-29, CUSTODY rule 2 amendment).
void main() {
  late Directory cache;
  late LocalWalSyncImpl sync;
  Completer<File>? playbackCopyWriteStarted;
  Completer<void>? releasePlaybackCopyWrite;
  var enabled = true;
  var failWrites = false;

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? Directory.systemTemp.path : null,
    );
    await WalFileManager.init();
    cache = await Directory.systemTemp.createTemp('omi-playback-copy-');
    addTearDown(() => cache.delete(recursive: true));
    enabled = true;
    failWrites = false;
    playbackCopyWriteStarted = null;
    releasePlaybackCopyWrite = null;
    sync = LocalWalSyncImpl(
      _Listener(),
      freeDiskBytes: () async => 50 * 1024 * 1024 * 1024,
      playbackCopyEnabled: () => enabled,
      playbackCopyPath: (filePath) async {
        if (failWrites) throw const FileSystemException('disk full');
        return '${cache.path}/${filePath!.split('/').last}';
      },
      playbackCopyWrite: (path, bytes) async {
        final started = playbackCopyWriteStarted;
        if (started != null && !started.isCompleted) {
          started.complete(File(path));
          await releasePlaybackCopyWrite!.future;
        }
        await File(path).writeAsBytes(bytes, mode: FileMode.append);
      },
    );
    await sync.onAudioCodecChanged(BleAudioCodec.opus);
    sync.setDeviceInfo('omi-pendant-1', 'Omi');
  });

  /// [count] pendant frames (3-byte BLE keys), each delivered over the socket unless [delivered]
  /// is false.
  void capture(int count, {bool delivered = true, int from = 0}) {
    for (var i = from; i < from + count; i++) {
      final key = FrameSyncKey([i & 0xFF, (i >> 8) & 0xFF, 0]);
      sync.onFrameCaptured(WalFrame(payload: List<int>.filled(40, i & 0xFF), syncKey: key));
      if (delivered) sync.markFrameSynced(key);
    }
  }

  Future<void> settle() async {
    await sync.finalizeCurrentSession();
    await sync.playbackCopyIdle;
  }

  List<Wal> copies() => sync.testWals.where((wal) => wal.playbackCopy).toList();

  test('delivered pendant frames become one playback copy, not custody', () async {
    capture(300);
    await settle();
    final copy = copies().single;
    expect(copy.status, WalStatus.synced);
    expect(copy.syncedAt, 0, reason: 'never server-confirmed custody');
    expect(copy.totalFrames, 300);
    expect(copy.seconds, 3);
    expect(copy.filePath, startsWith('$walPlaybackCopyDirectory/audio_playback_'));
    expect(copy.id, startsWith('playback_'));
    expect(copy.countsAsPendingWork(), isFalse);
    final file = File('${cache.path}/${copy.filePath!.split('/').last}');
    expect(await file.length(), 300 * (4 + 40), reason: 'length-prefixed frames, the WAL layout');
    expect(sync.testWals.where((wal) => !wal.playbackCopy), isEmpty, reason: 'nothing entered custody');
  });

  test('frames the socket did not deliver stay custody, with no copy', () async {
    capture(200, delivered: false);
    await settle();
    expect(copies(), isEmpty);
    expect(sync.testWals.where((wal) => wal.status == WalStatus.miss), isNotEmpty);
  });

  test('a contiguous stream appends to the open copy', () async {
    capture(200);
    await settle();
    capture(200, from: 200);
    await settle();
    expect(copies(), hasLength(1));
    expect(copies().single.totalFrames, 400);
  });

  test('no copy without the 7-day policy or with the kill switch', () async {
    enabled = false;
    capture(200);
    await settle();
    expect(copies(), isEmpty);
  });

  test('a write failure drops the copy, never a frame or a custody file', () async {
    failWrites = true;
    capture(100);
    capture(50, delivered: false, from: 100);
    await settle();
    expect(copies(), isEmpty);
    expect(sync.testFrames, isEmpty, reason: 'every captured frame was consumed');
    expect(sync.testWals.where((wal) => wal.status == WalStatus.miss), isNotEmpty,
        reason: 'the undelivered frames still reached custody');
  });

  test('a copy is never stamped into a conversation or judged for transcript repair', () async {
    capture(200);
    await settle();
    await sync.stampConversationId(0, 'conv-1');
    expect(copies().single.conversationId, isNull);
    final outcome = await sync.confirmSessionTranscription(0, 'conv-1', transcriptSpans: const [(0, 1)]);
    expect(outcome.kept, 0);
    expect(copies().single.status, WalStatus.synced);
  });

  test('sign-out deletes copies instead of retiring them', () async {
    capture(200);
    await settle();
    final file = File('${cache.path}/${copies().single.filePath!.split('/').last}');
    expect(await file.exists(), isTrue);
    sync.clearUserData();
    expect(sync.testRetiredWals.where((wal) => wal.playbackCopy), isEmpty);
    for (var i = 0; i < 20 && await file.exists(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(await file.exists(), isFalse);
  });

  test('sign-out during a new copy write deletes its unindexed file', () async {
    final started = playbackCopyWriteStarted = Completer<File>();
    final release = releasePlaybackCopyWrite = Completer<void>();
    capture(200);
    await sync.finalizeCurrentSession();
    final file = await started.future;
    expect(copies(), isEmpty, reason: 'the row is not indexed until the write completes');

    sync.clearUserData();
    release.complete();
    await sync.playbackCopyIdle;

    expect(await file.exists(), isFalse, reason: 'sign-out must remove bytes from a stale write');
    expect(copies(), isEmpty);
    expect(sync.testRetiredWals.where((wal) => wal.playbackCopy), isEmpty);
  });

  test('retention deletes playback copies before any confirmed audio', () {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal row({required bool copy, required int endDaysAgo}) => Wal(
          timerStart: now - endDaysAgo * 86400 - 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          custodyDigest: confirmedDigest(),
          audioEvidence: copy ? null : WalAudioEvidence.serverAudio,
          syncedAt: copy ? 0 : now - 30 * 86400,
          playbackCopy: copy,
          filePath: copy ? '$walPlaybackCopyDirectory/a.bin' : 'b_$endDaysAgo.bin',
        );
    final confirmedOld = row(copy: false, endDaysAgo: 3);
    final copyNew = row(copy: true, endDaysAgo: 1);
    final chosen = const LocalAudioRetention(capBytes: 10).select(
      [confirmedOld, copyNew],
      nowSeconds: now,
      sizeOf: (_) => 10,
    );
    expect(chosen.first, copyNew, reason: 'over the cap, the copy goes first even though it is newer');
    expect(LocalAudioRetention.deletable(row(copy: true, endDaysAgo: 0)), isTrue);
  });

  test('a copy round-trips through the index as a copy', () {
    final copy = Wal(
      timerStart: 1764400000,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'omi-pendant-1',
      playbackCopy: true,
    );
    final restored = Wal.fromJson(copy.toJson());
    expect(restored.playbackCopy, isTrue);
    expect(restored.id, copy.id);
    expect(Wal.fromJson((Wal(timerStart: 1, codec: BleAudioCodec.opus, seconds: 1)).toJson()).playbackCopy, isFalse);
  });
}
