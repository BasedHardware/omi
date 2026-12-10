import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _NoopListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const validRoot = '12345678-9abc-def0-1234-56789abcdef0';

  WalFrame pendantFrame(int i) => WalFrame(
        payload: [0x01, i & 0xFF],
        syncKey: FrameSyncKey([i & 0xFF, (i >> 8) & 0xFF, 0]),
      );

  WalFrame phoneFrame(int i) => WalFrame(
        payload: [0x02, i & 0xFF],
        syncKey: FrameSyncKey.fromIndex(i),
      );

  group('PendantBufferPolicy O(1) buffered frame tracking', () {
    late Directory tempDir;
    late LocalWalSyncImpl sync;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      tempDir = await Directory.systemTemp.createTemp('wal_hotpaths_pendant_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      await WalFileManager.init();
      sync = LocalWalSyncImpl(_NoopListener());
    });

    tearDown(() async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        null,
      );
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    });

    int bruteForceCount(LocalWalSyncImpl s, String? deviceId) {
      if (deviceId == null || deviceId.isEmpty || deviceId == 'phone') return 0;
      var count = s.testFrames.where((f) => f.syncKey.bytes.length == 3).length;
      for (final wal in s.testWals) {
        if (wal.storage == WalStorage.mem && wal.device == deviceId) {
          count += wal.totalFrames;
        }
      }
      return count;
    }

    test('maintains exact parity across frame, device, and WAL mutations', () {
      // Null / empty / 'phone' deviceId always count as 0.
      sync.testFrames.addAll([pendantFrame(1), phoneFrame(2), pendantFrame(3)]);
      expect(sync.testPendantBufferedFrames, 0);

      sync.setDeviceInfo('phone', 'Phone');
      expect(sync.testPendantBufferedFrames, 0);

      // Switching to a pendant device immediately reflects already-buffered 3-byte frames.
      sync.setDeviceInfo('omi-pendant-1', 'Omi');
      expect(sync.testPendantBufferedFrames, bruteForceCount(sync, 'omi-pendant-1'));
      expect(sync.testPendantBufferedFrames, 2);

      // Direct list mutations: []=, insert, removeAt, removeRange, length=, clear.
      sync.testFrames[1] = pendantFrame(4);
      expect(sync.testPendantBufferedFrames, 3);
      sync.testFrames.insert(0, phoneFrame(5));
      expect(sync.testPendantBufferedFrames, 3);
      sync.testFrames.removeAt(1);
      expect(sync.testPendantBufferedFrames, 2);
      sync.testFrames.removeRange(0, 2);
      expect(sync.testPendantBufferedFrames, bruteForceCount(sync, 'omi-pendant-1'));
      sync.testFrames.length = 0;
      expect(sync.testPendantBufferedFrames, 0);

      // onFrameCaptured + WalStorage.mem WAL mutations.
      sync.onFrameCaptured(pendantFrame(10));
      sync.onFrameCaptured(phoneFrame(11));
      sync.onFrameCaptured(pendantFrame(12));
      expect(sync.testPendantBufferedFrames, 2);

      final memWal = Wal(
        timerStart: 1790000000,
        codec: BleAudioCodec.opus,
        seconds: 10,
        totalFrames: 1000,
        status: WalStatus.miss,
        storage: WalStorage.mem,
        device: 'omi-pendant-1',
      );
      final otherMemWal = Wal(
        timerStart: 1790000010,
        codec: BleAudioCodec.opus,
        seconds: 10,
        totalFrames: 500,
        status: WalStatus.miss,
        storage: WalStorage.mem,
        device: 'omi-pendant-2',
      );
      final diskWal = Wal(
        timerStart: 1790000020,
        codec: BleAudioCodec.opus,
        seconds: 60,
        totalFrames: 6000,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'omi-pendant-1',
      );
      sync.testWals = [memWal, otherMemWal, diskWal];
      expect(sync.testPendantBufferedFrames, 1002);
      expect(sync.testPendantBufferedFrames, bruteForceCount(sync, 'omi-pendant-1'));

      // Mutating totalFrames, device, and storage invalidates the WAL cache automatically.
      memWal.totalFrames = 1250;
      expect(sync.testPendantBufferedFrames, 1252);

      sync.setDeviceInfo('omi-pendant-2', 'Omi');
      expect(sync.testPendantBufferedFrames, 502);

      sync.setDeviceInfo('omi-pendant-1', 'Omi');
      expect(sync.testPendantBufferedFrames, 1252);

      memWal.storage = WalStorage.disk;
      expect(sync.testPendantBufferedFrames, 2);

      sync.testFrames.clear();
      expect(sync.testPendantBufferedFrames, 0);
    });

    test('3,000-WAL scale: 1,000 pendant frames stay O(1) and exact', () {
      const baseStart = 1790000000;
      sync.setDeviceInfo('omi-pendant-scale', 'Omi');
      sync.testWals = [
        for (var i = 0; i < 3000; i++)
          Wal(
            timerStart: baseStart + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            totalFrames: 6000,
            status: WalStatus.synced,
            syncedAt: baseStart + i * 60 + 65,
            storage: WalStorage.disk,
            device: 'omi-pendant-scale',
            filePath: 'audio_omi_${baseStart + i * 60}.bin',
          ),
      ];

      final sw = Stopwatch()..start();
      for (var i = 0; i < 1000; i++) {
        sync.onFrameCaptured(pendantFrame(i));
      }
      sw.stop();

      expect(sync.testFrames.length, 1000);
      expect(sync.testPendantBufferedFrames, 1000);
      expect(sync.testPendantBufferedFrames, bruteForceCount(sync, 'omi-pendant-scale'));
      expect(sw.elapsedMilliseconds, lessThan(1500));
    });
  });

  group('captureEvidenceWalClaimable ASCII validator parity & scale', () {
    final refRootRegex = RegExp(
      r'^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$',
    );
    final refNameRegex = RegExp(r'^[A-Za-z0-9_.\-]{1,255}$');

    Wal makeClaimWal({required String? root, required String? filePath}) => Wal(
          timerStart: 1790000000,
          codec: BleAudioCodec.opus,
          seconds: 10,
          totalFrames: 1000,
          sampleRate: 16000,
          channel: 1,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'omi',
          filePath: filePath,
          captureRoot: root,
          sourceFrameStart: 0,
          sourceClockEpoch: 0,
        );

    test('matches exact RegExp character and length rules for roots and filenames', () {
      final roots = <String>[
        validRoot,
        'ABCDEF01-2345-6789-abcd-ef0123456789',
        '00000000-0000-0000-0000-000000000000',
        'ffffffff-ffff-ffff-ffff-ffffffffffff',
        'FFFFFFFF-FFFF-FFFF-FFFF-FFFFFFFFFFFF',
        // Wrong length
        '',
        '12345678-9abc-def0-1234-56789abcdef',
        '12345678-9abc-def0-1234-56789abcdef00',
        '$validRoot\n',
        // Misplaced / missing hyphens
        '123456789abc-def0-1234-56789abcdef0-',
        '12345678_9abc-def0-1234-56789abcdef0',
        '12345678-9abc_def0-1234-56789abcdef0',
        '12345678-9abc-def0_1234-56789abcdef0',
        '12345678-9abc-def0-1234_56789abcdef0',
        // Boundary non-hex ASCII code units ('/', ':', '@', 'G', '[', '`', 'g', '{')
        '/2345678-9abc-def0-1234-56789abcdef0',
        ':2345678-9abc-def0-1234-56789abcdef0',
        '@2345678-9abc-def0-1234-56789abcdef0',
        'G2345678-9abc-def0-1234-56789abcdef0',
        '[2345678-9abc-def0-1234-56789abcdef0',
        '`2345678-9abc-def0-1234-56789abcdef0',
        'g2345678-9abc-def0-1234-56789abcdef0',
        '{2345678-9abc-def0-1234-56789abcdef0',
        // Non-ASCII
        'é2345678-9abc-def0-1234-56789abcdef0',
      ];
      for (final root in roots) {
        final wal = makeClaimWal(root: root, filePath: 'audio_1790000000.bin');
        expect(
          captureEvidenceWalClaimable(wal),
          refRootRegex.hasMatch(root),
          reason: 'root=$root',
        );
      }

      final filePaths = <String>[
        'a',
        'audio_1790000000.bin',
        'nested/dir/audio-A_Z.09.bin',
        'a' * 255,
        'a' * 256,
        'dir/${'b' * 255}',
        'dir/${'b' * 256}',
        'trailing_slash/',
        '/',
        'audio with space.bin',
        'audio:colon.bin',
        'audio?query.bin',
        'audio+plus.bin',
        'audio@at.bin',
        'audio~tilde.bin',
        'audio_é.bin',
        'audio_\n.bin',
      ];
      for (final fp in filePaths) {
        final wal = makeClaimWal(root: validRoot, filePath: fp);
        final name = fp.split('/').last;
        expect(
          captureEvidenceWalClaimable(wal),
          refNameRegex.hasMatch(name),
          reason: 'filePath=$fp (name=$name)',
        );
      }
    });

    test('3,000-WAL scale check stays fast', () {
      final wals = [
        for (var i = 0; i < 3000; i++)
          makeClaimWal(
            root: i.isEven ? validRoot : 'not-a-uuid-$i',
            filePath: '/docs/audio_omi_opus_16000_1_fs160_${1790000000 + i}.bin',
          ),
      ];
      final sw = Stopwatch()..start();
      var claimable = 0;
      for (var pass = 0; pass < 5; pass++) {
        for (final wal in wals) {
          if (captureEvidenceWalClaimable(wal)) claimable++;
        }
      }
      sw.stop();

      expect(claimable, 1500 * 5);
      expect(sw.elapsedMilliseconds, lessThan(1000));
    });
  });

  group('recordingGroupKey memo (SCA-7213)', () {
    test('reuses the key per WAL and recomputes when any input changes', () {
      final location = Geolocation(latitude: 1.5, longitude: 2.5, time: DateTime.utc(2026, 12, 6));
      final wal = Wal(
        timerStart: 1700000000,
        codec: BleAudioCodec.opus,
        seconds: 60,
        geolocation: location,
        filePath: 'audio_omi_opus_1700000000.bin',
      )..recordingSessionId = 'session-a';
      final first = recordingGroupKey(wal);
      expect(identical(recordingGroupKey(wal), first), isTrue, reason: 'memoized');
      expect(recordingWaitGroupKey(wal), first);

      wal.conversationId = 'conversation-1';
      final withConversation = recordingGroupKey(wal);
      expect(withConversation, isNot(first));
      expect(withConversation, contains('conversation-1'));

      location.latitude = 9.5;
      final moved = recordingGroupKey(wal);
      expect(moved, isNot(withConversation), reason: 'Geolocation is mutable in place');
      expect(moved, contains('9.5'));

      wal.recordingSessionId = 'session-b';
      expect(recordingGroupKey(wal), contains('session-b'));
      wal.geolocation = null;
      expect(recordingGroupKey(wal), endsWith('|'));
    });
  });

  group('recordingGroupKeysForTargets parity & 3,000-WAL scale', () {
    test('matches recordingGroupKeys identically across keyed and id-less runs', () {
      const baseStart = 1790000000;
      final allWals = <Wal>[];
      final targets = <Wal>[];

      // 2,900 synced keyed WALs (should never be touched by targeted key lookup).
      for (var i = 0; i < 2900; i++) {
        allWals.add(
          Wal(
            timerStart: baseStart + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: WalStatus.synced,
            syncedAt: baseStart + i * 60 + 65,
            storage: WalStorage.disk,
            device: 'omi-a',
            conversationId: 'conv-${i ~/ 5}',
            recordingSessionId: 'sess-${i ~/ 5}',
            filePath: 'audio_omi_${baseStart + i * 60}.bin',
            geolocation: i % 10 == 0 ? Geolocation(latitude: 37.7, longitude: -122.4) : null,
          ),
        );
      }

      // Synced id-less WALs on 'omi-a' that anchor a contiguous run starting at runBase.
      const runBase = baseStart + 200000;
      for (var i = 0; i < 40; i++) {
        allWals.add(
          Wal(
            timerStart: runBase + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: WalStatus.synced,
            syncedAt: runBase + i * 60 + 65,
            storage: WalStorage.disk,
            device: 'omi-a',
            filePath: 'audio_sd_${runBase + i * 60}.bin',
          ),
        );
      }
      // Unrelated device 'omi-b' synced id-less WALs.
      for (var i = 0; i < 30; i++) {
        allWals.add(
          Wal(
            timerStart: runBase + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: WalStatus.synced,
            syncedAt: runBase + i * 60 + 65,
            storage: WalStorage.disk,
            device: 'omi-b',
            filePath: 'audio_sdb_${runBase + i * 60}.bin',
          ),
        );
      }

      // 20 pending keyed WALs.
      for (var i = 0; i < 20; i++) {
        final w = Wal(
          timerStart: runBase + 10000 + i * 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'omi-a',
          conversationId: 'pending-conv-${i ~/ 4}',
          recordingSessionId: 'pending-sess-${i ~/ 4}',
          filePath: 'audio_omimobilebatch_${runBase + 10000 + i * 60}.bin',
        );
        allWals.add(w);
        targets.add(w);
      }

      // 5 pending id-less WALs continuing the synced run on 'omi-a' (within 5s tolerance).
      for (var i = 0; i < 5; i++) {
        final w = Wal(
          timerStart: runBase + (40 + i) * 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'omi-a',
          filePath: 'audio_sd_cont_${runBase + (40 + i) * 60}.bin',
        );
        allWals.add(w);
        targets.add(w);
      }
      // 5 pending id-less WALs starting a new run on 'omi-a' (gap > 5s).
      const secondRunBase = runBase + 50 * 60 + 20;
      for (var i = 0; i < 5; i++) {
        final w = Wal(
          timerStart: secondRunBase + i * 60,
          codec: BleAudioCodec.opus,
          seconds: 60,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: 'omi-a',
          filePath: 'audio_sd_new_${secondRunBase + i * 60}.bin',
        );
        allWals.add(w);
        targets.add(w);
      }

      expect(allWals.length, 3000);
      final full = recordingGroupKeys(allWals);
      final targeted = recordingGroupKeysForTargets(allWals, targets);

      for (final wal in targets) {
        expect(targeted[wal], full[wal]);
      }
      // Continuing id-less WALs must anchor at the synced run's start!
      expect(targeted[targets[20]], 'device-run|omi-a|$runBase');
      // Separated id-less WALs must start a new run!
      expect(targeted[targets[25]], 'device-run|omi-a|$secondRunBase');

      // All-keyed target list skips scanning the 3,000-WAL list entirely.
      final keyedTargets = targets.take(20).toList();
      final sw = Stopwatch()..start();
      for (var iter = 0; iter < 50; iter++) {
        final k = recordingGroupKeysForTargets(allWals, keyedTargets);
        expect(k.length, 20);
      }
      sw.stop();
      expect(sw.elapsedMilliseconds, lessThan(1000));
    });
  });

  group('WalCoverageWaits & RecordingWaitDeferrals fast paths & scale', () {
    test('WalCoverageWaits empty-map fast path avoids hashing across 3,000 WALs', () async {
      var now = DateTime.fromMillisecondsSinceEpoch(1790000000000);
      final prefs = <String, String>{};
      final waits = WalCoverageWaits(
        () => now,
        (key) => prefs[key] ?? '',
        (key, value) async {
          prefs[key] = value;
          return true;
        },
      );

      final names = [for (var i = 0; i < 3000; i++) 'audio_scale_empty_$i.bin'];
      final sw = Stopwatch()..start();
      for (final name in names) {
        expect(waits.isPaced('acct-scale', name), isFalse);
        expect(waits.recoveryDue('acct-scale', name), isFalse);
        expect(waits.hasTrackedName('acct-scale', name), isFalse);
      }
      sw.stop();
      expect(sw.elapsedMilliseconds, lessThan(1000));

      // Adding one active wait preserves exact lookup and clear restores empty fast path.
      final claim = {'name': names[42], 'sha256': 'a' * 64};
      final bundleKey = WalCoverageWaits.bundleKey('dev-1', 'https://example.invalid/sync', [claim]);
      await waits.remember('acct-scale', [claim], bundleKey, null, 120);
      expect(waits.isPaced('acct-scale', names[42]), isTrue);
      expect(waits.isPaced('acct-scale', names[43]), isFalse);
      expect(waits.waitFor('acct-scale', claim), isNotNull);
      expect(waits.waitFor('acct-scale', {'name': names[43], 'sha256': 'b' * 64}), isNull);

      await waits.clear('acct-scale', [claim], bundleKey);
      expect(waits.isPaced('acct-scale', names[42]), isFalse);
    });

    test('RecordingWaitDeferrals empty, expired-streak, and active memoized lookups at 3,000 scale', () async {
      var now = DateTime.utc(2026, 12, 6, 12);
      final waits = RecordingWaitDeferrals(() => now);
      final keys = [for (var i = 0; i < 3000; i++) 'group:conv-$i|sess-$i|false|'];

      // 1. Empty-map fast path.
      final swEmpty = Stopwatch()..start();
      for (final key in keys) {
        expect(waits.isWaiting(key), isFalse);
      }
      swEmpty.stop();
      expect(swEmpty.elapsedMilliseconds, lessThan(500));

      // 2. Active wait: exact match on deferred key + memoized lookup across passes.
      await waits.defer({keys[7]}, 30);
      expect(waits.isWaiting(keys[7]), isTrue);
      expect(waits.isWaiting(keys[8]), isFalse);
      final swActive = Stopwatch()..start();
      for (var pass = 0; pass < 2; pass++) {
        var waitingCount = 0;
        for (final key in keys) {
          if (waits.isWaiting(key)) waitingCount++;
        }
        expect(waitingCount, 1);
      }
      swActive.stop();
      expect(swActive.elapsedMilliseconds, lessThan(1500));

      // 3. Expired deadline fast path (within 30-min streak window) still preserves backoff doubling.
      now = now.add(const Duration(seconds: 45));
      final swExpired = Stopwatch()..start();
      for (final key in keys) {
        expect(waits.isWaiting(key), isFalse);
      }
      swExpired.stop();
      expect(swExpired.elapsedMilliseconds, lessThan(500));

      // Re-deferring within streak retention doubles base from 30 -> 60s.
      await waits.defer({keys[7]}, 30);
      now = now.add(const Duration(seconds: 59));
      expect(waits.isWaiting(keys[7]), isTrue);
      now = now.add(const Duration(seconds: 17));
      expect(waits.isWaiting(keys[7]), isFalse);
    });
  });

  group('LocalWalSyncImpl._syncAll 3,000-WAL scale regression', () {
    late Directory tempDir;
    late LocalWalSyncImpl sync;
    late List<List<String>> uploadedBatches;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      tempDir = await Directory.systemTemp.createTemp('wal_hotpaths_syncall_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      await WalFileManager.init();
      SyncRateLimiter.instance.clear();
      uploadedBatches = [];
      final gate = SyncUploadGate(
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
          uploadedBatches.add([for (final f in files) f.uri.pathSegments.last]);
          return UploadFilesResult.queued('job-${uploadedBatches.length}');
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
      );
      sync = LocalWalSyncImpl(_NoopListener(), uploadGate: gate);
    });

    tearDown(() async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        null,
      );
      SyncRateLimiter.instance.clear();
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    });

    test('selects and uploads pending WALs quickly amid 2,980 synced historical WALs', () async {
      const baseStart = 1780000000;
      final wals = <Wal>[];
      // 2,970 synced keyed WALs + 10 synced id-less WALs anchoring an id-less run.
      for (var i = 0; i < 2970; i++) {
        wals.add(
          Wal(
            timerStart: baseStart + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            totalFrames: 6000,
            status: WalStatus.synced,
            syncedAt: baseStart + i * 60 + 65,
            storage: WalStorage.disk,
            device: 'omi-1',
            conversationId: 'hist-${i ~/ 5}',
            recordingSessionId: 'hist-sess-${i ~/ 5}',
            filePath: 'audio_hist_$i.bin',
            captureRoot: validRoot,
            sourceFrameStart: i * 6000,
            sourceClockEpoch: 0,
          ),
        );
      }
      const idlessAnchor = baseStart + 300000;
      for (var i = 0; i < 10; i++) {
        wals.add(
          Wal(
            timerStart: idlessAnchor + i * 60,
            codec: BleAudioCodec.opus,
            seconds: 60,
            status: WalStatus.synced,
            syncedAt: idlessAnchor + i * 60 + 65,
            storage: WalStorage.disk,
            device: 'omi-sd',
            filePath: 'audio_sd_hist_$i.bin',
          ),
        );
      }

      // 10 pending keyed WALs (2 conversations × 5 WALs) + 10 pending id-less WALs.
      Future<Wal> createPendingWal({
        required int timerStart,
        required String fileName,
        required String device,
        String? conversationId,
        String? recordingSessionId,
      }) async {
        await File('${tempDir.path}/$fileName').writeAsBytes(List<int>.filled(64, 1));
        return Wal(
          timerStart: timerStart,
          codec: BleAudioCodec.opus,
          seconds: 60,
          totalFrames: 6000,
          status: WalStatus.miss,
          storage: WalStorage.disk,
          device: device,
          conversationId: conversationId,
          recordingSessionId: recordingSessionId,
          filePath: fileName,
          captureRoot: conversationId != null ? validRoot : null,
          sourceFrameStart: conversationId != null ? timerStart : null,
          sourceClockEpoch: conversationId != null ? 0 : null,
        );
      }

      for (var i = 0; i < 10; i++) {
        final convIdx = i ~/ 5;
        wals.add(
          await createPendingWal(
            timerStart: baseStart + 400000 + i * 60,
            fileName: 'audio_pending_keyed_$i.bin',
            device: 'omi-1',
            conversationId: 'pending-conv-$convIdx',
            recordingSessionId: 'pending-sess-$convIdx',
          ),
        );
      }
      for (var i = 0; i < 10; i++) {
        wals.add(
          await createPendingWal(
            timerStart: idlessAnchor + (10 + i) * 60,
            fileName: 'audio_pending_idless_$i.bin',
            device: 'omi-sd',
          ),
        );
      }

      expect(wals.length, 3000);
      sync.testWals = wals;

      final sw = Stopwatch()..start();
      await sync.syncAll();
      sw.stop();

      final uploadedFiles = uploadedBatches.expand((b) => b).toList();
      expect(uploadedFiles.length, 20);
      expect(uploadedBatches.length, 4); // 2 keyed batches (5×60s each) + 2 id-less batches (5×60s each)
      expect(wals.where((w) => w.status == WalStatus.uploaded).length, 20);
      expect(wals.where((w) => w.status == WalStatus.synced).length, 2980);
      expect(sw.elapsedMilliseconds, lessThan(2000));
    });
  });
}
