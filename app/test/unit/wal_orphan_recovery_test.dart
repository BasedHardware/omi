import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_response_schema.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/legacy_recording_owners.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/deleted_account_uids.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/capture/local_stt_custody.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_evidence_runs.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:package_info_plus/package_info_plus.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../support/recording_analytics.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _RecoveryTimer implements Timer {
  _RecoveryTimer(this.callback);
  final void Function(Timer) callback;
  @override
  bool isActive = true;
  @override
  int tick = 0;
  void fire() {
    tick++;
    callback(this);
  }

  @override
  void cancel() {
    isActive = false;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  const now = 1794873600;
  String name(int seconds, [String device = 'pendant']) => 'audio_${device}_opus_fs320_16000_1_fs320_$seconds.bin';
  Map<String, Object?> row(String file, [String? owner = 'owner-a']) => {
        'file_path': file,
        'timer_start': now,
        'codec': 'opus_fs320',
        'storage': 'disk',
        'status': 'synced',
        'owner_uid': owner,
        'seconds': 1,
        'total_frames': 50,
      };
  Future<void> json(String name, Object value) => File('${dir.path}/$name').writeAsString(jsonEncode(value));
  Future<File> audio(String name, {List<int>? bytes}) => File('${dir.path}/$name').writeAsBytes(
        bytes ?? List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((v) => v).toList(),
      );
  Future<RecordingOrphanCensus> census({String currentOwner = 'owner-a'}) => captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now,
        currentOwner: currentOwner,
      );
  int receiptlessManagedCount(RecordingOrphanCensus result) {
    final classification = result.summary['orphan_classification'] as Map;
    final classes = classification['classes'] as Map;
    return ((classes['receiptless_managed'] as Map)['count'] as int);
  }

  Future<Wal> committedReceipt(int seconds) async {
    final id = LiveWalReceipt.newId();
    final fileName = LiveWalReceipt.uniqueName(name(now - seconds), id);
    final bytes = [seconds & 0xff, 1, 2, 3];
    final wal = Wal(
      codec: BleAudioCodec.opusFS320,
      timerStart: now - seconds,
      seconds: 1,
      totalFrames: 1,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      filePath: fileName,
      ownerUid: 'owner-a',
      liveFileWriteId: id,
      capturedOnDeviceOnly: false,
    );
    wal.fileSha256 = await LiveWalReceipt.prepare(
      File('${dir.path}/$fileName'),
      wal,
      id,
      bytes,
    );
    await File('${dir.path}/$fileName').writeAsBytes(bytes, flush: true);
    return wal;
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    LiveWalReceipt.resetDirectorySyncCircuitForTesting();
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    dir = await Directory.systemTemp.createTemp('orphan-recovery-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
    await WalFileManager.init();
    await json('wals.json', {
      'wals': [row('existing.bin')..['on_device_only'] = true],
    });
  });
  tearDown(() async {
    LiveWalReceipt.syncDirectoryForTesting = null;
    LiveWalReceipt.resetDirectorySyncCircuitForTesting();
    LiveWalReceipt.writeReceiptForTesting = null;
    LiveWalReceipt.writeAudioForTesting = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(seconds: 30);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  test(
    'the census backs off to every two hours while live audio streams, and still runs',
    () {
      final t0 = DateTime.utc(2026, 11, 21, 5);
      expect(orphanRecoveryDue(now: t0), isTrue, reason: 'never run: due');
      expect(
        orphanRecoveryDue(now: t0, lastLiveFrame: t0),
        isFalse,
        reason: 'streaming and never scanned: the first wake must not scan',
      );
      final idleLater = t0.add(const Duration(minutes: 15));
      expect(
        orphanRecoveryDue(now: idleLater, lastRun: t0),
        isTrue,
        reason: 'idle: every 15 minutes',
      );
      expect(
        orphanRecoveryDue(
          now: idleLater,
          lastRun: t0,
          lastLiveFrame: idleLater.subtract(const Duration(seconds: 5)),
        ),
        isFalse,
        reason: 'streaming: not each quarter hour',
      );
      expect(
        orphanRecoveryDue(
          now: idleLater,
          lastRun: t0,
          lastLiveFrame: idleLater.subtract(const Duration(minutes: 2)),
        ),
        isTrue,
        reason: 'a capture that stopped a while ago is idle',
      );
      final twoHours = t0.add(orphanRecoveryStreamingInterval);
      expect(
        orphanRecoveryDue(now: twoHours, lastRun: t0, lastLiveFrame: twoHours),
        isTrue,
        reason: 'it still runs while streaming, every two hours',
      );
    },
  );

  test(
    'classifies every class, strict frames and the inclusive recovery-window boundary without writes',
    () async {
      final files = [
        name(now - orphanRecoveryWindowSeconds),
        name(now - orphanRecoveryWindowSeconds - 1),
        // Admissible under the 60-day server lookback; the 28-day window used to expire it.
        name(now - 40 * 86400),
        name(now),
        '${name(now)}.part',
        '${name(now)}.torn',
        name(now, 'omibatchphone'),
        name(now, 'omimobilebatch'),
        'audio_bad.bin',
        name(now - 1),
      ];
      for (final f in files) {
        await audio(f);
      }
      await audio(
        name(now - 1),
        bytes: [1, 0, 0, 0, 7, 4],
      ); // valid prefix, torn tail
      final before = {
        for (final f in files) f: await File('${dir.path}/$f').readAsBytes(),
      };
      final result = await census();
      expect(result.complete, isTrue);
      expect(
        result.orphans.where((f) => f.classification == 'working').length,
        4,
      );
      expect(
        result.orphans.where((f) => f.classification == 'unparseable').length,
        2,
      );
      expect(
        result.orphans.where((f) => f.classification == 'expired').length,
        1,
      );
      expect(
        result.orphans.where((f) => f.classification == 'recoverable').length,
        3,
      );
      expect(
        result.orphans.singleWhere((f) => f.filePath.endsWith(name(now - 40 * 86400))).classification,
        'recoverable',
      );
      for (final f in files) {
        expect(await File('${dir.path}/$f').readAsBytes(), before[f]);
      }
      expect(jsonEncode(result.summary), isNot(contains('owner-a')));
      expect(jsonEncode(result.summary), isNot(contains('audio_pendant')));
    },
  );

  test('conflicting frame-size markers cannot invent a duration', () async {
    await audio('audio_device_opus_fs320_16000_1_fs160_$now.bin');
    expect((await census()).orphans.single.classification, 'unparseable');
  });

  test(
    'foreign history and foreign capture journal fence ownership; ownerless rows do not',
    () async {
      await audio(name(now));
      await json('wals_backup.json', {
        'wals': [row('old.bin', 'owner-b')],
      });
      expect((await census()).orphans.single.classification, 'owner_unknown');
      for (final owner in [null, '', 'legacy']) {
        await json('wals_backup.json', {
          'wals': [row('old.bin', owner)],
        });
        expect((await census()).orphans.single.classification, 'recoverable', reason: 'owner $owner');
      }
      await File('${dir.path}/wals_backup.json').delete();
      await json('capture_committed_foreign.json', []);
      expect((await census()).orphans.single.classification, 'owner_unknown');
    },
  );

  test('unreadable census cannot produce recoverable candidates', () async {
    await audio(name(now));
    await File('${dir.path}/wals.json.corrupt-1').writeAsString('{');
    final result = await census();
    expect(result.complete, isFalse);
    expect(
      result.orphans.where((f) => f.classification == 'recoverable'),
      isEmpty,
    );
  });

  test('every durable source reserves its audio and owner history', () async {
    final names = List.generate(8, (i) => name(now - i));
    for (final f in names) {
      await audio(f);
    }
    await json('wals.json', {
      'wals': [row(names[0])],
    });
    await json('wals_backup.json', {
      'wals': [row(names[1])],
    });
    await json('wals.json.corrupt-1', {
      'wals': [row(names[2])],
    });
    await json('wals.json.tmp', {
      'wals': [row(names[3])],
    });
    await json('${names[4]}.batch-journal', row(names[4]));
    await json('omibatch_owners.json', {names[5]: 'owner-a'});
    await Directory('${dir.path}/pendant_ring_custody').create();
    await json('pendant_ring_custody/custody_device.json', {
      'version': 1,
      'device_id': 'device',
      'ring_ranges': [],
      'live_ranges': [
        {
          'start_seq': 0,
          'end_seq': 1,
          'start_live': 0,
          'end_live': 50,
          'wals': [
            {'file': names[6], 'owner': 'owner-a', 'bytes': 250, 'frames': 50},
          ],
        },
      ],
    });
    final hash = sha256.convert(utf8.encode('owner-a'));
    await json('capture_committed_$hash.json', []);
    final result = await census();
    expect(result.complete, isTrue);
    expect(result.orphans.map((f) => f.filePath.split('/').last), [names[7]]);
    expect(result.orphans.single.classification, 'recoverable');
    expect(
      (result.summary['orphan_classification'] as Map)['classes']['recoverable']['count'],
      1,
    );
    await json('omibatch_owners.json', {names[5]: 'owner-b'});
    expect((await census()).orphans.single.classification, 'owner_unknown');
  });

  test('an owner receipt alone never proves the phone owner', () async {
    await json('wals.json', {'wals': []});
    await json('omibatch_owners.json', {'receipt.bin': 'owner-a'});
    await audio(name(now));
    expect((await census()).orphans.single.classification, 'owner_unknown');
  });

  test(
    'legal ownerless ring refs reserve files and do not block a proven owner',
    () async {
      await audio(name(now));
      await audio(name(now - 1));
      await Directory('${dir.path}/pendant_ring_custody').create();
      await json('pendant_ring_custody/custody_device.json', {
        'version': 1,
        'device_id': 'device',
        'live_ranges': [],
        'ring_ranges': [
          {
            'start_seq': 0,
            'end_seq': 1,
            'wals': [
              {'file': name(now), 'bytes': 250, 'frames': 50},
            ],
          },
        ],
      });
      final result = await census();
      expect(result.complete, isTrue);
      expect(result.orphans.length, 1);
      expect(result.orphans.single.classification, 'recoverable');
    },
  );

  test(
    'valid batch-session and download receipts reserve every file',
    () async {
      await Directory('${dir.path}/pendant_ring_custody').create();
      for (var i = 0; i < 3; i++) {
        await audio(name(now - i));
      }
      await json('pendant_ring_custody/custody_device.json', {
        'version': 1,
        'device_id': 'device',
        'live_ranges': [],
        'ring_ranges': [],
        'batch_sessions': [
          {
            'id': 's',
            'marks': [
              [0, 0, 0],
            ],
            'chunks': [
              {
                'file': name(now),
                'owner': 'owner-a',
                'bytes': 250,
                'frames': 50,
                'live_start': 0,
                'live_end': 50,
              },
            ],
          },
        ],
      });
      await json('pendant_ring_custody/custody_device.json.downloads.1.tmp', {
        'device': 'device',
        'ring': 1,
        'ranges': [
          {
            'start_seq': 0,
            'end_seq': 1,
            'wals': [
              {
                'file': name(now - 1),
                'owner': 'owner-a',
                'bytes': 250,
                'frames': 50,
                'download_ring': 1,
                'download_start': 0,
                'download_end': 1,
                'download_device': 'device',
              },
            ],
          },
        ],
      });
      final result = await census();
      expect(result.complete, isTrue);
      expect(result.orphans.single.filePath, '${dir.path}/${name(now - 2)}');
    },
  );

  test(
    'classifier scales to 3000 files and caches only unchanged framing',
    () async {
      await Future.wait(List.generate(3000, (i) => audio(name(now - i))));
      final result = await census();
      expect(result.orphans.length, 3000);
      expect(
        result.orphans.every((f) => f.classification == 'recoverable'),
        isTrue,
      );
      expect(
        (result.summary['orphan_classification'] as Map)['frame_files_read'],
        3000,
      );
      final cached = await captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now,
        currentOwner: 'owner-a',
        frameCache: result.frameCache,
      );
      expect(
        (cached.summary['orphan_classification'] as Map)['frame_files_read'],
        0,
      );
      expect(
        (cached.summary['orphan_classification'] as Map)['frame_cache_hits'],
        3000,
      );
      final exported = await captureRecordingInventory(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now,
        currentOwner: 'owner-a',
        frameCache: cached.frameCache,
      );
      expect((exported['orphan_classification'] as Map)['frame_files_read'], 0);
      expect(
        (exported['orphan_classification'] as Map)['frame_cache_hits'],
        3000,
      );
      final changed = File('${dir.path}/${name(now)}');
      final stamp = (await changed.stat()).modified;
      await changed.writeAsBytes(
        List.filled(250, 0),
      ); // same size, invalid framing
      await changed.setLastModified(stamp.add(const Duration(seconds: 1)));
      final rechecked = await captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now,
        currentOwner: 'owner-a',
        frameCache: cached.frameCache,
      );
      expect(
        (rechecked.summary['orphan_classification'] as Map)['frame_files_read'],
        1,
      );
      expect(
        (rechecked.summary['orphan_classification'] as Map)['frame_cache_hits'],
        2999,
      );
      expect(
        rechecked.orphans.singleWhere((f) => f.filePath == changed.path).classification,
        'unparseable',
      );
      // An unchanged malformed file is not reread on every wake...
      final sameDay = await captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now + 3600,
        currentOwner: 'owner-a',
        frameCache: rechecked.frameCache,
      );
      expect(
        (sameDay.summary['orphan_classification'] as Map)['frame_files_read'],
        0,
      );
      expect(
        (sameDay.summary['orphan_classification'] as Map)['frame_cache_hits'],
        3000,
      );
      expect(
        sameDay.orphans.singleWhere((f) => f.filePath == changed.path).classification,
        'unparseable',
      );
      // ...but zero may mean a transient read failure, so the negative result expires after a day.
      final retried = await captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now + 86400,
        currentOwner: 'owner-a',
        frameCache: sameDay.frameCache,
      );
      expect(
        (retried.summary['orphan_classification'] as Map)['frame_files_read'],
        1,
      );
      expect(
        (retried.summary['orphan_classification'] as Map)['frame_cache_hits'],
        2999,
      );
    },
  );
  test(
    'unowned and out-of-window orphans are classified without reading audio',
    () async {
      await audio(name(now - 40 * 86400));
      await json('wals_backup.json', {
        'wals': [row('foreign.bin', 'owner-b')],
      });
      await audio(name(now - 60));
      final result = await census();
      expect(
        (result.summary['orphan_classification'] as Map)['frame_files_read'],
        0,
      );
      expect(result.orphans.map((f) => f.classification).toSet(), {
        'owner_unknown',
      });
    },
  );
  Future<LocalWalSyncImpl> ledger({
    DateTime Function()? clock,
    SyncUploadGate? gate,
    Timer Function(Duration, void Function(Timer))? periodic,
    void Function(Map<String, Object?>)? onEvent,
    Future<RecordingOrphanCensus> Function()? scan,
    Future<bool> Function()? off,
    bool foreground = true,
    bool Function()? foregroundProbe,
    bool realCensus = false,
    bool realPersistence = false,
    bool typedTelemetry = false,
    Future<void> Function(List<Wal>)? persist,
    List<Map<String, Object?>>? events,
    Future<bool> Function()? reclaimOff,
    void Function(Map<String, Object?>)? onReclaim,
    void Function(WalWriteReceipt)? receiptTelemetry,
  }) async {
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: clock ?? () => DateTime.fromMillisecondsSinceEpoch(now * 1000),
      uploadGate: gate,
      orphanCensus: realCensus ? null : scan ?? census,
      orphanRecoveryOff: off ?? () async => false,
      orphanReclaimOff: reclaimOff,
      orphanReclaimTelemetry: onReclaim,
      orphanForeground: foregroundProbe ?? () => foreground,
      periodic: periodic ?? ((_, callback) => _RecoveryTimer(callback)),
      orphanTelemetry: typedTelemetry
          ? null
          : (v) {
              events?.add(v);
              onEvent?.call(v);
            },
      liveWalReceiptTelemetry: receiptTelemetry,
      deltaIndexAllowed: realPersistence ? () async => true : null,
      persistWals: realPersistence
          ? null
          : persist ??
              (rows) async {
                await WalFileManager.saveWals(rows);
              },
    );
    sync.start();
    await sync.walReady;
    addTearDown(() async {
      await sync.stop();
      (await sync.indexWorkerForTesting)?.close();
    });
    return sync;
  }

  test('foreground recovery publishes the daily report from its own bounded census', () async {
    final sync = await ledger(realCensus: true, reclaimOff: () async => true);
    await sync.recoverOrphanAudio();
    final file = File('${dir.path}/orphan_reclaim_dry_run.json');
    const enabled = bool.fromEnvironment('OMI_ORPHAN_RECLAIM_DRY_RUN', defaultValue: true) &&
        bool.fromEnvironment('OMI_BOUNDED_RECORDING_CENSUS', defaultValue: true);
    expect(await file.exists(), enabled);
    if (!enabled) return;
    final bytes = await file.readAsBytes();
    expect(jsonDecode(utf8.decode(bytes))['census_complete'], true);
    await sync.recoverOrphanAudio();
    expect(await file.readAsBytes(), bytes);
  });

  test('leaving the foreground cancels an in-flight census and writes no report', () async {
    // Wave 6A: a census started on resume used to keep walking, decoding and
    // allocation-probing every file after the phone locked, only for the
    // foreground fence to discard it.
    final events = <Map<String, Object?>>[];
    final sync = await ledger(realCensus: true, reclaimOff: () async => true, events: events);
    final pass = sync.recoverOrphanAudio();
    sync.didChangeAppLifecycleState(AppLifecycleState.hidden);
    expect(await pass, isNull);
    expect(events.single['result'], 'background');
    expect(await File('${dir.path}/orphan_reclaim_dry_run.json').exists(), isFalse);
    expect(await File('${dir.path}/orphan_reclaim_dry_run.incomplete.json').exists(), isFalse);

    // The next foreground pass runs a fresh census to completion.
    events.clear();
    expect(await sync.recoverOrphanAudio(), isNotNull);
    expect(events.single['result'], 'completed');
  });

  test('background-cancelled scheduled census restores the recovery due clock', () async {
    final events = <Map<String, Object?>>[];
    final sync = await ledger(realCensus: true, reclaimOff: () async => true, events: events);
    expect(sync.orphanRecoveryDueNow, isTrue);
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    sync.didChangeAppLifecycleState(AppLifecycleState.hidden);
    // The cancelled census reports, writes its audit file and only then restores the clock, all
    // behind real file work. Wait for both, up to 2 s: a fixed 50 ms was too short on a loaded runner.
    bool settled() => events.any((e) => e['result'] == 'background') && sync.orphanRecoveryDueNow;
    for (var i = 0; i < 200 && !settled(); i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(events.any((e) => e['result'] == 'background'), isTrue);
    expect(sync.orphanRecoveryDueNow, isTrue, reason: 'cancelled census must not consume the 15-min cooldown');
  });

  // iOS lag trace (2026-12-16): a scheduled census statted every Documents file (28.5 s of
  // File::Stat and 25 s of concurrent GC on its worker in a 75 s window) while David scrolled.
  test('a touch holds the scheduled census start until the screen is left alone', () async {
    var clock = DateTime.fromMillisecondsSinceEpoch(now * 1000);
    var scans = 0;
    final sync = await ledger(
      clock: () => clock,
      reclaimOff: () async => true,
      scan: () {
        scans++;
        return census();
      },
    );
    expect(sync.orphanRecoveryDueNow, isTrue);
    sync.testNoteUserTouch(const PointerMoveEvent());
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await Future<void>.delayed(const Duration(milliseconds: 50));
    expect(scans, 0, reason: 'no directory walk starts beside a scroll');
    expect(sync.orphanRecoveryDueNow, isTrue, reason: 'a held start does not spend the 15-minute clock');

    // Hover and other pointer kinds are not a scroll.
    clock = clock.add(orphanCensusStartQuiet);
    sync.testNoteUserTouch(const PointerHoverEvent());
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    for (var i = 0; i < 200 && scans == 0; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 10));
    }
    expect(scans, 1);
    expect(sync.orphanRecoveryDueNow, isFalse);
  });

  test('a census worker pauses while held and still stops promptly when cancelled', () async {
    Future<RecordingOrphanCensus> paced(RecordingCensusCancellation cancellation) => captureRecordingCensus(
          documents: dir.path,
          memoryBuckets: {'active': []},
          phoneSeconds: now,
          currentOwner: 'owner-a',
          bounded: true,
          cancellation: cancellation,
        );

    final held = RecordingCensusCancellation();
    held.holdUntil(DateTime.now().add(const Duration(milliseconds: 800)));
    final watch = Stopwatch()..start();
    final result = await paced(held);
    watch.stop();
    held.dispose();
    expect(watch.elapsedMilliseconds, greaterThanOrEqualTo(700), reason: 'the worker waited out the hold');
    expect(result.owner, 'owner-a');

    final cancelled = RecordingCensusCancellation();
    cancelled.holdUntil(DateTime.now().add(const Duration(minutes: 5)));
    final stopped = Stopwatch()..start();
    final pass = paced(cancelled);
    await Future<void>.delayed(const Duration(milliseconds: 200));
    cancelled.cancel();
    await expectLater(pass, throwsA(isA<RecordingCensusCancelled>()));
    cancelled.dispose();
    expect(stopped.elapsed, lessThan(const Duration(seconds: 5)), reason: 'a hold never outlives a cancel');
  });

  final receiptFrames = List.generate(50, (i) => [i]);

  Future<void> captureReceiptAudio(
    LocalWalSyncImpl sync, {
    String sessionId = 'receipt-session',
  }) async {
    await sync.onAudioCodecChanged(BleAudioCodec.opusFS320);
    sync.setDeviceInfo('pendant', 'Omi DevKit');
    sync.setActiveRecordingSessionId(sessionId);
    for (final payload in receiptFrames) {
      sync.onFrameCaptured(
        WalFrame(
          payload: payload,
          syncKey: FrameSyncKey([payload.single, 0, 0]),
        ),
        captureRoot: 'receipt-capture',
      );
    }
  }

  File receiptFor(String name) => File('${LiveWalReceipt.directory(dir).path}/$name.json');

  test(
    'receipt publication syncs both rename directories before returning',
    () async {
      final synced = <String>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async => synced.add(directory.path);
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final audioFile = File('${dir.path}/$filename');
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );
      await LiveWalReceipt.prepare(
        audioFile,
        captured,
        id,
        encodeWalFrames(receiptFrames),
      );
      expect(synced, [
        dir.path,
        LiveWalReceipt.directory(dir).path,
        dir.path,
        '${LiveWalReceipt.directory(dir).path}/staging',
        LiveWalReceipt.directory(dir).path,
      ]);
      expect(await audioFile.exists(), isFalse);
      expect(await receiptFor(filename).exists(), isTrue);
    },
  );

  test(
    'post-rename directory sync failure retires the unpublished receipt',
    () async {
      final receiptDirectory = LiveWalReceipt.directory(dir);
      var receiptDirectorySyncs = 0;
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path == receiptDirectory.path && ++receiptDirectorySyncs == 2) {
          throw const FileSystemException(
            'injected post-rename directory sync failure',
          );
        }
      };
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final audioFile = File('${dir.path}/$filename');
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );

      await expectLater(
        LiveWalReceipt.prepare(
          audioFile,
          captured,
          id,
          encodeWalFrames(receiptFrames),
        ),
        throwsA(isA<FileSystemException>()),
      );

      expect(
        receiptDirectorySyncs,
        3,
        reason: 'the failed publication gets a durable cleanup attempt',
      );
      expect(await receiptFor(filename).exists(), isFalse);
      expect(await audioFile.exists(), isFalse);
      expect(receiptDirectory.listSync().whereType<File>(), isEmpty);
    },
  );

  test(
    'partial staging receipt write is removed and its directory synced',
    () async {
      final synced = <String>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async => synced.add(directory.path);
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        await file.writeAsString(body.substring(0, 12), flush: true);
        throw const FileSystemException('injected partial receipt write');
      };
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final staging = Directory(
        '${LiveWalReceipt.directory(dir).path}/staging',
      );
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );

      await expectLater(
        LiveWalReceipt.prepare(
          File('${dir.path}/$filename'),
          captured,
          id,
          encodeWalFrames(receiptFrames),
        ),
        throwsA(isA<FileSystemException>()),
      );

      expect(staging.listSync(), isEmpty);
      expect(synced, contains(staging.path));
      expect(receiptFor(filename).existsSync(), isFalse);
    },
  );

  test(
    'receipt cleanup sync failure preserves the original publication error',
    () async {
      final staging = Directory(
        '${LiveWalReceipt.directory(dir).path}/staging',
      );
      const publicationFailure = FileSystemException(
        'injected receipt publication failure',
      );
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path == staging.path) {
          throw const FileSystemException(
            'injected staging cleanup sync failure',
          );
        }
      };
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        await file.writeAsString(body.substring(0, 12), flush: true);
        throw publicationFailure;
      };
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );

      LiveWalReceiptPublicationException? failure;
      try {
        await LiveWalReceipt.prepare(
          File('${dir.path}/$filename'),
          captured,
          id,
          encodeWalFrames(receiptFrames),
        );
      } on LiveWalReceiptPublicationException catch (error) {
        failure = error;
      }

      expect(failure, isNotNull);
      expect(identical(failure!.cause, publicationFailure), isTrue);
      expect(failure.directorySyncFailure.reportFailure, isTrue);
    },
  );

  test(
    'receipt cleanup sync failure emits typed telemetry from the WAL flush',
    () async {
      final staging = Directory(
        '${LiveWalReceipt.directory(dir).path}/staging',
      );
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path == staging.path) {
          throw const FileSystemException(
            'injected staging cleanup sync failure',
          );
        }
      };
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        await file.writeAsString(body.substring(0, 12), flush: true);
        throw const FileSystemException('injected receipt publication failure');
      };
      final events = <WalWriteReceipt>[];
      final writer = await ledger(
        realCensus: true,
        receiptTelemetry: events.add,
      );
      await captureReceiptAudio(writer);

      await writer.finalizeCurrentSession();

      final written = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(written.storage, WalStorage.disk);
      expect(written.liveFileWriteId, isNull);
      expect(
        events.any(
          (event) => event.result == WalWriteReceiptResult.publishFailed,
        ),
        isTrue,
      );
      expect(
        events.any(
          (event) => event.result == WalWriteReceiptResult.directorySyncFailed,
        ),
        isTrue,
      );
      expect(staging.listSync(), isEmpty);
    },
  );

  test(
    'receipt publication calls the durability channel with each exact directory',
    () async {
      LiveWalReceipt.syncDirectoryForTesting = null;
      final calls = <MethodCall>[];
      const channel = MethodChannel('com.omi/live_wal_receipt_durability');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      messenger.setMockMethodCallHandler(channel, (call) async {
        calls.add(call);
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(channel, (_) async => null),
      );
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );

      await LiveWalReceipt.prepare(
        File('${dir.path}/$filename'),
        captured,
        id,
        encodeWalFrames(receiptFrames),
      );

      expect(calls, isNotEmpty);
      expect(calls.every((call) => call.method == 'syncDirectory'), isTrue);
      final paths = calls.map((call) => (call.arguments as Map)['path']).toSet();
      expect(paths, contains(dir.path));
      expect(paths, contains(LiveWalReceipt.directory(dir).path));
      expect(paths, contains('${LiveWalReceipt.directory(dir).path}/staging'));
    },
  );

  test(
    'receipt-directory durability failure persists an owner-stamped audio fallback',
    () async {
      LiveWalReceipt.syncDirectoryForTesting = null;
      const channel = MethodChannel('com.omi/live_wal_receipt_durability');
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      final syncedPaths = <String>[];
      messenger.setMockMethodCallHandler(channel, (call) async {
        final directory = (call.arguments as Map)['path'] as String;
        syncedPaths.add(directory);
        if (directory == LiveWalReceipt.directory(dir).path) {
          throw PlatformException(
            code: 'injected_receipt_directory_sync_failure',
          );
        }
        return null;
      });
      addTearDown(
        () => messenger.setMockMethodCallHandler(channel, (_) async => null),
      );
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);

      await writer.finalizeCurrentSession();

      final written = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(written.storage, WalStorage.disk);
      expect(written.ownerUid, 'owner-a');
      expect(written.liveFileWriteId, isNull);
      final audioFile = File('${dir.path}/${written.filePath}');
      expect(
        await audioFile.readAsBytes(),
        orderedEquals(encodeWalFrames(receiptFrames)),
      );
      expect(syncedPaths, contains(dir.path));
      expect(syncedPaths, contains(LiveWalReceipt.directory(dir).path));
      final indexed = await WalFileManager.loadIndexedWals();
      expect(
        indexed.singleWhere((wal) => wal.filePath == written.filePath).ownerUid,
        'owner-a',
      );
      expect(await receiptFor(written.filePath!).exists(), isFalse);
      expect(
        LiveWalReceipt.directory(dir).listSync().whereType<File>(),
        isEmpty,
      );
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'audio directory sync failure keeps receiptless bytes and retries without rewriting',
    () async {
      var allowSync = false;
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path == dir.path && !allowSync) {
          throw const FileSystemException('injected directory sync failure');
        }
      };
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);
      SharedPreferencesUtil().uid = 'legacy';
      await writer.finalizeCurrentSession();
      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(pending.storage, WalStorage.mem);
      expect(pending.data, isNotEmpty);
      expect(
        (await WalFileManager.loadIndexedWals()).any(
          (wal) => wal.filePath == pending.filePath,
        ),
        isFalse,
      );
      final audioFiles = dir.listSync().whereType<File>().where((file) => file.path.endsWith('.bin')).toList();
      expect(audioFiles, hasLength(1));
      final file = audioFiles.single;
      final expected = encodeWalFrames(pending.data);
      expect(await file.readAsBytes(), orderedEquals(expected));
      expect(
        receiptlessManagedCount(await census()),
        1,
        reason: 'restart inventory sees aggregate-only bytes, not replayable ownership',
      );
      expect(
        (await WalFileManager.loadIndexedWals()).any(
          (wal) => wal.filePath == file.uri.pathSegments.last,
        ),
        isFalse,
      );
      expect(await file.readAsBytes(), orderedEquals(expected));
      final restarted = await ledger(realCensus: true);
      expect(
        restarted.testWals.any(
          (wal) => wal.filePath == file.uri.pathSegments.last,
        ),
        isFalse,
        reason: 'a fresh WAL service does not claim receiptless audio after restart',
      );
      expect(await file.readAsBytes(), orderedEquals(expected));

      allowSync = true;
      await writer.onAudioCodecChanged(BleAudioCodec.opus);
      final retried = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(retried.storage, WalStorage.disk);
      expect(
        retried.filePath,
        file.uri.pathSegments.last,
        reason: 'retry reuses the completed file',
      );
      expect(await file.readAsBytes(), orderedEquals(expected));
      expect(
        (await WalFileManager.loadIndexedWals()).any(
          (wal) => wal.filePath == retried.filePath,
        ),
        isTrue,
      );
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'account purge removes receiptless audio after its directory sync fails',
    () async {
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path == dir.path) throw const FileSystemException('injected directory sync failure');
      };
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);
      // Legacy capture uses receiptless writes; purge that same account.
      SharedPreferencesUtil().uid = 'legacy';
      await writer.finalizeCurrentSession();
      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(pending.ownerUid, 'legacy');
      expect(pending.storage, WalStorage.mem);
      final audioFile = dir.listSync().whereType<File>().singleWhere(
            (file) => file.path.endsWith('.bin'),
          );
      expect(await audioFile.exists(), isTrue);

      expect(await writer.purgeAccountWals('legacy'), 1);

      expect(await audioFile.exists(), isFalse);
      expect(writer.testWals, isNot(contains(pending)));
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'stale receipt publication failure after logout emits no publishFailed telemetry',
    () async {
      final entered = Completer<void>();
      final release = Completer<void>();
      final events = <WalWriteReceipt>[];
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        if (!entered.isCompleted) entered.complete();
        await release.future;
        throw const FileSystemException('injected receipt publication failure');
      };
      final writer = await ledger(receiptTelemetry: events.add);
      await captureReceiptAudio(writer);
      final finalize = writer.finalizeCurrentSession();
      await entered.future;
      writer.clearUserData();
      release.complete();
      await finalize;
      expect(
        events.where(
          (event) => event.result == WalWriteReceiptResult.publishFailed,
        ),
        isEmpty,
      );
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'stale directory sync failure after logout emits no directorySyncFailed telemetry',
    () async {
      final entered = Completer<void>();
      final release = Completer<void>();
      final events = <WalWriteReceipt>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path != dir.path) return;
        if (!entered.isCompleted) entered.complete();
        await release.future;
        throw const FileSystemException(
          'injected parent directory sync failure',
        );
      };
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        throw const FileSystemException('force receiptless fallback');
      };
      final writer = await ledger(receiptTelemetry: events.add);
      await captureReceiptAudio(writer);
      final finalize = writer.finalizeCurrentSession();
      await entered.future;
      writer.clearUserData();
      release.complete();
      await finalize;
      expect(
        events.where(
          (event) => event.result == WalWriteReceiptResult.directorySyncFailed,
        ),
        isEmpty,
      );
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'repeated directory sync failures back off and recover only after a successful barrier probe',
    () async {
      var currentSeconds = now;
      var syncElapsed = Duration.zero;
      var allowSync = false;
      var syncCalls = 0;
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path != dir.path) return;
        syncCalls++;
        if (!allowSync) {
          throw const FileSystemException(
            'injected persistent directory sync failure',
          );
        }
      };
      LiveWalReceipt.directorySyncElapsedForTesting = () => syncElapsed;
      final events = <WalWriteReceipt>[];
      final writer = await ledger(
        realCensus: true,
        clock: () => DateTime.fromMillisecondsSinceEpoch(currentSeconds * 1000),
        receiptTelemetry: events.add,
      );
      await captureReceiptAudio(writer);
      SharedPreferencesUtil().uid = 'legacy';
      await writer.finalizeCurrentSession();
      await writer.onAudioCodecChanged(BleAudioCodec.opus);
      await writer.onAudioCodecChanged(BleAudioCodec.opus);

      final held = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(held.storage, WalStorage.mem);
      expect(
        events.any(
          (event) => event.result == WalWriteReceiptResult.directorySyncFailed,
        ),
        isTrue,
      );
      expect(LiveWalReceipt.directorySyncCircuitOpenForTesting, isTrue);

      currentSeconds += 60;
      await captureReceiptAudio(writer, sessionId: 'fast-retry-session');
      await writer.finalizeCurrentSession();

      var retained = writer.testWals.where((wal) => wal.storage == WalStorage.mem).toList();
      expect(
        retained.map((wal) => wal.recordingSessionId),
        containsAll(['receipt-session', 'fast-retry-session']),
      );
      expect(
        syncCalls,
        3,
        reason: 'the open circuit fails fast without repeatedly calling the native channel',
      );
      expect(
        dir.listSync().whereType<File>().where(
              (file) => file.path.endsWith('.bin'),
            ),
        hasLength(1),
      );

      final firstRetryAfter = LiveWalReceipt.directorySyncRetryAfterForTesting!;
      syncElapsed = firstRetryAfter + const Duration(milliseconds: 1);
      await expectLater(
        LiveWalReceipt.syncAudioParentDirectory(File('${dir.path}/probe.bin')),
        throwsA(isA<LiveWalDirectorySyncException>()),
      );
      final secondRetryAfter = LiveWalReceipt.directorySyncRetryAfterForTesting!;
      expect(secondRetryAfter, syncElapsed + const Duration(seconds: 60));
      expect(syncCalls, 4);

      syncElapsed = secondRetryAfter + const Duration(milliseconds: 1);
      currentSeconds += 120;
      allowSync = true;
      await captureReceiptAudio(writer, sessionId: 'retry-session');
      await writer.finalizeCurrentSession();

      retained = writer.testWals.where((wal) => wal.storage == WalStorage.mem).toList();
      expect(retained, isEmpty);
      expect(LiveWalReceipt.directorySyncCircuitOpenForTesting, isFalse);
      expect(syncCalls, greaterThan(3));
      expect(
        writer.testWals.any(
          (wal) => wal.recordingSessionId == 'retry-session' && wal.storage == WalStorage.disk,
        ),
        isTrue,
      );
    },
  );

  test(
    'partial audio write retires its published receipt durably and keeps the WAL in memory',
    () async {
      final synced = <String>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async => synced.add(directory.path);
      LiveWalReceipt.writeAudioForTesting = (file, bytes) async {
        await file.writeAsBytes(
          bytes.take(bytes.length ~/ 2).toList(),
          flush: true,
        );
        throw const FileSystemException('injected partial audio write');
      };
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);

      await writer.finalizeCurrentSession();

      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(pending.storage, WalStorage.mem);
      expect(pending.data, isNotEmpty);
      expect(
        dir.listSync().whereType<File>().where(
              (file) => file.path.endsWith('.bin'),
            ),
        isEmpty,
      );
      expect(
        LiveWalReceipt.directory(dir).listSync().whereType<File>(),
        isEmpty,
      );
      expect(synced, contains(dir.path));
      expect(synced, contains(LiveWalReceipt.directory(dir).path));
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'receiptless audio retry probes an open directory circuit before writing',
    () async {
      var elapsed = Duration.zero;
      var allowSync = false;
      var syncCalls = 0;
      var writeCalls = 0;
      LiveWalReceipt.directorySyncElapsedForTesting = () => elapsed;
      LiveWalReceipt.syncDirectoryForTesting = (_) async {
        syncCalls++;
        if (!allowSync) throw const FileSystemException('injected retry-probe failure');
      };
      final audioFile = File('${dir.path}/receiptless-retry.bin');
      LiveWalReceipt.writeAudioForTesting = (file, bytes) async {
        writeCalls++;
        await file.writeAsBytes(bytes, flush: true);
      };

      for (var i = 0; i < 3; i++) {
        await expectLater(
          LiveWalReceipt.syncAudioParentDirectory(audioFile),
          throwsA(isA<LiveWalDirectorySyncException>()),
        );
      }
      expect(LiveWalReceipt.directorySyncCircuitOpenForTesting, isTrue);
      elapsed = LiveWalReceipt.directorySyncRetryAfterForTesting! + const Duration(milliseconds: 1);

      await expectLater(
        LiveWalReceipt.writeReceiptlessAudio(audioFile, [1, 2, 3]),
        throwsA(isA<LiveWalDirectorySyncException>()),
      );
      expect(writeCalls, 0);
      expect(await audioFile.exists(), isFalse);
      expect(
        syncCalls,
        4,
        reason: 'the expired circuit probes before any receiptless file is created',
      );

      elapsed = LiveWalReceipt.directorySyncRetryAfterForTesting! + const Duration(milliseconds: 1);
      allowSync = true;
      await LiveWalReceipt.writeReceiptlessAudio(audioFile, [1, 2, 3]);
      expect(writeCalls, 1);
      expect(await audioFile.readAsBytes(), [1, 2, 3]);
      expect(LiveWalReceipt.directorySyncCircuitOpenForTesting, isFalse);
      expect(
        syncCalls,
        6,
        reason: 'a successful preflight and post-write barrier are both required',
      );
    },
  );

  test(
    'complete audio after a late write error is flushed before index admission',
    () async {
      var failAfterComplete = true;
      LiveWalReceipt.writeAudioForTesting = (file, bytes) async {
        await file.writeAsBytes(bytes, flush: true);
        if (failAfterComplete) {
          failAfterComplete = false;
          throw const FileSystemException('injected late audio write failure');
        }
      };
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);

      await writer.finalizeCurrentSession();

      final written = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(written.storage, WalStorage.disk);
      expect(written.data, isEmpty);
      final audioFile = File('${dir.path}/${written.filePath}');
      expect(
        await audioFile.readAsBytes(),
        orderedEquals(encodeWalFrames(receiptFrames)),
      );
      expect(await receiptFor(written.filePath!).exists(), isTrue);
      expect(
        (await WalFileManager.loadIndexedWals()).any(
          (wal) => wal.filePath == written.filePath,
        ),
        isTrue,
      );
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'partial receiptless fallback write is removed and leaves the WAL in memory',
    () async {
      final synced = <String>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async => synced.add(directory.path);
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        await file.writeAsString(body.substring(0, 12), flush: true);
        throw const FileSystemException('injected receipt publication failure');
      };
      LiveWalReceipt.writeAudioForTesting = (file, bytes) async {
        await file.writeAsBytes(
          bytes.take(bytes.length ~/ 2).toList(),
          flush: true,
        );
        throw const FileSystemException('injected partial receiptless write');
      };
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);

      await writer.finalizeCurrentSession();

      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(pending.storage, WalStorage.mem);
      expect(pending.data, isNotEmpty);
      expect(
        dir.listSync().whereType<File>().where(
              (file) => file.path.endsWith('.bin'),
            ),
        isEmpty,
      );
      expect(
        LiveWalReceipt.directory(
          dir,
        ).listSync(recursive: true).whereType<File>(),
        isEmpty,
      );
      expect(synced, contains(dir.path));
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  test(
    'ownerless receiptless WAL cannot be adopted by a later account after index failure',
    () async {
      SharedPreferencesUtil().uid = '';
      var failIndex = false;
      final writer = await ledger(
        realCensus: true,
        persist: (rows) async {
          if (failIndex) throw const FileSystemException('injected ownerless index failure');
          expect(await WalFileManager.saveWals(rows), isTrue);
        },
      );
      await captureReceiptAudio(writer);

      failIndex = true;
      await expectLater(
        writer.finalizeCurrentSession(),
        throwsA(isA<FileSystemException>()),
      );
      failIndex = false;
      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      final fileName = pending.filePath!;
      final audioFile = File('${dir.path}/$fileName');
      expect(pending.ownerUid, 'legacy');
      expect(pending.storage, WalStorage.disk);
      expect(pending.liveFileWriteId, isNull);
      expect(LiveWalReceipt.isManagedBasename(fileName), isTrue);
      expect(
        await audioFile.readAsBytes(),
        orderedEquals(encodeWalFrames(receiptFrames)),
      );
      expect(await receiptFor(fileName).exists(), isFalse);

      // Simulate restart under a different account. Startup recovery must leave
      // this audio fenced and visible rather than infer the new account as owner.
      SharedPreferencesUtil().uid = 'owner-b';
      final restarted = await ledger(realCensus: true);
      expect(
        restarted.testWals.where((wal) => wal.filePath == fileName),
        isEmpty,
      );
      expect(await audioFile.exists(), isTrue);
      final afterRestart = await census(currentOwner: 'owner-b');
      expect(
        afterRestart.orphans.where((file) => file.filePath == audioFile.path),
        isEmpty,
      );
      expect(receiptlessManagedCount(afterRestart), 1);
    },
  );

  test(
    'surviving ambiguous receipt removes the empty exclusive audio reservation',
    () async {
      final receiptDirectory = LiveWalReceipt.directory(dir);
      String? sidecarPath;
      LiveWalReceipt.writeReceiptForTesting = (file, body) async {
        sidecarPath = '${receiptDirectory.path}/${file.uri.pathSegments.last}';
        await file.writeAsString(body, flush: true);
      };
      var syncs = 0;
      final audioParentSyncs = <String>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        if (directory.path == dir.path) {
          audioParentSyncs.add(directory.path);
          return;
        }
        if (directory.path != receiptDirectory.path) return;
        syncs++;
        if (syncs == 2) throw const FileSystemException('injected post-rename sync failure');
        if (syncs == 3) {
          final sidecar = File(sidecarPath!);
          await sidecar.writeAsString(
            'ambiguous surviving sidecar',
            flush: true,
          );
          throw const FileSystemException('injected cleanup sync failure');
        }
      };
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);

      await writer.finalizeCurrentSession();

      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      expect(pending.storage, WalStorage.mem);
      expect(pending.data, isNotEmpty);
      final sidecar = receiptDirectory.listSync().whereType<File>().single;
      final reservedAudio = File(
        '${dir.path}/${sidecar.uri.pathSegments.last.substring(0, sidecar.uri.pathSegments.last.length - 5)}',
      );
      expect(await reservedAudio.exists(), isFalse);
      expect(
        audioParentSyncs,
        hasLength(3),
        reason: 'receipt-directory creation, audio reservation, and reservation deletion are synced',
      );
    },
    skip: LiveWalReceipt.writeEnabled ? false : 'Receipt writer is disabled by dart-define',
  );

  for (final scenario in ['witness', 'no witness', 'new account']) {
    final hasOwnerWitness = scenario == 'witness';
    test(
      'real interrupted first index write survives restart ($scenario)',
      () async {
        await json('wals.json', {
          'wals': [if (hasOwnerWitness) row('existing.bin')],
        });
        var failWrite = false;
        final writer = await ledger(
          realCensus: true,
          persist: (rows) async {
            if (failWrite) throw const FileSystemException('injected index failure');
            expect(await WalFileManager.saveWals(rows), isTrue);
          },
        );
        await captureReceiptAudio(writer);

        failWrite = true;
        try {
          await expectLater(
            writer.finalizeCurrentSession(),
            throwsA(isA<FileSystemException>()),
          );
        } finally {
          failWrite = false;
        }
        final files = dir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).toList();
        expect(files, hasLength(1));
        expect(
          await files.single.readAsBytes(),
          orderedEquals(encodeWalFrames(receiptFrames)),
        );
        final fileName = files.single.uri.pathSegments.last;
        expect(await receiptFor(fileName).exists(), isTrue);
        expect(
          await WalFileManager.loadIndexedWals(),
          isNot(contains(predicate<Wal>((w) => w.filePath == fileName))),
        );

        if (scenario == 'new account') {
          SharedPreferencesUtil().uid = 'owner-b';
          await audio(name(now, 'other-device'));
          await json('wals.json', {
            'wals': [row(name(now, 'other-device'), 'owner-b')],
          });
        }

        // New ledger only sees durable state, simulating process loss before retry.
        final restarted = await ledger(realCensus: true);
        await restarted.recoverOrphanAudio();
        if (scenario == 'new account') {
          expect(
            restarted.testWals.where((w) => w.filePath == fileName),
            isEmpty,
          );
          expect(
            restarted.testForeignWals.singleWhere((w) => w.filePath == fileName).ownerUid,
            'owner-a',
          );
          SharedPreferencesUtil().uid = 'owner-a';
          await restarted.rehydrateForCurrentUser();
        }
        final recovered = restarted.testWals.singleWhere(
          (w) => w.filePath == fileName,
        );
        expect(recovered.ownerUid, 'owner-a');
        expect(recovered.holdForUser, isTrue);
        expect(recovered.totalFrames, receiptFrames.length);
        expect(recovered.recordingSessionId, 'receipt-session');
        expect(recovered.captureRoot, 'receipt-capture');
        expect(recovered.sourceFrameStart, 0);
        expect(recovered.liveRingId, isNull);
        expect(recovered.syncedAt, 0);
        expect(
          await restarted.hasDurableWal(
            recovered,
            admittedGeneration: restarted.sessionGeneration,
          ),
          isTrue,
        );
        expect(
          await files.single.readAsBytes(),
          orderedEquals(encodeWalFrames(receiptFrames)),
        );
      },
    );
  }

  test(
    'exact receipt keeps the original local policy without restoring release authority',
    () async {
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final file = File('${dir.path}/$filename');
      final bytes = encodeWalFrames(receiptFrames);
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
        onDeviceOnly: true,
        capturedOnDeviceOnly: true,
        liveRingId: 3,
        liveOrdinalStart: 0,
        liveOrdinalEnd: receiptFrames.length,
        liveDeviceId: 'pendant',
      )..liveConnectionEpoch = 2;
      await LiveWalReceipt.prepare(file, captured, id, bytes);
      await file.writeAsBytes(bytes, flush: true);

      final restarted = await ledger(realCensus: true);
      final replayed = restarted.testWals.singleWhere(
        (w) => w.filePath == filename,
      );
      expect(replayed.ownerUid, 'owner-a');
      expect(replayed.onDeviceOnly, isTrue);
      expect(replayed.capturedOnDeviceOnly, isTrue);
      expect(replayed.holdForUser, isTrue);
      expect(replayed.liveRingId, isNull);
      expect(replayed.liveOrdinalStart, isNull);
      expect(replayed.liveOrdinalEnd, isNull);
      expect(replayed.liveConnectionEpoch, isNull);
      expect(replayed.liveDeviceId, isNull);
      expect(replayed.syncedAt, 0);
      expect(isAutoUploadEligible(replayed), isFalse);
      expect(
        await restarted.hasDurableWal(
          replayed,
          admittedGeneration: restarted.sessionGeneration,
        ),
        isTrue,
      );
    },
  );

  Future<File> makePendingReceipt(
    String? owner, {
    List<int>? audioBytes,
  }) async {
    final id = LiveWalReceipt.newId();
    final basename = LiveWalReceipt.uniqueName(name(now), id);
    final file = File('${dir.path}/$basename');
    final bytes = encodeWalFrames(receiptFrames);
    final captured = Wal(
      codec: BleAudioCodec.opusFS320,
      timerStart: now,
      seconds: 1,
      totalFrames: receiptFrames.length,
      storage: WalStorage.mem,
      status: WalStatus.miss,
      ownerUid: owner,
      device: 'pendant',
    );
    await LiveWalReceipt.prepare(file, captured, id, bytes);
    return file.writeAsBytes(audioBytes ?? bytes, flush: true);
  }

  test(
    'stale receipt replay does not emit index unavailable telemetry',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      final basename = audioFile.uri.pathSegments.last;
      final persistStarted = Completer<void>();
      final releasePersist = Completer<void>();
      final events = <WalWriteReceipt>[];
      var failReplaySave = true;
      final sync = LocalWalSyncImpl(
        _Listener(),
        now: () => DateTime.fromMillisecondsSinceEpoch(now * 1000),
        liveWalReceiptTelemetry: events.add,
        persistWals: (rows) async {
          if (rows.any((wal) => wal.filePath == basename)) {
            if (failReplaySave) {
              if (!persistStarted.isCompleted) persistStarted.complete();
              await releasePersist.future;
              failReplaySave = false;
              throw const FileSystemException(
                'injected stale index save failure',
              );
            }
          }
          expect(await WalFileManager.saveWals(rows), isTrue);
        },
      );
      sync.start();
      addTearDown(() async {
        if (!releasePersist.isCompleted) releasePersist.complete();
        await sync.stop();
        (await sync.indexWorkerForTesting)?.close();
      });
      await persistStarted.future.timeout(const Duration(seconds: 5));
      sync.clearUserData();
      releasePersist.complete();
      await sync.walReady;
      expect(
        events.where(
          (event) => event.result == WalWriteReceiptResult.indexUnavailable,
        ),
        isEmpty,
      );
      expect(await audioFile.exists(), isTrue);
    },
  );

  Future<void> purgeOwnerA({
    required bool coldStart,
    LocalWalSyncImpl? existing,
    bool rejectForeignReplay = false,
  }) async {
    if (coldStart) {
      SharedPreferencesUtil().uid = 'owner-b';
      expect(await saveDeletedAccountUids(['owner-a']), isTrue);
      final restarted = await ledger(
        realCensus: true,
        persist: rejectForeignReplay
            ? (rows) async {
                // Exercise the purge check while this valid foreign file is
                // still unindexed. Successful replay would reserve its path.
                if (rows.any((wal) => wal.ownerUid == 'owner-c')) {
                  throw const FileSystemException(
                    'injected foreign replay save failure',
                  );
                }
                expect(await WalFileManager.saveWals(rows), isTrue);
              }
            : null,
      );
      expect(restarted.testWals.where((w) => w.ownerUid == 'owner-a'), isEmpty);
      await restarted.deletedAccountReceiptPurgeForTesting;
    } else {
      await existing!.purgeAccountWals('owner-a');
    }
  }

  for (final scenario in ['backup reference', 'mismatched journal', 'linked audio']) {
    test('deleted batch cleanup retains uncertain audio: $scenario', () async {
      final sync = await ledger(realCensus: true);
      final file = name(now, 'omimobilebatchphonemic1234567890abcdef1234567890abcdef');
      final target = await audio('other-owner.bin');
      final path = '${dir.path}/$file';
      if (scenario == 'linked audio') {
        await Link(path).create(target.path);
      } else {
        await audio(file);
      }
      await json(
          '$file.batch-journal',
          row(scenario == 'mismatched journal' ? 'other-owner.bin' : file)
            ..['device'] = 'omimobilebatchphonemic1234567890abcdef1234567890abcdef');
      if (scenario == 'backup reference') {
        await json('wals_backup.json', {
          'wals': [row(file, 'owner-b')]
        });
      }
      await sync.purgeAccountWals('owner-a');
      expect(await File(path).exists(), isTrue);
      expect(await File('$path.batch-journal').exists(), isTrue);
      expect(await target.exists(), isTrue);
    });
  }

  for (final coldStart in [false, true]) {
    test(
      'account purge removes its exact pending audio (cold start $coldStart)',
      () async {
        final existing = coldStart ? null : await ledger(realCensus: true);
        final deletedCopy = await makePendingReceipt('owner-a');
        final receipt = receiptFor(deletedCopy.uri.pathSegments.last);
        final indexed = await WalFileManager.loadIndexedWals();
        expect(
          indexed.map((wal) => wal.filePath),
          isNot(contains(deletedCopy.uri.pathSegments.last)),
        );

        await purgeOwnerA(coldStart: coldStart, existing: existing);

        const purgeOff = bool.fromEnvironment('OMI_LIVE_WAL_RECEIPT_PURGE_OFF');
        expect(await deletedCopy.exists(), purgeOff);
        expect(await receipt.exists(), purgeOff);
      },
    );

    for (final scenario in [
      'foreign owner',
      'unknown owner',
      'digest mismatch',
      'outside path',
      'symlink outside documents',
      'backup reference',
      'quarantined index reference',
      'unreadable quarantined index',
    ]) {
      test(
        'account purge keeps pending audio with $scenario (cold start $coldStart)',
        () async {
          final existing = coldStart ? null : await ledger(realCensus: true);
          final owner = switch (scenario) {
            'foreign owner' => 'owner-c',
            'unknown owner' => null,
            _ => 'owner-a',
          };
          final bytes = scenario == 'digest mismatch'
              ? encodeWalFrames(List.generate(50, (_) => [255]))
              : encodeWalFrames(receiptFrames);
          final retained = await makePendingReceipt(owner, audioBytes: bytes);
          final basename = retained.uri.pathSegments.last;
          final receipt = receiptFor(basename);
          if (scenario == 'outside path' || scenario == 'symlink outside documents') {
            final outside = await dir.parent.createTemp(
              'orphan-purge-outside-',
            );
            addTearDown(() => outside.delete(recursive: true));
            final otherFile = await retained.copy('${outside.path}/$basename');
            if (scenario == 'outside path') {
              final body = jsonDecode(await receipt.readAsString()) as Map<String, dynamic>;
              body['wal']['file_path'] = otherFile.path;
              await receipt.writeAsString(jsonEncode(body));
            } else {
              await retained.delete();
              await Link(retained.path).create(otherFile.path);
            }
            addTearDown(
              () async => expect(await otherFile.readAsBytes(), orderedEquals(bytes)),
            );
          }
          if (scenario == 'backup reference') {
            await json('wals_backup.json', {
              'wals': [row(basename, 'owner-c')],
            });
          }
          final quarantined = scenario == 'quarantined index reference' || scenario == 'unreadable quarantined index';
          if (quarantined) {
            if (scenario == 'quarantined index reference') {
              await json('wals.json', {
                'wals': [row(basename, 'owner-c')..['timer_start'] = 'invalid'],
              });
            } else {
              await File('${dir.path}/wals.json').writeAsString('{');
            }
            if (!coldStart) await WalFileManager.loadIndexedWals();
          }

          await purgeOwnerA(
            coldStart: coldStart,
            existing: existing,
            rejectForeignReplay: scenario == 'foreign owner',
          );

          if (quarantined) {
            expect(
              dir.listSync().where(
                    (file) => file.path.startsWith('${dir.path}/wals.json.corrupt-'),
                  ),
              isNotEmpty,
            );
          }
          expect(await retained.readAsBytes(), orderedEquals(bytes));
          expect(await receipt.exists(), isTrue);
        },
      );
    }
  }

  for (final replaceAudio in [false, true]) {
    test(
      'account purge requires exact bytes after a failed live index save (replaced $replaceAudio)',
      () async {
        var failWrite = false;
        final writer = await ledger(
          realCensus: true,
          persist: (rows) async {
            if (failWrite) throw const FileSystemException('injected index failure');
            expect(await WalFileManager.saveWals(rows), isTrue);
          },
        );
        await captureReceiptAudio(writer);
        failWrite = true;
        try {
          await expectLater(
            writer.finalizeCurrentSession(),
            throwsA(isA<FileSystemException>()),
          );
        } finally {
          failWrite = false;
        }
        final pending = writer.testWals.singleWhere(
          (wal) => wal.liveFileWriteId != null,
        );
        final basename = pending.filePath!;
        final file = File('${dir.path}/$basename');
        expect(
          (await WalFileManager.loadIndexedWals()).map((wal) => wal.filePath),
          isNot(contains(basename)),
        );
        if (replaceAudio) {
          await file.writeAsBytes(
            encodeWalFrames(List.generate(50, (_) => [255])),
            flush: true,
          );
        }

        await writer.purgeAccountWals('owner-a');

        const purgeOff = bool.fromEnvironment('OMI_LIVE_WAL_RECEIPT_PURGE_OFF');
        expect(await file.exists(), replaceAudio || purgeOff);
        expect(await receiptFor(basename).exists(), replaceAudio || purgeOff);
      },
    );
  }

  test(
    'bounded quarantine reference scan allows more than the former 64 archive limit',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      for (var i = 0; i < 65; i++) {
        await File(
          '${dir.path}/wals.json.corrupt-$i',
        ).writeAsString('{"wals":[]}');
      }

      final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
        owners: {'owner-a'},
        reservedNames: {},
        mayDelete: (_) => true,
      );

      expect(result.referenceScanIncomplete, isFalse);
      expect(result.removed, 1);
      expect(await audioFile.exists(), isFalse);
    },
  );

  test(
    'bounded index reference scan covers large Documents directories',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      await Future.wait(
        List.generate(4100, (i) => File('${dir.path}/unrelated-$i').create()),
      );

      final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
        owners: {'owner-a'},
        reservedNames: {},
        mayDelete: (_) => true,
      );

      expect(result.removed, 1);
      expect(result.referenceScanIncomplete, isFalse);
      expect(await audioFile.exists(), isFalse);
    },
  );

  test('startup purges tombstoned coverage files even without matching WAL rows', () async {
    await saveDeletedAccountUids(['deleted-a', 'deleted-b']);
    final store = WalCoverageFileStore(
      () async => dir.path,
      legacyRead: (_) => '',
      legacyWrite: (_, __) async => true,
      legacyRemove: (_) async => true,
    );
    final waits = WalCoverageWaits(DateTime.now, store.read, store.write, purgeOwner: store.purgeOwner);
    final folder = await Directory('${dir.path}/${WalCoverageFileStore.folder}').create();
    Future<List<File>> seed(String owner) async {
      final hash = sha256.convert(utf8.encode(jsonEncode(owner)));
      return [
        for (final suffix in ['json', 'jsonl'])
          await File('${folder.path}/walCoverageWaitsV1.$hash.$suffix').writeAsString(owner),
      ];
    }

    final deleted = [...await seed('deleted-a'), ...await seed('deleted-b')];
    final kept = await seed('owner-a');
    final sync = LocalWalSyncImpl(_Listener(), purgeCoverageWaits: waits.purgeOwner);
    addTearDown(() async {
      await sync.stop();
      (await sync.indexWorkerForTesting)?.close();
    });
    sync.start();
    await sync.walReady;
    for (final file in deleted) {
      expect(await file.exists(), isFalse);
    }
    for (final file in kept) {
      expect(await file.readAsString(), 'owner-a');
    }
  });

  test(
    'empty deleted-owner receipt archives skip the index reference snapshot',
    () async {
      final absent = await WalFileManager.captureLiveWalPurgeSnapshotForPendingReceipts();
      expect(absent.snapshot, isNull);
      expect(absent.referenceScanIncomplete, isFalse);

      await LiveWalReceipt.directory(dir).create();
      final empty = await WalFileManager.captureLiveWalPurgeSnapshotForPendingReceipts();
      expect(empty.snapshot, isNull);
      expect(empty.referenceScanIncomplete, isFalse);
    },
  );

  for (final tempIndex in ['wals.json.tmp', 'wals_backup.json.tmp']) {
    test(
      '$tempIndex references protect receipt audio during deleted-owner purge',
      () async {
        final audioFile = await makePendingReceipt('owner-a');
        final basename = audioFile.uri.pathSegments.last;
        await json(tempIndex, {
          'wals': [row(basename)],
        });

        final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
          owners: {'owner-a'},
          reservedNames: {},
          mayDelete: (_) => true,
        );

        expect(result.referenceScanIncomplete, isFalse);
        expect(result.removed, 0);
        expect(await audioFile.exists(), isTrue);
        expect(await receiptFor(basename).exists(), isTrue);
      },
    );
  }

  test('unreadable temporary index reference evidence fails closed', () async {
    final audioFile = await makePendingReceipt('owner-a');
    await File('${dir.path}/wals_backup.json.tmp').writeAsString('{');

    final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
      owners: {'owner-a'},
      reservedNames: {},
      mayDelete: (_) => true,
    );

    expect(result.referenceScanIncomplete, isTrue);
    expect(result.removed, 0);
    expect(await audioFile.exists(), isTrue);
  });

  test('unindexed account purge drains receipts in bounded pages', () async {
    final audioFiles = <File>[];
    for (var i = 0; i < LiveWalReceipt.maxUnindexedPurgeBatchEntries + 1; i++) {
      audioFiles.add(await makePendingReceipt('owner-a'));
    }

    final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
      owners: {'owner-a'},
      reservedNames: {},
      mayDelete: (_) => true,
    );

    expect(result.referenceScanIncomplete, isFalse);
    expect(result.removed, audioFiles.length);
    expect(
      await Future.wait(audioFiles.map((file) => file.exists())),
      everyElement(isFalse),
    );
  });

  test(
    'bounded reference scan accepts the maximum receipt census alongside other sources',
    () async {
      final ringDirectory = Directory('${dir.path}/pendant_ring_custody')..createSync();
      for (var i = 0; i < 511; i++) {
        await File('${ringDirectory.path}/receipt-$i.json').writeAsString('{}');
      }
      for (var i = 0; i < LiveWalReceipt.maxInventorySourceEntries; i++) {
        await makePendingReceipt('owner-a');
      }

      final result = await census();

      expect(
        result.sourcesUnchanged(),
        isTrue,
        reason: '512 other metadata sources plus the 128-entry receipt budget fit the 640-source fence',
      );
    },
  );

  test(
    'receipt scan excludes staging and retired directories from its entry budget',
    () async {
      await Directory(
        '${LiveWalReceipt.directory(dir).path}/staging',
      ).create(recursive: true);
      await Directory(
        '${LiveWalReceipt.directory(dir).path}/retired',
      ).create(recursive: true);
      for (var i = 0; i < 127; i++) {
        await makePendingReceipt('owner-a');
      }

      final result = await census();

      expect(result.complete, isTrue);
      expect(result.summary['orphan_census_complete'], isTrue);
      expect(result.summary['receipt_scan_truncated'], isFalse);
    },
  );

  test(
    'unexpected receipt-directory entries do not fence unrelated census results',
    () async {
      final basename = LiveWalReceipt.uniqueName(
        name(now - 2),
        LiveWalReceipt.newId(),
      );
      final managedAudio = await audio(basename);
      final receiptDirectory = LiveWalReceipt.directory(dir);
      await Directory(
        '${receiptDirectory.path}/unexpected-directory',
      ).create(recursive: true);
      await File(
        '${receiptDirectory.path}/notes.txt',
      ).writeAsString('not a receipt');

      final result = await census();

      expect(result.complete, isTrue);
      expect(result.summary['receipt_scan_errors'], 2);
      expect(result.summary['symlinks_skipped'], 0);
      expect(
        result.orphans.any((file) => file.filePath == managedAudio.path),
        isFalse,
      );
      expect(receiptlessManagedCount(result), 1);
    },
  );

  test(
    'invalid receipt leaves managed audio visible without fencing unrelated recovery',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      final basename = audioFile.uri.pathSegments.last;
      await receiptFor(basename).writeAsString('{');

      final result = await census();

      expect(result.complete, isTrue);
      expect(result.summary['receipt_scan_errors'], 1);
      expect(result.summary['unreadable_metadata_files'], 0);
      expect(
        result.orphans.any((file) => file.filePath == audioFile.path),
        isFalse,
      );
      expect(receiptlessManagedCount(result), 1);
      final classification = result.summary['orphan_classification'] as Map;
      final ageBuckets = classification['age_buckets'] as Map;
      expect(
        ageBuckets.values.fold<int>(
          0,
          (sum, bucket) => sum + (bucket as Map)['count'] as int,
        ),
        0,
      );
    },
  );

  test(
    'receipt budget truncation preserves census and withholds managed recovery authority',
    () async {
      for (var i = 0; i < 129; i++) {
        await makePendingReceipt('owner-a');
      }

      final result = await census();

      expect(result.complete, isTrue);
      expect(result.summary['receipt_scan_truncated'], isTrue);
      expect(receiptlessManagedCount(result), greaterThan(0));
    },
  );

  test(
    'recovery emits typed receiptless custody counts and scan status',
    () async {
      final analytics = RecordingAnalytics();
      AnalyticsManager.resetForTesting();
      AnalyticsManager.configure(analytics.adapter);
      PackageInfo.setMockInitialValues(
        appName: 'Omi Test',
        packageName: 'com.omi.test',
        version: '1.0.543',
        buildNumber: '992',
        buildSignature: '',
      );
      await AnalyticsManager.init();
      try {
        final sync = await ledger(realCensus: true, typedTelemetry: true);
        for (var i = 0; i <= LiveWalReceipt.maxInventorySourceEntries; i++) {
          await makePendingReceipt('owner-a');
        }
        final snapshot = await census();
        expect(snapshot.complete, isTrue);
        expect(snapshot.summary['receipt_scan_truncated'], isTrue);
        final classes = (snapshot.summary['orphan_classification'] as Map)['classes'] as Map;
        final receiptless = classes['receiptless_managed'] as Map;

        await sync.recoverOrphanAudio();
        await AnalyticsManager.flushPending(force: true);

        analytics.expectSingle('Orphan Audio Receiptless Custody', {
          'phase': 'recovery',
          'receiptless_managed_count': receiptless['count'] as int,
          'receiptless_managed_bytes': receiptless['bytes'] as int,
          'managed_receipt_missing_skip_count': receiptless['count'] as int,
          'receipt_scan_truncated': true,
          'census_complete': true,
        });
      } finally {
        AnalyticsManager.resetForTesting();
      }
    },
  );

  test(
    'over-budget quarantine reference scan retains audio and reports incomplete evidence',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      await Future.wait(
        List.generate(
          4097,
          (i) => File(
            '${dir.path}/wals.json.corrupt-$i',
          ).writeAsString('{"wals":[]}'),
        ),
      );

      final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
        owners: {'owner-a'},
        reservedNames: {},
        mayDelete: (_) => true,
      );

      expect(result.referenceScanIncomplete, isTrue);
      expect(result.removed, 0);
      expect(await audioFile.exists(), isTrue);
    },
  );

  test(
    'over-byte-budget quarantine reference scan fails closed without reading it',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      final oversizedIndex = File('${dir.path}/wals.json.corrupt-oversized');
      await oversizedIndex.writeAsString('{"wals":[]}');
      final handle = await oversizedIndex.open(mode: FileMode.append);
      await handle.truncate(128 * 1024 * 1024 + 1);
      await handle.close();

      final result = await WalFileManager.purgeUnindexedLiveWalReceipts(
        owners: {'owner-a'},
        reservedNames: {},
        mayDelete: (_) => true,
      );

      expect(result.referenceScanIncomplete, isTrue);
      expect(result.removed, 0);
      expect(await audioFile.exists(), isTrue);
    },
  );

  test('stale purge snapshots refresh under the index writer lock', () async {
    final audioFile = await makePendingReceipt('owner-a');
    final basename = audioFile.uri.pathSegments.last;
    final receiptBody = jsonDecode(await receiptFor(basename).readAsString()) as Map<String, dynamic>;
    final wal = Wal.fromJson(receiptBody['wal'] as Map<String, dynamic>);
    final snapshot = (await WalFileManager.captureLiveWalPurgeSnapshot())!;
    final capturedRevision = snapshot.revision;
    expect(
      await WalFileManager.saveWals(await WalFileManager.loadIndexedWals()),
      isTrue,
    );
    expect(WalFileManager.indexRevision, greaterThan(capturedRevision));

    expect(
      await WalFileManager.matchesPendingLiveWalPurge(audioFile, wal, snapshot),
      isTrue,
    );
    expect(snapshot.revision, WalFileManager.indexRevision);
  });

  test(
    'stale purge snapshot denies deletion when the basename gains an index reference',
    () async {
      final audioFile = await makePendingReceipt('owner-a');
      final basename = audioFile.uri.pathSegments.last;
      final receiptBody = jsonDecode(await receiptFor(basename).readAsString()) as Map<String, dynamic>;
      final wal = Wal.fromJson(receiptBody['wal'] as Map<String, dynamic>);
      final snapshot = (await WalFileManager.captureLiveWalPurgeSnapshot())!;
      final indexed = await WalFileManager.loadIndexedWals();
      expect(await WalFileManager.saveWals([...indexed, wal]), isTrue);

      expect(
        await WalFileManager.matchesPendingLiveWalPurge(
          audioFile,
          wal,
          snapshot,
        ),
        isFalse,
      );
      expect(await audioFile.exists(), isTrue);
      expect(await receiptFor(basename).exists(), isTrue);
    },
  );

  test(
    'account purge retains managed audio when its reference snapshot is incomplete',
    () async {
      final writer = await ledger(realCensus: true);
      final audioFile = await makePendingReceipt('owner-a');
      final basename = audioFile.uri.pathSegments.last;
      final receiptBody = jsonDecode(await receiptFor(basename).readAsString()) as Map<String, dynamic>;
      final wal = Wal.fromJson(receiptBody['wal'] as Map<String, dynamic>);
      writer.testWals.add(wal);
      await File('${dir.path}/wals.json.corrupt-unreadable').writeAsString('{');

      await writer.purgeAccountWals('owner-a');

      expect(writer.testWals, isNot(contains(wal)));
      expect(writer.testForeignWals, contains(wal));
      expect(await audioFile.exists(), isTrue);
      expect(await receiptFor(basename).exists(), isTrue);
    },
  );

  test('failed purge-snapshot refresh is memoized for later rows', () async {
    final audioFile = await makePendingReceipt('owner-a');
    final basename = audioFile.uri.pathSegments.last;
    final receiptBody = jsonDecode(await receiptFor(basename).readAsString()) as Map<String, dynamic>;
    final wal = Wal.fromJson(receiptBody['wal'] as Map<String, dynamic>);
    final snapshot = (await WalFileManager.captureLiveWalPurgeSnapshot())!;
    expect(
      await WalFileManager.saveWals(await WalFileManager.loadIndexedWals()),
      isTrue,
    );
    final unreadable = File('${dir.path}/wals.json.corrupt-refresh');
    await unreadable.writeAsString('{');

    expect(
      await WalFileManager.matchesPendingLiveWalPurge(audioFile, wal, snapshot),
      isFalse,
    );
    expect(snapshot.refreshFailed, isTrue);
    await unreadable.delete();
    expect(
      await WalFileManager.matchesPendingLiveWalPurge(audioFile, wal, snapshot),
      isFalse,
    );
    expect(await audioFile.exists(), isTrue);
    expect(await receiptFor(basename).exists(), isTrue);
  });

  test(
    'account purge can use exact in-memory writer proof after receipt loss',
    () async {
      var failWrite = false;
      final writer = await ledger(
        realCensus: true,
        persist: (rows) async {
          if (failWrite) throw const FileSystemException('injected index failure');
          expect(await WalFileManager.saveWals(rows), isTrue);
        },
      );
      await captureReceiptAudio(writer);
      failWrite = true;
      await expectLater(
        writer.finalizeCurrentSession(),
        throwsA(isA<FileSystemException>()),
      );
      failWrite = false;
      final pending = writer.testWals.singleWhere(
        (wal) => wal.liveFileWriteId != null,
      );
      final audioFile = File('${dir.path}/${pending.filePath}');
      final receipt = receiptFor(pending.filePath!);
      expect(await audioFile.exists(), isTrue);
      expect(await receipt.exists(), isTrue);
      await receipt.delete();

      await writer.purgeAccountWals('owner-a');

      expect(await audioFile.exists(), isFalse);
      expect(writer.testWals, isNot(contains(pending)));
    },
  );

  test(
    'account purge can use exact in-memory proof for receiptless live writes',
    () async {
      var failWrite = false;
      final writer = await ledger(
        realCensus: true,
        persist: (rows) async {
          if (failWrite) throw const FileSystemException('injected index failure');
          expect(await WalFileManager.saveWals(rows), isTrue);
        },
      );
      await captureReceiptAudio(writer);
      failWrite = true;
      await expectLater(
        writer.finalizeCurrentSession(),
        throwsA(isA<FileSystemException>()),
      );
      failWrite = false;
      final pending = writer.testWals.singleWhere(
        (wal) => wal.recordingSessionId == 'receipt-session',
      );
      final audioFile = File('${dir.path}/${pending.filePath}');
      expect(pending.liveFileWriteId, isNull);
      expect(LiveWalReceipt.isManagedBasename(pending.filePath!), isTrue);
      expect(await audioFile.exists(), isTrue);
      expect(await receiptFor(pending.filePath!).exists(), isFalse);

      await writer.purgeAccountWals('owner-a');

      expect(await audioFile.exists(), isFalse);
      expect(writer.testWals, isNot(contains(pending)));
    },
    skip: LiveWalReceipt.writeEnabled ? 'Run with --dart-define=OMI_LIVE_WAL_RECEIPT_OFF=true' : false,
  );

  test(
    'receiptless managed audio is visible but cannot be recovered or reclaimed',
    () async {
      final basename = LiveWalReceipt.uniqueName(
        name(now - 2),
        LiveWalReceipt.newId(),
      );
      final candidate = await audio(basename);
      final managedBatchName = LiveWalReceipt.uniqueName(
        'audio_omibatch_opus_fs320_16000_1_fs320_${now - 3}.bin',
        LiveWalReceipt.newId(),
      );
      final managedBatch = await audio(managedBatchName);
      final result = await census();
      expect(
        result.orphans.any((file) => file.filePath == candidate.path),
        isFalse,
      );
      expect(
        result.orphans.any((file) => file.filePath == managedBatch.path),
        isFalse,
      );
      expect(receiptlessManagedCount(result), 2);
      expect(result.summary['orphan_census_complete'], isTrue);
      final classification = result.summary['orphan_classification'] as Map;
      final ageBuckets = classification['age_buckets'] as Map;
      expect(
        ageBuckets.values.fold<int>(
          0,
          (sum, bucket) => sum + (bucket as Map)['count'] as int,
        ),
        0,
      );
    },
  );

  test(
    'receipt-managed basename keeps both backend timestamp contracts and estimated run identity',
    () {
      final id = List.filled(32, 'a').join();
      const original = 'audio_pendant_opus_fs320_16000_1_fs320_clkeoriginal_1795272480.125.bin';
      final managed = LiveWalReceipt.uniqueName(original, id);
      final tokens = managed.split('_');
      expect(tokens.take(7), [
        'audio',
        'pendant',
        'opus',
        '16000',
        '1',
        'fs320',
        '1795272480.125',
      ]);
      expect(tokens[tokens.length - 2], 'clkeoriginal');
      expect(tokens.last, '1795272480.125.bin');
      expect(LiveWalReceipt.isManagedBasename(managed), isTrue);
      expect(LiveWalReceipt.isManagedBasename(original), isFalse);
    },
  );

  for (final indexFails in [false, true]) {
    test(
      'receipt custody distinguishes publication and index failures ($indexFails)',
      () async {
        final directory = LiveWalReceipt.directory(dir);
        if (!indexFails) {
          await File(
            directory.path,
          ).writeAsString('cannot create receipt directory');
        }
        var failWrite = false;
        var persistCalls = 0;
        final writer = await ledger(
          realCensus: true,
          persist: (rows) async {
            persistCalls++;
            if (failWrite) throw const FileSystemException('injected index failure');
            expect(await WalFileManager.saveWals(rows), isTrue);
          },
        );
        await captureReceiptAudio(writer);
        failWrite = indexFails;
        if (indexFails) {
          await expectLater(
            writer.finalizeCurrentSession(),
            throwsA(isA<FileSystemException>()),
          );
        } else {
          await writer.finalizeCurrentSession();
        }
        failWrite = false;
        final written = writer.testWals.singleWhere(
          (w) => w.recordingSessionId == 'receipt-session',
        );
        if (indexFails) {
          expect(persistCalls, greaterThan(0));
          expect(written.storage, WalStorage.disk);
          expect(written.liveFileWriteId, isNotNull);
          expect(
            await File('${dir.path}/${written.filePath}').exists(),
            isTrue,
          );
          expect(await receiptFor(written.filePath!).exists(), isTrue);
          expect(
            (await WalFileManager.loadIndexedWals()).map((wal) => wal.filePath),
            isNot(contains(written.filePath)),
          );
        } else {
          expect(persistCalls, greaterThan(0));
          expect(written.storage, WalStorage.disk);
          expect(written.liveFileWriteId, isNull);
          final audioFile = File('${dir.path}/${written.filePath}');
          expect(
            await audioFile.readAsBytes(),
            orderedEquals(encodeWalFrames(receiptFrames)),
          );
          expect(await receiptFor(written.filePath!).exists(), isFalse);
          expect(
            (await WalFileManager.loadIndexedWals()).singleWhere((wal) => wal.filePath == written.filePath).ownerUid,
            'owner-a',
          );

          final restarted = await ledger(realCensus: true);
          final replayed = restarted.testWals.singleWhere(
            (wal) => wal.filePath == written.filePath,
          );
          expect(replayed.ownerUid, 'owner-a');
          expect(replayed.liveFileWriteId, isNull);
        }
      },
    );
  }

  test(
    'receipt issuance kill switch still replays and retires existing receipts',
    () async {
      final syncedDirectories = <String>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async => syncedDirectories.add(directory.path);
      final id = LiveWalReceipt.newId();
      final filename = LiveWalReceipt.uniqueName(name(now - 10), id);
      final file = File('${dir.path}/$filename');
      final bytes = encodeWalFrames(receiptFrames);
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now - 10,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );
      await LiveWalReceipt.prepare(file, captured, id, bytes);
      await file.writeAsBytes(bytes, flush: true);

      final writer = await ledger(realCensus: true, realPersistence: true);
      expect(
        writer.testWals.singleWhere((w) => w.filePath == filename).liveFileWriteId,
        id,
      );
      await captureReceiptAudio(writer);
      final audioParentSyncsBeforeFlush = syncedDirectories.where((path) => path == dir.path).length;
      await writer.finalizeCurrentSession();
      final newlyWritten = writer.testWals.singleWhere(
        (w) => w.recordingSessionId == 'receipt-session',
      );
      expect(newlyWritten.liveFileWriteId, isNull);
      expect(LiveWalReceipt.isManagedBasename(newlyWritten.filePath!), isTrue);
      expect(
        syncedDirectories.where((path) => path == dir.path).length,
        greaterThan(audioParentSyncsBeforeFlush),
      );
      expect(await receiptFor(filename).exists(), isTrue);

      await ledger(realCensus: true);
      expect(await receiptFor(filename).exists(), isFalse);
      expect(await file.readAsBytes(), orderedEquals(bytes));
    },
    skip: LiveWalReceipt.writeEnabled ? 'Run with --dart-define=OMI_LIVE_WAL_RECEIPT_OFF=true' : false,
  );

  test(
    'receipt retirement keeps its journal until index directory sync succeeds',
    () async {
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);
      await writer.finalizeCurrentSession();
      final written = writer.testWals.singleWhere(
        (wal) => wal.liveFileWriteId != null,
      );
      final fileName = written.filePath!;
      final receipt = receiptFor(fileName);
      expect(await receipt.exists(), isTrue);

      // Put the committed row in both restart generations before attempting
      // retirement; the receipt must remain if the rename directory barrier fails.
      expect(
        await WalFileManager.saveWals(await WalFileManager.loadIndexedWals()),
        isTrue,
      );
      var allowDirectorySync = false;
      var directorySyncCalls = 0;
      final events = <WalWriteReceiptResult>[];
      LiveWalReceipt.syncDirectoryForTesting = (directory) async {
        expect(directory.path, dir.path);
        directorySyncCalls++;
        if (!allowDirectorySync) {
          throw const FileSystemException(
            'injected index directory sync failure',
          );
        }
      };

      await WalFileManager.retireCommittedLiveWalReceipts(
        onDirectorySyncFailure: () => events.add(WalWriteReceiptResult.directorySyncFailed),
      );
      expect(directorySyncCalls, 1);
      expect(
        await receipt.exists(),
        isTrue,
        reason: 'failed index directory sync keeps replay proof',
      );
      expect(events, [WalWriteReceiptResult.directorySyncFailed]);

      allowDirectorySync = true;
      await WalFileManager.retireCommittedLiveWalReceipts();
      expect(directorySyncCalls, 2);
      expect(
        await receipt.exists(),
        isFalse,
        reason: 'durable main and backup names permit retirement',
      );
      expect(events, [WalWriteReceiptResult.directorySyncFailed]);
    },
  );

  test(
    'committed receipt retirement advances a bounded durable cursor and wrap across launches',
    () async {
      final wals = <Wal>[];
      for (var i = 0; i < 130; i++) {
        wals.add(await committedReceipt(i + 1));
      }
      final index = {
        'version': 1,
        'timestamp': now,
        'wals': [for (final wal in wals) wal.toJson()],
      };
      await json('wals.json', index);
      await json('wals_backup.json', index);
      final receipts = LiveWalReceipt.directory(dir);

      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isTrue,
      );
      expect(
        await receipts.list(followLinks: false).where((entry) => entry is File && entry.path.endsWith('.json')).length,
        2,
      );

      await WalFileManager.init(); // A new process resumes from the persisted cursor.
      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isTrue,
      );
      expect(
        await receipts.list(followLinks: false).where((entry) => entry is File && entry.path.endsWith('.json')).length,
        0,
      );
      expect(await File('${receipts.path}/.retire-cursor').exists(), isTrue);

      await WalFileManager.init(); // A crash before the queued wrap must still resume from the start.
      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isFalse,
      );
      expect(await File('${receipts.path}/.retire-cursor').exists(), isFalse);
      for (final wal in wals) {
        expect(await File('${dir.path}/${wal.filePath}').exists(), isTrue);
      }
    },
  );

  test(
    'receipt that becomes eligible behind the cursor is retired after restart without another index write',
    () async {
      final wals = <Wal>[];
      for (var i = 0; i < 130; i++) {
        wals.add(await committedReceipt(i + 1));
      }
      wals.sort((a, b) => a.filePath!.compareTo(b.filePath!));
      final early = wals.first;

      Future<void> writeIndexes(Iterable<Wal> indexed) async {
        final index = {
          'version': 1,
          'timestamp': now,
          'wals': [for (final wal in indexed) wal.toJson()],
        };
        await json('wals.json', index);
        await json('wals_backup.json', index);
      }

      await writeIndexes(wals.where((wal) => !identical(wal, early)));
      final primary = File('${dir.path}/wals.json'), backup = File('${dir.path}/wals_backup.json');
      final receipts = LiveWalReceipt.directory(dir);
      final earlyReceipt = receiptFor(early.filePath!);

      expect(await LiveWalReceipt.retireCommitted(primary, backup), isTrue);
      expect(
        await earlyReceipt.exists(),
        isTrue,
        reason: 'the early receipt is not covered by both indexes yet',
      );

      // Both index generations now cover the receipt, after its name was passed.
      await writeIndexes(wals);
      await WalFileManager.init();
      expect(await LiveWalReceipt.retireCommitted(primary, backup), isTrue);
      expect(
        await earlyReceipt.exists(),
        isTrue,
        reason: 'restart resumes after the old cursor first',
      );

      // Simulate exiting before the queued wrap pass, then starting without another index write.
      await WalFileManager.init();
      expect(await LiveWalReceipt.retireCommitted(primary, backup), isFalse);
      expect(await earlyReceipt.exists(), isFalse);
      expect(await File('${dir.path}/${early.filePath}').exists(), isTrue);
      expect(await File('${receipts.path}/.retire-cursor').exists(), isFalse);
    },
  );

  test(
    'receipt retirement ends a sweep after the final page when records are ineligible',
    () async {
      final wals = <Wal>[];
      for (var i = 0; i < 129; i++) {
        wals.add(await committedReceipt(i + 1));
      }
      await json('wals.json', {
        'version': 1,
        'timestamp': now,
        'wals': [wals.first.toJson()],
      });
      await json('wals_backup.json', {
        'version': 1,
        'timestamp': now,
        'wals': [wals.last.toJson()],
      });
      final receipts = LiveWalReceipt.directory(dir);

      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isTrue,
      );
      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isTrue,
      );
      expect(await File('${receipts.path}/.retire-cursor').exists(), isTrue);
      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isTrue,
      );
      expect(
        await LiveWalReceipt.retireCommitted(
          File('${dir.path}/wals.json'),
          File('${dir.path}/wals_backup.json'),
        ),
        isFalse,
      );
      expect(await File('${receipts.path}/.retire-cursor').exists(), isFalse);
      expect(
        await receipts.list(followLinks: false).where((entry) => entry is File && entry.path.endsWith('.json')).length,
        129,
      );
    },
  );

  test('normal WAL index worker writes schedule receipt retirement', () async {
    final wal = await committedReceipt(1);
    final index = {
      'version': 1,
      'timestamp': now,
      'wals': [wal.toJson()],
    };
    await json('wals.json', index);
    await json('wals_backup.json', index);
    final worker = await WalFileManager.createIndexWorker(seedFromDisk: true);
    try {
      await worker.apply({0: wal.toJson()}, []);
    } finally {
      worker.close();
    }

    expect(WalFileManager.liveWalReceiptMaintenanceScheduledForTesting, isTrue);
    await WalFileManager.runLiveWalReceiptMaintenanceForTesting();
    expect(await receiptFor(wal.filePath!).exists(), isFalse);
    expect(await File('${dir.path}/${wal.filePath}').exists(), isTrue);
  });

  for (final delta in [false, true]) {
    test(
      'retire only after both restart indexes cover the transaction (delta $delta)',
      () async {
        final writer = await ledger(realCensus: true, realPersistence: delta);
        await captureReceiptAudio(writer);
        await writer.finalizeCurrentSession();
        final written = writer.testWals.singleWhere(
          (w) => w.liveFileWriteId != null,
        );
        final fileName = written.filePath!;
        expect(await receiptFor(fileName).exists(), isTrue);

        final beforeCleanup = await ledger(realCensus: true);
        final reopen = beforeCleanup.testWals.where((w) => w.filePath == fileName).toList();
        expect(
          reopen,
          hasLength(1),
          reason: 'a committed main row supersedes receipt replay',
        );
        expect(reopen.single.holdForUser, written.holdForUser);
        expect(await receiptFor(fileName).exists(), isTrue);

        final extraName = name(now - 5, 'different-device');
        await audio(extraName);
        await writer.addExternalWal(
          Wal.fromJson(row(extraName)),
          admittedGeneration: writer.sessionGeneration,
        );
        expect(
          await receiptFor(fileName).exists(),
          isTrue,
          reason: 'index writes alone do not retire cover',
        );
        final confirmed = await ledger(realCensus: true);
        expect(
          confirmed.testWals.singleWhere((w) => w.filePath == fileName).ownerUid,
          'owner-a',
        );
        expect(await receiptFor(fileName).exists(), isFalse);

        await File('${dir.path}/wals.json').writeAsString('{', flush: true);
        final restarted = await ledger(realCensus: true);
        final recovered = restarted.testWals.singleWhere(
          (w) => w.filePath == fileName,
        );
        expect(recovered.ownerUid, 'owner-a');
        expect(recovered.liveFileWriteId, written.liveFileWriteId);
        expect(
          await File('${dir.path}/$fileName').readAsBytes(),
          orderedEquals(encodeWalFrames(receiptFrames)),
        );
      },
    );
  }

  test(
    'an unreadable backup row with matching identity cannot retire the receipt',
    () async {
      final writer = await ledger(realCensus: true, realPersistence: true);
      await captureReceiptAudio(writer);
      await writer.finalizeCurrentSession();
      final original = writer.testWals.singleWhere(
        (w) => w.liveFileWriteId != null,
      );
      final fileName = original.filePath!;
      await json('wals.json', {
        'wals': [original.toJson()..['total_frames'] = 'invalid'],
      });

      final extraName = name(now - 5, 'different-device');
      await audio(extraName);
      await writer.addExternalWal(
        Wal.fromJson(row(extraName)),
        admittedGeneration: writer.sessionGeneration,
      );
      await ledger(realCensus: true);
      expect(await receiptFor(fileName).exists(), isTrue);

      await File('${dir.path}/wals.json').delete();
      final restarted = await ledger(realCensus: true);
      final replayed = restarted.testWals.singleWhere(
        (w) => w.filePath == fileName,
      );
      expect(replayed.ownerUid, 'owner-a');
      expect(replayed.liveFileWriteId, original.liveFileWriteId);
      expect(replayed.totalFrames, receiptFrames.length);
      expect(replayed.holdForUser, isTrue);
    },
  );

  test(
    'a replaced or missing file cannot replay a stale receipt or be heuristically adopted',
    () async {
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);
      await writer.finalizeCurrentSession();
      final written = writer.testWals.singleWhere(
        (w) => w.liveFileWriteId != null,
      );
      final nameOfFile = written.filePath!;
      final file = File('${dir.path}/$nameOfFile');
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await file.delete();

      final afterDelete = await ledger(realCensus: true);
      expect(
        afterDelete.testWals.where((w) => w.filePath == nameOfFile),
        isEmpty,
      );
      expect(await receiptFor(nameOfFile).exists(), isTrue);
      await file.writeAsBytes(
        encodeWalFrames(List.generate(50, (_) => [255])),
        flush: true,
      );

      final afterReuse = await ledger(realCensus: true);
      expect(
        afterReuse.testWals.where((w) => w.filePath == nameOfFile),
        isEmpty,
      );
      expect(
        (await census()).orphans.where(
              (file) => file.filePath.endsWith(nameOfFile),
            ),
        isEmpty,
      );
    },
  );

  test(
    'deleting a shared row disarms its pending receipt while leaving the other file reference intact',
    () async {
      final writer = await ledger(realCensus: true);
      await captureReceiptAudio(writer);
      await writer.finalizeCurrentSession();
      final original = writer.testWals.singleWhere(
        (w) => w.liveFileWriteId != null,
      );
      final fileName = original.filePath!;
      final companion = Wal.fromJson(
        original.toJson()
          ..['device'] = 'other'
          ..remove('live_file_write_id'),
      );
      writer.testWals = [original, companion];
      await writer.deleteWal(original);

      final file = File('${dir.path}/$fileName');
      expect(await file.exists(), isTrue);
      expect(await receiptFor(fileName).exists(), isFalse);
      expect(writer.testWals, [companion]);

      await json('wals.json', {'wals': []});
      final restarted = await ledger(realCensus: true);
      expect(restarted.testWals, isEmpty);
      expect(
        (await census()).orphans.where((entry) => entry.filePath == file.path),
        isEmpty,
      );
    },
  );

  test('staging residue does not consume the pending replay budget', () async {
    final directory = await LiveWalReceipt.directory(dir).create();
    final staging = await Directory('${directory.path}/staging').create();
    for (var i = 0; i < 130; i++) {
      final tempName = LiveWalReceipt.uniqueName(
        name(now - 100 - i),
        LiveWalReceipt.newId(),
      );
      await File('${staging.path}/$tempName.json').writeAsString('{');
    }
    final writer = await ledger(realCensus: true);
    await captureReceiptAudio(writer);
    await writer.finalizeCurrentSession();
    final written = writer.testWals.singleWhere(
      (w) => w.liveFileWriteId != null,
    );
    await json('wals.json', {'wals': []});

    final restarted = await ledger(realCensus: true);
    final replayed = restarted.testWals.singleWhere(
      (w) => w.filePath == written.filePath,
    );
    expect(replayed.liveFileWriteId, written.liveFileWriteId);
    expect(replayed.ownerUid, 'owner-a');
  });

  test(
    'later startup replays past receipts the previous batch indexed',
    () async {
      final bytes = encodeWalFrames(receiptFrames);
      for (var i = 0; i < 129; i++) {
        final id = LiveWalReceipt.newId();
        final timestamp = now - i;
        final filename = LiveWalReceipt.uniqueName(name(timestamp), id);
        final file = File('${dir.path}/$filename');
        final captured = Wal(
          codec: BleAudioCodec.opusFS320,
          timerStart: timestamp,
          seconds: 1,
          totalFrames: receiptFrames.length,
          storage: WalStorage.mem,
          status: WalStatus.miss,
          ownerUid: 'owner-a',
          device: 'pendant',
        );
        await LiveWalReceipt.prepare(file, captured, id, bytes);
        await file.writeAsBytes(bytes, flush: true);
      }

      final first = await ledger(realCensus: true);
      final initial = first.testWals.where((w) => w.liveFileWriteId != null);
      expect(initial, hasLength(128));
      final remainingAudio = dir.listSync().whereType<File>().where((f) => f.path.endsWith('.bin')).singleWhere(
            (file) => initial.every((w) => w.filePath != file.uri.pathSegments.last),
          );
      final firstCensus = await census();
      expect(firstCensus.complete, isTrue);
      expect(firstCensus.summary['receipt_scan_truncated'], isTrue);
      expect(
        firstCensus.orphans.any((file) => file.filePath == remainingAudio.path),
        isFalse,
      );
      expect(await remainingAudio.readAsBytes(), orderedEquals(bytes));

      final next = await ledger(realCensus: true);
      final replayed = next.testWals.where((w) => w.liveFileWriteId != null);
      expect(replayed.map((w) => w.liveFileWriteId).toSet(), hasLength(129));
      expect(replayed, hasLength(129));
    },
  );

  test(
    'replay progresses past a full page of invalid receipts on a later launch',
    () async {
      final directory = await LiveWalReceipt.directory(dir).create();
      for (var i = 0; i < 128; i++) {
        final id = i.toRadixString(16).padLeft(32, '0');
        final nameWithReceipt = LiveWalReceipt.uniqueName(
          name(now - 100 - i),
          id,
        );
        await File(
          '${directory.path}/$nameWithReceipt.json',
        ).writeAsString('{');
      }
      final id = 'f' * 32;
      final filename = LiveWalReceipt.uniqueName(name(now), id);
      final file = File('${dir.path}/$filename');
      final bytes = encodeWalFrames(receiptFrames);
      final captured = Wal(
        codec: BleAudioCodec.opusFS320,
        timerStart: now,
        seconds: 1,
        totalFrames: receiptFrames.length,
        storage: WalStorage.mem,
        status: WalStatus.miss,
        ownerUid: 'owner-a',
        device: 'pendant',
      );
      await LiveWalReceipt.prepare(file, captured, id, bytes);
      await file.writeAsBytes(bytes, flush: true);

      final first = await ledger(realCensus: true);
      expect(first.testWals.where((wal) => wal.filePath == filename), isEmpty);

      final next = await ledger(realCensus: true);
      expect(
        next.testWals.singleWhere((wal) => wal.filePath == filename).ownerUid,
        'owner-a',
      );
      expect(await file.readAsBytes(), orderedEquals(bytes));
    },
  );

  test('an unreadable receipt leaves its audio receiptless and held', () async {
    final directory = await LiveWalReceipt.directory(dir).create();
    final base = LiveWalReceipt.uniqueName(
      name(now - 2),
      LiveWalReceipt.newId(),
    );
    final candidate = await audio(base);
    for (var i = 0; i < 130; i++) {
      await File(
        '${directory.path}/${name(now - 100 - i)}.json.tmp',
      ).writeAsString('{');
    }
    await receiptFor(base).writeAsString('{');
    final restarted = await ledger(realCensus: true);
    await restarted.recoverOrphanAudio();
    expect(restarted.testWals.where((w) => w.filePath == base), isEmpty);
    final result = await census();
    expect(
      result.orphans.any((file) => file.filePath == candidate.path),
      isFalse,
    );
    expect(receiptlessManagedCount(result), 1);
    expect(await candidate.exists(), isTrue);
  });

  test(
    'clean single-owner phone automatically uploads recovered miss rows',
    () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await audio(name(now));
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      final recovered = sync.testWals.singleWhere(
        (w) => w.status == WalStatus.miss,
      );
      expect(recovered.holdForUser, isFalse);
      expect(recovered.onDeviceOnly, isFalse);
      expect(isAutoUploadEligible(recovered), isTrue);
      expect(Wal.fromJson(recovered.toJson()).holdForUser, isFalse);
    },
  );

  for (final source in [
    'wals.json',
    'wals_backup.json',
    'wals.json.tmp',
    'wals.json.corrupt-1',
    'wals_backup.json.corrupt-1',
  ]) {
    for (final policy in ['on_device_only', 'hold_for_user']) {
      test('$source $policy history keeps recovered audio held', () async {
        await json('wals.json', {
          'wals': [row('existing.bin')],
        });
        final sync = await ledger(realCensus: true);
        await json(source, {
          'wals': [row('historic.bin')..[policy] = true],
        });
        await audio(name(now));
        await sync.recoverOrphanAudio();
        final recovered = sync.testWals.singleWhere(
          (w) => w.status == WalStatus.miss,
        );
        expect(recovered.holdForUser, isTrue);
        expect(isAutoUploadEligible(recovered), isFalse);
      });
    }
  }

  for (final bucket in ['active', 'retired', 'foreign']) {
    for (final policy in ['on_device_only', 'hold_for_user']) {
      test(
        '$bucket $policy appearing after census prevents automatic adoption',
        () async {
          await json('wals.json', {
            'wals': [row('existing.bin')],
          });
          await audio(name(now));
          final history = Wal.fromJson(row('memory-only.bin')..[policy] = true);
          final events = <Map<String, Object?>>[];
          late List<Wal> target;
          final sync = await ledger(
            events: events,
            scan: () async {
              final result = await census();
              target.add(history);
              return result;
            },
          );
          // walReady precedes startup native intake. Queue behind its scan so owner
          // reconciliation cannot move the injected row and invalidate the census.
          await sync.intakeNativeRecordings();
          target = switch (bucket) {
            'active' => sync.testWals,
            'retired' => sync.testRetiredWals,
            'foreign' => sync.testForeignWals,
            _ => throw StateError(bucket),
          };
          await sync.recoverOrphanAudio();
          expect(target, contains(history));
          final misses = sync.testWals.where((w) => w.status == WalStatus.miss);
          expect(misses, hasLength(1), reason: 'Recovery events: $events');
          expect(misses.single.filePath, name(now));
          expect(misses.single.holdForUser, isTrue);
        },
      );
    }
  }

  for (final preference in [
    'autoSyncOfflineRecordings',
    'onDeviceTranscription.keepEverythingOnDevice',
    'onDeviceTranscription.saveLiveHours',
    'onDeviceOverflowActive',
  ]) {
    test(
      '$preference local-only preference holds clean-phone recovery',
      () async {
        await json('wals.json', {
          'wals': [row('existing.bin')],
        });
        await SharedPreferencesUtil().saveBool(
          preference,
          preference != 'autoSyncOfflineRecordings',
        );
        await audio(name(now));
        final sync = await ledger(realCensus: true);
        await sync.recoverOrphanAudio();
        expect(
          sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
          isTrue,
        );
      },
    );
  }

  for (final config in [
    '{"provider":"onDeviceWhisper","send_raw_audio_to_omi":false}',
    '{"provider":"deepgram","send_raw_audio_to_omi":true}',
    '{"provider":"omi","send_raw_audio_to_omi":false}',
    '{"provider":"unknown"}',
    '{}',
    '{',
  ]) {
    test('durable STT choice $config holds recovery on a cold start', () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await SharedPreferencesUtil().saveString('customSttConfig', config);
      await audio(name(now));
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
    });
  }

  final malformedCloudConfigs = <Map<String, Object?>>[
    for (final key in [
      'api_key',
      'language',
      'model',
      'url',
      'host',
      'request_type',
      'audio_field_name',
    ])
      {key: 7},
    for (final port in <Object>['bad', 1.5, -1, 0, 65536]) {'port': port},
    {'request_type': 'future_transport'},
    {'request_type': ''},
    {'headers': true},
    {
      'headers': {'key': 7},
    },
    {
      'headers': {'': 'value'},
    },
    {'params': []},
    {
      'params': {'key': []},
    },
    {'schema': []},
    for (final key in [
      'segments_path',
      'segments_text_field',
      'segments_start_field',
      'segments_end_field',
      'segments_speaker_field',
      'segments_speaker_id_field',
      'segments_is_user_field',
      'segments_person_id_field',
      'segments_translations_field',
      'text_path',
    ])
      {
        'schema': {key: true},
      },
    for (final duration in <Object>['bad', -1, 0])
      {
        'schema': {'default_segment_duration': duration},
      },
    {
      'schema': {'future_policy': true},
    },
    {'keep_everything_on_device': true},
  ];
  for (final patch in malformedCloudConfigs) {
    test('raw STT schema $patch cannot grant cloud consent', () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await SharedPreferencesUtil().saveString(
        'customSttConfig',
        jsonEncode({
          'provider': 'omi',
          'send_raw_audio_to_omi': true,
          ...patch,
        }),
      );
      await audio(name(now));
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
    });
  }
  for (final config in [
    CustomSttConfig.defaultConfig.toJson(),
    CustomSttConfig.defaultConfig
        .copyWith(
          port: 9000,
          headers: {'fixture': 'value'},
          params: {'language': 'en'},
          requestType: 'multipart_form',
          schemaJson: SttResponseSchema.openAI.toJson(),
        )
        .toJson(),
  ]) {
    test(
      'valid complete Omi STT schema $config permits cloud recovery',
      () async {
        await json('wals.json', {
          'wals': [row('existing.bin')],
        });
        await SharedPreferencesUtil().saveString(
          'customSttConfig',
          jsonEncode(config),
        );
        await audio(name(now));
        final sync = await ledger(realCensus: true);
        await sync.recoverOrphanAudio();
        expect(
          sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
          isFalse,
        );
      },
    );
  }

  test(
    'a kill switch settling during the budget write fences publication',
    () async {
      await audio(name(now));
      var reads = 0;
      final sync = await ledger(off: () async => ++reads >= 3);
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    },
  );

  for (final value in [
    1,
    true,
    <String>['local'],
  ]) {
    test('non-string STT setting $value cannot grant cloud consent', () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      final prefs = await SharedPreferences.getInstance();
      if (value is int) await prefs.setInt('customSttConfig', value);
      if (value is bool) await prefs.setBool('customSttConfig', value);
      if (value is List<String>) await prefs.setStringList('customSttConfig', value);
      await audio(name(now));
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
    });
  }

  for (final key in [
    'autoSyncOfflineRecordings',
    'onDeviceTranscription.keepEverythingOnDevice',
    'onDeviceTranscription.saveLiveHours',
    'onDeviceOverflowActive',
    'customSttConfig.corrupt-1',
  ]) {
    test('unknown or quarantined consent $key stays held', () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await (await SharedPreferences.getInstance()).setInt(key, 1);
      await audio(name(now));
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
    });
  }

  for (final key in [
    'localRecordingJobs',
    'localRecordingJobsCorrupt',
    'batchAudioDir',
    'flash_page_pending_uploads',
    'localRecordingJobs.corrupt-1',
  ]) {
    test(
      'invalid custody preference $key makes adoption fail closed',
      () async {
        await (await SharedPreferences.getInstance()).setInt(key, 1);
        await audio(name(now));
        final sync = await ledger(realCensus: true);
        await sync.recoverOrphanAudio();
        expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
      },
    );
  }

  for (final payload in <Map<String, Object?>>[
    {'version': 99, 'device_id': 'device'},
    {'version': 1.0, 'device_id': 'device'},
    {
      'version': 1,
      'device_id': 'device',
      'ring_ranges': [7],
    },
    {'version': 1, 'device_id': 'device', 'live_ranges': {}},
    {
      'version': 1,
      'device_id': 'device',
      'ring_ranges': [
        {
          'start_seq': 0,
          'end_seq': 1,
          'wals': [7],
        },
      ],
    },
    {
      'version': 1,
      'device_id': 'device',
      'batch_sessions': [
        {
          'id': 's',
          'marks': [],
          'chunks': [7],
        },
      ],
    },
    {'version': 1, 'device_id': 'device', 'future_refs': []},
    {
      'device': 'device',
      'ring': 1,
      'ranges': [7],
    },
  ]) {
    test('unsupported ring checkpoint $payload is incomplete', () async {
      await Directory('${dir.path}/pendant_ring_custody').create();
      await json('pendant_ring_custody/custody_device.json', {
        if (!payload.containsKey('ranges')) ...{
          'live_ranges': [],
          'ring_ranges': [],
        },
        ...payload,
      });
      await audio(name(now));
      expect((await census()).complete, isFalse);
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    });
  }

  test('legacy references appearing during census fence admission', () async {
    await audio(name(now));
    final sync = await ledger(
      scan: () async {
        final result = await census();
        await (await SharedPreferences.getInstance()).setString(
          'localRecordingJobs',
          jsonEncode({name(now): 'job'}),
        );
        return result;
      },
    );
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
  });

  test(
    'preference changed during census is rechecked before admission',
    () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await audio(name(now));
      final sync = await ledger(
        scan: () async {
          final result = await census();
          await SharedPreferencesUtil().saveBool(
            'autoSyncOfflineRecordings',
            false,
          );
          return result;
        },
      );
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
    },
  );

  // SCA-7373 (David, 2026-12-09): ownerless legacy traces are no ownership
  // evidence; only a different account's trace blocks automatic adoption.
  Future<RecordingOrphanCensus> legacyCensus(String source) => captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: now,
        currentOwner: 'owner-a',
        legacyFiles: source == 'pending files' ? ['${dir.path}/${name(now - 1)}'] : [],
        legacyJobs: source == 'jobs' ? jsonEncode({name(now - 1): 'old-job'}) : '',
        corruptLegacyJobs: source == 'quarantined jobs' ? jsonEncode({name(now - 1): 'old-job'}) : '',
      );

  // The same legacy references, seeded where the production census reads them.
  Future<void> seedLegacy(String source, String file) async {
    final prefs = await SharedPreferences.getInstance();
    if (source == 'pending files') {
      await prefs.setStringList('flash_page_pending_uploads', ['${dir.path}/$file']);
    } else {
      await prefs.setString(
        source == 'jobs' ? 'localRecordingJobs' : 'localRecordingJobsCorrupt',
        jsonEncode({file: 'old-job'}),
      );
    }
  }

  for (final source in ['pending files', 'jobs', 'quarantined jobs']) {
    test(
      'ownerless legacy $source does not block adoption beside a current-owner row',
      () async {
        final orphan = await audio(name(now));
        await audio(name(now - 1));
        final snapshot = await legacyCensus(source);
        expect(snapshot.complete, isTrue);
        expect(snapshot.orphans.length, 1, reason: 'the legacy reference still reserves its own file');
        expect(snapshot.orphans.single.classification, 'recoverable');
        // The ledger imports pending-file preferences as rows when it starts, so only the
        // job preferences, which it leaves in place, can be exercised through admission.
        if (source == 'pending files') return;
        final bytes = await orphan.readAsBytes();
        await seedLegacy(source, name(now - 1));
        final events = <Map<String, Object?>>[];
        final sync = await ledger(realCensus: true, events: events);
        await sync.recoverOrphanAudio();
        // setUp's current-owner row is on-device-only history, so the adopted row is held.
        final adopted = sync.testWals.where((w) => w.status == WalStatus.miss).toList();
        expect(adopted.map((w) => w.filePath?.split('/').last), [name(now)], reason: '$events');
        expect(adopted.single.holdForUser, isTrue);
        expect(await orphan.readAsBytes(), bytes);
      },
    );

    test('a foreign account trace still blocks adoption beside ownerless legacy $source', () async {
      await audio(name(now));
      await audio(name(now - 1));
      await json('wals_backup.json', {
        'wals': [row('old.bin', 'owner-b')],
      });
      final snapshot = await legacyCensus(source);
      expect(snapshot.complete, isTrue);
      expect(snapshot.orphans.single.classification, 'owner_unknown');
      final sync = await ledger(scan: () async => snapshot);
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    });

    test('ownerless legacy $source without a current-owner index row proves no owner', () async {
      await json('wals.json', {
        'wals': [row('existing.bin', null)],
      });
      await audio(name(now));
      await audio(name(now - 1));
      final snapshot = await legacyCensus(source);
      expect(snapshot.complete, isTrue);
      expect(snapshot.orphans.single.classification, 'owner_unknown');
    });

    test('an incomplete census still blocks adoption beside ownerless legacy $source', () async {
      await audio(name(now));
      await audio(name(now - 1));
      await File('${dir.path}/wals.json.corrupt-1').writeAsString('{');
      final snapshot = await legacyCensus(source);
      expect(snapshot.complete, isFalse);
      expect(snapshot.orphans.where((f) => f.classification == 'recoverable'), isEmpty);
      final sync = await ledger(scan: () async => snapshot);
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    });
  }

  test('ownerless ledger rows pass the adoption commit fence as well as the census', () async {
    // Pre-upgrade rows without owner_uid (as the legacy pending-file migration writes them) and
    // signed-out 'legacy' rows sit in the ledger's memory, which the commit fence re-reads.
    await json('wals.json', {
      'wals': [
        row('existing.bin')..['on_device_only'] = true,
        row('pre-upgrade.bin', null),
        row('signed-out.bin', 'legacy'),
      ],
    });
    final orphan = await audio(name(now));
    final bytes = await orphan.readAsBytes();
    final events = <Map<String, Object?>>[];
    final sync = await ledger(realCensus: true, events: events);
    await sync.recoverOrphanAudio();
    expect(events.single['result'], 'completed', reason: '$events');
    final adopted = sync.testWals.where((w) => w.status == WalStatus.miss).toList();
    expect(adopted.map((w) => w.filePath?.split('/').last), [name(now)], reason: '$events');
    expect(await orphan.readAsBytes(), bytes);
  });

  test('a foreign ledger row still blocks adoption', () async {
    await json('wals.json', {
      'wals': [
        row('existing.bin')..['on_device_only'] = true,
        row('other-account.bin', 'owner-b'),
      ],
    });
    await audio(name(now));
    final sync = await ledger(realCensus: true);
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
  });

  test(
    'thousands of orphans beside one ownerless legacy preference row become recoverable',
    () async {
      const orphans = 2000;
      await audio(name(now - orphans));
      for (var i = 0; i < orphans; i++) {
        await audio(name(now - i));
      }
      await seedLegacy('jobs', name(now - orphans));
      final events = <Map<String, Object?>>[];
      final sync = await ledger(realCensus: true, events: events);
      await sync.recoverOrphanAudio();
      final classes = (events.single['classification'] as Map)['classes'] as Map;
      expect((classes['recoverable'] as Map)['count'], orphans, reason: '$events');
      expect((classes['owner_unknown'] as Map)['count'], 0);
      expect(sync.testWals.where((w) => w.status == WalStatus.miss).length, orphanRecoveryPassCap);
    },
    timeout: const Timeout(Duration(minutes: 3)),
  );

  test(
    'adoption is batched, oldest first, capped, durable, idempotent and never changes audio',
    () async {
      for (var i = 0; i < 205; i++) {
        await audio(name(now - i));
      }
      var saves = 0;
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        realCensus: true,
        events: events,
        persist: (rows) async {
          saves++;
          await WalFileManager.saveWals(rows);
        },
      );
      saves = 0;
      final bytes = await File('${dir.path}/${name(now - 204)}').readAsBytes();
      await sync.recoverOrphanAudio();
      expect(saves, 1);
      final adopted = sync.testWals.where((w) => w.status == WalStatus.miss).toList();
      expect(adopted.length, 200);
      expect(
        adopted.every(
          (w) => w.holdForUser && !w.onDeviceOnly && !isAutoUploadEligible(w),
        ),
        isTrue,
      );
      expect(Wal.fromJson(adopted.first.toJson()).holdForUser, isTrue);
      expect(adopted.first.timerStart, now - 204);
      expect(adopted.last.timerStart, now - 5);
      expect(
        adopted.every(
          (w) => w.ownerUid == 'owner-a' && w.totalFrames == 50 && w.seconds == 1,
        ),
        isTrue,
      );
      expect(await File('${dir.path}/${name(now - 204)}').readAsBytes(), bytes);
      final exported = await captureRecordingInventory(
        documents: dir.path,
        memoryBuckets: sync.recordingInventorySnapshot,
        phoneSeconds: now,
        currentOwner: 'owner-a',
        frameCache: sync.orphanFrameCache,
      );
      expect((exported['orphan_classification'] as Map)['frame_files_read'], 0);
      expect((exported['orphan_classification'] as Map)['frame_cache_hits'], 5);
      expect(jsonEncode(exported), isNot(contains(dir.path)));
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.where((w) => w.status == WalStatus.miss).length,
        205,
      );
      expect((events.first['classification'] as Map)['frame_files_read'], 205);
      expect((events[1]['classification'] as Map)['frame_files_read'], 0);
      expect((events[1]['classification'] as Map)['frame_cache_hits'], 5);
      final before = saves;
      await sync.recoverOrphanAudio();
      expect(saves, before);
      expect((await WalFileManager.loadIndexedWals()).length, 206);
    },
  );

  test(
    'a durable adoption publishes the held view after a background transition',
    () async {
      await audio(name(now));
      var foreground = true, armed = false;
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        foregroundProbe: () => foreground,
        events: events,
        persist: (rows) async {
          await WalFileManager.saveWals(rows);
          if (armed) foreground = false;
        },
      );
      final view = LocalRecordingsProvider(ledger: sync);
      addTearDown(view.dispose);
      await view.refresh();
      final revision = sync.heldRevision.value;
      armed = true;
      await sync.recoverOrphanAudio();
      await pumpEventQueue(times: 100);
      expect(sync.heldRevision.value, revision + 1);
      expect(view.recordings.length, 1);
      expect(events.single['result'], 'completed');
      expect((events.single['counts'] as Map)['adopted'], 1);
      expect(
        (await WalFileManager.loadIndexedWals()).where((w) => w.status == WalStatus.miss).length,
        1,
      );
    },
  );

  test(
    'production delta worker rolls back failed orphan publication and retries',
    () async {
      final file = await audio(name(now));
      final bytes = await file.readAsBytes();
      final events = <Map<String, Object?>>[];
      final sync = await ledger(realPersistence: true, events: events);
      final tmp = await Directory('${dir.path}/wals.json.tmp').create();
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
      expect((events.last['counts'] as Map)['adopted'] ?? 0, 0);
      expect(
        events.last['result'],
        'failed',
        reason: 'exercise worker failure rather than an earlier census fence',
      );
      expect(await sync.indexWorkerForTesting, isNotNull);
      expect(await file.readAsBytes(), bytes);
      await tmp.delete();
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss).length, 1);
      expect(
        (await WalFileManager.loadIndexedWals()).where((w) => w.filePath == name(now)).length,
        1,
      );
      expect(await file.readAsBytes(), bytes);
    },
  );

  test(
    'selected local capture route holds otherwise clean-phone recovery',
    () async {
      await json('wals.json', {
        'wals': [row('existing.bin')],
      });
      await audio(name(now));
      LocalSttCustody.selectedLocalRoute = true;
      addTearDown(() => LocalSttCustody.selectedLocalRoute = false);
      final sync = await ledger(realCensus: true);
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
    },
  );

  test(
    'persisted ring store envelope is compatible with read-only census',
    () async {
      final ring = await Directory('${dir.path}/pendant_ring_custody').create();
      final checkpoint = RingCustodyCheckpoint(deviceId: 'device');
      expect(checkpoint.toJson().containsKey('version'), isFalse);
      final store = PendantCustodyStore(directoryProvider: () async => ring);
      await store.saveJson('device', checkpoint.toJson());
      final persisted = jsonDecode(
        await File('${ring.path}/custody_device.json').readAsString(),
      );
      expect(persisted['version'], 1);
      expect((await store.load('device'))?.deviceId, 'device');
      expect((await census()).complete, isTrue);
      final legacy = Wal.fromJson(row('legacy.bin'));
      expect(legacy.onDeviceOnly, isFalse);
      expect(legacy.holdForUser, isFalse);
    },
  );

  test(
    'failed index save rolls back unpublished held rows and a later pass retries them',
    () async {
      final file = await audio(name(now));
      final bytes = await file.readAsBytes();
      var fail = false, saves = 0;
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        events: events,
        persist: (rows) async {
          saves++;
          if (fail) throw const FileSystemException('synthetic index failure');
          await WalFileManager.saveWals(rows);
        },
      );
      final revision = sync.heldRevision.value;
      addTearDown(() {
        fail = false;
      });
      saves = 0;
      fail = true;
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
      expect(sync.heldRevision.value, revision);
      expect(events.single['result'], 'failed');
      expect((events.single['counts'] as Map)['adopted'], 0);
      expect(saves, 1);
      expect(await file.readAsBytes(), bytes);
      fail = false;
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.singleWhere((w) => w.status == WalStatus.miss).holdForUser,
        isTrue,
      );
      expect(sync.heldRevision.value, revision + 1);
      expect(saves, 2);
      expect(await file.readAsBytes(), bytes);
    },
  );

  SyncUploadGate uploadGate(SyncFilesUploader uploader) => SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => {'stage': 'none'},
        uploader: uploader,
      );

  test(
    'recovered rows appear in the existing view, never auto-drain, and allow explicit upload or delete',
    () async {
      final uploadFile = await audio(name(now));
      final deleteFile = await audio(name(now - 1));
      final bytes = await uploadFile.readAsBytes();
      var uploads = 0;
      final sync = await ledger(
        gate: uploadGate((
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
          return UploadFilesResult.queued('manual-job');
        }),
      );
      final view = LocalRecordingsProvider(ledger: sync);
      addTearDown(view.dispose);
      await view.refresh();
      expect(view.recordings, isEmpty);
      // The open view reads file sizes before it shows the rows, so wait for it, not for a number of turns.
      final shown = Completer<void>();
      view.addListener(() {
        if (view.recordings.length == 2 && !shown.isCompleted) shown.complete();
      });
      await sync.recoverOrphanAudio();
      await shown.future.timeout(const Duration(seconds: 10), onTimeout: () {});
      expect(
        view.recordings.length,
        2,
        reason: 'heldRevision publishes to an already-open recordings view',
      );
      expect(
        view.recordings.every((r) => r.state == LocalRecordingState.pending),
        isTrue,
      );
      final held = sync.testWals.where((w) => w.holdForUser).toList();
      expect(held.length, 2);
      expect(held.every((w) => !isAutoUploadEligible(w)), isTrue);
      expect(
        (await WalFileManager.loadIndexedWals()).where((w) => w.holdForUser).length,
        2,
      );
      await sync.syncAll();
      await sync.syncLiveCaptureOnly();
      expect(sync.getOrphanedWals(), isEmpty);
      expect(uploads, 0);
      expect(
        await view.upload(view.getById(name(now))!),
        LocalUploadOutcome.started,
      );
      expect(uploads, 1);
      final uploaded = sync.testWals.singleWhere(
        (w) => w.filePath == name(now),
      );
      expect(uploaded.status, WalStatus.uploaded);
      expect(uploaded.holdForUser, isTrue);
      expect(await uploadFile.readAsBytes(), bytes);
      await view.delete(view.getById(name(now - 1))!);
      expect(
        await deleteFile.exists(),
        isFalse,
        reason: 'only the explicit user delete removes audio',
      );
      expect(view.getById(name(now - 1)), isNull);
      expect(sync.testWals.any((w) => w.filePath == name(now - 1)), isFalse);
    },
  );

  test(
    'a refused manual upload stays held even when its automatic refusal retry is due',
    () async {
      var seconds = now, uploads = 0;
      final file = await audio(name(now));
      final bytes = await file.readAsBytes();
      final sync = await ledger(
        clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
        gate: uploadGate((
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
          if (uploads == 1) throw const SyncUploadHttpException(400, 'request refused');
          return UploadFilesResult.queued('explicit-retry');
        }),
      );
      await sync.recoverOrphanAudio();
      final view = LocalRecordingsProvider(ledger: sync, initialize: false);
      addTearDown(view.dispose);
      await view.refresh();
      expect(
        await view.upload(view.getById(name(now))!),
        LocalUploadOutcome.failed,
      );
      final recovered = sync.testWals.singleWhere(
        (w) => w.filePath == name(now),
      );
      expect(recovered.status, WalStatus.uploadRejected);
      expect(recovered.holdForUser, isTrue);
      expect(uploads, 1);
      seconds += 86400;
      expect(recovered.refusalRetryDue(seconds), isTrue);
      expect(isAutoUploadEligible(recovered, nowSeconds: seconds), isFalse);
      await sync.syncAll();
      await sync.syncLiveCaptureOnly();
      expect(
        uploads,
        1,
        reason: 'a refusal cannot turn a user hold into automatic consent',
      );
      expect(
        await view.upload(view.getById(name(now))!),
        LocalUploadOutcome.started,
      );
      expect(
        uploads,
        2,
        reason: 'a later explicit Process now action still reaches the uploader',
      );
      expect(recovered.status, WalStatus.uploaded);
      expect(recovered.holdForUser, isTrue);
      expect(await file.readAsBytes(), bytes);
    },
  );

  for (final reason in [
    WalUploadRejection.tooLarge,
    WalUploadRejection.tooManyParts,
  ]) {
    test(
      'held $reason keeps the existing deterministic refusal guard',
      () async {
        await audio(name(now));
        var uploads = 0;
        final sync = await ledger(
          gate: uploadGate((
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
            throw SyncUploadHttpException(
              413,
              'request refused',
              reasonCode: reason,
            );
          }),
        );
        await sync.recoverOrphanAudio();
        final view = LocalRecordingsProvider(ledger: sync, initialize: false);
        addTearDown(view.dispose);
        await view.refresh();
        expect(
          await view.upload(view.getById(name(now))!),
          LocalUploadOutcome.failed,
        );
        expect(
          await view.upload(view.getById(name(now))!),
          LocalUploadOutcome.failed,
        );
        expect(uploads, 1);
        final held = sync.testWals.singleWhere((w) => w.filePath == name(now));
        expect(held.holdForUser, isTrue);
        expect(held.status, WalStatus.uploadRejected);
        expect(await File('${dir.path}/${name(now)}').exists(), isTrue);
      },
    );
  }

  test(
    'manual upload past the server lookback marks outsideRecoveryWindow and retains the held file',
    () async {
      var seconds = now;
      const capture = now - orphanRecoveryWindowSeconds;
      final file = await audio(name(capture));
      final bytes = await file.readAsBytes();
      var uploads = 0;
      final sync = await ledger(
        clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
        gate: uploadGate((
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
          expect(audioStartSeconds, capture.toDouble());
          expect(seconds - capture, greaterThan(serverSyncLookbackSeconds));
          throw const SyncRecoveryWindowExceededException();
        }),
      );
      await sync.recoverOrphanAudio();
      final recovered = sync.testWals.singleWhere(
        (w) => w.status == WalStatus.miss,
      );
      final view = LocalRecordingsProvider(ledger: sync, initialize: false);
      addTearDown(view.dispose);
      await view.refresh();
      expect(view.getById(name(capture)), isNotNull);
      seconds += 3 * 86400;
      expect(
        await view.upload(view.getById(name(capture))!),
        LocalUploadOutcome.failed,
      );
      expect(uploads, 1);
      expect(recovered.status, WalStatus.outsideRecoveryWindow);
      expect(recovered.holdForUser, isTrue);
      expect(isAutoUploadEligible(recovered), isFalse);
      expect(view.getById(name(capture))!.state, LocalRecordingState.failed);
      expect(sync.testWals.contains(recovered), isTrue);
      expect(await file.readAsBytes(), bytes);
      final durable = (await WalFileManager.loadIndexedWals()).singleWhere(
        (w) => w.filePath == name(capture),
      );
      expect(durable.status, WalStatus.outsideRecoveryWindow);
      expect(durable.holdForUser, isTrue);
    },
  );

  test('pressure threshold never grows beyond 720', () async {
    await json('wals.json', {
      'wals': List.generate(
        719,
        (i) => {...row('existing$i.bin'), 'status': 'miss'},
      ),
    });
    for (var i = 0; i < 5; i++) {
      await audio(name(now - i));
    }
    final sync = await ledger();
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.status == WalStatus.miss).length, 720);
    await sync.recoverOrphanAudio();
    expect(sync.testWals.length, 720);
  });

  test('uploads the server already holds and terminal rows leave the 720 threshold free', () async {
    // Dec 2026: a phone with thousands of rows waiting on a server processing
    // backlog adopted nothing, while its orphans aged past the upload window.
    await json('wals.json', {
      'wals': [
        for (var i = 0; i < 2000; i++) {...row('uploaded$i.bin'), 'status': 'uploaded', 'job_id': 'bp_job$i'},
        for (final status in ['corrupted', 'outsideRecoveryWindow', 'unsupportedAudio'])
          for (var i = 0; i < 300; i++) {...row('$status$i.bin'), 'status': status},
      ],
    });
    for (var i = 0; i < 5; i++) {
      await audio(name(now - i));
    }
    final events = <Map<String, Object?>>[];
    final sync = await ledger(events: events);
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan && w.status == WalStatus.miss).length, 5);
    expect((events.single['counts'] as Map)['pressureCap'] ?? 0, 0);
    expect(sync.testWals.where((w) => w.status == WalStatus.uploaded).length, 2000);
  });

  test('rows still waiting to upload, including refused retries, keep the 720 threshold', () async {
    await json('wals.json', {
      'wals': [
        for (var i = 0; i < 700; i++) {...row('existing$i.bin'), 'status': 'miss'},
        for (var i = 0; i < 18; i++) {...row('refused$i.bin'), 'status': 'uploadRejected'},
        for (var i = 0; i < 500; i++) {...row('uploaded$i.bin'), 'status': 'uploaded', 'job_id': 'bp_job$i'},
      ],
    });
    for (var i = 0; i < 5; i++) {
      await audio(name(now - i));
    }
    final events = <Map<String, Object?>>[];
    final sync = await ledger(events: events);
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 2);
    expect((events.single['counts'] as Map)['pressureCap'], 3);
  });

  test('phone-only and held rows never upload on their own, so they leave the 720 threshold free', () async {
    // Dec 2026: thousands of on-device backups of saved conversations held the count at the cap.
    Map<String, Object?> phoneOnly(String file, {Object? conversation}) => {
          ...row(file),
          'status': 'miss',
          'on_device_only': true,
          'captured_on_device_only': true,
          if (conversation != null) 'conversation_id': conversation,
        };
    await json('wals.json', {
      'wals': [
        for (var i = 0; i < 1500; i++) phoneOnly('backup$i.bin', conversation: 'saved$i'),
        for (var i = 0; i < 300; i++) phoneOnly('ondevice$i.bin'),
        for (var i = 0; i < 300; i++) {...row('held$i.bin'), 'status': 'miss', 'hold_for_user': true},
      ],
    });
    for (var i = 0; i < 5; i++) {
      await audio(name(now - i));
    }
    final events = <Map<String, Object?>>[];
    final sync = await ledger(events: events);
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 5);
    expect((events.single['counts'] as Map)['pressureCap'] ?? 0, 0);
  });

  test('cloud-uploadable rows still hit the 720 threshold beside phone-only backups', () async {
    await json('wals.json', {
      'wals': [
        for (var i = 0; i < 1000; i++)
          {...row('backup$i.bin'), 'status': 'miss', 'on_device_only': true, 'conversation_id': 'saved$i'},
        for (var i = 0; i < 718; i++) {...row('existing$i.bin'), 'status': 'miss'},
      ],
    });
    for (var i = 0; i < 5; i++) {
      await audio(name(now - i));
    }
    final events = <Map<String, Object?>>[];
    final sync = await ledger(events: events);
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 2);
    expect((events.single['counts'] as Map)['pressureCap'], 3);
  });

  test('daily cap survives a fresh ledger instance', () async {
    for (var i = 0; i < 450; i++) {
      await audio(name(now - i));
    }
    final first = await ledger();
    await first.recoverOrphanAudio();
    await first.recoverOrphanAudio();
    expect(first.testWals.where((w) => w.status == WalStatus.miss).length, 400);
    await first.stop();
    final prefs = await SharedPreferences.getInstance();
    await prefs.clear();
    await prefs.setString('uid', 'owner-a');
    final second = await ledger();
    await second.recoverOrphanAudio();
    expect(
      second.testWals.where((w) => w.status == WalStatus.miss).length,
      400,
    );
  });

  Future<List<int>> spentRows() async {
    final budget = jsonDecode(await File('${dir.path}/orphan_audio_recovery_budget.json').readAsString()) as Map;
    return [
      for (final entries in budget.values)
        for (final entry in entries as List) entry['count'] as int,
    ];
  }

  test('a new file during the pass costs nothing from the daily limit', () async {
    for (var i = 0; i < 450; i++) {
      await audio(name(now - 100 - i));
    }
    var recording = true, saved = 0;
    final events = <Map<String, Object?>>[];
    final sync = await ledger(
      events: events,
      scan: () async {
        final result = await census();
        // The pendant finishes another file between the census and the commit.
        if (recording) await audio(name(now - saved++));
        return result;
      },
    );
    for (var i = 0; i < 3; i++) {
      await sync.recoverOrphanAudio();
      expect(events.last['result'], 'sources_changed');
      expect(await spentRows(), isEmpty);
    }
    expect(sync.testWals.where((w) => w.recoveredOrphan), isEmpty);
    recording = false;
    await sync.recoverOrphanAudio();
    await sync.recoverOrphanAudio();
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 400, reason: 'the full daily limit is still there');
    expect(await spentRows(), [200, 200]);
  });

  test('the daily limit counts only the files that returned', () async {
    final files = [for (var i = 0; i < 3; i++) await audio(name(now - i))];
    final events = <Map<String, Object?>>[];
    final sync = await ledger(
      events: events,
      scan: () async {
        final result = await census();
        await files.first.writeAsBytes([1, 0, 0, 0, 8, 9]);
        return result;
      },
    );
    await sync.recoverOrphanAudio();
    expect((events.single['counts'] as Map)['changed'], 1);
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 2);
    expect(await spentRows(), [2]);
  });

  test('leaving the app before the commit costs nothing, a failed save keeps the reservation', () async {
    await audio(name(now));
    var foreground = true, reads = 0, fail = false;
    final events = <Map<String, Object?>>[];
    final sync = await ledger(
      events: events,
      foregroundProbe: () => foreground,
      off: () async {
        // The third read follows the durable reservation.
        if (++reads == 3) foreground = false;
        return false;
      },
      persist: (rows) async {
        if (fail) throw const FileSystemException('synthetic index failure');
        await WalFileManager.saveWals(rows);
      },
    );
    await sync.recoverOrphanAudio();
    expect(events.last['result'], 'background');
    expect(await spentRows(), isEmpty);
    foreground = fail = true;
    await sync.recoverOrphanAudio();
    expect(events.last['result'], 'failed');
    expect(await spentRows(), [1], reason: 'the disk may still hold rows from a save that failed');
    fail = false;
  });

  final key = sha256.convert(utf8.encode('owner-a')).toString();
  for (final (kind, damaged) in [
    ('empty', <int>[]),
    ('torn', utf8.encode('{"$key":[{"at":${now - 60},"cou')),
    ('zero-filled', [...utf8.encode('{"$key":[]}'), 0, 0, 0]),
    ('not text', [0xff, 0xfe]),
  ]) {
    test('a budget file left $kind counts as spent today and recovery resumes tomorrow', () async {
      for (var i = 0; i < 3; i++) {
        await audio(name(now - i));
      }
      final file = File('${dir.path}/orphan_audio_recovery_budget.json');
      await file.writeAsBytes(damaged);
      var seconds = now;
      final events = <Map<String, Object?>>[];
      final sync = await ledger(events: events, clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000));
      int returned() => sync.testWals.where((w) => w.recoveredOrphan).length;
      await sync.recoverOrphanAudio();
      expect(events.last['result'], 'budget_unavailable');
      expect(jsonDecode(await file.readAsString()), {
        '*': [
          {'at': now, 'count': 400}
        ]
      });
      expect(await File('${file.path}.tmp').exists(), isFalse);
      seconds += 86399;
      await sync.recoverOrphanAudio();
      expect(events.last['result'], 'completed');
      expect(returned(), 0, reason: 'nothing extra comes back on the day the file was damaged');
      seconds += 1;
      await sync.recoverOrphanAudio();
      expect(returned(), 3);
    });
  }

  test('a clock set back neither frees nor rewrites the daily limit', () async {
    await audio(name(now - 3 * 86400));
    final file = File('${dir.path}/orphan_audio_recovery_budget.json');
    final spent = '{"$key":[{"at":$now,"count":400}]}';
    await file.writeAsString(spent);
    var seconds = now - 2 * 86400;
    final events = <Map<String, Object?>>[];
    final sync = await ledger(events: events, clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000));
    await sync.recoverOrphanAudio();
    expect(events.last['result'], 'budget_unavailable');
    expect(await file.readAsString(), spent);
    seconds = now + 60;
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan), isEmpty);
    seconds = now + 86400;
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 1);
  });

  test('a day lost to a damaged budget counts for every account on the phone', () async {
    await audio(name(now));
    await json('wals.json', {
      'wals': [row('existing.bin', 'owner-b')..['on_device_only'] = true],
    });
    await (await SharedPreferences.getInstance()).setString('uid', 'owner-b');
    // What a pass under another account wrote when it found the damage.
    await json('orphan_audio_recovery_budget.json', {
      '*': [
        {'at': now, 'count': 400}
      ]
    });
    var seconds = now + 60;
    final events = <Map<String, Object?>>[];
    final sync = await ledger(
      events: events,
      scan: () => census(currentOwner: 'owner-b'),
      clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
    );
    await sync.recoverOrphanAudio();
    expect((events.last['counts'] as Map)['dailyCap'], 1);
    expect(sync.testWals.where((w) => w.recoveredOrphan), isEmpty);
    seconds = now + 86400;
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 1);
  });

  test('a missing budget file starts a new day even after a kill while creating it', () async {
    await audio(name(now));
    final file = File('${dir.path}/orphan_audio_recovery_budget.json');
    await File('${file.path}.tmp').writeAsString('{');
    final sync = await ledger();
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.recoveredOrphan).length, 1);
    expect(await spentRows(), [1]);
    expect(await File('${file.path}.tmp').exists(), isFalse);
  });

  test(
    'fractional capture filenames from the real producer classify and adopt',
    () async {
      final base = Wal(
        timerStart: now - 1,
        codec: BleAudioCodec.opusFS320,
        seconds: 1,
        storage: WalStorage.disk,
        ownerUid: 'owner-a',
        device: 'pendant',
      );
      final fractional = walEvidenceRunFileName(base, now - 0.5, 0, 50);
      expect(fractional, contains('.5.bin'));
      await audio(fractional);
      final classified = await census();
      expect(classified.orphans.single.classification, 'recoverable');
      final sync = await ledger();
      await sync.recoverOrphanAudio();
      final recovered = sync.testWals.singleWhere(
        (w) => w.status == WalStatus.miss,
      );
      expect(recovered.filePath, fractional);
      expect(recovered.timerStart, now - 1);
      expect(recovered.totalFrames, 50);
    },
  );

  test(
    'Limitless collision and clock-run producer filenames retain timing and clock provenance',
    () async {
      const run = 'a1b2c3d4e5f6';
      final source = Wal(
        timerStart: now - 2,
        codec: BleAudioCodec.opusFS320,
        seconds: 1,
        storage: WalStorage.disk,
        ownerUid: 'owner-a',
        device: 'pendant',
        clockRun: run,
      );
      expect(source.id, 'pendant_${now - 2}');
      expect(
        Wal.fromJson(source.toJson()).id,
        source.id,
        reason: 'legacy row ids must stay unchanged',
      );
      final clockName = source.getFileName() as String;
      final prefix = clockName.substring(0, clockName.lastIndexOf('_'));
      final names = [
        'audio_limitless_opus_16000_1_fs320_r1234_0_${(now - 1) * 1000}.bin',
        'audio_limitless_opus_16000_1_fs320_r1234_1_clke${run}_${now * 1000}.bin',
        clockName,
        '${deviceClockCollisionPrefix(prefix, 1)}_${now - 2}.bin',
        walCollisionName(clockName, 2, false),
      ];
      for (final file in names) {
        await audio(file);
      }
      // The server cannot preserve a run separated from time by a nonce. Keep
      // that unsupported historical shape unparseable rather than lose lineage.
      final unsupported = await audio(walCollisionName(clockName, 3, true));
      final classified = await census();
      expect(
        classified.orphans.where((f) => f.classification == 'recoverable').length,
        names.length,
      );
      expect(
        classified.orphans.singleWhere((f) => f.filePath == unsupported.path).classification,
        'unparseable',
      );
      final sync = await ledger();
      await sync.recoverOrphanAudio();
      final recovered = sync.testWals.where((w) => w.status == WalStatus.miss).toList();
      expect(recovered.map((w) => w.filePath), unorderedEquals(names));
      expect(
        recovered.map((w) => w.id).toSet(),
        hasLength(names.length),
        reason: 'playback/share caches are keyed by WAL id, not just the source path',
      );
      final restored = await WalFileManager.loadWals();
      for (final wal in recovered) {
        expect(
          restored.singleWhere((w) => w.filePath == wal.filePath).id,
          wal.id,
          reason: 'file-specific recovery identity must survive the durable index',
        );
      }
      for (final wal in recovered) {
        expect(wal.holdForUser, isTrue);
        expect(wal.totalFrames, 50);
        expect(wal.seconds, 1);
        expect(wal.clockRun, wal.filePath!.contains('_clke') ? run : null);
        expect(
          wal.timerStart,
          wal.filePath == names[0]
              ? now - 1
              : wal.filePath == names[1]
                  ? now
                  : now - 2,
        );
      }
      expect(await unsupported.exists(), isTrue);
    },
  );

  test(
    '400 reservations is a true rolling 24-hour cap across a window boundary',
    () async {
      for (var i = 0; i < 850; i++) {
        await audio(name(now - i));
      }
      var seconds = now;
      final sync = await ledger(
        clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
      );
      await sync.recoverOrphanAudio(); // 200 at t0
      seconds += 23 * 3600;
      await sync.recoverOrphanAudio(); // 200 at t0+23h
      seconds = now + 86401;
      await sync.recoverOrphanAudio(); // t0 expired, so another 200 fits
      await sync.recoverOrphanAudio(); // t0+23h and t0+24h still spend all 400
      expect(
        sync.testWals.where((w) => w.status == WalStatus.miss).length,
        600,
      );
    },
  );

  test('changed audio and newly referenced files are skipped', () async {
    final file = await audio(name(now));
    final sync = await ledger(
      scan: () async {
        final result = await census();
        await file.writeAsBytes([1, 0, 0, 0, 8, 9]);
        return result;
      },
    );
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    expect(await file.readAsBytes(), [1, 0, 0, 0, 8, 9]);
  });

  test('a new index reference during census invalidates the commit', () async {
    final file = await audio(name(now));
    final events = <Map<String, Object?>>[];
    final sync = await ledger(
      events: events,
      scan: () async {
        final result = await census();
        await json('wals.json.corrupt-new', {
          'wals': [row(name(now))],
        });
        return result;
      },
    );
    await sync.recoverOrphanAudio();
    expect(events.single['result'], 'sources_changed');
    expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    expect(await file.length(), 250);
  });

  test('an in-memory row registered during census is not adopted again', () async {
    await audio(name(now));
    late LocalWalSyncImpl sync;
    final events = <Map<String, Object?>>[];
    sync = await ledger(
      events: events,
      scan: () async {
        final result = await census();
        final existing = Wal(
          timerStart: now,
          codec: result.orphans.single.info!.codec,
          seconds: 1,
          totalFrames: 50,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          ownerUid: 'owner-a',
          filePath: name(now),
        );
        // Simulate intake publication without a durable write, so the file/source
        // stamp is unchanged and only the live-reference fence can protect it.
        sync.testWals.add(existing);
        return result;
      },
    );
    await sync.recoverOrphanAudio();
    expect(sync.testWals.where((w) => w.filePath == name(now)).length, 1);
    expect((events.single['counts'] as Map)['referenced'], 1);
  });

  test(
    'configured non-Documents audio is classified and retained with a skip reason',
    () async {
      final native = await Directory.systemTemp.createTemp('orphan-native-');
      addTearDown(() => native.delete(recursive: true));
      final file = await File(
        '${native.path}/${name(now)}',
      ).writeAsBytes([1, 0, 0, 0, 7]);
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        events: events,
        scan: () => captureRecordingCensus(
          documents: dir.path,
          memoryBuckets: {'active': []},
          phoneSeconds: now,
          currentOwner: 'owner-a',
          additionalDirectories: [native.path],
        ),
      );
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
      expect((events.single['counts'] as Map)['outsideDocuments'], 1);
      expect(await file.readAsBytes(), [1, 0, 0, 0, 7]);
    },
  );

  test(
    'outside-Documents files cannot spend the adoption budget or starve eligible files',
    () async {
      final native = await Directory.systemTemp.createTemp('orphan-native-');
      addTearDown(() => native.delete(recursive: true));
      await Future.wait(
        List.generate(
          200,
          (i) => File(
            '${native.path}/${name(now - 1000 - i)}',
          ).writeAsBytes([1, 0, 0, 0, 7]),
        ),
      );
      await audio(name(now));
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        events: events,
        scan: () => captureRecordingCensus(
          documents: dir.path,
          memoryBuckets: {'active': []},
          phoneSeconds: now,
          currentOwner: 'owner-a',
          additionalDirectories: [native.path],
        ),
      );
      await sync.recoverOrphanAudio();
      expect(
        sync.testWals.where((w) => w.status == WalStatus.miss).single.filePath,
        name(now),
      );
      expect((events.single['counts'] as Map)['outsideDocuments'], 200);
      final raw = jsonDecode(
        await File(
          '${dir.path}/orphan_audio_recovery_budget.json',
        ).readAsString(),
      ) as Map;
      final spent = (raw.values.single as List).fold<int>(
        0,
        (n, r) => n + (r['count'] as int),
      );
      expect(spent, 1);
      expect((await native.list().toList()).length, 200);
    },
  );

  test(
    'a large metadata archive defers the bounded commit, never the outside-queue census',
    () async {
      await audio(name(now));
      for (var i = 0; i < 513; i++) {
        await json('wals.json.corrupt-$i', {'wals': []});
      }
      final snapshot = await census();
      expect(snapshot.complete, isTrue);
      final events = <Map<String, Object?>>[];
      final sync = await ledger(events: events, scan: () async => snapshot);
      await sync.recoverOrphanAudio();
      expect(events.single['result'], 'sources_changed');
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    },
  );

  test(
    'expiry while waiting for adoption is counted and retains the original',
    () async {
      await audio(name(now - orphanRecoveryWindowSeconds));
      var seconds = now;
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        events: events,
        clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
        scan: () async {
          final snapshot = await census();
          seconds += 86400;
          return snapshot;
        },
      );
      await sync.recoverOrphanAudio();
      expect((events.single['counts'] as Map)['expiredSinceCensus'], 1);
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
    },
  );

  test(
    'expiry after the budget timestamp is rechecked immediately before admission',
    () async {
      final file = await audio(name(now - orphanRecoveryWindowSeconds));
      final bytes = await file.readAsBytes();
      var censusComplete = false, postCensusClockReads = 0;
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        events: events,
        clock: () => DateTime.fromMillisecondsSinceEpoch(
          (now + (censusComplete && postCensusClockReads++ > 0 ? 1 : 0)) * 1000,
        ),
        scan: () async {
          final snapshot = await census();
          censusComplete = true;
          return snapshot;
        },
      );
      await sync.recoverOrphanAudio();
      expect(sync.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
      expect((events.single['counts'] as Map)['expiredSinceCensus'], 1);
      expect(await file.readAsBytes(), bytes);
    },
  );

  test('resume and timer wakes share one 15-minute pacing gate', () async {
    var seconds = now, scans = 0;
    var done = Completer<void>();
    final timers = <_RecoveryTimer>[];
    final sync = await ledger(
      clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
      periodic: (_, callback) {
        final timer = _RecoveryTimer(callback);
        timers.add(timer);
        return timer;
      },
      scan: () {
        scans++;
        return census();
      },
      onEvent: (_) {
        if (!done.isCompleted) done.complete();
      },
    );
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await done.future;
    expect(scans, 1);
    timers[2].fire();
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await pumpEventQueue(times: 100);
    expect(scans, 1);
    seconds += 15 * 60;
    done = Completer<void>();
    timers[2].fire();
    await done.future;
    expect(scans, 2);
  });

  test('live audio does not census until two hours, including the first wake', () async {
    var seconds = now, scans = 0;
    final timers = <_RecoveryTimer>[];
    var done = Completer<void>();
    final sync = await ledger(
      clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
      periodic: (_, callback) {
        final timer = _RecoveryTimer(callback);
        timers.add(timer);
        return timer;
      },
      scan: () {
        scans++;
        return census();
      },
      onEvent: (_) {
        if (!done.isCompleted) done.complete();
      },
    );
    sync.onFrameCaptured(WalFrame(payload: const [0xAA], syncKey: FrameSyncKey([1])));
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    timers[2].fire();
    await pumpEventQueue(times: 100);
    expect(scans, 0, reason: 'streaming and never scanned: no recording_census');
    expect(sync.orphanRecoveryDueNow, isFalse);

    seconds += 15 * 60;
    sync.onFrameCaptured(WalFrame(payload: const [0xBB], syncKey: FrameSyncKey([2])));
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    timers[2].fire();
    await pumpEventQueue(times: 100);
    expect(scans, 0, reason: 'fifteen minutes of live audio is still inside the two-hour interval');

    seconds += orphanRecoveryStreamingInterval.inSeconds;
    sync.onFrameCaptured(WalFrame(payload: const [0xCC], syncKey: FrameSyncKey([3])));
    expect(sync.orphanRecoveryDueNow, isTrue);
    sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await done.future.timeout(const Duration(seconds: 30));
    expect(scans, 1, reason: 'a two-hour stream still gets one census');
  });

  test('streaming anchor persists across process restarts so short-lived sessions cannot starve census', () async {
    var seconds = now, scans = 0;
    final timers1 = <_RecoveryTimer>[];
    final sync1 = await ledger(
      clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
      periodic: (_, callback) {
        final timer = _RecoveryTimer(callback);
        timers1.add(timer);
        return timer;
      },
      scan: () {
        scans++;
        return census();
      },
    );
    // Process 1 anchors on first streaming wake and dies before two hours.
    sync1.onFrameCaptured(WalFrame(payload: const [0xAA], syncKey: FrameSyncKey([1])));
    sync1.didChangeAppLifecycleState(AppLifecycleState.resumed);
    timers1[2].fire();
    await pumpEventQueue(times: 50);
    // A pending timer can finish its drain after the clock jumps and see an idle session.
    await sync1.stop();
    expect(scans, 0);
    // The clock is shared: a tick of process 1 still writing its tail would wake at the later time and scan.
    await sync1.stop();

    // Process 2 starts 30m later while streaming: keeps the persisted anchor (no reset).
    seconds += 30 * 60;
    final timers2 = <_RecoveryTimer>[];
    final sync2 = await ledger(
      clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
      periodic: (_, callback) {
        final timer = _RecoveryTimer(callback);
        timers2.add(timer);
        return timer;
      },
      scan: () {
        scans++;
        return census();
      },
    );
    sync2.onFrameCaptured(WalFrame(payload: const [0xBB], syncKey: FrameSyncKey([2])));
    sync2.didChangeAppLifecycleState(AppLifecycleState.resumed);
    timers2[2].fire();
    await pumpEventQueue(times: 50);
    await sync2.stop();
    expect(scans, 0, reason: 'still inside two-hour window from persisted anchor');

    await sync2.stop();

    // Process 3 starts 2h after Process 1's anchor while streaming: census is now due.
    seconds += 90 * 60;
    final done = Completer<void>();
    final sync3 = await ledger(
      clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
      scan: () {
        scans++;
        return census();
      },
      onEvent: (_) {
        if (!done.isCompleted) done.complete();
      },
    );
    sync3.onFrameCaptured(WalFrame(payload: const [0xCC], syncKey: FrameSyncKey([3])));
    expect(sync3.orphanRecoveryDueNow, isTrue);
    sync3.didChangeAppLifecycleState(AppLifecycleState.resumed);
    await done.future.timeout(const Duration(seconds: 30));
    expect(scans, 1, reason: 'persisted anchor must not reset on restart');
  });

  test('a recording that names no owner is read once at each start, also beside live audio', () async {
    addTearDown(LegacyRecordingOwners.forget);
    await SharedPreferencesUtil().saveString('batchAudioDir', dir.path);
    await File('${dir.path}/audio_omibatch_opus_fs320_16000_1_fs320_${now - 60}.bin').writeAsBytes([1, 0, 0, 0, 5]);
    var seconds = now, scans = 0;
    // Short-lived processes of someone who wears the pendant all day.
    for (var process = 0; process < 6; process++) {
      LegacyRecordingOwners.forget();
      final timers = <_RecoveryTimer>[];
      final sync = await ledger(
        clock: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
        periodic: (_, callback) {
          final timer = _RecoveryTimer(callback);
          timers.add(timer);
          return timer;
        },
        scan: () {
          scans++;
          return census();
        },
      );
      await sync.intakeNativeRecordings();
      sync.onFrameCaptured(WalFrame(payload: [process], syncKey: FrameSyncKey([process])));
      timers[2].fire();
      await pumpEventQueue(times: 100);
      expect(scans, process + 1);
      timers[2].fire();
      await pumpEventQueue(times: 100);
      expect(scans, process + 1, reason: 'then the two-hour clock again');
      await sync.stop();
      seconds += 30 * 60;
    }
  });

  test('reclaim does not walk again when the recovery census has nothing to delete', () async {
    var scans = 0;
    final sync = await ledger(
      reclaimOff: () async => false,
      scan: () {
        scans++;
        return census();
      },
    );
    final found = await sync.recoverOrphanAudio();
    expect(found, isNotNull);
    await sync.reclaimOrphanAudio(reuseCensus: found);
    expect(scans, 1);
  });

  test('reclaim still walks and deletes when the recovery census has an old file', () async {
    const stamp = now - orphanReclaimAgeSeconds - 86400;
    final file = await audio(name(stamp));
    await file.setLastModified(DateTime.fromMillisecondsSinceEpoch(stamp * 1000));
    var scans = 0;
    final sync = await ledger(
      reclaimOff: () async => false,
      scan: () {
        scans++;
        return census();
      },
    );
    final found = await sync.recoverOrphanAudio();
    await sync.reclaimOrphanAudio(reuseCensus: found);
    expect(scans, 2, reason: 'a deletable file still gets its own census and commit fences');
    expect(await file.exists(), isFalse);
  });

  test(
    'one foreground wake runs recovery, then reclaim after recovery settles',
    () async {
      final order = <String>[];
      final reclaimed = Completer<void>();
      final sync = await ledger(
        onEvent: (_) => order.add('recovery'),
        reclaimOff: () async => false,
        onReclaim: (_) {
          order.add('reclaim');
          if (!reclaimed.isCompleted) reclaimed.complete();
        },
      );
      sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
      await reclaimed.future.timeout(const Duration(seconds: 10));
      expect(order, ['recovery', 'reclaim']);
    },
  );

  test('incomplete census and kill switch adopt nothing', () async {
    await audio(name(now));
    final events = <Map<String, Object?>>[];
    final sync = await ledger(off: () async => true, events: events);
    await sync.recoverOrphanAudio();
    expect(events.single['result'], 'kill_switch');
    expect(sync.testWals.length, 1);
    await File('${dir.path}/wals.json.corrupt-1').writeAsString('{');
    final other = await ledger(events: events);
    await other.recoverOrphanAudio();
    expect(events.last['result'], 'incomplete_census');
    expect(other.testWals.where((w) => w.status == WalStatus.miss), isEmpty);
  });

  test(
    'admission pending, headless and background never start a census',
    () async {
      var scans = 0;
      Future<RecordingOrphanCensus> scan() {
        scans++;
        return census();
      }

      final barrier = Completer<List<Wal>>();
      final pending = LocalWalSyncImpl(
        _Listener(),
        loadWals: () => barrier.future,
        orphanCensus: scan,
        orphanForeground: () => true,
        orphanRecoveryOff: () async => false,
        orphanTelemetry: (_) {},
      );
      pending.start();
      await pending.recoverOrphanAudio();
      expect(scans, 0);
      barrier.complete([]);
      await pending.walReady;
      await pending.stop();
      final headless = LocalWalSyncImpl(
        _Listener(),
        orphanCensus: scan,
        orphanTelemetry: (_) {},
      );
      await headless.loadForOnDeviceWorker();
      await headless.recoverOrphanAudio();
      expect(scans, 0);
      final background = await ledger(scan: scan, foreground: false);
      await background.recoverOrphanAudio();
      expect(scans, 0);
    },
  );

  test(
    'generation changes during census stop adoption and emit one aggregate event',
    () async {
      await audio(name(now));
      final entered = Completer<void>(), release = Completer<void>();
      final events = <Map<String, Object?>>[];
      final sync = await ledger(
        events: events,
        scan: () async {
          final result = await census();
          entered.complete();
          await release.future;
          return result;
        },
      );
      final pass = sync.recoverOrphanAudio();
      await entered.future;
      sync.clearUserData();
      release.complete();
      await pass;
      expect(sync.testWals, isEmpty);
      expect(events.single['result'], 'generation_changed');
      expect(jsonEncode(events), isNot(contains('owner-a')));
      expect(await File('${dir.path}/${name(now)}').exists(), isTrue);
    },
  );
}
