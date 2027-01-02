import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/models/sync_state.dart' show SyncPhase;
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/capture/capture_stall_detector.dart';
import 'package:omi/services/capture/end_checkpoint.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_index_inventory.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

class _NoopListener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _Progress implements IWalSyncProgressListener {
  final counts = <(int?, int?)>[];

  @override
  void onWalSyncedProgress(
    double percentage, {
    double? speedKBps,
    SyncPhase? phase,
    int? currentFile,
    int? totalFiles,
    int? uploadedBytes,
    int? totalBytesToUpload,
  }) {
    if (phase == SyncPhase.uploadingToCloud) counts.add((currentFile, totalFiles));
  }
}

class _CountingUploadGate extends SyncUploadGate {
  _CountingUploadGate({
    required super.limiter,
    required super.uploader,
    required super.fairUseStatusLoader,
    super.clock,
    super.recordingWaits,
  });

  int isRecordingWaitingCalls = 0;

  @override
  bool isRecordingWaiting({String? recordingGroup, String? filePath}) {
    isRecordingWaitingCalls++;
    return super.isRecordingWaiting(recordingGroup: recordingGroup, filePath: filePath);
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const validRoot = '12345678-9abc-def0-1234-56789abcdef0';

  Wal makeWal({
    int timerStart = 1790000000,
    int seconds = 60,
    int totalFrames = 6000,
    BleAudioCodec codec = BleAudioCodec.opus,
    WalStatus status = WalStatus.miss,
    WalStorage storage = WalStorage.disk,
    String device = 'omi-1',
    String? filePath,
    String? conversationId,
    String? recordingSessionId,
    Geolocation? geolocation,
    String? captureRoot,
    int? sourceFrameStart,
    int? sourceClockEpoch,
    int retryCount = 0,
    int storageOffset = 0,
    int fileNum = 1,
    double? deviceDownloadFraction,
  }) =>
      Wal(
        timerStart: timerStart,
        codec: codec,
        seconds: seconds,
        totalFrames: totalFrames,
        sampleRate: 16000,
        channel: 1,
        status: status,
        storage: storage,
        device: device,
        filePath: filePath,
        conversationId: conversationId,
        recordingSessionId: recordingSessionId,
        geolocation: geolocation,
        captureRoot: captureRoot,
        sourceFrameStart: sourceFrameStart,
        sourceClockEpoch: sourceClockEpoch,
        retryCount: retryCount,
        storageOffset: storageOffset,
        fileNum: fileNum,
      )..deviceDownloadFraction = deviceDownloadFraction;

  test('overlapping recordings from two pendants use separate upload jobs', () {
    final a = makeWal(device: 'a');
    final b = makeWal(device: 'b');
    final next = makeWal(device: 'a', timerStart: a.timerStart + 60);
    expect(nextSyncUploadBatch([a, b, next], a.timerStart + 86400), [a, next]);
  });

  test('drain batches and sweeps holds only for the same pendant without recording IDs', () {
    final a = makeWal(device: 'a');
    final b = makeWal(device: 'b');
    final next = makeWal(device: 'a', timerStart: a.timerStart + 60);
    final now = a.timerStart + 86400;
    final drain = SyncUploadDrain();
    addTearDown(drain.dispose);
    drain.refresh(WalIndexInventory().track([a, b, next]), now, (_) => SyncUploadDrain.ready, fullScan: true);

    expect(drain.batch(a, now, drain.admitted, (_) => true, null), [a, next]);
    expect(drain.excludeHeld([a], (_) => SyncUploadDrain.untilChanged), isTrue);
    expect(drain.admitted(a), isFalse);
    expect(drain.admitted(next), isFalse);
    expect(drain.admitted(b), isTrue);
  });

  for (final (seconds, limit) in [(55, 5), (14, 20)]) {
    test('mobile batch file tokens share one bounded request of $limit files', () {
      final files = [
        for (var i = 0; i <= limit; i++)
          makeWal(
            timerStart: 1790000000 + i * seconds,
            seconds: seconds,
            device: 'omimobilebatch$i',
            filePath: 'audio_omimobilebatch${i}_opus_16000_1_fs160_${1790000000 + i * seconds}.bin',
            recordingSessionId: 'session',
          ),
      ];
      final now = files.last.timerStart + 86400;
      final drain = SyncUploadDrain();
      addTearDown(drain.dispose);
      drain.refresh(WalIndexInventory().track(files), now, (_) => SyncUploadDrain.ready, fullScan: true);

      expect(nextSyncUploadBatch(files, now), files.take(limit));
      expect(drain.batch(files.first, now, drain.admitted, (_) => true, null), files.take(limit));
    });
  }

  group('walUploadFileName and zero-alloc upload predicates parity', () {
    String refUploadFileName(Wal wal) {
      final fp = wal.filePath;
      return (fp != null && fp.isNotEmpty) ? fp.split('/').last : wal.getFileName();
    }

    bool refIsPhoneMic(Wal wal) {
      final lower = refUploadFileName(wal).toLowerCase();
      return lower.contains('phonemic') || lower.contains('omibatchphone');
    }

    bool refIsMobileStandardBatch(Wal wal) => refUploadFileName(wal).startsWith('audio_omimobilebatch');

    test('matches reference implementations across all WAL filename formats', () {
      final cases = <Wal>[
        makeWal(filePath: null, device: 'omi-1'),
        makeWal(filePath: '', device: 'PhoneMic'),
        makeWal(filePath: null, device: 'omimobilebatch'),
        makeWal(filePath: 'audio_omi_opus_16000_1_fs160_1790000000.bin'),
        makeWal(filePath: '/docs/audio_omi_opus_16000_1_fs160_1790000000.bin'),
        makeWal(filePath: '/var/mobile/Documents/audio_phonemic_pcm16_16000_1_fs320_1790000000.bin'),
        makeWal(filePath: '/var/mobile/Documents/audio_PhoneMic_pcm16_16000_1_fs320_1790000000.bin'),
        makeWal(filePath: '/var/mobile/Documents/audio_PHONEMIC_1790000000.bin'),
        makeWal(filePath: '/var/mobile/Documents/audio_omibatchphone_1790000000.bin'),
        makeWal(filePath: '/var/mobile/Documents/audio_OmiBatchPhone_1790000000.bin'),
        makeWal(filePath: 'phonemic/dir/audio_omi_1790000000.bin'),
        makeWal(filePath: 'omibatchphone/dir/audio_omi_1790000000.bin'),
        makeWal(filePath: 'audio_omimobilebatch_opus_16000_1_fs160_1790000000.bin'),
        makeWal(filePath: '/nested/dir/audio_omimobilebatch_opus_16000_1_fs160_1790000000.bin'),
        makeWal(filePath: '/nested/dir/AUDIO_OMIMOBILEBATCH_1790000000.bin'),
        makeWal(filePath: 'audio_omimobilebatch'),
        makeWal(filePath: 'audio_omimobilebatc'),
        makeWal(filePath: 'trailing_slash/'),
        makeWal(filePath: '/'),
        makeWal(filePath: 'audio_limitless_opus_16000_1_fs320_r1_2_1790000000000.bin'),
      ];

      for (final wal in cases) {
        final label = 'filePath=${wal.filePath} device=${wal.device}';
        expect(walUploadFileName(wal), refUploadFileName(wal), reason: label);
        expect(isPhoneMicrophoneUpload(wal), refIsPhoneMic(wal), reason: label);
        expect(isMobileStandardBatchWal(wal), refIsMobileStandardBatch(wal), reason: label);
      }

      // Claimable check short-circuits on missing captureRoot and matches exact name slice rules.
      final nonClaimable = makeWal(filePath: 'invalid name with space.bin', captureRoot: null);
      expect(captureEvidenceWalClaimable(nonClaimable), isFalse);

      final claimableNullPath = makeWal(
        filePath: null,
        device: 'omi-1',
        captureRoot: validRoot,
        sourceFrameStart: 0,
        sourceClockEpoch: 0,
      );
      expect(captureEvidenceWalClaimable(claimableNullPath), isTrue);

      final claimableNested = makeWal(
        filePath: '/dir with space/audio_valid-1.bin',
        captureRoot: validRoot,
        sourceFrameStart: 100,
        sourceClockEpoch: 1,
      );
      expect(captureEvidenceWalClaimable(claimableNested), isTrue);

      final nonClaimableBadBase = makeWal(
        filePath: '/valid_dir/audio invalid.bin',
        captureRoot: validRoot,
        sourceFrameStart: 100,
        sourceClockEpoch: 1,
      );
      expect(captureEvidenceWalClaimable(nonClaimableBadBase), isFalse);
    });
  });

  group('EndCheckpointUploads.endIdForPath fast path and exact suffix matching', () {
    tearDown(EndCheckpointUploads.clearForTesting);

    test('matches exact and slash-delimited suffix without false substring matches', () {
      expect(EndCheckpointUploads.hasTaggedFiles, isFalse);
      expect(EndCheckpointUploads.endIdForPath(null), isNull);
      expect(EndCheckpointUploads.endIdForPath(''), isNull);
      expect(EndCheckpointUploads.endIdForPath('audio_1.bin'), isNull);

      EndCheckpointUploads.tag('audio_1.bin', 'end-1');
      expect(EndCheckpointUploads.hasTaggedFiles, isTrue);
      expect(EndCheckpointUploads.endIdForPath('audio_1.bin'), 'end-1');
      expect(EndCheckpointUploads.endIdForPath('/docs/audio_1.bin'), 'end-1');
      expect(EndCheckpointUploads.endIdForPath('/docs/xaudio_1.bin'), isNull);
      expect(EndCheckpointUploads.endIdForPath('xaudio_1.bin'), isNull);
      expect(EndCheckpointUploads.endIdFor(['/docs/other.bin', '/docs/audio_1.bin']), 'end-1');
    });
  });

  group('recordingGroupKeyForTarget and nextSyncUploadBatch parity & scale', () {
    test('recordingGroupKeyForTarget matches recordingGroupKeys across keyed and id-less WALs', () {
      const base = 1790000000;
      final wals = <Wal>[
        makeWal(timerStart: base, device: 'omi-sd', filePath: 'sd_0.bin', status: WalStatus.synced),
        makeWal(timerStart: base + 60, device: 'omi-sd', filePath: 'sd_1.bin', status: WalStatus.miss),
        makeWal(timerStart: base + 500, device: 'omi-sd', filePath: 'sd_2.bin', status: WalStatus.miss),
        makeWal(
          timerStart: base + 1000,
          device: 'omi-1',
          conversationId: 'c1',
          recordingSessionId: 's1',
          filePath: 'audio_omimobilebatch_1.bin',
        ),
      ];
      final full = recordingGroupKeys(wals);
      for (final wal in wals) {
        expect(recordingGroupKeyForTarget(wals, wal), full[wal]);
      }
    });

    test('nextSyncUploadBatch preserves grouping, geolocation equality, and claimable skipping order', () {
      const now = 1790100000;
      final utc = DateTime.utc(2026, 12, 6, 10, 0, 0);
      final localSameInstant = utc.toLocal();

      // Unclaimable first WAL (240s), followed by a 120s claimable WAL (must be skipped before budget check!),
      // followed by a 60s unclaimable WAL (fits 240 + 60 = 300s).
      final w1 = makeWal(
        timerStart: 1790000000,
        seconds: 240,
        conversationId: 'c-mix',
        recordingSessionId: 's-mix',
        filePath: 'audio_1.bin',
        geolocation: Geolocation(latitude: 37.77, longitude: -122.41, time: utc),
      );
      final w2Claimable = makeWal(
        timerStart: 1790000240,
        seconds: 120,
        conversationId: 'c-mix',
        recordingSessionId: 's-mix',
        filePath: 'audio_2.bin',
        captureRoot: validRoot,
        sourceFrameStart: 0,
        sourceClockEpoch: 0,
        geolocation: Geolocation(latitude: 37.77, longitude: -122.41, time: localSameInstant),
      );
      final w3Fits = makeWal(
        timerStart: 1790000360,
        seconds: 60,
        conversationId: 'c-mix',
        recordingSessionId: 's-mix',
        filePath: 'audio_3.bin',
        geolocation: Geolocation(latitude: 37.77, longitude: -122.41, time: localSameInstant),
      );
      final w4OtherLoc = makeWal(
        timerStart: 1790000420,
        seconds: 60,
        conversationId: 'c-mix',
        recordingSessionId: 's-mix',
        filePath: 'audio_4.bin',
        geolocation: Geolocation(latitude: 38.0, longitude: -122.41, time: utc),
      );
      final w5PhoneMic = makeWal(
        timerStart: 1790000480,
        seconds: 60,
        conversationId: 'c-mix',
        recordingSessionId: 's-mix',
        filePath: 'audio_PhoneMic_5.bin',
        geolocation: Geolocation(latitude: 37.77, longitude: -122.41, time: utc),
      );

      final batch = nextSyncUploadBatch([w5PhoneMic, w4OtherLoc, w3Fits, w2Claimable, w1], now);
      expect(batch, [w1, w3Fits]);
    });

    test('nextSyncUploadBatch stays fast across 3,000 pending WALs from 600 conversations', () {
      const now = 1790500000;
      final pending = <Wal>[
        for (var i = 0; i < 3000; i++)
          makeWal(
            timerStart: 1790000000 + i * 60,
            seconds: 60,
            conversationId: 'conv-${i ~/ 5}',
            recordingSessionId: 'sess-${i ~/ 5}',
            filePath: '/docs/audio_omi_${1790000000 + i * 60}.bin',
          ),
      ];
      final sw = Stopwatch()..start();
      for (var pass = 0; pass < 20; pass++) {
        final batch = nextSyncUploadBatch(pending, now);
        expect(batch.length, 5);
        expect(batch.first.conversationId, 'conv-0');
      }
      sw.stop();
      expect(sw.elapsedMilliseconds, lessThan(1000));
    });
  });

  group('Zero-wait fast path in SyncUploadGate and LocalWalSyncImpl._syncAll', () {
    late Directory tempDir;

    setUp(() async {
      SharedPreferences.setMockInitialValues({'uid': 'zero-wait-uid'});
      await SharedPreferencesUtil.init();
      tempDir = await Directory.systemTemp.createTemp('sync_alloc_zero_wait_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      await WalFileManager.init();
      SyncRateLimiter.instance.clear();
    });

    tearDown(() async {
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        null,
      );
      SyncRateLimiter.instance.clear();
      if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
    });

    test('SyncUploadGate.hasActiveRecordingWaits reflects empty, active, and expired deferrals', () async {
      var now = DateTime.utc(2026, 12, 6, 12);
      final deferrals = RecordingWaitDeferrals(() => now);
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
                geolocation}) async =>
            UploadFilesResult.queued('job-1'),
        fairUseStatusLoader: () async => {'stage': 'none'},
        clock: () => now,
        recordingWaits: deferrals,
      );

      expect(gate.hasActiveRecordingWaits, isFalse);
      expect(gate.isRecordingWaiting(recordingGroup: 'g1', filePath: '/docs/a.bin'), isFalse);

      await deferrals.defer({'group:g1'}, 30);
      expect(gate.hasActiveRecordingWaits, isTrue);
      expect(gate.isRecordingWaiting(recordingGroup: 'g1'), isTrue);
      expect(gate.isRecordingWaiting(recordingGroup: 'g2'), isFalse);

      now = now.add(const Duration(seconds: 60));
      expect(gate.hasActiveRecordingWaits, isFalse);
      expect(gate.isRecordingWaiting(recordingGroup: 'g1'), isFalse);
    });

    test('_syncAll drains without active waits and still honors active recording wait deferrals', () async {
      var now = DateTime.utc(2026, 12, 6, 12);
      final deferrals = RecordingWaitDeferrals(() => now);
      final uploaded = <String>[];
      final gate = _CountingUploadGate(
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
          uploaded.addAll(files.map((f) => f.uri.pathSegments.last));
          return UploadFilesResult.queued('job-${uploaded.length}');
        },
        fairUseStatusLoader: () async => {'stage': 'none'},
        clock: () => now,
        recordingWaits: deferrals,
      );
      final sync = LocalWalSyncImpl(_NoopListener(), uploadGate: gate, now: () => now);

      Future<Wal> diskWal(String name, int ts, String conv, String sess) async {
        await File('${tempDir.path}/$name').writeAsBytes(List<int>.filled(32, 1));
        return makeWal(
          timerStart: ts,
          filePath: name,
          conversationId: conv,
          recordingSessionId: sess,
          captureRoot: validRoot,
          sourceFrameStart: 0,
          sourceClockEpoch: 0,
        );
      }

      final wWaiting = await diskWal('audio_waiting.bin', 1790000000, 'c-wait', 's-wait');
      final wReady = await diskWal('audio_ready.bin', 1790000060, 'c-ready', 's-ready');
      sync.testWals = [wWaiting, wReady];

      // Defer wWaiting's group; _syncAll must skip wWaiting and upload wReady.
      await deferrals.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(wWaiting))!}, 60);
      expect(gate.hasActiveRecordingWaits, isTrue);

      await sync.syncAll();
      expect(uploaded, ['audio_ready.bin']);
      expect(wWaiting.status, WalStatus.miss);
      expect(wReady.status, WalStatus.uploaded);
      expect(gate.isRecordingWaitingCalls, greaterThan(0));

      // Once deferral expires, zero-wait fast path skips isRecordingWaiting / recordingWaitGroupKey completely.
      gate.isRecordingWaitingCalls = 0;
      now = now.add(const Duration(seconds: 90));
      expect(gate.hasActiveRecordingWaits, isFalse);
      await sync.syncAll();
      expect(uploaded, ['audio_ready.bin', 'audio_waiting.bin']);
      expect(wWaiting.status, WalStatus.uploaded);
      expect(gate.isRecordingWaitingCalls, 0);
    });

    // iOS lag trace (2026-12-16): every batch turn re-evaluated every paced WAL (coverage and
    // recording-group waits) — 28 full scans of thousands of WALs in 75 s of scrolling.
    group('drain over a paced backlog', () {
      late DateTime now;
      late RecordingWaitDeferrals deferrals;
      late List<String> uploaded;
      late List<({String? conversation, bool claim, List<String> files})> uploads;
      void Function()? onUpload;

      LocalWalSyncImpl newSync() {
        final gate = _CountingUploadGate(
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
            final names = [for (final f in files) f.uri.pathSegments.last];
            uploaded.addAll(names);
            uploads.add((conversation: conversationId, claim: claimLiveCapture, files: names));
            onUpload?.call();
            return UploadFilesResult.queued('job-${uploaded.length}');
          },
          fairUseStatusLoader: () async => {'stage': 'none'},
          clock: () => now,
          recordingWaits: deferrals,
        );
        return LocalWalSyncImpl(_NoopListener(), uploadGate: gate, now: () => now);
      }

      Future<Wal> readyWal(String name, int ts, String? conv) async {
        await File('${tempDir.path}/$name').writeAsBytes(List<int>.filled(32, 1));
        return makeWal(
            timerStart: ts, filePath: name, conversationId: conv, recordingSessionId: conv == null ? null : 's-$conv');
      }

      List<Wal> pacedWals(int count) => [
            for (var i = 0; i < count; i++)
              makeWal(
                timerStart: 1789000000 + i * 60,
                filePath: 'audio_paced_$i.bin',
                conversationId: 'c-paced',
                recordingSessionId: 's-paced',
              ),
          ];

      setUp(() {
        now = DateTime.utc(2026, 12, 6, 12);
        deferrals = RecordingWaitDeferrals(() => now);
        uploaded = [];
        uploads = [];
        onUpload = null;
      });

      test('a skipped sibling that becomes eligible mid-drain joins before its conversation claims', () async {
        final sync = newSync();
        final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
        final first = await readyWal('audio_first.bin', nowSeconds - 10, 'c-first');
        final ready = await readyWal('audio_live_a.bin', nowSeconds - 60, 'c-live');
        // A long record wait holds it when the drain scans, and is cleared during the first upload.
        final sibling = await readyWal('audio_live_b.bin', nowSeconds - 50, 'c-live');
        for (var i = 0; i <= walRecordWaitLongAfterAnswers; i++) {
          sibling.noteRecordWait(nowSeconds: nowSeconds, longestServerHint: true);
        }
        expect(sibling.recordWaitHolds(nowSeconds), isTrue);
        sync.testWals = [first, ready, sibling];
        onUpload = () {
          if (uploaded.length == 1) sibling.clearRecordWait();
        };
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploads.first.files, ['audio_first.bin']);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, lessThanOrEqualTo(2), reason: 'no per-batch rescan');
        final live = uploads.where((upload) => upload.conversation == 'c-live').toList();
        expect(live.expand((upload) => upload.files), unorderedEquals(['audio_live_a.bin', 'audio_live_b.bin']));
        for (final upload in live.where((upload) => upload.claim)) {
          expect(upload.files, unorderedEquals(['audio_live_a.bin', 'audio_live_b.bin']),
              reason: 'an immutable live-capture claim never covers part of the conversation');
        }
      });

      test('a skipped sibling stamped with a conversationId mid-drain joins before its sibling claims', () async {
        final sync = newSync();
        final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
        final first = await readyWal('audio_first_stamp.bin', nowSeconds - 10, 'c-first');
        final ready = await readyWal('audio_unstamped_a.bin', nowSeconds - 60, null);
        final sibling = await readyWal('audio_unstamped_b.bin', nowSeconds - 50, null);
        for (var i = 0; i <= walRecordWaitLongAfterAnswers; i++) {
          sibling.noteRecordWait(nowSeconds: nowSeconds, longestServerHint: true);
        }
        expect(sibling.recordWaitHolds(nowSeconds), isTrue);
        sync.testWals = [first, ready, sibling];
        onUpload = () {
          if (uploaded.length == 1) {
            ready.conversationId = 'c-stamped';
            sibling.conversationId = 'c-stamped';
            sibling.clearRecordWait();
          }
        };
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploads.first.files, ['audio_first_stamp.bin']);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, lessThanOrEqualTo(2));
        final live = uploads.where((upload) => upload.conversation == 'c-stamped').toList();
        expect(
            live.expand((upload) => upload.files), unorderedEquals(['audio_unstamped_a.bin', 'audio_unstamped_b.bin']));
        for (final upload in live.where((upload) => upload.claim)) {
          expect(upload.files, unorderedEquals(['audio_unstamped_a.bin', 'audio_unstamped_b.bin']),
              reason: 'a sibling stamped after the initial scan still joins before claimLiveCapture');
        }
      });

      test('10 batches over 6,800 paced WALs evaluate the paced backlog once, not per batch', () async {
        final sync = newSync();
        final paced = pacedWals(6800);
        final ready = [for (var i = 0; i < 10; i++) await readyWal('audio_ready_$i.bin', 1790000000 + i * 60, 'c-$i')];
        sync.testWals = [...paced, ...ready];
        await deferrals.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(paced.first))!}, 600);

        LocalWalSyncImpl.drainPendingChecksForTesting = 0;
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;
        await sync.syncAll();

        expect(uploaded, [for (var i = 0; i < 10; i++) 'audio_ready_$i.bin'], reason: 'batch order is unchanged');
        expect(paced.every((wal) => wal.status == WalStatus.miss), isTrue);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1,
            reason: 'the wait has 10 minutes left, so nothing can have lapsed when the drain ends');
        expect(LocalWalSyncImpl.drainPendingChecksForTesting, lessThan(2 * 6810),
            reason: 'O(N) once, not 10 x N (was ${10 * 6810}+)');
      });

      test('a wait that lapses mid-drain still rejoins the same drain', () async {
        final sync = newSync();
        final paced = pacedWals(3);
        final ready = [for (var i = 0; i < 3; i++) await readyWal('audio_ready_$i.bin', 1790000000 + i * 60, 'c-$i')];
        for (final wal in paced) {
          await File('${tempDir.path}/${wal.filePath}').writeAsBytes(List<int>.filled(32, 1));
        }
        sync.testWals = [...paced, ...ready];
        await deferrals.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(paced.first))!}, 60);
        // The first upload takes long enough for the recording wait to lapse.
        onUpload = () {
          if (uploaded.length == 1) now = now.add(const Duration(seconds: 90));
        };

        await sync.syncAll();

        // Once lapsed, the older paced recording is oldest-first again, as before.
        expect(uploaded, [
          'audio_ready_0.bin',
          for (final wal in paced) wal.filePath,
          'audio_ready_1.bin',
          'audio_ready_2.bin',
        ]);
        expect([...paced, ...ready].every((wal) => wal.status == WalStatus.uploaded), isTrue);
      });

      test('a refused WAL whose daily retry comes due during the drain is sent before it ends', () async {
        final sync = newSync();
        final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
        final ready = await readyWal('audio_ready.bin', 1790000000, 'c-ready');
        final refused = await readyWal('audio_refused.bin', 1790000600, 'c-refused')
          ..markUploadRejected(reasonCode: 'invalid_file', statusCode: 400, nowSeconds: nowSeconds - 86400 + 10)
          ..uploadRefusalLastAttemptAt = nowSeconds - 86400 + 10;
        expect(refused.refusalRetryDue(nowSeconds), isFalse);
        sync.testWals = [ready, refused];
        // Less than the timed rescan, so only the retry deadline can bring it back.
        onUpload = () => now = now.add(const Duration(seconds: 12));

        await sync.syncAll();

        expect(uploaded, ['audio_ready.bin', 'audio_refused.bin']);
      });

      test('a record wait that already ended adds no scan while another wait holds the row', () async {
        final sync = newSync();
        final paced = pacedWals(3);
        for (final wal in paced) {
          for (var i = 0; i <= walRecordWaitLongAfterAnswers; i++) {
            wal.noteRecordWait(nowSeconds: now.millisecondsSinceEpoch ~/ 1000 - 86400, longestServerHint: true);
          }
          expect(wal.recordWaitUntil, greaterThan(0));
        }
        sync.testWals = [...paced, await readyWal('audio_ready.bin', 1790000000, 'c-ready')];
        await deferrals.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(paced.first))!}, 600);
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, ['audio_ready.bin']);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1);
      });

      test('a WAL captured mid-drain preempts the remaining backlog without a full rescan', () async {
        final sync = newSync();
        final paced = pacedWals(500);
        final ready = [for (var i = 0; i < 3; i++) await readyWal('audio_ready_$i.bin', 1790000000 + i * 60, 'c-$i')];
        final live = await readyWal('audio_live.bin', 1789000000 - 60, 'c-live');
        sync.testWals = [...paced, ...ready];
        await deferrals.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(paced.first))!}, 600);
        onUpload = () {
          if (uploaded.length == 1) sync.testWals = [...paced, ...ready, live];
        };
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, ['audio_ready_0.bin', 'audio_live.bin', 'audio_ready_1.bin', 'audio_ready_2.bin']);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1);
      });

      // iOS lag trace (2026-12-17): ~6,800 backlog WALs were all ADMITTED, so the waiting-only
      // cache was empty and every 1 s batch re-ran admits() over the whole backlog (55-81 ms each).
      Future<List<Wal>> admittedWals(int count, {int start = 1791000000, String prefix = 'backlog'}) async => [
            for (var i = 0; i < count; i++) await readyWal('audio_${prefix}_$i.bin', start + i * 60, 'c-$prefix-$i'),
          ];

      test('10 batches over 6,800 ADMITTED WALs evaluate admits() ~1-2x, not 10xN', () async {
        final sync = newSync();
        final backlog = await admittedWals(6800);
        sync.testWals = backlog;
        onUpload = () {
          if (uploads.length == 10) sync.cancelSync();
        };
        LocalWalSyncImpl.drainCandidateVisitsForTesting = 0;
        LocalWalSyncImpl.drainPendingChecksForTesting = 0;
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, [for (var i = 0; i < 10; i++) 'audio_backlog_$i.bin'],
            reason: 'oldest-first order is unchanged');
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, lessThanOrEqualTo(2));
        expect(LocalWalSyncImpl.drainCandidateVisitsForTesting, lessThan(3 * 6800),
            reason: 'candidate selection and progress must not revisit the backlog on each batch');
        expect(LocalWalSyncImpl.drainPendingChecksForTesting, lessThan(3 * 6800),
            reason: 'admitted backlog is checked O(N) once, not 10 x N');
      });

      test('an appended live WAL preempts without changing progress for the original files', () async {
        final sync = newSync();
        final backlog = await admittedWals(2);
        final live = await readyWal('audio_appended.bin', now.millisecondsSinceEpoch ~/ 1000 - 5, 'live');
        sync.testWals = backlog;
        onUpload = () {
          if (uploads.length == 1) sync.testWals.add(live);
        };
        final progress = _Progress();
        await sync.syncAll(progress: progress);
        expect(uploaded, ['audio_backlog_0.bin', 'audio_appended.bin', 'audio_backlog_1.bin']);
        expect(progress.counts, [(0, 2), (1, 2), (1, 2), (1, 2), (1, 2), (2, 2)]);
      });

      test('clock transitions reprioritize admitted files before the next timed scan', () async {
        final sync = newSync();
        final start = now.millisecondsSinceEpoch ~/ 1000;
        final first = await readyWal('audio_first.bin', start, 'first');
        final aging = await readyWal('audio_aging.bin', start - liveCaptureMaxAgeSeconds, 'aging');
        final older = await readyWal('audio_old.bin', start - liveCaptureMaxAgeSeconds - 60, 'old');
        final future = await readyWal('audio_future.bin', start + 1, 'future');
        sync.testWals = [aging, older, first, future];
        onUpload = () {
          if (uploads.length == 1) now = now.add(const Duration(seconds: 2));
        };
        await sync.syncAll();
        expect(uploaded, ['audio_first.bin', 'audio_future.bin', 'audio_old.bin', 'audio_aging.bin']);
      });

      test('a newly stamped admitted sibling in another session prevents a partial claim', () async {
        final sync = newSync();
        final start = now.millisecondsSinceEpoch ~/ 1000;
        final first = await readyWal('audio_first.bin', start, 'first');
        final ready = await readyWal('audio_a.bin', start - 30, 'live');
        final sibling = await readyWal('audio_b.bin', start - 60, 'other');
        sync.testWals = [first, ready, sibling];
        onUpload = () {
          if (uploads.length == 1) sibling.conversationId = 'live';
        };
        await sync.syncAll();
        expect(uploaded, ['audio_first.bin', 'audio_a.bin', 'audio_b.bin']);
        expect(uploads.map((upload) => upload.claim), [true, false, false]);
      });

      test('a recording wait added mid-drain catches its WALs before upload without rescanning the backlog', () async {
        final sync = newSync();
        final ready = await admittedWals(3, start: 1790000000, prefix: 'ready');
        final paced = await admittedWals(4, start: 1791000000, prefix: 'paced');
        for (final wal in paced) {
          wal
            ..conversationId = 'c-paced'
            ..recordingSessionId = 's-paced';
        }
        sync.testWals = [...ready, ...paced];
        onUpload = () {
          if (uploads.length == 1) {
            deferrals.defer({RecordingWaitDeferrals.key(recordingGroup: recordingWaitGroupKey(paced.first))!}, 600);
          }
        };
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, ['audio_ready_0.bin', 'audio_ready_1.bin', 'audio_ready_2.bin']);
        expect(paced.every((wal) => wal.status == WalStatus.miss), isTrue);
        // Start only: the pre-upload batch check caught the deferred group without a full rescan.
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1);
      });

      test('per-batch wait mutations across 6,800 admitted WALs never trigger per-batch full scans', () async {
        final sync = newSync();
        final backlog = await admittedWals(6800);
        sync.testWals = backlog;
        onUpload = () {
          // Simulate a recording/coverage wait recorded on every completed batch, as on a busy backlog.
          final last = uploads.last.files.first;
          deferrals.defer({RecordingWaitDeferrals.key(filePath: last)!}, 600);
          if (uploads.length == 10) sync.cancelSync();
        };
        LocalWalSyncImpl.drainCandidateVisitsForTesting = 0;
        LocalWalSyncImpl.drainPendingChecksForTesting = 0;
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, [for (var i = 0; i < 10; i++) 'audio_backlog_$i.bin']);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1,
            reason: 'per-batch wait updates must not force a 6,800-WAL rescan every second');
        expect(LocalWalSyncImpl.drainCandidateVisitsForTesting, lessThan(3 * 6800),
            reason: 'candidate selection and progress must not revisit the backlog on each batch');
        expect(LocalWalSyncImpl.drainPendingChecksForTesting, lessThan(2 * 6800));
      });

      test('over an admitted backlog a new live WAL preempts and a deleted WAL is never uploaded', () async {
        final sync = newSync();
        final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
        final backlog = await admittedWals(200);
        final live = await readyWal('audio_live_now.bin', nowSeconds - 10, 'c-live-now');
        sync.testWals = backlog;
        onUpload = () {
          if (uploads.length == 1) sync.testWals = [...backlog.where((wal) => !identical(wal, backlog[1])), live];
          if (uploads.length == 3) sync.cancelSync();
        };
        LocalWalSyncImpl.drainPendingFullScansForTesting = 0;

        await sync.syncAll();

        expect(uploaded, ['audio_backlog_0.bin', 'audio_live_now.bin', 'audio_backlog_2.bin']);
        expect(LocalWalSyncImpl.drainPendingFullScansForTesting, 1, reason: 'no rescan for a new or removed WAL');
      });

      test('wait-excluded sibling restored to miss after a non-full reindex rejoins before live claim', () {
        final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
        final w1 = makeWal(timerStart: nowSeconds - 30, seconds: 10, conversationId: 'conv-restore');
        final w2 = makeWal(timerStart: nowSeconds - 20, seconds: 10, conversationId: 'conv-restore');
        final other = makeWal(timerStart: nowSeconds - 5000, seconds: 10, conversationId: 'conv-other');
        final list = WalIndexInventory().track([w1, w2, other]);
        final drain = SyncUploadDrain();
        addTearDown(drain.dispose);

        var allowW2 = false;
        int hold(Wal w) => !identical(w, w2) || allowW2 ? SyncUploadDrain.ready : SyncUploadDrain.untilChanged;

        // Initial full scan excludes w2 due to wait.
        drain.refresh(list, nowSeconds, hold, fullScan: true);
        expect(drain.admitted(w1), isTrue);
        expect(drain.admitted(w2), isFalse);

        // w2 temporarily becomes synced while a non-full reindex runs (triggered by removing `other`).
        w2.status = WalStatus.synced;
        list.remove(other);
        drain.refresh(list, nowSeconds + 1, hold, fullScan: false);
        expect(drain.admitted(w2), isFalse);

        // Persistence fails and restores w2 to miss, and its wait has now lifted.
        allowW2 = true;
        w2.status = WalStatus.miss;
        drain.refresh(list, nowSeconds + 2, hold, fullScan: false);
        expect(drain.admitted(w2), isTrue, reason: 'restored sibling must re-enter admitted set before live claim');
      });

      test('clock rollback relative to previous refresh reclassifies newly live WAL ahead of historical', () {
        final t = now.millisecondsSinceEpoch ~/ 1000;
        final borderline = makeWal(
          timerStart: t - liveCaptureMaxAgeSeconds + 5,
          seconds: 10,
          conversationId: 'conv-borderline',
        );
        final olderHistorical = makeWal(
          timerStart: t - liveCaptureMaxAgeSeconds - 1000,
          seconds: 10,
          conversationId: 'conv-old',
        );
        final list = WalIndexInventory().track([olderHistorical, borderline]);
        final drain = SyncUploadDrain();
        addTearDown(drain.dispose);

        int hold(Wal _) => SyncUploadDrain.ready;
        bool always(Wal _) => true;

        // Scan at T: borderline is live and beats olderHistorical.
        drain.refresh(list, t, hold, fullScan: true);
        expect(drain.pending(always).first, same(borderline));

        // Age-boundary reindex at T+10: borderline ages into historical, so olderHistorical (smaller start) wins.
        drain.refresh(list, t + 10, hold, fullScan: false);
        expect(drain.pending(always).first, same(olderHistorical));

        // Clock rolls back to T+5 (still >= initial scan T): borderline is live again and must win priority.
        drain.refresh(list, t + 5, hold, fullScan: false);
        expect(drain.pending(always).first, same(borderline));
      });
    });
  });

  group('CaptureStallSnapshotBuilder memoization, parity, and scale', () {
    CaptureStallSnapshotBuilder<Wal> newBuilder() => CaptureStallSnapshotBuilder<Wal>(
          idOf: (w) => w.id,
          statusOf: (w) => w.status,
          statusNameOf: (w) => w.status.name,
          retryCountOf: (w) => w.retryCount,
          isOnConnectedDevice: (w, id) =>
              (w.storage == WalStorage.sdcard || w.storage == WalStorage.flashPage) && w.device == id,
          secondsOf: (w) => w.seconds,
          deviceSlotOf: SyncProvider.captureStallDeviceSlot,
          storageOffsetOf: (w) => w.storageOffset,
          downloadFractionOf: (w) => w.deviceDownloadFraction,
        );

    test('interns miss tokens, reuses unchanged map, invalidates on mutation, and computes device metrics in one pass',
        () {
      expect(identical(CaptureStallSnapshot.walStateToken('miss', 0), CaptureStallSnapshot.walStateToken('miss', 0)),
          isTrue);
      expect(CaptureStallSnapshot.walStateToken('miss', 99), 'miss:99');
      expect(CaptureStallSnapshot.walStateToken('uploaded', 0), 'uploaded:0');

      final builder = newBuilder();
      final detector = CaptureStallDetector();
      final t0 = DateTime.utc(2026, 12, 6, 9, 0);

      final p1 = makeWal(timerStart: 1790000000, seconds: 600, retryCount: 0);
      final p2 = makeWal(timerStart: 1790000600, seconds: 600, retryCount: 2);
      final d1 = makeWal(
        timerStart: 1790001200,
        seconds: 1800,
        storage: WalStorage.sdcard,
        device: 'omi-1',
        fileNum: 3,
        storageOffset: 512,
        deviceDownloadFraction: 0.4,
      );
      final dOther = makeWal(
        timerStart: 1790001800,
        seconds: 900,
        storage: WalStorage.flashPage,
        device: 'omi-other',
        fileNum: 7,
        storageOffset: 100,
      );
      final missing = [p1, p2, d1, dOther];

      final s1 = builder.build(
        phoneItems: [p1, p2],
        phonePendingSeconds: 1200,
        hasNetwork: true,
        connectedDeviceId: 'omi-1',
        missingItems: missing,
      );
      expect(s1.phoneWalStates, {p1.id: 'miss:0', p2.id: 'miss:2'});
      expect(s1.devicePendingSeconds, 1800);
      expect(s1.deviceOffsets, {'sdcard:3': 512});
      expect(s1.deviceDownloadFractions, {'sdcard:3': 0.4});

      // Unchanged phone list returns the exact same map reference.
      final s2 = builder.build(
        phoneItems: [p1, p2],
        phonePendingSeconds: 1200,
        hasNetwork: true,
        connectedDeviceId: null,
        missingItems: missing,
      );
      expect(identical(s1.phoneWalStates, s2.phoneWalStates), isTrue);
      expect(s2.devicePendingSeconds, 0);
      expect(s2.deviceOffsets, isEmpty);
      expect(s2.deviceDownloadFractions, isEmpty);

      // Detector sees no movement on unchanged snapshots and detects movement on retryCount / timerStart changes.
      detector.evaluate(s1, t0);
      detector.evaluate(s2, t0.add(const Duration(minutes: 10)));
      expect(detector.clocks?.phoneProgressAt, t0);

      p2.retryCount = 3;
      final s3 = builder.build(
        phoneItems: [p1, p2],
        phonePendingSeconds: 1200,
        hasNetwork: true,
        connectedDeviceId: null,
        missingItems: missing,
      );
      expect(identical(s2.phoneWalStates, s3.phoneWalStates), isFalse);
      expect(s3.phoneWalStates[p2.id], 'miss:3');
      detector.evaluate(s3, t0.add(const Duration(minutes: 20)));
      expect(detector.clocks?.phoneProgressAt, t0.add(const Duration(minutes: 20)));

      // In-place timerStart mutation changes wal.id and must invalidate cache.
      p1.timerStart = 1790000001;
      final s4 = builder.build(
        phoneItems: [p1, p2],
        phonePendingSeconds: 1200,
        hasNetwork: true,
        connectedDeviceId: null,
        missingItems: missing,
      );
      expect(identical(s3.phoneWalStates, s4.phoneWalStates), isFalse);
      expect(s4.phoneWalStates.containsKey('omi-1_1790000001'), isTrue);
    });

    test('3,000-WAL repeated unchanged and draining refreshes stay fast', () {
      final builder = newBuilder();
      final detector = CaptureStallDetector();
      final wals = [for (var i = 0; i < 3000; i++) makeWal(timerStart: 1790000000 + i * 60, seconds: 60)];
      var now = DateTime.utc(2026, 12, 6, 9, 0);

      final sw = Stopwatch()..start();
      // 30 unchanged refreshes + 10 shrinking drain refreshes.
      for (var i = 0; i < 30; i++) {
        final snap = builder.build(
          phoneItems: wals,
          phonePendingSeconds: wals.length * 60,
          hasNetwork: true,
          connectedDeviceId: null,
          missingItems: wals,
        );
        detector.evaluate(snap, now);
        now = now.add(const Duration(seconds: 1));
      }
      for (var i = 0; i < 10; i++) {
        wals.removeRange(0, 5);
        final snap = builder.build(
          phoneItems: wals,
          phonePendingSeconds: wals.length * 60,
          hasNetwork: true,
          connectedDeviceId: null,
          missingItems: wals,
        );
        detector.evaluate(snap, now);
        now = now.add(const Duration(seconds: 1));
      }
      sw.stop();
      expect(wals.length, 2950);
      expect(sw.elapsedMilliseconds, lessThan(1000));
    });
  });
}
