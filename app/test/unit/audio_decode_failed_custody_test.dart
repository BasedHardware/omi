import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/cv1_wal_repair_gate.dart';
import 'package:omi/services/wals/cv1_wal_repair.dart';
import 'package:omi/services/wals/legacy_ring_receipts.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/ring_storage_sync.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

List<List<int>> _brokenCv1Frames({int validCount = 60, int foreignSeed = 0x01}) {
  // Foreign first frame triggers cv1FrameIsForeign while valid 0xb8 frames after it
  // pass strict chain scan with at least cv1RepairMinFrames (50) frames.
  final foreign = [foreignSeed, 0xaa, 0xbb, 0xcc];
  final valid = List<int>.generate(40, (i) => i == 0 ? cv1LegacyOpusToc : (i + foreignSeed) % 256);
  return [foreign, for (var i = 0; i < validCount; i++) List<int>.of(valid)];
}

int _testDecode(List<int> frame) => frame.isNotEmpty && frame[0] == cv1LegacyOpusToc ? cv1FrameSamples : -1;

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory dir;
  late DateTime now;

  setUp(() async {
    now = DateTime.utc(2026, 12, 14, 12);
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    Cv1WalRepairGate.readFlag = (_) => false;
    dir = await Directory.systemTemp.createTemp('audio_decode_failed_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => dir.path,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    Cv1WalRepairGate.readFlag = null;
    SyncRateLimiter.instance.clear();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  LocalWalSyncImpl makeLedger(
    Future<UploadFilesResult> Function(List<File> files) uploader, {
    DateTime Function()? clock,
  }) {
    final gate = SyncUploadGate(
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
      }) =>
          uploader(files),
    );
    return LocalWalSyncImpl(
      _Listener(),
      now: clock ?? () => now,
      uploadGate: gate,
      freeDiskBytes: () async => 4 * 1024 * 1024 * 1024,
    );
  }

  test('single-file HTTP 400 audio_decode_failed stops resends, keeps file, and stays repair-eligible', () async {
    var calls = 0;
    final sync = makeLedger((files) async {
      calls++;
      throw const SyncUploadHttpException(
        400,
        'Audio file could not be processed by server',
        reasonCode: 'server_refused',
        serverCode: 'audio_decode_failed',
      );
    });
    final frames = _brokenCv1Frames();
    final source = Wal(
      timerStart: now.millisecondsSinceEpoch ~/ 1000 - 120,
      codec: BleAudioCodec.opusFS320,
      seconds: 0,
      device: 'cv1-pendant',
      deviceModel: 'Omi CV 1',
    );
    final wal = await sync.persistDeviceChunk(
      source: source,
      frames: frames,
      timerStart: source.timerStart,
      admittedGeneration: sync.sessionGeneration,
      nextCollisionSequence: () => 0,
    );
    final originalPath = '${dir.path}/${wal.filePath}';
    final originalBytes = await File(originalPath).readAsBytes();

    await sync.syncAll();
    expect(calls, 1);
    expect(wal.status, WalStatus.uploadRejected);
    expect(wal.uploadRejectionReason, 'audio_decode_failed');
    expect(wal.uploadRejectionStatusCode, 400);
    expect(wal.refusalRetryDue(now.millisecondsSinceEpoch ~/ 1000), isFalse);
    expect(wal.refusalRetryDue(now.add(const Duration(days: 1)).millisecondsSinceEpoch ~/ 1000), isFalse);
    expect(
      isAutoUploadEligible(wal, nowSeconds: now.add(const Duration(days: 1)).millisecondsSinceEpoch ~/ 1000),
      isFalse,
    );
    expect(LocalAudioRetention.deletable(wal), isFalse);
    expect(storageClearScopeOf(wal), StorageClearScope.all);
    expect(await File(originalPath).readAsBytes(), originalBytes);
    expect(cv1RepairCandidate(wal), isTrue);

    // Survives restart and never retries automatically over subsequent days.
    for (var day = 1; day <= 7; day++) {
      now = now.add(const Duration(days: 1));
      final reopened = makeLedger((_) async {
        calls++;
        throw StateError('should not upload');
      });
      await reopened.loadForOnDeviceWorker();
      await reopened.syncAll();
      expect(calls, 1, reason: 'day $day must not resend audio_decode_failed');
      final persisted = reopened.testWals.single;
      expect(persisted.status, WalStatus.uploadRejected);
      expect(persisted.uploadRejectionReason, 'audio_decode_failed');
      expect(cv1RepairCandidate(persisted), isTrue);
    }
  });

  test('repaired file from stopped audio_decode_failed WAL uploads normally', () async {
    final attempts = <List<String>>[];
    final sync = makeLedger((files) async {
      final names = files.map((f) => f.uri.pathSegments.last).toList();
      attempts.add(names);
      if (attempts.length == 1) {
        throw const SyncUploadHttpException(
          400,
          'Audio file could not be processed by server',
          reasonCode: 'server_refused',
          serverCode: 'audio_decode_failed',
        );
      }
      return UploadFilesResult.queued('repaired-job');
    });
    final t0 = now.millisecondsSinceEpoch ~/ 1000 - 120;
    final source = Wal(
      timerStart: t0,
      codec: BleAudioCodec.opusFS320,
      seconds: 0,
      device: 'cv1-pendant',
      deviceModel: 'Omi CV 1',
    );
    final original = await sync.persistDeviceChunk(
      source: source,
      frames: _brokenCv1Frames(validCount: 65),
      timerStart: t0,
      admittedGeneration: sync.sessionGeneration,
      nextCollisionSequence: () => 0,
    );

    await sync.syncAll();
    expect(attempts, hasLength(1));
    expect(original.status, WalStatus.uploadRejected);
    expect(original.uploadRejectionReason, 'audio_decode_failed');

    final report = (await sync.repairRefusedLegacyRingWals(decode: _testDecode))!;
    expect(report.outputs, 1);
    final repaired = sync.testWals.singleWhere((w) => !identical(w, original));
    expect(repaired.status, WalStatus.miss);

    await sync.syncAll();
    expect(attempts, hasLength(2));
    expect(attempts.last, [repaired.filePath]);
    expect(repaired.status, WalStatus.uploaded);
    expect(repaired.jobId, 'repaired-job');
    expect(original.status, WalStatus.uploadRejected);
    expect(File('${dir.path}/${original.filePath}').existsSync(), isTrue);
  });

  test('multi-file HTTP 400 audio_decode_failed still isolates so healthy siblings upload', () async {
    final attempts = <List<String>>[];
    final sync = makeLedger((files) async {
      final names = files.map((f) => f.uri.pathSegments.last).toList();
      attempts.add(names);
      if (names.length > 1 || names.contains('broken.bin')) {
        throw const SyncUploadHttpException(
          400,
          'Audio file could not be processed by server',
          reasonCode: 'server_refused',
          serverCode: 'audio_decode_failed',
        );
      }
      return UploadFilesResult.queued('healthy-job');
    });
    final t0 = now.millisecondsSinceEpoch ~/ 1000 - 120;
    await File('${dir.path}/broken.bin').writeAsBytes(encodeWalFrames(_brokenCv1Frames()));
    await File('${dir.path}/healthy.bin').writeAsBytes(encodeWalFrames(_brokenCv1Frames().sublist(1)));
    final broken = Wal(
      timerStart: t0,
      codec: BleAudioCodec.opusFS320,
      seconds: 2,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'cv1-pendant',
      ownerUid: 'owner-a',
      filePath: 'broken.bin',
    );
    final healthy = Wal(
      timerStart: t0 + 2,
      codec: BleAudioCodec.opusFS320,
      seconds: 2,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'cv1-pendant',
      ownerUid: 'owner-a',
      filePath: 'healthy.bin',
    );
    sync.testWals = [broken, healthy];

    await sync.syncAll();
    expect(attempts.first, unorderedEquals(['broken.bin', 'healthy.bin']));
    expect(broken.status, WalStatus.uploadRejected);
    expect(broken.uploadRejectionReason, 'audio_decode_failed');
    expect(broken.refusalRetryDue(now.add(const Duration(days: 1)).millisecondsSinceEpoch ~/ 1000), isFalse);
    expect(healthy.status, WalStatus.uploaded);
    expect(healthy.jobId, 'healthy-job');
  });

  test('invalid_capture_time, other 400 reasons, and non-400 audio_decode_failed keep existing behavior', () async {
    var calls = 0;
    late Object nextError;
    final sync = makeLedger((files) async {
      calls++;
      throw nextError;
    });
    final t0 = now.millisecondsSinceEpoch ~/ 1000;

    // 1. invalid_capture_time keeps daily + weekly retry schedule.
    final clockWal = Wal(
      timerStart: 2145916800,
      codec: BleAudioCodec.opus,
      seconds: 10,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      ownerUid: 'owner-a',
      filePath: 'clock.bin',
    );
    await File('${dir.path}/clock.bin').writeAsBytes([1, 0, 0, 0, 42]);
    sync.testWals = [clockWal];
    nextError = const SyncInvalidCaptureTimeException(serverReason: 'invalid_capture_time');
    await sync.syncAll();
    expect(clockWal.status, WalStatus.uploadRejected);
    expect(clockWal.uploadRejectionReason, WalUploadRejection.invalidCaptureTime);
    expect(clockWal.refusalRetryDue(t0 + 86400), isTrue);
    expect(clockWal.refusalRetryDue(t0 + 14 * 86400), isTrue);

    // 2. Generic 400 server_refused without audio_decode_failed keeps 7-day daily retry schedule.
    final genericWal = Wal(
      timerStart: t0 - 60,
      codec: BleAudioCodec.opus,
      seconds: 10,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'omi',
      ownerUid: 'owner-a',
      filePath: 'generic.bin',
    );
    await File('${dir.path}/generic.bin').writeAsBytes([1, 0, 0, 0, 42]);
    sync.testWals = [genericWal];
    nextError = const SyncUploadHttpException(400, 'generic', reasonCode: 'server_refused', serverCode: 'invalid_file');
    await sync.syncAll();
    expect(genericWal.status, WalStatus.uploadRejected);
    expect(genericWal.uploadRejectionReason, WalUploadRejection.serverRefused);
    expect(genericWal.refusalRetryDue(t0 + 86400), isTrue);
    expect(genericWal.refusalRetryDue(t0 + 8 * 86400), isFalse);

    // 3. Non-400 status (e.g., 500 or 422) with serverCode audio_decode_failed stays miss (not permanently stopped).
    for (final status in [422, 500, 503]) {
      final transientWal = Wal(
        timerStart: t0 - 30,
        codec: BleAudioCodec.opus,
        seconds: 10,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'omi',
        ownerUid: 'owner-a',
        filePath: 'status_$status.bin',
      );
      await File('${dir.path}/status_$status.bin').writeAsBytes([1, 0, 0, 0, 42]);
      sync.testWals = [transientWal];
      nextError = SyncUploadHttpException(status, 'non-400', serverCode: 'audio_decode_failed');
      await sync.syncAll();
      expect(transientWal.status, WalStatus.miss, reason: 'HTTP $status must stay retryable');
    }
    expect(calls, 5);
  });

  test(
    'identical pendant chunk bytes after audio_decode_failed are not re-saved, while different bytes and owners are',
    () async {
      var calls = 0;
      final sync = makeLedger((files) async {
        calls++;
        throw const SyncUploadHttpException(
          400,
          'Audio file could not be processed by server',
          reasonCode: 'server_refused',
          serverCode: 'audio_decode_failed',
        );
      });
      final t0 = now.millisecondsSinceEpoch ~/ 1000 - 120;
      final source = Wal(
        timerStart: t0,
        codec: BleAudioCodec.opusFS320,
        seconds: 0,
        device: 'cv1-pendant',
        deviceModel: 'Omi CV 1',
      );
      final brokenFrames = _brokenCv1Frames(foreignSeed: 0x01);
      final first = await sync.persistDeviceChunk(
        source: source,
        frames: brokenFrames,
        timerStart: t0,
        clockRun: 'run-1',
        admittedGeneration: sync.sessionGeneration,
        nextCollisionSequence: () => 0,
      );
      await sync.syncAll();
      expect(calls, 1);
      expect(first.status, WalStatus.uploadRejected);
      expect(first.uploadRejectionReason, 'audio_decode_failed');

      final filesBeforeLoop = dir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).length;

      // Re-persisting the exact same pendant bytes under a fresh clockRun / timerStart must be skipped.
      final skipped = await sync.persistDeviceChunk(
        source: source,
        frames: brokenFrames,
        timerStart: t0 + 30,
        clockRun: 'run-2',
        admittedGeneration: sync.sessionGeneration,
        nextCollisionSequence: () => 1,
      );
      expect(identical(skipped, first), isTrue);
      expect(sync.testWals, hasLength(1));
      expect(dir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).length, filesBeforeLoop);

      await sync.syncAll();
      expect(calls, 1, reason: 'no new file or upload attempt after skipping duplicate broken chunk');

      // Genuinely different bytes from the same device and owner still save normally.
      final differentFrames = _brokenCv1Frames(foreignSeed: 0x02);
      final different = await sync.persistDeviceChunk(
        source: source,
        frames: differentFrames,
        timerStart: t0 + 60,
        clockRun: 'run-3',
        admittedGeneration: sync.sessionGeneration,
        nextCollisionSequence: () => 2,
      );
      expect(different.filePath, isNot(first.filePath));
      expect(different.status, WalStatus.miss);
      expect(sync.testWals, hasLength(2));

      // Unrefused chunk (different.status == miss) is NOT suppressed if identical bytes arrive before refusal.
      final beforeRefusalAgain = await sync.persistDeviceChunk(
        source: source,
        frames: differentFrames,
        timerStart: t0 + 90,
        clockRun: 'run-4',
        admittedGeneration: sync.sessionGeneration,
        nextCollisionSequence: () => 3,
      );
      expect(beforeRefusalAgain.filePath, isNot(different.filePath));
      expect(sync.testWals, hasLength(3));

      // Switching account owner must NEVER inherit owner-a's audio_decode_failed suppression.
      sync.clearUserData();
      SharedPreferences.setMockInitialValues({'uid': 'owner-b'});
      await SharedPreferencesUtil.init();
      final ownerB = await sync.persistDeviceChunk(
        source: source,
        frames: brokenFrames,
        timerStart: t0 + 120,
        clockRun: 'run-5',
        admittedGeneration: sync.sessionGeneration,
        nextCollisionSequence: () => 4,
      );
      expect(ownerB.ownerUid, 'owner-b');
      expect(ownerB.status, WalStatus.miss);
      expect(ownerB.filePath, isNot(first.filePath));
    },
  );

  test('backward and downgrade serialization compatibility', () async {
    final t0 = now.millisecondsSinceEpoch ~/ 1000;
    final wal = Wal(
      timerStart: t0,
      codec: BleAudioCodec.opusFS320,
      seconds: 10,
      status: WalStatus.uploadRejected,
      storage: WalStorage.disk,
      device: 'cv1-pendant',
      ownerUid: 'owner-a',
      filePath: 'audio_test.bin',
      fileSha256: sha256.convert([1, 2, 3, 4, 5]).toString(),
      uploadRejectionReason: 'audio_decode_failed',
      uploadRejectionStatusCode: 400,
      uploadRejectedAt: t0,
      uploadRefusalLastAttemptAt: t0,
    );
    final json = wal.toJson();
    final restored = Wal.fromJson(json);
    expect(restored.status, WalStatus.uploadRejected);
    expect(restored.uploadRejectionReason, 'audio_decode_failed');
    expect(restored.refusalRetryDue(t0 + 86400), isFalse);

    // Unknown future rejection tokens still bound cleanly to server_refused.
    final legacyDowngraded = Wal.fromJson({...json, 'upload_rejection_reason': 'some_future_reason'});
    expect(legacyDowngraded.uploadRejectionReason, WalUploadRejection.serverRefused);

    // Legacy WAL persisted as server_refused without file_sha256 upgrades cleanly upon next 400 audio_decode_failed.
    final legacyBytes = encodeWalFrames(_brokenCv1Frames());
    await File('${dir.path}/legacy_refused.bin').writeAsBytes(legacyBytes);
    final legacyWal = Wal.fromJson({
      'timer_start': t0 - 60,
      'codec': 'opusFS320',
      'seconds': 2,
      'status': 'uploadRejected',
      'storage': 'disk',
      'device': 'cv1-pendant',
      'owner_uid': 'owner-a',
      'file_path': 'legacy_refused.bin',
      'upload_rejection_reason': 'server_refused',
      'upload_rejection_status_code': 400,
      'upload_rejected_at': t0 - 86400,
      'upload_refusal_last_attempt_at': t0 - 86400,
    });
    expect(legacyWal.fileSha256, isNull);
    final sync = makeLedger((_) async {
      throw const SyncUploadHttpException(
        400,
        'Audio file could not be processed by server',
        reasonCode: 'server_refused',
        serverCode: 'audio_decode_failed',
      );
    });
    sync.testWals = [legacyWal];
    await sync.syncAll();
    expect(legacyWal.uploadRejectionReason, 'audio_decode_failed');
    expect(legacyWal.fileSha256, sha256.convert(legacyBytes).toString());
    expect(legacyWal.refusalRetryDue(t0 + 86400), isFalse);

    // Verify JSON keys stay within expected schema (no unexpected keys breaking decodeWalIndexRow).
    final decoded = jsonDecode(jsonEncode(legacyWal.toJson())) as Map<String, dynamic>;
    expect(decoded['upload_rejection_reason'], 'audio_decode_failed');
  });

  test(
    'single-WAL syncWal path also stops retries on HTTP 400 audio_decode_failed and stays repair-eligible',
    () async {
      var calls = 0;
      final sync = makeLedger((_) async {
        calls++;
        throw const SyncUploadHttpException(
          400,
          'Audio file could not be processed by server',
          reasonCode: 'server_refused',
          serverCode: 'audio_decode_failed',
        );
      });
      final t0 = now.millisecondsSinceEpoch ~/ 1000 - 120;
      final source = Wal(timerStart: t0, codec: BleAudioCodec.opusFS320, seconds: 0, device: 'cv1-pendant');
      final wal = await sync.persistDeviceChunk(
        source: source,
        frames: _brokenCv1Frames(),
        timerStart: t0,
        admittedGeneration: sync.sessionGeneration,
        nextCollisionSequence: () => 0,
      );

      await sync.syncWal(wal: wal);
      expect(calls, 1);
      expect(wal.status, WalStatus.uploadRejected);
      expect(wal.uploadRejectionReason, WalUploadRejection.audioDecodeFailed);
      expect(wal.refusalRetryDue(now.add(const Duration(days: 1)).millisecondsSinceEpoch ~/ 1000), isFalse);
      expect(cv1RepairCandidate(wal), isTrue);

      // Repeating syncWal or syncAll will not resend those bytes.
      await sync.syncWal(wal: wal);
      await sync.syncAll();
      expect(calls, 1);
    },
  );

  test(
    'indexed ring drain skipping pre-existing audio_decode_failed WAL (null ringId and null fileSha256) persists fileSha256 and advances ring',
    () async {
      final frames = [
        [0x01, 0xaa, 0xbb, 0xcc, 0xdd, 0xee],
        List<int>.generate(40, (i) => i == 0 ? cv1LegacyOpusToc : (i + 7) % 256),
      ];
      final rawBytes = encodeWalFrames(frames);
      final expectedSha = sha256.convert(rawBytes).toString();
      const existingFile = 'audio_cv1-pendant_opusFS320_16000_1_fs320_1700000000.bin';
      await File('${dir.path}/$existingFile').writeAsBytes(rawBytes, flush: true);

      // Simulate a pre-upgrade / non-indexed audio_decode_failed WAL on disk with downloadRingId == null and fileSha256 == null.
      final refusedWal = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.opusFS320,
        seconds: 1,
        totalFrames: frames.length,
        status: WalStatus.uploadRejected,
        storage: WalStorage.disk,
        device: 'cv1-pendant',
        ownerUid: 'owner-a',
        filePath: existingFile,
        uploadRejectionReason: WalUploadRejection.audioDecodeFailed,
        uploadRejectionStatusCode: 400,
        uploadRejectedAt: 1700000050,
        uploadRefusalLastAttemptAt: 1700000050,
      );
      await WalFileManager.saveWals([refusedWal]);

      final local = makeLedger((_) async => throw StateError('no upload expected'));
      addTearDown(local.stop);
      local.start();
      await local.walReady;

      final custody = PendantRingCustody();
      addTearDown(custody.flush);
      final card = _TestRingDevice(
        ringInfo: _ringInfo(readSeq: 5, writeSeq: 6, caps: RingProtocol.capMaskV1, ringId: 42),
        caps: RingProtocol.capMaskV1,
      );
      final ringSync = RingStorageSyncImpl(_Listener())
        ..testConnection = card
        ..testCustody = custody;
      addTearDown(ringSync.stop);
      addTearDown(card.controller.close);
      ringSync.setLocalSync(local);
      ringSync.setDevice(BtDevice(id: 'cv1-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40));

      final source = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.opusFS320,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: 'cv1-pendant',
        storageTotalBytes: 444,
      );
      ringSync.testWals = [source];

      final transfer = ringSync.syncWal(wal: source);
      await card.readReady;
      card.emit(_ringReadBegin(5, 1));
      card.emit(_ringDataRecord(timestamp: 1700000100, frames: frames));
      card.emit(_ringDone(0, 6));
      await expectLater(transfer, completes);

      // Ring advanced cleanly and did NOT create a duplicate WAL or duplicate file.
      expect(card.advances.map((a) => a.seq), contains(6));
      expect(card.ringInfo.readSeq, 6);
      final onDiskWals = await WalFileManager.loadIndexedWals();
      expect(onDiskWals, hasLength(1));
      expect(onDiskWals.single.fileSha256, expectedSha, reason: 'fileSha256 must be persisted to wals.json');
      expect(
        dir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).length,
        1,
        reason: 'no duplicate audio file should be written',
      );
    },
  );

  test(
    'indexed ring drain skipping audio_decode_failed WAL from a different ring/seq advances ring cleanly',
    () async {
      final frames = [
        [0x01, 0xaa, 0xbb, 0xcc, 0xdd, 0xee],
        List<int>.generate(40, (i) => i == 0 ? cv1LegacyOpusToc : (i + 11) % 256),
      ];
      final rawBytes = encodeWalFrames(frames);
      final expectedSha = sha256.convert(rawBytes).toString();
      const existingFile = 'audio_cv1-pendant_opusFS320_16000_1_fs320_1700000200.bin';
      await File('${dir.path}/$existingFile').writeAsBytes(rawBytes, flush: true);

      final priorRingRefusedWal = Wal(
        timerStart: 1700000200,
        codec: BleAudioCodec.opusFS320,
        seconds: 1,
        totalFrames: frames.length,
        status: WalStatus.uploadRejected,
        storage: WalStorage.disk,
        device: 'cv1-pendant',
        ownerUid: 'owner-a',
        filePath: existingFile,
        downloadRingId: 7,
        downloadSeqStart: 0,
        downloadSeqEnd: 1,
        downloadFileBytes: rawBytes.length,
        fileSha256: expectedSha,
        uploadRejectionReason: WalUploadRejection.audioDecodeFailed,
        uploadRejectionStatusCode: 400,
        uploadRejectedAt: 1700000210,
        uploadRefusalLastAttemptAt: 1700000210,
      );
      await WalFileManager.saveWals([priorRingRefusedWal]);

      final local = makeLedger((_) async => throw StateError('no upload expected'));
      addTearDown(local.stop);
      local.start();
      await local.walReady;

      final custody = PendantRingCustody();
      addTearDown(custody.flush);
      final card = _TestRingDevice(
        ringInfo: _ringInfo(readSeq: 10, writeSeq: 11, caps: RingProtocol.capMaskV1, ringId: 99),
        caps: RingProtocol.capMaskV1,
      );
      final ringSync = RingStorageSyncImpl(_Listener())
        ..testConnection = card
        ..testCustody = custody;
      addTearDown(ringSync.stop);
      addTearDown(card.controller.close);
      ringSync.setLocalSync(local);
      ringSync.setDevice(BtDevice(id: 'cv1-pendant', name: 'Omi', type: DeviceType.omi, rssi: -40));

      final source = Wal(
        timerStart: 1700000200,
        codec: BleAudioCodec.opusFS320,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.sdcard,
        device: 'cv1-pendant',
        storageTotalBytes: 444,
      );
      ringSync.testWals = [source];

      final transfer = ringSync.syncWal(wal: source);
      await card.readReady;
      card.emit(_ringReadBegin(10, 1));
      card.emit(_ringDataRecord(timestamp: 1700000300, frames: frames));
      card.emit(_ringDone(0, 11));
      await expectLater(transfer, completes);

      expect(card.advances.map((a) => a.seq), contains(11));
      expect(card.ringInfo.readSeq, 11);
      expect(await WalFileManager.loadIndexedWals(), hasLength(1));
    },
  );

  test(
    'legacy ring drain backfills and persists fileSha256 on audio_decode_failed WAL for LegacyRingReceipts validation',
    () async {
      final frames = [
        [0x01, 0xaa, 0xbb, 0xcc, 0xdd, 0xee],
        List<int>.generate(40, (i) => i == 0 ? cv1LegacyOpusToc : (i + 19) % 256),
      ];
      final rawBytes = encodeWalFrames(frames);
      final expectedSha = sha256.convert(rawBytes).toString();
      const existingFile = 'audio_cv1-pendant_opusFS320_16000_1_fs320_1700000400.bin';
      await File('${dir.path}/$existingFile').writeAsBytes(rawBytes, flush: true);

      final legacyRefusedWal = Wal(
        timerStart: 1700000400,
        codec: BleAudioCodec.opusFS320,
        seconds: 1,
        totalFrames: frames.length,
        status: WalStatus.uploadRejected,
        storage: WalStorage.disk,
        device: 'cv1-pendant',
        ownerUid: 'owner-a',
        filePath: existingFile,
        uploadRejectionReason: WalUploadRejection.audioDecodeFailed,
        uploadRejectionStatusCode: 400,
        uploadRejectedAt: 1700000410,
        uploadRefusalLastAttemptAt: 1700000410,
      );
      await WalFileManager.saveWals([legacyRefusedWal]);

      final local = makeLedger((_) async => throw StateError('no upload expected'));
      addTearDown(local.stop);
      local.start();
      await local.walReady;

      final source = Wal(
        timerStart: 1700000400,
        codec: BleAudioCodec.opusFS320,
        seconds: 0,
        device: 'cv1-pendant',
      );
      final returned = await local.persistDeviceChunk(
        source: source,
        frames: frames,
        timerStart: 1700000400,
        stampFileDigest: true,
        admittedGeneration: local.sessionGeneration,
        nextCollisionSequence: () => 0,
      );
      expect(returned.fileSha256, expectedSha);

      // Verify on-disk wals.json has the backfilled fileSha256 so LegacyRingReceipts._valid succeeds.
      final onDisk = await WalFileManager.loadIndexedWals();
      expect(onDisk.single.fileSha256, expectedSha);

      final receipts = LegacyRingReceipts(uid: () => 'owner-a', clock: () => now);
      await receipts.open('cv1-pendant');
      await receipts.add(
        wal: onDisk.single,
        fileName: existingFile,
        bytes: rawBytes.length,
        startSeq: 5,
        fps: [Uint8List.fromList(List<int>.filled(LegacyRingReceipts.fingerprintBytes, 0x33))],
      );
      final validated = await receipts.validated(5, 6);
      expect(validated.keys, [5]);
    },
  );

  test(
    'non-audio_decode_failed WALs with mismatched ring/seq coordinates still fail strict custody validation',
    () async {
      final frames = [
        [0x01, 0xaa, 0xbb, 0xcc, 0xdd, 0xee],
      ];
      final rawBytes = encodeWalFrames(frames);
      final digest = sha256.convert(rawBytes).toString();

      for (final reason in [null, WalUploadRejection.serverRefused, WalUploadRejection.invalidCaptureTime]) {
        final name = 'audio_non_decode_${reason ?? 'miss'}.bin';
        await File('${dir.path}/$name').writeAsBytes(rawBytes, flush: true);
        final wal = Wal(
          timerStart: 1700000500,
          codec: BleAudioCodec.opusFS320,
          seconds: 1,
          totalFrames: frames.length,
          status: reason == null ? WalStatus.miss : WalStatus.uploadRejected,
          storage: WalStorage.disk,
          device: 'cv1-pendant',
          ownerUid: 'owner-a',
          filePath: name,
          downloadRingId: reason == null ? 7 : null,
          downloadSeqStart: reason == null ? 0 : null,
          downloadSeqEnd: reason == null ? 1 : null,
          downloadFileBytes: reason == null ? rawBytes.length : null,
          fileSha256: digest,
          uploadRejectionReason: reason,
          uploadRejectionStatusCode: reason == null ? 0 : 400,
        );
        await WalFileManager.saveWals([wal]);

        final ref = CustodyWalRef(
          fileName: name,
          bytes: rawBytes.length,
          frames: frames.length,
          ownerUid: 'owner-a',
          fileSha256: digest,
          downloadRingId: 99,
          downloadSeqStart: 10,
          downloadSeqEnd: 11,
          downloadDeviceId: 'cv1-pendant',
        );
        expect(
          await walFileManagerCustodyValidator(ref),
          isFalse,
          reason: 'mismatched coordinates must still be rejected for ${reason ?? 'miss'}',
        );
      }
    },
  );
}

class _TestAdvance {
  _TestAdvance(this.seq, this.epoch, this.ringId);
  final int seq;
  final int epoch;
  final int? ringId;
}

class _TestRingDevice implements DeviceConnection {
  _TestRingDevice({required this.ringInfo, required this.caps});

  RingInfo ringInfo;
  final int caps;
  void Function(List<int>)? onBytes;
  final controller = StreamController<List<int>>.broadcast();
  final advances = <_TestAdvance>[];
  final _readReady = Completer<void>();

  void emit(List<int> bytes) => onBytes?.call(bytes);
  Future<void> get readReady => _readReady.future;

  @override
  Future<RingInfo?> getRingInfo() async => ringInfo;

  @override
  Future<RingStatus?> getRingStatus() async =>
      RingStatus(usedBytes: 0, unreadPackets: ringInfo.unreadPackets, freeBytes: 0, rtcValid: 1);

  @override
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (!_readReady.isCompleted) _readReady.complete();
    return true;
  }

  @override
  Future<bool> stopStorageSync() async => true;

  @override
  Future<RingCommandAck?> advanceRingCustody(
    int newReadSeq, {
    required int expectedEpoch,
    required int? expectedRingId,
  }) async {
    advances.add(_TestAdvance(newReadSeq, expectedEpoch, expectedRingId));
    if (newReadSeq > ringInfo.readSeq) {
      final previous = ringInfo;
      ringInfo = RingInfo(
        readSeq: newReadSeq,
        writeSeq: previous.writeSeq,
        capacityPackets: previous.capacityPackets,
        droppedPackets: previous.droppedPackets,
        packetSize: previous.packetSize,
        advertisedCaps: previous.advertisedCaps,
        contractVersion: previous.contractVersion,
        ringId: previous.ringId,
        infoBytes: previous.infoBytes,
      );
    }
    return const RingCommandAck(status: RingProtocol.ackOk);
  }

  @override
  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    onBytes = onStorageBytesReceived;
    return controller.stream.listen((_) {});
  }

  @override
  int get ringCustodyEpoch => 7;

  @override
  Future<void> get ringCustodyReady => Future.value();

  @override
  int get ringEffectiveCaps => caps;

  @override
  RingInfo? get lastRingInfo => ringInfo;

  @override
  bool get ringLivePersistEnabled => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

List<int> _ringDataRecord({required int timestamp, required List<List<int>> frames}) {
  final audio = <int>[];
  for (final frame in frames) {
    audio.add(frame.length);
    audio.addAll(frame);
  }
  audio.addAll(List<int>.filled(440 - audio.length, 0));
  final rec = ByteData(4)..setUint32(0, timestamp, Endian.big);
  return [RingProtocol.notifyData, ...rec.buffer.asUint8List(), ...audio];
}

List<int> _ringReadBegin(int startSeq, int packetCount) {
  final bd = ByteData(13);
  bd.setUint8(0, RingProtocol.notifyReadBegin);
  bd.setUint64(1, startSeq, Endian.big);
  bd.setUint32(9, packetCount, Endian.big);
  return bd.buffer.asUint8List();
}

List<int> _ringDone(int status, int nextSeq) {
  final bd = ByteData(10);
  bd.setUint8(0, RingProtocol.notifyDone);
  bd.setUint8(1, status);
  bd.setUint64(2, nextSeq, Endian.big);
  return bd.buffer.asUint8List();
}

RingInfo _ringInfo({int readSeq = 5, int writeSeq = 6, int caps = 0, int? ringId}) => RingInfo(
      readSeq: readSeq,
      writeSeq: writeSeq,
      capacityPackets: 100,
      droppedPackets: 0,
      packetSize: 444,
      advertisedCaps: caps,
      contractVersion: caps == 0 ? 0 : 1,
      ringId: ringId,
      infoBytes: caps == 0 ? 31 : 41,
    );
