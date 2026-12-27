import 'dart:io';
import 'package:crypto/crypto.dart';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/transcription_allowance_cache.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// The Offline Sync card counted "N recordings need attention" and offered a
/// Sync button that ran the automatic drain — which skips every one of those
/// recordings by design. A user with a recording whose retry budget was spent
/// pressed Sync and nothing happened, with no other way to move it.

class _Listener implements IWalSyncListener {
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}

  @override
  void onWalUpdated() {}
}

class _LocalSyncs {
  _LocalSyncs(this.phone);

  final LocalWalSyncImpl phone;
  int passes = 0;
  bool get isStorageSyncing => false;
  bool get isSdCardSyncing => false;

  Future<void> refreshWalsFromDevice({String? firmwareVersion}) async {}

  Future<List<Wal>> getAllWals() => phone.getAllWals();
  void Function()? onDelete;
  Future<dynamic> deleteWal(Wal wal) async {
    onDelete?.call();
    return phone.deleteWal(wal);
  }

  Future<dynamic> syncAll({IWalSyncProgressListener? progress}) {
    passes++;
    return phone.syncAll(progress: progress);
  }

  Future<dynamic> syncWal({required Wal wal, IWalSyncProgressListener? progress}) =>
      phone.syncWal(wal: wal, progress: progress);

  FlashSyncStallReason get flashStallReason => FlashSyncStallReason.none;
}

class _WalService implements IWalService {
  _WalService(this.syncs);

  final _LocalSyncs syncs;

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

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  late List<List<String>> uploads;
  Object? uploadFailure;
  late Duration ahead;
  late SyncUploadGate gate;
  late RecordingWaitDeferrals waits;
  late LocalWalSyncImpl localSync;
  late _LocalSyncs stores;
  SyncProvider? provider;

  void openPhone({bool persist = false}) {
    gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      recordingWaits: waits = RecordingWaitDeferrals(() => DateTime.now().add(ahead), persist: persist),
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads.add([for (final file in files) file.uri.pathSegments.last]);
        if (uploadFailure != null) throw uploadFailure!;
        return UploadFilesResult.queued('job-${uploads.length}');
      },
      fairUseStatusLoader: () async => {'stage': 'none'},
    );
    localSync = LocalWalSyncImpl(_Listener(), uploadGate: gate);
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();

    tempDir = await Directory.systemTemp.createTemp('needs_attention_retry_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory') return tempDir.path;
        return null;
      },
    );
    await WalFileManager.init();

    uploads = [];
    uploadFailure = null;
    ahead = Duration.zero;
    openPhone();
  });

  tearDown(() async {
    provider?.dispose();
    provider = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    SyncRateLimiter.instance.clear();
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  Future<Wal> diskWal(String name, {required int timerStart}) async {
    await File('${tempDir.path}/$name').writeAsBytes(List<int>.filled(64, 1));
    return Wal(
      timerStart: timerStart,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: name,
    );
  }

  Future<SyncProvider> start(List<Wal> wals) async {
    localSync.testWals = wals;
    final syncProvider = SyncProvider(
      walService: _WalService(stores = _LocalSyncs(localSync)),
      uploadGate: gate,
      startBackgroundSync: false,
    );
    provider = syncProvider;
    await syncProvider.initialized;
    return syncProvider;
  }

  for (final (code, sentAgain) in [
    ('record_capture_conflict', true),
    ('record_capture_privacy_blocked', false),
    ('record_capture_byok_conflict', false),
  ]) {
    test('with Auto-Sync off, 409 $code ${sentAgain ? 'is sent by Sync after a day' : 'stays held'}', () async {
      SharedPreferencesUtil().uid = 'owner';
      SharedPreferencesUtil().autoSyncOfflineRecordings = false;
      final wal = await diskWal('refused.bin', timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - 900);
      final syncProvider = await start([wal]);
      uploadFailure = SyncUploadHttpException.refused(http.Response('{"code":"$code"}', 409));
      await syncProvider.syncWal(wal);
      expect(uploads, hasLength(1));
      expect(wal.syncDisplayState, WalSyncDisplayState.uploadRejected);
      expect(syncProvider.terminallyFailedWalsCount, 1);
      expect(syncProvider.needsAttentionWalsCount, 0);
      expect(syncProvider.dueRefusals, isEmpty, reason: 'the gate would stop it now');
      await syncProvider.syncWalsAfterConfirmation();
      expect(uploads, hasLength(1));

      ahead = const Duration(hours: 25);
      expect(syncProvider.dueRefusals, sentAgain ? [wal] : isEmpty);
      uploadFailure = null;
      await syncProvider.syncWalsAfterConfirmation();
      expect(uploads, hasLength(sentAgain ? 2 : 1));
      expect(wal.status, sentAgain ? WalStatus.uploaded : WalStatus.miss);
      expect(syncProvider.dueRefusals, isEmpty);
    });
  }

  for (final status in [401, 403]) {
    test('Sync respects a $status stop after a conflict while sending new audio', () async {
      SharedPreferencesUtil().uid = 'owner';
      SharedPreferencesUtil().autoSyncOfflineRecordings = false;
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final row = await diskWal('conflict.bin', timerStart: now - 1800);
      final sync = await start([row]);
      uploadFailure = SyncUploadHttpException.refused(http.Response('{"code":"record_capture_conflict"}', 409));
      await sync.syncWal(row);
      ahead = const Duration(hours: 25);
      expect(sync.dueRefusals, [row]);
      uploadFailure = SyncUploadHttpException(status, 'sign in');
      await sync.syncWalsAfterConfirmation();
      expect(row.retryCount, walMaxAutoRetries);
      expect(sync.needsAttentionWalsCount, 1);
      expect(sync.dueRefusals, isEmpty);

      expect(sync.retryableAttentionWals, isEmpty);
      final reloaded = (await WalFileManager.loadWals()).single;
      reloaded.prepareManualRetry();
      expect(reloaded.retryCount, walMaxAutoRetries);
      await sync.retryNeedsAttentionWals();
      await sync.syncWal(row);
      expect(uploads, hasLength(2));
      final fresh = await diskWal('fresh.bin', timerStart: now - 600);
      localSync.testWals = [row, fresh];
      await sync.refreshWals();
      uploadFailure = null;
      await sync.syncWalsAfterConfirmation();
      expect(uploads, [
        ['conflict.bin'],
        ['conflict.bin'],
        ['fresh.bin']
      ]);
      expect(row.retryCount, walMaxAutoRetries);
    });
  }

  for (final guard in ['group wait', 'coverage pacing', 'user hold']) {
    test('a $guard alone stops a refused file from becoming due', () async {
      final prefs = SharedPreferencesUtil()..uid = 'owner-$guard';
      final row = (await diskWal('held.bin', timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - 900))
        ..recordingSessionId = 'recording'
        ..clearRecordWait(refused: true);
      if (guard == 'coverage pacing') {
        final coverage = WalCoverageWaits(DateTime.now, (key) => prefs.getString(key), prefs.saveString);
        await coverage.remember(
            prefs.uid,
            [
              {'name': row.filePath!, 'sha256': 'a' * 64}
            ],
            'bundle',
            null,
            1800);
      }
      final sync = await start([row]);
      expect(sync.derivedWals.listedFailed, [row]);
      if (guard != 'coverage pacing') expect(sync.dueRefusals, [row]);
      if (guard == 'group wait') {
        await waits.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(row))!}, 1800);
      }
      if (guard == 'user hold') row.holdForUser = true;
      expect(gate.isRecordingWaiting(filePath: row.filePath), isFalse);
      expect(sync.dueRefusals, isEmpty);
    });
  }

  test('Use this month’s minutes reaches the allowance ledger through the real provider', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final kept = (await diskWal('kept.bin', timerStart: now - 900))
      ..onDeviceOnly = true
      ..keptForAllowance = true;
    final private = (await diskWal('private.bin', timerStart: now - 600))..onDeviceOnly = true;
    final syncProvider = await start([kept, private]);
    expect(await syncProvider.uploadPhoneKeptAudio(), 1);
    expect(uploads, [
      ['kept.bin']
    ]);
    expect(private.onDeviceOnly, isTrue);
  });

  test('linked recordings wait for an upgrade; this month’s minutes ignore how long unlinked ones are', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    // The server charges speech, not length, so a balance shorter than the recordings holds none back.
    TranscriptionAllowanceCache.replace(
        const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'plan_allowance', remainingSeconds: 60));
    addTearDown(TranscriptionAllowanceCache.clear);
    final [linked, ...unlinked] = [
      for (final (name, age) in [('linked.bin', 90000), ('one.bin', 900), ('two.bin', 40000)])
        (await diskWal(name, timerStart: now - age))
          ..capturedOnDeviceOnly = false
          ..onDeviceOnly = true
          ..keptForAllowance = true
    ];
    linked.conversationId = 'conversation';
    final syncProvider = await start([linked, ...unlinked]);
    expect(syncProvider.derivedWals.phoneKeptSeconds, 120, reason: 'the card shows what its button sends');
    expect(await syncProvider.uploadPhoneKeptAudio(), 2);
    expect(linked.isLinkedAudioKept, isTrue);
    uploads.clear();
    await syncProvider.uploadLinkedAudioAfterUpgrade(null);
    expect(uploads, [
      ['linked.bin']
    ]);
  });

  test('the provider skips a phone-only backlog and sends only the reviewed historical files', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    SharedPreferencesUtil().uid = 'owner';
    TranscriptionAllowanceCache.replace(
        const TranscriptionAllowanceSnapshot(mode: 'managed', reason: 'support_credit', remainingSeconds: 6000));
    addTearDown(TranscriptionAllowanceCache.clear);
    final private = (await diskWal('private.bin', timerStart: now - 3 * 86400))
      ..capturedOnDeviceOnly = true
      ..onDeviceOnly = true
      ..ownerUid = 'owner'
      ..totalFrames = 3000;
    final copy = (await diskWal('copy.bin', timerStart: now - 600))
      ..capturedOnDeviceOnly = true
      ..onDeviceOnly = true
      ..ownerUid = 'owner'
      ..totalFrames = 3000
      ..conversationId = 'live';
    final syncProvider = await start([private, copy]);
    await syncProvider.drainForTesting();
    expect(uploads, isEmpty);
    expect(stores.passes, 0, reason: 'no eligible files means no empty sync pass');
    // The linked copy is a backup of a saved conversation, never audio waiting on the phone.
    expect(syncProvider.phoneOnlyPendingSeconds, 60);
    expect(syncProvider.derivedWals.phoneBackupSeconds, 60);
    final review = syncProvider.reviewPhoneRecordings(syncProvider.phoneReviewCandidates)!;
    expect(review.seconds, 60);
    expect(await syncProvider.confirmPhoneRecordings(review), isTrue);
    expect(uploads, [
      ['private.bin']
    ]);
    expect(copy.onDeviceOnly, isTrue);
  });

  test('saved wait ends when a single upload fails without a response', () async {
    final row = await diskWal('failed.bin', timerStart: DateTime.now().millisecondsSinceEpoch ~/ 1000 - 600)
      ..restoreFileWait(refused: false);
    final sync = await start([row]);
    uploadFailure = const SocketException('offline');
    await sync.syncWal(row);
    expect(uploads, hasLength(1));
    expect(row.retryCount, 1);
    expect(row.syncDisplayState, WalSyncDisplayState.retrying);
    row.retryCount = 0;
    expect(row.unresolvedFileWait, isFalse, reason: 'a new retry budget cannot revive the old display wait');
  });

  for (final code in [401, 403]) {
    test('saved wait does not cover a $code stop on index reload', () async {
      SharedPreferencesUtil().uid = 'owner';
      final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
      final row = await diskWal('paused.bin', timerStart: now - 600)
        ..ownerUid = 'owner'
        ..pauseForAuthentication(now);
      await WalFileManager.saveWals([row]);
      final saved = RecordingWaitDeferrals(DateTime.now, persist: true);
      await saved.defer({'wal:paused.bin'}, null, park: true, allowDailyRetry: true);
      final loaded = (await WalFileManager.loadWals()).single;
      expect(loaded.refusedByServer, isFalse);
      expect(loaded.unresolvedFileWait, isFalse);
      expect(loaded.syncDisplayState, WalSyncDisplayState.failed);
      expect(saved.isWaiting('wal:paused.bin'), isTrue);
    });
  }

  test('saved wait cannot hide a spent row after restart and Retry sends it once', () async {
    final prefs = SharedPreferencesUtil();
    prefs.uid = 'owner';
    prefs.autoSyncOfflineRecordings = false;
    final now = DateTime.now();
    final row = await diskWal('spent.bin', timerStart: now.millisecondsSinceEpoch ~/ 1000 - 600)
      ..ownerUid = prefs.uid
      ..retryCount = walMaxAutoRetries
      ..lastRetryAt = now.millisecondsSinceEpoch ~/ 1000;
    var clock = now.subtract(const Duration(days: 6));
    final saved = RecordingWaitDeferrals(() => clock, persist: true);
    await saved.defer({'wal:spent.bin'}, 30);
    clock = now.subtract(const Duration(days: 2));
    await saved.defer({'wal:spent.bin'}, null, park: true, allowDailyRetry: true);
    expect(row.syncDisplayState, WalSyncDisplayState.failed);
    await WalFileManager.saveWals([row]);

    // Reopen the durable index, wait ledger and provider with normal startup recovery.
    await WalFileManager.resetIndexStoreForTesting();
    await WalFileManager.init();
    openPhone(persist: true);
    localSync.start();
    addTearDown(() async => localSync.stop());
    await localSync.walReady;
    final sync = provider = SyncProvider(
      walService: _WalService(stores = _LocalSyncs(localSync)),
      uploadGate: gate,
      startRecovery: () async {},
    );
    await sync.initialized;
    final loaded = sync.allWals.single;
    expect(loaded, isNot(same(row)));
    expect(loaded.syncDisplayState, WalSyncDisplayState.failed);
    expect(sync.attentionWals, [loaded]);
    expect(sync.retryableAttentionWals, [loaded]);
    expect(uploads, isEmpty);
    await sync.retryNeedsAttentionWals();
    expect(uploads, [
      ['spent.bin']
    ]);
    expect(loaded.status, WalStatus.uploaded);
    expect(sync.attentionWals, isEmpty);
  });

  test('the Needs Attention retry uploads a recording whose automatic budget is spent', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final spent = (await diskWal('audio_spent.bin', timerStart: now - 600))
      ..retryCount = walMaxAutoRetries
      ..lastRetryAt = now - 60;
    final syncProvider = await start([spent]);

    expect(syncProvider.needsAttentionWalsCount, 1);
    expect(syncProvider.retryableAttentionWals, [spent]);

    // What the card's Sync used to do: the automatic drain skips it.
    await syncProvider.syncWals();
    expect(uploads, isEmpty);
    expect(spent.syncDisplayState, WalSyncDisplayState.failed);

    await syncProvider.retryNeedsAttentionWals();

    // Same re-arm as resetExhaustedAutoRetries: both retry fields cleared.
    expect(spent.lastRetryAt, 0);
    expect(uploads, [
      ['audio_spent.bin'],
    ]);
    expect(spent.status, WalStatus.uploaded);
    expect(syncProvider.retryableAttentionWals, isEmpty);
  });

  test('terminal recordings need attention but are never offered as retryable', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final tooOld = (await diskWal('audio_too_old.bin', timerStart: now - 600))..markOutsideRecoveryWindow();
    final syncProvider = await start([tooOld]);

    expect(syncProvider.needsAttentionWalsCount, 1);
    expect(syncProvider.retryableAttentionWals, isEmpty);

    await syncProvider.retryNeedsAttentionWals();

    expect(uploads, isEmpty);
    expect(tooOld.status, WalStatus.outsideRecoveryWindow);
  });

  test('a manual retry leaves quiet persisted refusals and permanent audio verdicts retained', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final rejected = (await diskWal('audio_refused.bin', timerStart: now - 600))..markUploadRejected();
    final restored = Wal.fromJson(rejected.toJson());
    final tooOld = (await diskWal('audio_expired.bin', timerStart: now - 900))..markOutsideRecoveryWindow();
    final localOnly = (await diskWal('audio_private.bin', timerStart: now - 1200))
      ..markUploadRejected()
      ..onDeviceOnly = true;
    final unsupported = (await diskWal('audio_unsupported.bin', timerStart: now - 1500))..markUnsupportedAudio();
    final syncProvider = await start([restored, tooOld, localOnly, unsupported]);

    await syncProvider.syncWals();
    expect(uploads, isEmpty, reason: 'automatic wakes must not re-arm historical refusals');
    expect(syncProvider.retryableAttentionWals, isEmpty);
    await syncProvider.retryNeedsAttentionWals();

    expect(uploads, isEmpty);
    expect(restored.status, WalStatus.uploadRejected);
    expect(restored.timerStart, rejected.timerStart);
    expect(tooOld.status, WalStatus.outsideRecoveryWindow);
    expect(localOnly.status, WalStatus.uploadRejected);
    expect(unsupported.status, WalStatus.unsupportedAudio);
    expect(File('${tempDir.path}/audio_refused.bin').existsSync(), isTrue);
  });

  test('a refusal does not create an error card or an immediate manual retry', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final wal = await diskWal('audio_card_retry.bin', timerStart: now - 600);
    final syncProvider = await start([wal]);
    uploadFailure = const SyncUploadHttpException(400, 'request refused');
    await syncProvider.syncWals();
    expect(wal.status, WalStatus.uploadRejected);
    expect(syncProvider.syncState.hasError, isFalse);

    uploadFailure = null;
    await syncProvider.retrySync();

    expect(uploads, [
      ['audio_card_retry.bin']
    ]);
    expect(wal.status, WalStatus.uploadRejected);
    expect(File('${tempDir.path}/audio_card_retry.bin').existsSync(), isTrue);
  });

  test('the error card retry never re-sends a too-large refusal', () async {
    // The failed sync the banner reports is the 413 itself: the bytes cannot
    // shrink, so the banner's Retry must skip it and leave the row's Delete
    // as the only way out.
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final wal = await diskWal('audio_card_too_large.bin', timerStart: now - 600);
    final syncProvider = await start([wal]);
    uploadFailure = const SyncUploadHttpException(413, 'Audio file is too large to upload');
    await syncProvider.syncWal(wal);
    expect(wal.status, WalStatus.uploadRejected);
    expect(wal.uploadRejectionReason, WalUploadRejection.tooLarge);
    expect(syncProvider.syncState.hasError, isFalse);
    expect(syncProvider.failedWal, isNull);

    uploadFailure = null;
    await syncProvider.retrySync();

    expect(uploads, hasLength(1), reason: 'a retry cannot change the bytes');
    expect(wal.status, WalStatus.uploadRejected);
  });

  test('deterministic refusals aggregate without requesting user attention', () async {
    // 413 is deterministic: the same bytes are the same size, so the card's
    // retry-all must skip it and leave it to the row's Delete.
    // Invalid dates can recover on the persisted daily/weekly schedule, never an immediate attention retry.
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final tooLarge = (await diskWal('audio_too_large.bin', timerStart: now - 600))
      ..markUploadRejected(reasonCode: WalUploadRejection.tooLarge);
    final invalidDate = (await diskWal('audio_bad_date.bin', timerStart: now - 900))
      ..markUploadRejected(reasonCode: WalUploadRejection.invalidCaptureTime);
    final syncProvider = await start([tooLarge, invalidDate]);

    expect(syncProvider.needsAttentionWalsCount, 0);
    expect(syncProvider.corruptedWals, isEmpty);
    expect(syncProvider.corruptedStatusCount, 0);
    expect(syncProvider.storageAmounts.allCount, 2,
        reason: 'an explicit storage clear still includes retained refusals');
    expect(syncProvider.refusalSummary.count, 2);
    expect(syncProvider.retryableAttentionWals, isEmpty);

    expect(invalidDate.refusalRetryDue(now), isFalse);
    await syncProvider.drainForTesting();
    await syncProvider.retryNeedsAttentionWals();

    expect(uploads, isEmpty);
    expect(invalidDate.status, WalStatus.uploadRejected);
    expect(tooLarge.status, WalStatus.uploadRejected, reason: 'a retry cannot change the bytes');
  });
  test('a verified copy cannot follow a change of owner', () async {
    final row = await diskWal('one.bin', timerStart: 1700000000);
    row
      ..ownerUid = 'first'
      ..clearRecordWait(refused: true)
      ..audioEvidence = WalAudioEvidence.serverAudio
      ..custodyDigest = sha256.convert(List.filled(64, 1)).toString();
    await row.verifyRefusalCopy();
    expect(row.verifiedRefusal, isTrue);
    row.ownerUid = 'second';
    expect(row.verifiedRefusal, isFalse);
  });

  test('a later deletion failure refreshes the list and reports incomplete', () async {
    final first = await diskWal('one.bin', timerStart: 1700000000);
    final second = await diskWal('two.bin', timerStart: 1700000060);
    final sync = await start([first, second]);
    var calls = 0;
    stores.onDelete = () {
      if (++calls == 2) throw StateError('second deletion failed');
    };
    final result = await sync.deleteRecordingFiles([RecordingDeleteTarget(first), RecordingDeleteTarget(second)]);
    expect(calls, 2);
    expect(result.complete, isFalse);
    expect(sync.allWals, [second]);
    expect(await File('${tempDir.path}/two.bin').exists(), isTrue);
  });

  test('a grouped delete cannot report success in a new session', () async {
    SharedPreferencesUtil().uid = 'owner';
    final row = await diskWal('one.bin', timerStart: 1700000000);
    final sync = await start([row]);
    stores.onDelete = () {
      SharedPreferencesUtil().uid = '';
      SharedPreferencesUtil().uid = 'owner';
    };
    final result = await sync.deleteRecordingFiles([RecordingDeleteTarget(row)]);
    expect(result.complete, isFalse);
    expect(result.answers, isEmpty);
  });

  for (final newJob in [true, false]) {
    test('provider cannot delete a replacement row even with the same file and id (job: $newJob)', () async {
      final row = (await diskWal('same.bin', timerStart: 1700000000))..clearRecordWait(refused: true);
      final sync = await start([row]);
      final confirmed = sync.allWals.single;
      final replacement = Wal.fromJson(row.toJson());
      if (newJob) {
        replacement
          ..status = WalStatus.uploaded
          ..jobId = 'new-job';
      }
      localSync.testWals = [replacement];
      await sync.deleteWal(confirmed);
      expect(sync.allWals.single, same(replacement));
      expect(await File('${tempDir.path}/same.bin').exists(), isTrue);
    });
  }

  for (final status in [400, 409, 413]) {
    test('only current bytes confirm a refused $status after index reload', () async {
      SharedPreferencesUtil().uid = 'owner';
      final row = await diskWal('same.bin', timerStart: 1700000000);
      if (status == 409) {
        row.clearRecordWait(refused: true);
      } else {
        row.markUploadRejected(statusCode: status);
      }
      row.audioEvidence = WalAudioEvidence.serverAudio;
      final file = File('${tempDir.path}/same.bin');
      row.custodyDigest = sha256.convert(await file.readAsBytes()).toString();
      await WalFileManager.saveWals([row]);
      final verified = (await WalFileManager.loadWals()).single;
      expect(verified.syncDisplayState, WalSyncDisplayState.waiting);
      expect(verified.verifiedRefusal, isTrue);
      final sync = await start([verified]);
      expect(sync.derivedWals.listedFailed, isEmpty);
      await file.writeAsBytes([...List.filled(63, 1), 2]);
      await sync.refreshWals();
      expect(sync.derivedWals.listedFailed, [verified]);
      expect(verified.syncDisplayState, WalSyncDisplayState.uploadRejected);
      final stale = (await WalFileManager.loadWals()).single;
      expect(stale.syncDisplayState, WalSyncDisplayState.uploadRejected);
      stale.custodyDigest = '?' * 64;
      await stale.verifyRefusalCopy();
      expect(stale.syncDisplayState, WalSyncDisplayState.uploadRejected);
    });
  }

  test('manual Sync includes due generic 400 only and keeps final or paced refusals out', () async {
    SharedPreferencesUtil().autoSyncOfflineRecordings = false;
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final due = (await diskWal('due.bin', timerStart: now - 900))..markUploadRejected(nowSeconds: now - 90000);
    final recent = (await diskWal('recent.bin', timerStart: now - 600))..markUploadRejected(nowSeconds: now - 3600);
    final large = (await diskWal('large.bin', timerStart: now - 400))
      ..markUploadRejected(statusCode: 413, reasonCode: WalUploadRejection.tooLarge, nowSeconds: now - 90000);
    final finalRow = (await diskWal('decode.bin', timerStart: now - 200))
      ..markUploadRejected(reasonCode: WalUploadRejection.audioDecodeFailed, nowSeconds: now - 90000);
    final sync = await start([due, recent, large, finalRow]);
    expect(sync.dueRefusals, [due]);
    await waits.defer({RecordingWaitDeferrals.key(filePath: due.filePath)!}, 1800);
    expect(sync.dueRefusals, isEmpty);
    ahead = const Duration(hours: 1);
    expect(sync.dueRefusals, [due]);
    await sync.syncWalsAfterConfirmation();
    expect(uploads, [
      ['due.bin']
    ]);
  });

  test('daily eligible refusal is picked up by the provider drain with no other work', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final refused = (await diskWal('daily.bin', timerStart: now - 600))..markUploadRejected(nowSeconds: now - 86401);
    final syncProvider = await start([refused]);
    await syncProvider.drainForTesting();
    expect(uploads, [
      ['daily.bin']
    ]);
    expect(refused.status, WalStatus.uploaded);
  });

  test('a cold start re-arms recordings whose transient retry budget was spent', () async {
    final now = DateTime.now().millisecondsSinceEpoch ~/ 1000;
    final spent = (await diskWal('audio_cold_start.bin', timerStart: now - 600))
      ..retryCount = walMaxAutoRetries
      ..lastRetryAt = now - 60;
    // A durable HTTP refusal keeps its clock across restarts; only the
    // transient miss class is re-armed.
    final refused = (await diskWal('audio_refused_restart.bin', timerStart: now - 700))
      ..markUploadRejected(nowSeconds: now - 60);

    localSync.start();
    await localSync.walReady;
    localSync.testWals = [spent, refused];
    addTearDown(() async => localSync.stop());
    // Keep the coordinator from draining anything in the background: this test
    // measures the startup re-arm itself, not a racing upload.
    SharedPreferencesUtil().autoSyncOfflineRecordings = false;
    final syncProvider = SyncProvider(
      walService: _WalService(stores = _LocalSyncs(localSync)),
      uploadGate: gate,
      startBackgroundSync: true,
      startRecovery: () async {},
    );
    provider = syncProvider;
    await syncProvider.initialized;
    await Future<void>.delayed(const Duration(milliseconds: 50));

    expect(spent.retryCount, 0, reason: 'startup grants the same fresh budget a connectivity restore does');
    expect(spent.lastRetryAt, 0);
    expect(spent.syncDisplayState, WalSyncDisplayState.waiting);
    expect(refused.status, WalStatus.uploadRejected, reason: 'refused rows keep their persisted refusal clock');
  });
}
