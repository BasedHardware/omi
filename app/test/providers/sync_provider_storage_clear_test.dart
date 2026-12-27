import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/ring_drain_policy.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_syncs.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  void onWalUpdated() {}
}

/// The pendant's 11 h ring: a reader that runs until cancelled and refuses a
/// clear while it reads, as the real reader does.
class _Ring extends RingStorageSyncImpl {
  _Ring() : super(_Listener());

  final events = <String>[];
  Completer<void>? _read;
  int reads = 0;
  final pending = Wal(
    timerStart: 1704067200,
    codec: BleAudioCodec.opus,
    seconds: 11 * 3600,
    storage: WalStorage.sdcard,
    status: WalStatus.miss,
    fileNum: -1,
    device: 'pendant',
  );

  void finishRead() {
    final read = _read;
    if (read != null && !read.isCompleted) read.complete();
  }

  @override
  bool get isSyncing => _read != null;
  @override
  Future<void> refreshWalsFromDevice() async {}
  @override
  Future<List<Wal>> getMissingWals() async => pending.status == WalStatus.miss ? [pending] : [];
  @override
  Future<SyncLocalFilesResponse?> syncAll({IWalSyncProgressListener? progress, bool manual = false}) async {
    reads++;
    final read = _read = Completer<void>();
    await read.future;
    _read = null;
    return null;
  }

  @override
  void cancelSync() => finishRead();

  @override
  Future<void> deleteAllPendingWals() async {
    if (isSyncing) {
      events.add('clear-refused');
      return;
    }
    events.add('clear');
    pending.status = WalStatus.synced;
  }
}

class _Service implements IWalService {
  _Service(this.syncs);
  final WalSyncs syncs;
  @override
  dynamic getSyncs() => syncs;
  @override
  void start() {}
  @override
  Future<void> stop() async {}
  @override
  void subscribe(IWalServiceListener subscription, Object context) {}
  @override
  void unsubscribe(Object context) {}
}

SyncUploadGate _offlineGate() => SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        throw StateError('unexpected upload in storage-clear test');
      },
      fairUseStatusLoader: () async => {'stage': 'none'},
    );

Future<void> _settle() async {
  for (var i = 0; i < 5; i++) {
    await Future<void>.delayed(Duration.zero);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory tempDir;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    tempDir = await Directory.systemTemp.createTemp('storage_clear_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => ['getApplicationDocumentsDirectory', 'getApplicationCacheDirectory'].contains(call.method)
          ? tempDir.path
          : null,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    if (tempDir.existsSync()) await tempDir.delete(recursive: true);
  });

  test('deleting not-uploaded audio per place stops an active pendant read, clears only that place, then resumes',
      () async {
    if (!ringDrainRecoveryEnabled) return;
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal phoneWal(int ago, WalStatus status) => Wal(
          timerStart: now - ago,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: status,
          storage: WalStorage.disk,
          device: 'phone',
          syncedAt: status == WalStatus.synced ? now - ago : 0,
          uploadedAt: status == WalStatus.synced ? now - ago : 0,
          audioEvidence: status == WalStatus.synced ? WalAudioEvidence.serverAudio : null,
        );
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    final waiting = [phoneWal(600, WalStatus.miss), phoneWal(540, WalStatus.miss)];
    final uploaded = phoneWal(300, WalStatus.synced);
    // Accepted by the server, not settled: not "not uploaded", and its row is
    // the only handle reconciliation has on the job.
    final accepted = phoneWal(240, WalStatus.uploaded);
    phone.testWals = [...waiting, uploaded, accepted];
    final ring = _Ring();
    final syncs = WalSyncs(_Listener(), phoneSync: phone, ringSync: ring);
    final pendant = BtDevice(id: 'pendant', name: 'Omi', type: DeviceType.omi, rssi: -40);
    syncs.setDevice(pendant, firmwareVersion: '3.0.21');
    syncs.configureRingDrain(() => true);
    await _settle();
    expect(ring.isSyncing, isTrue, reason: 'the drain is reading the pendant when the user opens Manage Storage');

    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(() {
      ring.finishRead();
      syncs.disableRingDrain();
      provider.dispose();
    });
    await provider.initialized;
    expect(provider.storageAmounts.devicePendingSeconds, 11 * 3600);
    expect(provider.storageAmounts.phonePendingSeconds, 120);

    final phases = <StorageClearPhase>[];
    final onPhone = await provider.clearStorage(
      StorageClearScope.notUploadedPhone,
      firmwareVersion: '3.0.21',
      onProgress: (p) => phases.add(p.phase),
    );

    expect(ring.events, isEmpty, reason: "deleting the phone's audio leaves the pendant's copy alone");
    expect(onPhone.complete, isTrue);
    expect(onPhone.deletedSeconds, 120);
    expect(phases.first, StorageClearPhase.stopping);
    expect(phases, contains(StorageClearPhase.deleting));
    expect(phases.last, StorageClearPhase.verifying);
    expect(provider.allWals, unorderedEquals([ring.pending, uploaded, accepted]));
    expect(provider.storageAmounts.devicePendingSeconds, 11 * 3600);
    expect(syncs.transfersHeldForClear, isFalse, reason: 'the hold is released on the way out');

    final onOmi = await provider.clearStorage(StorageClearScope.notUploadedOmi, firmwareVersion: '3.0.21');

    expect(ring.events, ['clear'], reason: 'the read stopped before the ring clear, so it was not refused');
    expect(onOmi.complete, isTrue);
    expect(onOmi.deletedSeconds, 11 * 3600);
    expect(provider.allWals, unorderedEquals([uploaded, accepted]), reason: 'uploaded audio is not part of this scope');
    expect(syncs.transfersHeldForClear, isFalse);

    final readsBefore = ring.reads;
    ring.pending.status = WalStatus.miss; // the pendant kept recording
    unawaited(syncs.wakeRingDrain());
    await _settle();
    expect(ring.reads, readsBefore + 1, reason: 'the drain resumes after the clear');
  });

  test('saved conversation backups are their own clear, apart from audio not uploaded yet and Free up space', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal phoneOnly(int ago, {String? conversation, bool recovery = false, bool recordWait = false}) => Wal(
          timerStart: now - ago,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'phone',
          onDeviceOnly: true,
          capturedOnDeviceOnly: true,
          conversationId: conversation,
          keptForTranscriptRecovery: recovery,
          recordWaitCopy: recordWait,
        );
    final backup = phoneOnly(900, conversation: 'saved');
    // Copies that may still hold speech the conversation lacks stay with "Not uploaded yet".
    final recovery = phoneOnly(840, conversation: 'partial', recovery: true);
    final recordWait = phoneOnly(780, conversation: 'waiting', recordWait: true);
    final untranscribed = phoneOnly(720);
    final cloud = Wal(
        timerStart: now - 660,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone');
    final uploaded = Wal(
        timerStart: now - 300,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'phone',
        syncedAt: now - 300,
        uploadedAt: now - 300,
        audioEvidence: WalAudioEvidence.serverAudio);
    expect(backup.processing, WalProcessing.phoneBackup);
    expect([recovery, recordWait].map((w) => w.processing), everyElement(WalProcessing.phoneBackup));
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    phone.testWals = [backup, recovery, recordWait, untranscribed, cloud, uploaded];
    final syncs = WalSyncs(_Listener(), phoneSync: phone);
    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;

    final amounts = provider.storageAmounts;
    expect(amounts.savedBackupSeconds, 60);
    expect(amounts.savedBackupCount, 1);
    expect(amounts.phonePendingCount, 4);
    expect(amounts.uploadedCount, 0, reason: 'neither a backup nor a synced original is disposable');
    expect(amounts.allCount, 6);
    expect(storageClearScopeOf(backup), StorageClearScope.savedBackups);
    expect(storageClearTargets(provider.allWals, StorageClearScope.uploaded, ownerUid: 'owner'), isEmpty);

    final pending = await provider.clearStorage(StorageClearScope.notUploadedPhone);
    expect(pending.complete, isTrue);
    expect(pending.deletedSeconds, 240);
    expect(provider.allWals, unorderedEquals([backup, uploaded]));

    final backups = await provider.clearStorage(StorageClearScope.savedBackups);
    expect(backups.complete, isTrue);
    expect(backups.deletedSeconds, 60);
    expect(provider.allWals, [uploaded]);
    expect(syncs.transfersHeldForClear, isFalse);
  });

  test('freeing space leaves uploaded originals alone and never stops the pendant read', () async {
    if (!ringDrainRecoveryEnabled) return;
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    final waiting = Wal(
        timerStart: now - 600,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone');
    final uploaded = Wal(
        timerStart: now - 300,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'phone',
        syncedAt: now - 300,
        uploadedAt: now - 300,
        audioEvidence: WalAudioEvidence.serverAudio);
    phone.testWals = [waiting, uploaded];
    final ring = _Ring();
    final syncs = WalSyncs(_Listener(), phoneSync: phone, ringSync: ring);
    syncs.setDevice(BtDevice(id: 'pendant', name: 'Omi', type: DeviceType.omi, rssi: -40), firmwareVersion: '3.0.21');
    syncs.configureRingDrain(() => true);
    await _settle();
    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(() {
      ring.finishRead();
      syncs.disableRingDrain();
      provider.dispose();
    });
    await provider.initialized;
    final outcome = await provider.clearStorage(StorageClearScope.uploaded);

    expect(outcome.complete, isTrue);
    expect(outcome.deletedSeconds, 0);
    expect(ring.isSyncing, isTrue, reason: 'nothing that is lost by deleting was touched');
    expect(provider.allWals, containsAll([ring.pending, waiting]));
    expect(provider.allWals, contains(uploaded));
  });

  test('Free up space deletes only playback cache, then Delete everything removes all owned originals', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    final serverConfirmed = Wal(
      timerStart: now - 600,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'phone',
      syncedAt: now - 500,
      audioEvidence: WalAudioEvidence.serverAudio,
    );
    final playback = Wal(
      timerStart: now - 480,
      codec: BleAudioCodec.opus,
      seconds: 30,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'phone',
      playbackCopy: true,
      filePath: 'omi_playback/extra.bin',
      ownerUid: 'owner',
    );
    final transcriptOnlyRecent = Wal(
      timerStart: now - 3 * 86400,
      codec: BleAudioCodec.opus,
      seconds: 120,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'phone',
      conversationId: 'conv-1',
      syncedAt: now - 3 * 86400,
      audioEvidence: WalAudioEvidence.transcriptOnly,
    );
    final legacyUnproven = Wal(
      timerStart: now - 2 * 86400,
      codec: BleAudioCodec.opus,
      seconds: 45,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'phone',
      conversationId: 'conv-2',
      syncedAt: now - 2 * 86400,
    );
    final transcriptOnlyExpired = Wal(
      timerStart: now - 61 * 86400,
      codec: BleAudioCodec.opus,
      seconds: 90,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'phone',
      conversationId: 'conv-3',
      syncedAt: now - 61 * 86400,
      audioEvidence: WalAudioEvidence.transcriptOnly,
    );
    phone.testWals = [serverConfirmed, playback, transcriptOnlyRecent, legacyUnproven, transcriptOnlyExpired];
    for (final wal in phone.testWals) {
      wal.filePath ??= 'audio_${wal.timerStart}.bin';
      final file = File('${tempDir.path}/${wal.filePath}');
      await file.parent.create(recursive: true);
      await file.writeAsBytes([1, 2, 3]);
    }
    final syncs = WalSyncs(_Listener(), phoneSync: phone, ringSync: RingStorageSyncImpl(_Listener()));
    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;

    expect(provider.storageAmounts.uploadedCount, 1);
    expect(provider.storageAmounts.uploadedSeconds, 30);
    expect(provider.storageAmounts.allCount, 5);
    expect(provider.storageAmounts.allSeconds, 345);

    final freeUp = await provider.clearStorage(StorageClearScope.uploaded);
    expect(freeUp.complete, isTrue);
    expect(freeUp.targetCount, 1);
    expect(freeUp.targetSeconds, 30);
    expect(freeUp.deletedSeconds, 30);
    final originals = [serverConfirmed, transcriptOnlyRecent, legacyUnproven, transcriptOnlyExpired];
    expect(provider.allWals, unorderedEquals(originals));
    expect(await File('${tempDir.path}/${playback.filePath}').exists(), isFalse);
    for (final row in originals) {
      expect(await File('${tempDir.path}/${row.filePath}').readAsBytes(), [1, 2, 3]);
    }
    expect(provider.storageAmounts.uploadedCount, 0);
    expect(provider.storageAmounts.uploadedSeconds, 0);
    expect(provider.storageAmounts.allCount, 4);
    expect(provider.storageAmounts.allSeconds, 315);

    final deleteAll = await provider.clearStorage(StorageClearScope.all);
    expect(deleteAll.complete, isTrue);
    expect(deleteAll.targetCount, 4);
    expect(deleteAll.deletedSeconds, 315);
    expect(provider.allWals, isEmpty);
    for (final row in originals) {
      expect(await File('${tempDir.path}/${row.filePath}').exists(), isFalse);
    }
  });

  test(
    'Crossing the 60-day cutoff cannot turn either original into a disposable copy',
    () async {
      // 200 days in the past relative to wall-clock DateTime.now(): only consistent ledger clock keeps it <60d.
      final baseNow = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 200 * 86400;
      var clock = DateTime.fromMillisecondsSinceEpoch(baseNow * 1000);
      final phone = LocalWalSyncImpl(
        _Listener(),
        uploadGate: _offlineGate(),
        now: () => clock,
        persistWals: (_) async {},
      );
      // 59d 23h 59m 55s old at baseNow (5s before 60d cutoff).
      final onBoundary = Wal(
        timerStart: baseNow - 60 * 86400 + 5 - 60,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'phone',
        conversationId: 'conv-boundary',
        syncedAt: baseNow - 59 * 86400,
        audioEvidence: WalAudioEvidence.transcriptOnly,
      );
      final confirmed = Wal(
        timerStart: baseNow - 300,
        codec: BleAudioCodec.opus,
        seconds: 30,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'phone',
        syncedAt: baseNow - 200,
        audioEvidence: WalAudioEvidence.serverAudio,
      );
      phone.testWals = [onBoundary, confirmed];
      final syncs = WalSyncs(_Listener(), phoneSync: phone, ringSync: RingStorageSyncImpl(_Listener()));
      final provider = SyncProvider(
        walService: _Service(syncs),
        uploadGate: _offlineGate(),
        startBackgroundSync: false,
      );
      addTearDown(provider.dispose);
      await provider.initialized;

      // A completed upload and a transcript are both insufficient.
      expect(provider.storageAmounts.uploadedCount, 0);
      expect(provider.storageAmounts.uploadedSeconds, 0);

      final clearAtBoundary = await provider.clearStorage(StorageClearScope.uploaded);
      expect(clearAtBoundary.complete, isTrue);
      expect(clearAtBoundary.targetCount, 0);
      expect(clearAtBoundary.deletedSeconds, 0);
      expect(provider.allWals, [onBoundary, confirmed]);

      // Advancing the same test clock must not grant permission to erase bytes.
      clock = clock.add(const Duration(seconds: 10));
      expect(provider.storageAmounts.uploadedCount, 0);
      expect(provider.storageAmounts.uploadedSeconds, 0);
      final clearPastBoundary = await provider.clearStorage(StorageClearScope.uploaded);
      expect(clearPastBoundary.complete, isTrue);
      expect(clearPastBoundary.targetCount, 0);
      expect(clearPastBoundary.deletedSeconds, 0);
      expect(provider.allWals, [onBoundary, confirmed]);
    },
  );

  test('missing, mislabeled and shared files never report a successful hour freed', () async {
    Wal row(int start, String path, {bool copy = true, String? owner = 'owner'}) => Wal(
          timerStart: start,
          codec: BleAudioCodec.opus,
          seconds: 3600,
          status: WalStatus.synced,
          storage: WalStorage.disk,
          device: 'omi',
          playbackCopy: copy,
          filePath: path,
          ownerUid: owner,
          audioEvidence: WalAudioEvidence.serverAudio,
        );
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    final missing = row(10, 'missing.bin', copy: false);
    final mislabeled = row(20, 'real.bin');
    final foreign = row(30, 'omi_playback/other.bin', owner: 'other');
    final unknown = row(40, 'omi_playback/unknown.bin', owner: null);
    final duplicate = row(50, 'omi_playback/shared.bin');
    final ref = row(60, 'omi_playback/shared.bin', owner: 'other');
    final sharedOriginal = row(70, 'also-shared.bin', copy: false);
    final second = row(80, 'also-shared.bin', copy: false, owner: 'other');
    final absentCache = row(90, 'omi_playback/missing.bin');
    final existing = [mislabeled, foreign, unknown, duplicate, sharedOriginal];
    for (final wal in existing) {
      final file = File('${tempDir.path}/${wal.filePath}');
      await file.parent.create(recursive: true);
      await file.writeAsBytes([7, 8, 9]);
    }
    phone.testWals = [missing, ...existing, absentCache];
    phone.testForeignWals.addAll([ref, second]);
    final syncs = WalSyncs(_Listener(), phoneSync: phone);
    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;
    final clear = await provider.clearStorage(StorageClearScope.uploaded);
    expect(clear.deletedSeconds, 0);
    expect(clear.complete, isFalse);
    expect(provider.allWals, containsAll([missing, ...existing]));
    for (final row in existing) {
      expect(await File('${tempDir.path}/${row.filePath}').readAsBytes(), [7, 8, 9]);
    }
    final all = await provider.clearStorage(StorageClearScope.all);
    expect(all.deletedSeconds, 3600, reason: 'only the owner’s mislabeled real.bin was physically deleted');
    expect(await File('${tempDir.path}/real.bin').exists(), isFalse);
    for (final row in [foreign, unknown, duplicate, sharedOriginal]) {
      expect(await File('${tempDir.path}/${row.filePath}').readAsBytes(), [7, 8, 9]);
    }
    expect(provider.allWals, unorderedEquals([foreign, unknown]));
  });

  test('an upload started outside the coordinator is waited for, and a clear never deletes it', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    Wal waitingWal(int ago) => Wal(
        timerStart: now - ago,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone');
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    // A live-session retry calls phone.syncWal directly, outside WalSyncs.
    final uploading = waitingWal(600)..isSyncing = true;
    final idle = waitingWal(540);
    phone.testWals = [uploading, idle];
    final syncs = WalSyncs(_Listener(), phoneSync: phone, ringSync: _Ring());
    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(provider.dispose);
    await provider.initialized;

    final outcome = await provider.clearStorage(
      StorageClearScope.notUploadedPhone,
      settleTimeout: const Duration(milliseconds: 200),
    );
    expect(outcome.failed, isTrue);
    expect(phone.testWals, containsAll([uploading, idle]), reason: 'nothing is deleted while an upload runs');

    // Even inside a clear, the bulk delete never removes a recording mid-upload.
    await phone.deleteAllPendingWals(includeAccepted: false);
    expect(phone.testWals, [uploading]);
  });

  test('a transfer that will not stop in time aborts the clear and deletes nothing', () async {
    if (!ringDrainRecoveryEnabled) return;
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final phone = LocalWalSyncImpl(_Listener(), uploadGate: _offlineGate(), persistWals: (_) async {});
    final waiting = Wal(
        timerStart: now - 600,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'phone');
    phone.testWals = [waiting];
    final ring = _StuckRing();
    final syncs = WalSyncs(_Listener(), phoneSync: phone, ringSync: ring);
    syncs.setDevice(BtDevice(id: 'pendant', name: 'Omi', type: DeviceType.omi, rssi: -40), firmwareVersion: '3.0.21');
    syncs.configureRingDrain(() => true);
    await _settle();
    final provider = SyncProvider(walService: _Service(syncs), uploadGate: _offlineGate(), startBackgroundSync: false);
    addTearDown(() {
      ring.release();
      syncs.disableRingDrain();
      provider.dispose();
    });
    await provider.initialized;

    final outcome = await provider.clearStorage(StorageClearScope.notUploadedPhone,
        settleTimeout: const Duration(milliseconds: 300));

    expect(outcome.failed, isTrue);
    expect(outcome.deletedSeconds, 0);
    expect(ring.events, isEmpty, reason: 'no clear was sent while the read was still running');
    expect(provider.allWals, contains(waiting));
    expect(syncs.transfersHeldForClear, isFalse);
  });
}

/// A reader that ignores cancellation, as a wedged BLE read would.
class _StuckRing extends _Ring {
  @override
  void cancelSync() {}
  void release() => finishRead();
}
