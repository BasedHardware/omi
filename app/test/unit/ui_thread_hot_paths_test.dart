// Hot paths the 2026-12-02 TestFlight profile found on the UI isolate while a capture was live:
// caches and fast paths here must never return stale results.
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/services/on_device/on_device_provenance.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/wals/capture_committed_journal.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/mobile_batch_buffer.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:omi/utils/wal_index_worker.dart';

import '../support/on_device_fakes.dart';

const _owner = 'private-owner';

Wal _claimableWal() => Wal(
      timerStart: 100,
      codec: BleAudioCodec.pcm16,
      storage: WalStorage.disk,
      status: WalStatus.miss,
      sampleRate: 16000,
      seconds: 1,
      totalFrames: 1,
      ownerUid: _owner,
      captureRoot: '11111111-2222-4333-8444-555555555555',
      sourceFrameStart: 7,
      sourceClockEpoch: 2,
      recordingSessionId: 'recording',
      device: 'phone',
      filePath: 'audio_phone_pcm16_16000_1_100.bin',
    );

ServerConversation _conversation(String id, {Map<String, dynamic>? provenance}) => ServerConversation(
      id: id,
      createdAt: DateTime.utc(2026, 12, 2),
      onDeviceProvenance: provenance,
      structured: Structured('T', 'O'),
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory directory;

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    directory = await Directory.systemTemp.createTemp('ui_thread_hot_paths');
  });
  tearDown(() => directory.delete(recursive: true));

  test('provenance follows every cached-conversation write without re-decoding per row', () async {
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      readGate: () async => true,
      readStorefrontGate: () async => true,
      manageNativeCustody: false,
    );
    addTearDown(controller.dispose);
    await controller.ensureLoaded();
    expect(controller.isActive, isTrue);

    final prefs = SharedPreferencesUtil();
    prefs.uid = 'owner';
    prefs.cachedConversations = [
      _conversation('c1', provenance: {'summary': 'phone'})
    ];
    final first = prefs.cachedConversationsRevision;
    expect(controller.provenanceFor('c1')?.summary, OnDeviceSummaryOrigin.phone);
    expect(prefs.cachedConversationsRevision, first, reason: 'a read is not a write');

    prefs.cachedConversations = [_conversation('c1')];
    expect(prefs.cachedConversationsRevision, isNot(first));
    expect(controller.provenanceFor('c1'), isNull);

    prefs.cachedConversations = [
      _conversation('c1', provenance: {'summary': 'cloud'})
    ];
    expect(controller.provenanceFor('c1')?.summary, OnDeviceSummaryOrigin.cloud);
    await prefs.recordConfirmedConversationDelete('c1');
    expect(controller.provenanceFor('c1'), isNull, reason: 'a confirmed delete hides the row at once');

    // The persisted eviction list alone (no generation bump) is also the deletion filter's input.
    prefs.uid = 'owner';
    prefs.cachedConversations = [
      _conversation('c2', provenance: {'summary': 'phone'})
    ];
    expect(controller.provenanceFor('c2')?.summary, OnDeviceSummaryOrigin.phone);
    await prefs.saveStringList('pendingConversationCacheEvictions:owner', ['c2']);
    expect(controller.provenanceFor('c2'), isNull);
  });

  test('provenance stays cached while the legacy cache migration rewrites rows on every read', () async {
    // Legacy cachedMemories has no account stamp; migrate via the compatibility loader first so the
    // owner-scoped sync getter can read it while cachedMemories remains populated.
    SharedPreferences.setMockInitialValues({
      'uid': 'owner',
      'migratedMemories': true,
      'cachedMemories': [
        jsonEncode(_conversation('c1', provenance: {'summary': 'phone'}).toJson())
      ],
    });
    await SharedPreferencesUtil.init();
    final prefs = SharedPreferencesUtil();
    await prefs.loadCachedConversations();
    final controller = OnDeviceTranscriptionController(
      model: FakeOnDeviceModel(),
      readGate: () async => true,
      readStorefrontGate: () async => true,
      manageNativeCustody: false,
    );
    addTearDown(controller.dispose);
    await controller.ensureLoaded();

    expect(controller.provenanceFor('c1')?.summary, OnDeviceSummaryOrigin.phone, reason: 'loaded at startup');
    // Ids the startup load did not cover go through the cached map; the first one builds it.
    expect(controller.provenanceFor('c2'), isNull);
    final settled = prefs.cachedConversationsRevision;
    expect(controller.provenanceFor('c2'), isNull);
    expect(controller.provenanceFor('c3'), isNull);
    expect(prefs.cachedConversationsRevision, settled,
        reason: 'later rows reuse the cache instead of re-reading (and re-migrating) the list');
  });

  test('the custody journal resolves Documents once, and retries a failed lookup', () async {
    var calls = 0;
    var fail = true;
    final journal = CaptureCommittedJournal(() async {
      calls++;
      if (fail) throw const FileSystemException('path_provider unavailable');
      return directory;
    });
    final wal = _claimableWal();
    expect(await journal.evaluate(_owner, wal), (covered: false, audited: null));
    expect(calls, 1);
    fail = false;
    expect(await journal.evaluate(_owner, wal), (covered: false, audited: null));
    expect(await journal.evaluate(_owner, wal), (covered: false, audited: null));
    expect(calls, 2, reason: 'a failure is not cached; a success is');
  });

  test('batch buffer initialization counts retained batch audio and follows deletions', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin');
    await retained.writeAsBytes(List.filled(10, 1));
    await File('${directory.path}/audio_phone_pcm16_16000_1_100.bin').writeAsBytes(List.filled(50, 1));
    await File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin.batch-journal').writeAsString('{}');
    final buffer = MobileBatchBuffer(directory: directory, maxFiles: 1, publish: (_) async {});
    final now = DateTime.now();

    final workers = offUiIsolateWorkerCompletions;
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workers + 1,
        reason: 'the first scan runs on a worker: inline it stalled the UI 1.8 s (SCA-9445)');
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now), isFalse,
        reason: 'the one retained file fills a one-file budget');

    await retained.delete();
    await buffer.initialize();
    expect(offUiIsolateWorkerCompletions, workers + 2, reason: 'a re-scan runs on a worker');
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now), isTrue,
        reason: 're-initialization sees the uploader deleted it');
    await buffer.close();
  });

  test('during a pending batch re-scan, account-change preservation still journals its frames', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin')
      ..writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(directory: directory, maxFiles: 1, publish: (_) async {});
    final now = DateTime.now();
    await buffer.initialize();
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now), isFalse, reason: 'at its one-file cap');

    // The uploader deletes the file, a re-grant starts a worker scan, and preservation appends
    // before that scan lands (the account-switch path is synchronous and cannot wait).
    retained.deleteSync();
    final rescan = buffer.initialize();
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now), isFalse,
        reason: 'an ordinary frame keeps its live/WAL path until the worker answers; no inline scan');
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now, preserveAccountChangeFrames: true), isTrue,
        reason: 'preservation does not trust the stale count during a re-scan');
    await rescan;
    buffer.seal();
    expect(buffer.append([2], uid: 'u', codec: BleAudioCodec.opus, now: now), isFalse,
        reason: 'the file just written still counts once the worker result arrives');
    await buffer.close();
  });

  test('overlapping batch re-scans apply only the newest listing', () async {
    final retained = File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin')
      ..writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(directory: directory, maxFiles: 1, publish: (_) async {});
    final now = DateTime.now();
    await buffer.initialize();

    final older = buffer.initialize();
    retained.deleteSync();
    final newer = buffer.initialize();
    await Future.wait([older, newer]);
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now), isTrue,
        reason: 'the newest scan saw the deletion; an older listing finishing last must not restore it');
    await buffer.close();
  });

  test('a failed inline re-read refuses instead of throwing out of append', () async {
    File('${directory.path}/audio_omimobilebatch_opus_16000_1_fs320_100.bin').writeAsBytesSync(List.filled(10, 1));
    final buffer = MobileBatchBuffer(directory: directory, maxFiles: 1, publish: (_) async {});
    final now = DateTime.now();
    await buffer.initialize();

    // A regular file where the directory was: the listing throws a FileSystemException.
    directory.deleteSync(recursive: true);
    File(directory.path).writeAsStringSync('not a directory');
    final rescan = buffer.initialize();
    expect(buffer.append([1], uid: 'u', codec: BleAudioCodec.opus, now: now), isFalse,
        reason: 'the caller keeps the audio on its own path');
    await expectLater(rescan, throwsA(isA<FileSystemException>()));

    File(directory.path).deleteSync();
    directory.createSync();
    await buffer.close();
  });

  test('the index worker writes exactly jsonEncode of the envelope and never backs up a corrupt main', () async {
    final path = '${directory.path}/wals.json';
    final backup = File('${directory.path}/wals_backup.json');
    final worker = await WalIndexWorker.start(path);
    addTearDown(worker.close);
    Map<String, dynamic> row(int start) => Wal(
            timerStart: start,
            codec: BleAudioCodec.opus,
            seconds: 30,
            storage: WalStorage.disk,
            filePath: 'audio_$start.bin')
        .toJson();

    await worker.apply({0: row(1), 1: row(2)}, const []);
    await worker.apply({1: row(3)}, const []);
    final written = await File(path).readAsString();
    final decoded = jsonDecode(written) as Map<String, dynamic>;
    expect(
        written,
        jsonEncode({
          'version': 1,
          'timestamp': decoded['timestamp'],
          'wals': [row(1), row(3)]
        }));
    expect((jsonDecode(await backup.readAsString())['wals'] as List).map((w) => w['timer_start']), [1, 2]);

    // Another writer corrupts the main index: the next save must not copy it over the backup.
    await File(path).writeAsString('{"version": 1, "wals": [');
    await worker.apply(const {}, const [0]);
    expect((jsonDecode(await backup.readAsString())['wals'] as List).map((w) => w['timer_start']), [1, 2],
        reason: 'the corrupt main is not copied; the last good backup stays');
    expect((jsonDecode(await File(path).readAsString())['wals'] as List).map((w) => w['timer_start']), [3]);
  });

  test('receipt retirement does not decode either index while no receipt is pending', () async {
    await Directory(LiveWalReceipt.directory(directory).path).create();
    final primary = File('${directory.path}/wals.json')..writeAsStringSync('{"wals": []}');
    final backup = File('${directory.path}/wals_backup.json')..writeAsStringSync('{"wals": []}');
    final before = offUiIsolateWorkerCompletions;
    expect(await LiveWalReceipt.retireCommitted(primary, backup), isFalse);
    expect(offUiIsolateWorkerCompletions, before);
  });

  test('receipt retirement leaves a saved cursor alone when the indexes are unusable', () async {
    final pending = Directory(LiveWalReceipt.directory(directory).path)..createSync();
    final cursor = File('${pending.path}/.retire-cursor');
    const saved = '{"version":1,"after":"audio_x_wr00000000000000000000000000000000_1.bin","wrapping":false}';
    cursor.writeAsStringSync(saved);
    final primary = File('${directory.path}/wals.json')..writeAsStringSync('{"wals": [');
    final backup = File('${directory.path}/wals_backup.json')..writeAsStringSync('{"wals": []}');
    expect(await LiveWalReceipt.retireCommitted(primary, backup), isFalse);
    expect(cursor.readAsStringSync(), saved);
  });

  test('receipt retirement leaves even a malformed cursor alone when the indexes are unusable', () async {
    final pending = Directory(LiveWalReceipt.directory(directory).path)..createSync();
    final cursor = File('${pending.path}/.retire-cursor')..writeAsStringSync('not a cursor');
    final primary = File('${directory.path}/wals.json')..writeAsStringSync('{"wals": [');
    final backup = File('${directory.path}/wals_backup.json')..writeAsStringSync('{"wals": []}');
    expect(await LiveWalReceipt.retireCommitted(primary, backup), isFalse);
    expect(cursor.readAsStringSync(), 'not a cursor');
  });
}
