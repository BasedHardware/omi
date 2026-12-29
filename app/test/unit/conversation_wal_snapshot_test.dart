import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:math';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart'
    show
        SyncJobFetch,
        SyncJobFetchOutcome,
        SyncUploadHttpException,
        deleteConversationServer,
        reloadWalUploadAttemptsForTesting,
        uploadLocalFilesV2;
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_batch.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../helpers/known_account_auth.dart';
import '../support/capture/virtual_capture_time.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
  @override
  void onWalUpdated() {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  late Directory tempDir;
  late ManualScheduler scheduler;
  late LocalWalSyncImpl sync;
  var failuresRemaining = 0;
  Completer<void>? persistBarrier;
  Completer<void>? persistStarted;
  var clockShift = Duration.zero;

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    AuthService.installLocalHarnessTokenGateway(const KnownAccountGateway('owner-a'));
    AuthService.instance.markAuthenticatedUser('owner-a');
    tempDir = await Directory.systemTemp.createTemp('conversation_wal_snapshot_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
    );
    await WalFileManager.init();
    scheduler = ManualScheduler(clock: VirtualClock(DateTime.utc(2026, 11, 22)));
    failuresRemaining = 0;
    persistBarrier = null;
    persistStarted = null;
    clockShift = Duration.zero;
    sync = LocalWalSyncImpl(
      _Listener(),
      now: () => scheduler.clock.now().add(clockShift),
      periodic: scheduler.periodic,
      freeDiskBytes: () async => 1 << 40,
      persistWals: (wals) async {
        if (failuresRemaining > 0) {
          failuresRemaining--;
          throw const FileSystemException('injected full disk');
        }
        final barrier = persistBarrier;
        if (barrier != null) {
          if (!persistStarted!.isCompleted) persistStarted!.complete();
          await barrier.future;
        }
        if (!await WalFileManager.saveWals(wals)) throw const FileSystemException('test index save failed');
      },
    );
    sync.setDeviceInfo('phone-mic', 'Phone Microphone');
    sync.setActiveRecordingSessionId('recording-1');
    sync.start();
    await sync.walReady;
  });

  tearDown(() async {
    if (persistBarrier != null && !persistBarrier!.isCompleted) persistBarrier!.complete();
    await scheduler.waitForCallbackIo();
    await sync.stop();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  int getStart() => scheduler.clock.now().millisecondsSinceEpoch ~/ 1000 - 60;

  void capture(int first, int count, {bool transportSynced = false, String? root = 'capture-root'}) {
    for (var i = first; i < first + count; i++) {
      final key = FrameSyncKey([i & 0xFF, i >> 8]);
      sync.onFrameCaptured(WalFrame(payload: [0xAA, i & 0xFF], syncKey: key), captureRoot: root);
      if (transportSynced) sync.markFrameSynced(key);
    }
  }

  Future<ConversationWalSnapshot> cut({String? recording = 'recording-1'}) async =>
      (await sync.finalizeAndSnapshotSession(sessionStartSeconds: getStart(), recordingSessionId: recording))!;

  void listen(String session, String conversation,
      {String captureId = 'recording-1', bool open = true, bool Function()? current}) {
    final event = MessageEvent.fromJson({
      'type': 'conversation_session',
      'status': open ? 'in_progress' : 'processing',
      'conversation_id': conversation,
      'recording_session_id': session,
    }) as ConversationSessionEvent;
    sync.observeListenSession(event,
        owner: 'owner-a', capture: captureId, root: 'capture-root', current: current ?? () => true);
  }

  /// Two seconds of audio unless told otherwise, with bytes of its own.
  void filler([int frames = 200]) {
    for (var i = 0; i < frames; i++) {
      sync.onFrameCaptured(WalFrame(payload: [0xBB, i], syncKey: FrameSyncKey([i, 0xFF])), captureRoot: 'capture-root');
    }
  }

  /// Closes the current file, as the seal timer does.
  Future<void> seal() async {
    await sync.finalizeCurrentSession();
    scheduler.clock.advanceTo(scheduler.clock.now().add(const Duration(seconds: 1)));
  }

  /// Cuts the card two seconds after its last file. Those two seconds are its edge while Listen has not named
  /// the next card; their file is removed so that a card keeps one file.
  Future<ConversationWalSnapshot> cutPastEdge({String? recording = 'recording-1'}) async {
    await seal();
    filler();
    final snapshot = await cut(recording: recording);
    await sync.deleteWal(sync.testWals.last);
    return snapshot;
  }

  /// The first card. [split]: Listen names the second card's pair before the first card closes, as the server does.
  Future<void> firstWindow({bool split = false, bool Function()? current}) async {
    listen('recording-1', 'first');
    capture(0, 3);
    if (split) listen('second-session', 'second', current: current);
    filler();
    await sync.stampConversationSnapshot(await cut(), 'first');
  }

  void tick([Duration by = const Duration(seconds: 1)]) => scheduler.clock.advanceTo(scheduler.clock.now().add(by));

  /// A refused file is tried again once a day.
  void nextDay() => tick(const Duration(hours: 25));

  /// Loopback peer: takes only [accepted] pairs and refuses any other pair for good.
  Future<List<({(String?, String?) pair, String body, bool taken})>> peer(Set<(String?, String?)> accepted) async {
    final posts = <({(String?, String?) pair, String body, bool taken})>[];
    final previous = HttpOverrides.current;
    HttpOverrides.global = null;
    addTearDown(() => HttpOverrides.global = previous);
    final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
    addTearDown(() => server.close(force: true));
    Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
    addTearDown(Env.clearApiBaseUrlOverrideForTesting);
    PlatformManager.initializeForLocalHarness();
    server.listen((request) async {
      final body = await latin1.decoder.bind(request).join();
      if (request.method == 'POST' && request.uri.path == '/v2/sync-local-files') {
        final query = request.uri.queryParameters;
        final pair = (query['recording_session_id'], query['conversation_id']);
        final taken = accepted.contains(pair);
        posts.add((pair: pair, body: body, taken: taken));
        request.response.statusCode = taken ? 202 : 409;
        request.response.write(taken
            ? '{"job_id":"job_${posts.length}","total_files":1,"total_segments":0,"poll_after_ms":2000,"status":"queued"}'
            : '{"code":"record_capture_conflict","detail":"Retain local audio","retryable":false}');
      } else if (request.uri.path == '/v2/sync-capture-manifest') {
        request.response.write('{"manifest":"synthetic"}');
      } else {
        request.response.statusCode = 204;
      }
      await request.response.close();
    });
    return posts;
  }

  /// Only durable rows survive: the live session, the index cache and in-memory markers are gone.
  Future<void> reopen(
      {String? recording, Future<SyncJobFetch> Function(String)? jobStatus, bool Function()? dispatchHeld}) async {
    await sync.stop();
    await WalFileManager.resetIndexStoreForTesting();
    await SharedPreferencesUtil.init();
    reloadWalUploadAttemptsForTesting();
    scheduler = ManualScheduler(clock: scheduler.clock);
    sync = LocalWalSyncImpl(
      _Listener(),
      now: scheduler.clock.now,
      periodic: scheduler.periodic,
      freeDiskBytes: () async => 1 << 40,
      jobStatusFetcher: jobStatus,
      uploadGate: SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        uploader: uploadLocalFilesV2,
        fairUseStatusLoader: () async => {'stage': 'none'},
        recordingWaits: RecordingWaitDeferrals(scheduler.clock.now, persist: true),
        dispatchHeld: dispatchHeld,
      ),
    );
    sync.setDeviceInfo('phone-mic', 'Phone Microphone');
    if (recording != null) sync.setActiveRecordingSessionId(recording);
    sync.start();
    await sync.walReady;
  }

  Future<void> sendAll({required bool manual}) async {
    if (!manual) {
      await sync.syncAll();
      return;
    }
    for (final wal in sync.testWals.where((w) => w.status == WalStatus.miss).toList()) {
      try {
        await sync.syncWal(wal: wal);
      } on SyncUploadHttpException catch (e) {
        expect(e.statusCode, 409);
      }
    }
  }

  Future<File> fileOf(Wal wal) async => File((await Wal.getFilePath(wal.filePath))!);
  Future<String> audioOf(Wal wal) async => latin1.decode(await (await fileOf(wal)).readAsBytes());

  const s1c1 = ('recording-1', 'first');
  const s1c2 = ('recording-1', 'second');
  const s2c2 = ('second-session', 'second');
  const s1c3 = ('recording-1', 'third');
  const s3c3 = ('third-session', 'third');
  List<(String?, String?)> pairs() => [for (final w in sync.testWals) (w.uploadSessionId, w.conversationId)];

  /// Two cards with one file each: two ordinary recordings, or one recording that became two cards.
  /// [named]: Listen named the second card's own pair.
  Future<void> twoCards({required bool split, bool named = false}) async {
    final next = split ? 'recording-1' : 'second-session';
    await firstWindow(split: named);
    tick();
    sync.setActiveRecordingSessionId(next);
    capture(3, 4);
    await sync.stampConversationSnapshot(await cutPastEdge(recording: next), 'second');
  }

  /// A deletion the server confirmed. It leaves the cache and takes its marker with it.
  Future<void> deleteCard(String id, {DeletedConversationTime? time}) async {
    final prefs = SharedPreferencesUtil();
    await prefs.recordConfirmedConversationDelete(id, time: time);
    expect(await prefs.evictCachedConversation(id), isTrue);
    await SharedPreferencesUtil.init();
    expect(prefs.isConversationDeleteConfirmed(id), isFalse);
  }

  for (final (kind, split, named) in [
    ('ordinary', false, false),
    ('split', true, false),
    ('split and paired', true, true),
  ]) {
    for (final manual in [false, true]) {
      test(
          'a deleted card is never sent after its cache is evicted and the app restarts: '
          '$kind recording, ${manual ? 'manual' : 'automatic'} upload', () async {
        await twoCards(split: split, named: named);
        expect(sync.testWals.last.uploadSessionId, split && !named ? 'recording-1' : 'second-session');
        final audio = await audioOf(sync.testWals.last);
        await deleteCard('second');
        await reopen();
        final posts = await peer({s1c1, s1c2, s2c2});
        await sendAll(manual: manual);
        expect(posts.map((p) => p.pair), [s1c1]);
        expect(sync.testWals.first.status, WalStatus.uploaded);

        // Naming the row does not send it either, now or after another restart.
        for (var pass = 0; pass < 2; pass++) {
          final row = sync.testWals.last;
          await sync.syncWal(wal: row);
          await sync.syncAll();
          expect((row.conversationId, row.status, row.jobId), ('second', WalStatus.synced, null));
          expect(await audioOf(row), audio);
          tick(const Duration(days: 1));
          await reopen();
        }
        expect(posts, hasLength(1));

        // Offline Sync still lists the recording, and removing it there removes the file.
        final row = sync.testWals.last;
        expect((walListedSynced(row), walDisplaySynced(row)), (true, true));
        final file = await fileOf(row);
        await sync.deleteWal(row);
        expect(await file.exists(), isFalse);
        await reopen();
        expect(sync.testWals.single.conversationId, 'first');
      });
    }
  }

  for (final named in [false, true]) {
    test('a deleted card stays unsent when its accepted job later disappears: ${named ? 'paired' : 'ordinary'}',
        () async {
      await twoCards(split: named, named: named);
      await reopen();
      final posts = await peer({s1c1, s2c2});
      await sync.syncAll();
      expect(posts, hasLength(2));
      final row = sync.testWals.last;
      final audio = await audioOf(row);
      await deleteCard('second');
      expect(row.status, WalStatus.uploaded);
      expect(row.jobId, isNotNull);
      await reopen(jobStatus: (_) async => const SyncJobFetch(SyncJobFetchOutcome.notFound));
      for (var read = 0; read < 2; read++) {
        await sync.reconcileUploadedWals();
        tick(const Duration(minutes: 6));
      }
      expect(sync.testWals.map((w) => (w.status, w.jobId)), everyElement((WalStatus.miss, null)));
      posts.clear();
      await sendAll(manual: true);
      await sync.syncAll();
      expect(posts.map((p) => p.pair), [s1c1]);
      final kept = sync.testWals.last;
      expect((kept.conversationId, kept.status), ('second', WalStatus.synced));
      expect(await audioOf(kept), audio);
    });
  }

  test('the deletion marker stays until the mark on the recording is on disk', () async {
    await twoCards(split: false);
    final prefs = SharedPreferencesUtil();
    await prefs.recordConfirmedConversationDelete('second');
    failuresRemaining = 1;
    await prefs.evictCachedConversation('second');
    await SharedPreferencesUtil.init();
    expect(prefs.isConversationDeleteConfirmed('second'), isTrue);
    await prefs.evictCachedConversation('second');
    expect(prefs.isConversationDeleteConfirmed('second'), isFalse);
    final rows = await WalFileManager.loadIndexedWals();
    expect(rows.map(isAutoUploadEligible), [true, false]);
  });

  for (final named in [false, true]) {
    test('a card deleted before its last file is linked never sends that file: ${named ? 'paired' : 'ordinary'}',
        () async {
      await firstWindow(split: named);
      tick();
      capture(3, 4);
      final snapshot = await cutPastEdge();
      await SharedPreferencesUtil().recordConfirmedConversationDelete('second');
      await SharedPreferencesUtil().evictCachedConversation('second');
      await sync.stampConversationSnapshot(snapshot, 'second');
      await SharedPreferencesUtil().evictCachedConversation('second');
      await reopen();
      final posts = await peer({s1c1, s1c2, s2c2});
      await sendAll(manual: true);
      await sync.syncAll();
      expect(posts.map((p) => p.pair), [s1c1]);
    });
  }

  test('the mark belongs to the account that deleted the card', () async {
    await twoCards(split: false);
    final prefs = SharedPreferencesUtil();
    prefs.uid = 'owner-b';
    await deleteCard('second');
    prefs.uid = 'owner-a';
    expect((await WalFileManager.loadIndexedWals()).map(isAutoUploadEligible), [true, true]);

    await deleteCard('second');
    prefs.uid = 'owner-b';
    await reopen();
    final posts = await peer({s1c1, s2c2});
    await sync.syncAll();
    expect(posts, isEmpty);
    prefs.uid = 'owner-a';
    await reopen();
    await sync.syncAll();
    expect(posts.map((p) => p.pair), [s1c1]);
  });

  // Such rows are admitted for the signed-in account, so its deletions must fence them too.
  for (final owner in [null, 'legacy']) {
    for (final restart in [false, true]) {
      for (final manual in [false, true]) {
        test('a deleted card with owner $owner is never sent, restart $restart, manual $manual', () async {
          await twoCards(split: false);
          await reopen();
          final row = sync.testWals.last..ownerUid = owner;
          final audio = await audioOf(row);
          if (restart) {
            await deleteCard('second');
            await reopen();
          } else {
            await SharedPreferencesUtil().recordConfirmedConversationDelete('second');
          }
          final posts = await peer({s1c1, s2c2});
          await sendAll(manual: manual);
          await sendAll(manual: !manual);
          expect(posts.map((p) => p.pair), [s1c1]);
          final kept = sync.testWals.last;
          expect((kept.ownerUid, kept.conversationId, kept.status), (owner, 'second', WalStatus.synced));
          expect(await audioOf(kept), audio);
        });
      }
    }
  }

  test('a card without an owner belongs to the account whose sign-out is still pending', () async {
    await twoCards(split: false);
    final row = sync.testWals.last..ownerUid = null;
    final prefs = SharedPreferencesUtil();
    await prefs.saveString(WalFileManager.ownerStampPendingKey, 'owner-b');
    await deleteCard('second');
    expect(row.status, WalStatus.miss);
    await prefs.remove(WalFileManager.ownerStampPendingKey);
    expect(isAutoUploadEligible(row), isTrue);
    await deleteCard('second');
    expect(row.status, WalStatus.synced);
  });

  test('the mark adds no stored field', () async {
    await twoCards(split: false);
    final before = (await WalFileManager.loadIndexedWals()).map((w) => w.toJson()).toList();
    await deleteCard('second');
    final after = (await WalFileManager.loadIndexedWals()).map((w) => w.toJson()).toList();
    expect(jsonEncode(after.first), jsonEncode(before.first));
    final changed = {
      for (final key in {...before.last.keys, ...after.last.keys})
        if (jsonEncode(before.last[key]) != jsonEncode(after.last[key])) key: after.last[key],
    };
    expect(changed.keys, unorderedEquals(['status', 'synced_at', 'on_device_upload_failure']));
    expect((changed['status'], changed['on_device_upload_failure']), ('synced', 'conversation_deleted_unsent'));
  });

  test('split preserves source, stores a rollback-readable pair and freezes each cut before awaits', () async {
    await firstWindow(split: true);
    final first = sync.testWals.single;
    final firstBytes = jsonEncode(first.toJson());
    expect(first.uploadSessionId, 'recording-1');
    expect(first.toJson(), isNot(contains('source_recording_session_id')));
    capture(3, 2);
    listen('second-session', 'second');
    capture(5, 2);
    final snapshot = await cutPastEdge();
    final second = sync.testWals.last;
    final audio = File((await Wal.getFilePath(second.filePath))!);
    final bytes = await audio.readAsBytes();
    capture(7, 2);
    await sync.stampConversationSnapshot(snapshot, 'second');
    expect(jsonEncode(first.toJson()), firstBytes);
    expect(await audio.readAsBytes(), bytes);
    expect(second.awaitingSplitSave, isFalse);
    final saved = (await WalFileManager.loadIndexedWals()).last;
    expect((saved.recordingSessionId, saved.uploadSessionId, saved.conversationId),
        ('recording-1', 'second-session', 'second'));
    expect((saved.sourceFrameStart, saved.totalFrames), (203, 4));
    final legacy = saved.toJson()..remove('source_recording_session_id');
    expect((legacy['recording_session_id'], legacy['conversation_id']), ('second-session', 'second'));
    final replay = Wal.fromJson(legacy);
    expect((replay.uploadSessionId, replay.conversationId), ('second-session', 'second'));
    expect(recordingGroupKey(saved), recordingGroupKey(replay));
    final stale = Wal.fromJson({...legacy, 'recording_session_id': 'recording-1'});
    expect(recordingGroupKey(saved), isNot(recordingGroupKey(stale)));
    final before = jsonEncode(stale.toJson());
    stale.bindSplitUpload('second', 'second-session');
    expect(jsonEncode(stale.toJson()), before);
  });

  Future<void> splitCapture() async {
    await firstWindow(split: true);
    tick();
    capture(3, 4);
  }

  test('switching accounts between the Listen event and the queued stamp cannot persist the pair', () async {
    await splitCapture();
    final snapshot = await cutPastEdge();
    final barrier = Completer<void>();
    final queued = sync.testQueueWalIo(barrier.future);
    final pending = sync.stampConversationSnapshot(snapshot, 'second');
    SharedPreferencesUtil().uid = 'owner-b';
    barrier.complete();
    await queued;
    await pending;
    SharedPreferencesUtil().uid = 'owner-a';
    final saved = (await WalFileManager.loadIndexedWals()).last;
    expect(saved.conversationId, isNull);
    expect(saved.uploadSessionId, 'recording-1');
    expect(saved.toJson().containsKey('source_recording_session_id'), isFalse);
  });

  test('a recording removed before the split cannot reappear under the next pair', () async {
    await firstWindow(split: true);
    final old = sync.testWals.single;
    final path = (await Wal.getFilePath(old.filePath))!;
    await sync.deleteWal(old);
    expect(await File(path).exists(), isFalse);
    capture(3, 4);
    await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
    final restored = (await WalFileManager.loadWals()).single;
    expect(restored.filePath, isNot(old.filePath));
    expect((restored.uploadSessionId, restored.conversationId), ('second-session', 'second'));
    expect(await File(path).exists(), isFalse);
  });

  // Both fixtures send S1+C1 and S2+C2. Only the second part's source capture differs.
  for (final split in [false, true]) {
    for (final deletion in [
      'none',
      'before',
      'during',
      'lost reply',
      'after restart',
      'recovered job',
      'restart after lost reply',
      'file before',
      'file during',
      'file lost reply',
      'file after restart',
    ]) {
      test('${split ? "split" : "ordinary"} capture, restart before upload, deletion: $deletion', () async {
        await firstWindow(split: split);
        tick();
        final source = split ? 'recording-1' : 'second-session';
        if (!split) sync.setActiveRecordingSessionId(source);
        listen('second-session', 'second', captureId: source);
        capture(3, 4);
        await sync.stampConversationSnapshot(await cutPastEdge(recording: source), 'second');
        final files = sync.testWals.toList();
        expect(files, hasLength(2));
        expect(files.every((w) => w.jobId == null && w.status == WalStatus.miss), isTrue);
        final audio = [
          for (final w in files) latin1.decode(await File((await Wal.getFilePath(w.filePath))!).readAsBytes()),
        ];
        expect(audio.first, isNotEmpty);
        expect(audio.last, isNotEmpty);
        expect(audio.first, isNot(audio.last));

        // Forget the live session and the index cache. Only durable rows survive this restart.
        await sync.stop();
        await WalFileManager.resetIndexStoreForTesting();
        scheduler = ManualScheduler(clock: scheduler.clock);
        reloadWalUploadAttemptsForTesting();
        final target = File((await Wal.getFilePath(files.last.filePath))!);
        final neighbor = File((await Wal.getFilePath(files.first.filePath))!);
        final previous = HttpOverrides.current;
        HttpOverrides.global = null;
        addTearDown(() => HttpOverrides.global = previous);
        final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
        addTearDown(() => server.close(force: true));
        Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
        addTearDown(Env.clearApiBaseUrlOverrideForTesting);
        PlatformManager.initializeForLocalHarness();
        const pairs = [('recording-1', 'first'), ('second-session', 'second')];
        final attempts = <(String?, String?)>[];
        final deletes = <String>[];
        final lookups = <String>[];
        String job(int index) =>
            '{"job_id":"bp_part_$index","total_files":1,"total_segments":0,"poll_after_ms":2000,"status":"queued"}';
        final posted = Completer<void>();
        final release = Completer<void>();
        addTearDown(() {
          if (!release.isCompleted) release.complete();
        });
        server.listen((request) async {
          final body = await latin1.decoder.bind(request).join();
          if (request.method == 'DELETE') {
            deletes.add(request.uri.toString());
            if (request.uri.path.startsWith('/v2/sync-local-files/')) {
              request.response.write('{"outcome":"cancelled","erasure":"complete"}');
            } else {
              request.response.statusCode = 204;
            }
            await request.response.close();
            return;
          }
          if (request.method == 'PUT' && request.uri.path == '/v2/sync-local-files') {
            final claim = jsonDecode(body) as Map<String, dynamic>;
            lookups.add(claim['conversation_id'] as String);
            request.response.headers.set('X-Omi-Wal-Receipt', 'found');
            request.response.write(job(1));
            await request.response.close();
            return;
          }
          if (request.method == 'POST' && request.uri.path == '/v2/sync-capture-manifest') {
            request.response.write('{"manifest":"synthetic"}');
            await request.response.close();
            return;
          }
          final query = request.uri.queryParameters;
          final pair = (query['recording_session_id'], query['conversation_id']);
          attempts.add(pair);
          final index = pairs.indexWhere((p) => p == pair);
          if (request.method != 'POST' ||
              request.uri.path != '/v2/sync-local-files' ||
              index < 0 ||
              !body.contains(audio[index]) ||
              body.contains(audio[1 - index])) {
            request.response.statusCode = 409;
            request.response.write('{"detail":"session_mismatch"}');
          } else {
            if (index == 1 && deletion.endsWith('during')) {
              posted.complete();
              await release.future;
            }
            if (index == 1 && (deletion.endsWith('lost reply') || deletion == 'recovered job')) {
              // Bytes reached the peer, but the phone never received the job id.
              final socket = await request.response.detachSocket(writeHeaders: false);
              socket.destroy();
              return;
            }
            request.response.statusCode = 202;
            request.response.write(job(index));
          }
          await request.response.close();
        });
        Future<Wal> boot() async {
          sync = LocalWalSyncImpl(
            _Listener(),
            now: scheduler.clock.now,
            periodic: scheduler.periodic,
            freeDiskBytes: () async => 1 << 40,
            uploadGate: SyncUploadGate(
              limiter: SyncRateLimiter.instance,
              uploader: uploadLocalFilesV2,
              fairUseStatusLoader: () async => {'stage': 'none'},
            ),
          )..start();
          await sync.walReady;
          expect(sync.testWals, hasLength(2));
          final row = sync.testWals.singleWhere((w) => w.conversationId == 'second');
          expect((row.recordingSessionId, row.uploadSessionId), (source, 'second-session'));
          return row;
        }

        var second = await boot();
        final local = deletion.startsWith('file ');
        Future<void> remove() async {
          if (local) {
            await sync.deleteWal(second);
            return;
          }
          final id = second.conversationId!;
          expect(await deleteConversationServer(id), isTrue);
          await SharedPreferencesUtil().recordConfirmedConversationDelete(id);
          expect(await SharedPreferencesUtil().evictCachedConversation(id), isTrue);
        }

        if (deletion.endsWith('before')) await remove();
        final drain = sync.syncAll();
        if (deletion.endsWith('during')) {
          await posted.future.timeout(const Duration(seconds: 5));
          await remove();
          release.complete();
        }
        await drain;
        if (deletion.endsWith('lost reply')) {
          expect(second.jobId, isNull);
          await remove();
        }
        final reopen = deletion == 'restart after lost reply';
        if (reopen || deletion.endsWith('after restart')) {
          await sync.stop();
          await WalFileManager.resetIndexStoreForTesting();
          await SharedPreferencesUtil.init();
          scheduler = ManualScheduler(clock: scheduler.clock);
          reloadWalUploadAttemptsForTesting();
          second = await boot();
          if (reopen) {
            // The cache marker is gone. The mark on the row keeps the file from being sent or asked about.
            expect(SharedPreferencesUtil().isConversationDeleteConfirmed('second'), isFalse);
            expect(second.jobId, isNull);
          } else {
            expect(second.jobId, 'bp_part_1');
            await remove();
          }
        }
        if (deletion == 'recovered job') {
          expect(second.jobId, isNull);
          await sync.syncWal(wal: second);
          expect(second.jobId, 'bp_part_1');
          await sync.deleteWal(second);
        }
        final cancel = deletion == 'recovered job' || deletion == 'file after restart';
        final card = !local && !cancel && deletion != 'none';
        if (card) {
          expect(SharedPreferencesUtil().isConversationDeleteConfirmed('first'), isFalse);
          expect(isAutoUploadEligible(second), isFalse);
          await sync.syncWal(wal: second);
          await sync.syncAll();
        }
        expect(lookups, deletion == 'recovered job' ? ['second'] : isEmpty);
        expect(deletes, [
          if (card) '/v1/conversations/second?cascade=true',
          if (cancel) '/v2/sync-local-files/bp_part_1',
        ]);
        expect((await SharedPreferences.getInstance()).getStringList(walServerCancelTombstonesKey) ?? [], isEmpty);
        expect(attempts, unorderedEquals([pairs.first, if (!deletion.endsWith('before')) pairs.last]));
        final first = sync.testWals.singleWhere((w) => w.conversationId == 'first');
        expect((first.status, first.jobId), (WalStatus.uploaded, 'bp_part_0'));
        expect(latin1.decode(await neighbor.readAsBytes()), audio.first);
        final kept = !cancel && (!local || deletion == 'file during');
        expect(await target.exists(), kept);
        expect(sync.testWals.contains(second), kept);
        if (kept) {
          expect(latin1.decode(await target.readAsBytes()), audio.last);
          if (deletion == 'before' || deletion.endsWith('lost reply')) {
            expect((second.status, second.jobId), (WalStatus.synced, null));
          } else {
            expect((second.status, second.jobId), (WalStatus.uploaded, 'bp_part_1'));
          }
        }
      });
    }
  }

  for (final manual in [false, true]) {
    final path = manual ? 'manual' : 'automatic';
    test('a row reloaded before the split keeps its link to the next card: $path upload', () async {
      await firstWindow();
      tick();
      capture(3, 4);
      await sync.finalizeCurrentSession();
      await reopen(recording: 'recording-1');
      expect(sync.testWals.last.conversationId, isNull);
      tick();
      listen('second-session', 'second');
      filler();
      await seal();
      capture(7, 4);
      await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
      // The stored high-water mark places the event, so the two seconds after it are the edge of the card.
      expect(pairs(), [s1c1, s1c2, s1c2, s2c2]);
      await sync.deleteWal(sync.testWals[2]);
      final rows = sync.testWals.toList();
      final audio = [for (final w in rows) await audioOf(w)];

      await reopen();
      final posts = await peer({s1c1, s2c2});
      await sendAll(manual: manual);
      expect(posts.map((p) => p.pair), unorderedEquals([s1c1, s1c2, s2c2]));
      for (final (i, pair) in [s1c1, s1c2, s2c2].indexed) {
        final body = posts.singleWhere((p) => p.pair == pair).body;
        expect([for (final a in audio) body.contains(a)], [for (var j = 0; j < 3; j++) j == i]);
      }
      // A refused file stays on the phone and is never given the other session afterwards.
      for (var pass = 0; pass < 2; pass++) {
        final refused = sync.testWals.singleWhere((w) => w.jobId == null);
        expect((refused.uploadSessionId, refused.conversationId, refused.status),
            ('recording-1', 'second', WalStatus.miss));
        expect(await audioOf(refused), audio[1]);
        nextDay();
        await reopen();
        posts.clear();
        await sendAll(manual: manual);
        expect(posts.map((p) => p.pair), [s1c2]);
      }
    });
  }

  test('a file refused before the split is never given the next session', () async {
    await firstWindow();
    await reopen(recording: 'recording-1');
    final posts = await peer({s1c1});
    tick();
    capture(3, 4);
    await sync.finalizeCurrentSession();
    await sync.syncAll();
    expect(posts.map((p) => p.pair), unorderedEquals([s1c1, ('recording-1', null)]));
    final audio = await audioOf(sync.testWals.last);
    listen('second-session', 'second');
    await sync.stampConversationSnapshot(await cut(), 'second');
    for (final restart in [false, true]) {
      nextDay();
      if (restart) await reopen();
      posts.clear();
      await sync.syncAll();
      expect(posts.map((p) => p.pair), [s1c2]);
      expect(await audioOf(sync.testWals.last), audio);
    }
  });

  test('the next session event before the previous close leaves each card its own pair', () async {
    await firstWindow(split: true);
    tick();
    capture(3, 3);
    await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
    expect([for (final w in sync.testWals) (w.uploadSessionId, w.conversationId)], [s1c1, s2c2]);
    expect(sync.testWals.every(isAutoUploadEligible), isTrue);
  });

  test('a reconnect that repeats the pair keeps the files sealed before it', () async {
    var connected = true;
    await firstWindow(split: true, current: () => connected);
    tick();
    capture(3, 4);
    connected = false;
    capture(7, 4);
    listen('second-session', 'second');
    capture(11, 4);
    await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
    expect((sync.testWals.last.uploadSessionId, sync.testWals.last.conversationId), s2c2);
  });

  for (final removed in ['file', 'first card', 'second card', 'both cards', 'recording', 'account']) {
    test('removed before upload, never sent after the cache is evicted and the app restarts: $removed', () async {
      await splitCapture();
      await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
      final rows = sync.testWals.toList();
      expect([for (final w in rows) (w.uploadSessionId, w.conversationId)], [s1c1, s2c2]);
      switch (removed) {
        case 'file':
          await sync.deleteWal(rows.last);
        case 'recording':
          expect(await sync.discardRecording('recording-1'), 2);
        case 'account':
          TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
              const MethodChannel('plugins.flutter.io/path_provider'), (_) async => tempDir.path);
          expect(await sync.purgeAccountWals('owner-a'), 2);
        default:
          for (final card in [if (removed != 'second card') 'first', if (removed != 'first card') 'second']) {
            await SharedPreferencesUtil().recordConfirmedConversationDelete(card);
            expect(await SharedPreferencesUtil().evictCachedConversation(card), isTrue);
          }
      }
      await reopen();
      final posts = await peer({s1c1, s2c2});
      for (final manual in [false, true]) {
        await sendAll(manual: manual);
      }
      expect(posts.map((p) => p.pair), [
        if (removed == 'file' || removed == 'second card') s1c1,
        if (removed == 'first card') s2c2,
      ]);
    });
  }

  // Two hours through the real seal timers with three splits. Each split lists when the previous card
  // closes and when Listen names the next one (null: never), in tenths of a second. [expected] counts
  // the files of the first card, those sent with their own later pair, and those left on the old path.
  for (final (name, cards, expected) in [
    ('event 0.2 s after close', [(18673, 18675), (37604, 37606), (56009, 56011)], (187, 528, 8)),
    ('event 3 s before close', [(18673, 18643), (37604, 37574), (56009, 55979)], (187, 531, 5)),
    ('event 90 s late, then never', [(18673, 18675), (37604, 38504), (56009, null)], (187, 370, 166)),
  ]) {
    test('two hours, three splits: $name', () async {
      const names = ['first', 'second', 'third', 'fourth'];
      const sessions = ['recording-1', 'second-session', 'third-session', 'fourth-session'];
      const tenths = 72000, perTenth = 10;
      final stops = {
        for (var t = 10; t <= tenths; t += 10) t,
        for (final (close, event) in cards) ...[close, if (event != null) event],
      }.toList()
        ..sort();
      var card = 0, from = 0;
      listen(sessions[0], names[0]);
      for (final to in stops) {
        for (var i = from * perTenth; i < to * perTenth; i++) {
          final bytes = [i & 0xFF, i >> 8 & 0xFF, i >> 16];
          sync.onFrameCaptured(WalFrame(payload: bytes, syncKey: FrameSyncKey(bytes)), captureRoot: 'capture-root');
        }
        scheduler.elapse(Duration(milliseconds: (to - from) * 100));
        if (scheduler.hasInFlightIo) await scheduler.waitForCallbackIo();
        for (final (i, (close, event)) in cards.indexed) {
          if (event == to) listen(sessions[i + 1], names[i + 1]);
          if (close == to) await sync.stampConversationSnapshot(await cut(), names[card++]);
        }
        from = to;
      }
      await sync.stampConversationSnapshot(await cut(), names[card]);

      List<int> framesIn(List<int> bytes) => [
            for (var i = 0; i < bytes.length; i += 7) bytes[i + 4] | bytes[i + 5] << 8 | bytes[i + 6] << 16,
          ];
      await reopen();
      final rows = sync.testWals.toList();
      final files = {
        for (final w in rows) w: await File((await Wal.getFilePath(w.filePath))!).readAsBytes(),
      };
      expect(files.values.expand(framesIn).toList()..sort(), [for (var i = 0; i < tenths * perTenth; i++) i],
          reason: 'every frame saved exactly once');

      final posts = await peer({for (var i = 0; i < 4; i++) (sessions[i], names[i])});
      // Two pieces that start in the same second share a row id, so the second one goes in the next pass.
      await sync.syncAll();
      await sync.syncAll();
      final sent = <Wal>[];
      for (final post in posts) {
        for (final w in rows.where((w) => post.body.contains(w.filePath!.split('/').last))) {
          expect(post.pair, (w.uploadSessionId, w.conversationId));
          expect(post.body.contains(latin1.decode(files[w]!)), isTrue);
          if (post.taken) sent.add(w);
        }
      }
      final waiting = rows.where((w) => w.jobId == null).toList();
      expect(sent.toSet().length, sent.length, reason: 'no file accepted twice');
      expect({...waiting, ...sent}, rows.toSet());
      for (final w in rows) {
        expect(await File((await Wal.getFilePath(w.filePath))!).readAsBytes(), files[w]);
      }
      int count(bool Function(Wal) test) => rows.where(test).length;
      final first = count((w) => w.conversationId == 'first');
      final paired = count((w) => w.uploadSessionId != 'recording-1');
      final old = count((w) => w.uploadSessionId == 'recording-1' && w.conversationId != 'first');
      expect((first, paired, old), expected);
      expect(waiting, hasLength(old));
    }, timeout: const Timeout(Duration(minutes: 2)));
  }

  test('a close for another card cannot inherit the only observed session', () async {
    listen('recording-1', 'first');
    capture(0, 2);
    await sync.stampConversationSnapshot(await cut(), 'second');
    final row = (await WalFileManager.loadIndexedWals()).single;
    expect((row.uploadSessionId, row.conversationId), s1c2);
  });

  test('a new session contradicting the previous card is not a split proof', () async {
    await firstWindow();
    listen('second-session', 'first');
    capture(3, 2);
    await sync.stampConversationSnapshot(await cut(), 'first');
    expect((sync.testWals.last.uploadSessionId, sync.testWals.last.conversationId), s1c1);
  });

  for (final (scenario, expected) in [
    ('the connection named both cards', [s1c1, s1c2, s2c2, s2c2]),
    ('a reconnect came first', [s1c1, s1c2, s1c2, s2c2]),
    ('the earlier card closed under another id', [('recording-1', 'other'), s1c2, s1c2, s1c2]),
    ('the earlier card never closed', [s1c2, s1c2, s1c2, s1c2]),
  ]) {
    test('files before a late event get its pair only from a known start of the card: $scenario', () async {
      var connected = true;
      listen('recording-1', 'first', current: () => connected);
      capture(0, 3);
      if (scenario == 'the earlier card never closed') {
        await seal();
      } else {
        await sync.stampConversationSnapshot(await cut(), expected.first.$2);
        tick();
      }
      filler();
      await seal();
      capture(3, 4);
      await seal();
      if (scenario == 'a reconnect came first') connected = false;
      listen('second-session', 'second');
      if (scenario == 'a reconnect came first') {
        filler();
        await seal();
        await sync.deleteWal(sync.testWals.last);
      }
      capture(7, 4);
      await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
      expect(pairs(), expected);
    });
  }

  // The server usually closes a card before it names the next one, so the start of that one can already
  // be in the last file.
  for (final tail in [0, 200, 500, 5900]) {
    for (final named in [false, true]) {
      test('the last file before the cut, $tail frames of it of the next card, named after the cut: $named', () async {
        await firstWindow(split: true);
        tick();
        capture(3, 4);
        await seal();
        filler();
        await seal();
        capture(7, 4);
        filler(tail);
        final snapshot = await cut();
        final waiting = sync.stampConversationSnapshot(snapshot, 'second');
        if (named) listen('third-session', 'third');
        await waiting;
        expect(pairs(), [s1c1, s2c2, tail < 196 ? s1c2 : s2c2, s1c2]);
        if (!named) listen('third-session', 'third');
        expect(pairs().last, s1c2);
      });
    }
  }

  for (final (frames, expected) in [(199, s1c2), (200, s2c2)]) {
    test('a file $frames frames before the cut of a card without a named next one', () async {
      await firstWindow(split: true);
      tick();
      capture(3, 4);
      await seal();
      filler(frames);
      await sync.stampConversationSnapshot(await cut(), 'second');
      expect(pairs(), [s1c1, expected, s1c2]);
    });
  }

  for (final (before, after, expected) in [(199, 200, s1c2), (200, 199, s1c2), (200, 200, s2c2)]) {
    test('a file $before frames after its card starts and $after before the next one', () async {
      listen('recording-1', 'first');
      capture(0, 3);
      listen('second-session', 'second');
      filler(before);
      await sync.stampConversationSnapshot(await cut(), 'first');
      tick();
      capture(3, 4);
      await seal();
      filler(after);
      listen('third-session', 'third');
      capture(7, 1);
      await sync.stampConversationSnapshot(await cut(), 'second');
      expect(pairs(), [s1c1, expected, s1c2]);
    });
  }

  test('two splits whose events arrive in the wrong order leave both cards on the capture session', () async {
    listen('recording-1', 'first');
    capture(0, 3);
    listen('third-session', 'third');
    filler();
    listen('second-session', 'second');
    filler();
    await sync.stampConversationSnapshot(await cut(), 'first');
    for (final (card, next) in [('second', null), ('third', 'fourth'), ('fourth', null)]) {
      tick();
      capture(3, 4);
      await seal();
      filler();
      if (next != null) listen('$next-session', next);
      filler();
      await sync.stampConversationSnapshot(await cut(), card);
    }
    expect(pairs(), [
      s1c1,
      s1c2,
      s1c2,
      s1c3,
      s1c3,
      ('fourth-session', 'fourth'),
      ('recording-1', 'fourth'),
    ]);
  });

  test('a card without speech that Listen drops unannounced costs only the card after it', () async {
    await firstWindow(split: true);
    filler();
    for (final (card, next) in [('third', 'fourth'), ('fourth', null)]) {
      if (card == 'third') listen('third-session', 'third');
      filler();
      await seal();
      capture(3, 4);
      if (next != null) listen('$next-session', next);
      filler();
      await sync.stampConversationSnapshot(await cut(), card);
      tick();
    }
    expect(pairs(), [s1c1, s1c3, s1c3, ('fourth-session', 'fourth'), ('recording-1', 'fourth')]);
  });

  for (final named in [false, true]) {
    test('a next card named across a reconnect has an unknown start: ${named ? 'named' : 'not named'}', () async {
      var connected = true;
      await firstWindow(split: true, current: () => connected);
      tick();
      capture(3, 4);
      final snapshot = await cutPastEdge();
      connected = false;
      filler();
      if (named) listen('third-session', 'third');
      await sync.stampConversationSnapshot(snapshot, 'second');
      expect(pairs(), [s1c1, named ? s1c2 : s2c2]);
    });
  }

  for (final seconds in [-3, 0, 3]) {
    test('the phone clock moving by $seconds s changes no pair and loses no audio', () async {
      listen('recording-1', 'first');
      capture(0, 3);
      clockShift += Duration(seconds: seconds);
      listen('second-session', 'second');
      filler();
      await sync.stampConversationSnapshot(await cut(), 'first');
      tick();
      capture(3, 4);
      await seal();
      clockShift += Duration(seconds: seconds);
      filler();
      await seal();
      listen('third-session', 'third');
      filler();
      await sync.stampConversationSnapshot(await cut(), 'second');
      expect(pairs(), [s1c1, s2c2, s1c2, s1c2]);
      clockShift += Duration(seconds: seconds);
      tick();
      capture(7, 4);
      await sync.stampConversationSnapshot(await cutPastEdge(), 'third');
      expect(pairs().last, s3c3);
      final stored = await WalFileManager.loadIndexedWals();
      expect(stored.map((w) => w.totalFrames).toList()..sort(), [4, 4, 200, 200, 203]);
      expect(await Future.wait(stored.map(audioOf)), everyElement(isNotEmpty));
    });
  }

  test('a file from another device never gets the pair named for this one', () async {
    await firstWindow(split: true);
    tick();
    sync.setDeviceInfo('another-device', 'Omi');
    capture(3, 4);
    await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
    expect(pairs(), [s1c1, s1c2]);
  });

  test('a late event does not change a file already offered for upload', () async {
    listen('recording-1', 'first');
    capture(0, 3);
    await sync.stampConversationSnapshot(await cut(), 'first');
    tick();
    filler();
    await seal();
    capture(3, 4);
    await seal();
    sync.testWals.last.noteUploadStarted();
    capture(7, 4);
    listen('second-session', 'second');
    await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
    expect(pairs(), [s1c1, s1c2, s1c2, s2c2]);
  });

  /// Three cards, each closed after Listen named the next one, with an edge file at the end of the second.
  Future<void> threeCards() async {
    await firstWindow(split: true);
    tick();
    capture(3, 4);
    await seal();
    filler();
    listen('third-session', 'third');
    filler();
    await sync.stampConversationSnapshot(await cut(), 'second');
    tick();
    capture(7, 4);
    await sync.stampConversationSnapshot(await cutPastEdge(), 'third');
    expect(pairs(), [s1c1, s2c2, s1c2, s3c3]);
  }

  for (final deleted in ['first', 'second', 'third']) {
    for (final restart in [false, true]) {
      test('a card deleted between the event and the upload takes only its own files: $deleted, restart $restart',
          () async {
        await threeCards();
        if (!restart) await reopen();
        await deleteCard(deleted);
        if (restart) await reopen();
        final posts = await peer({s1c1, s1c2, s2c2, s3c3});
        await sync.syncAll();
        await sendAll(manual: true);
        expect(posts.map((p) => p.pair), unorderedEquals([s1c1, s1c2, s2c2, s3c3].where((p) => p.$2 != deleted)));
        for (final wal in sync.testWals) {
          expect(wal.status, wal.conversationId == deleted ? WalStatus.synced : WalStatus.uploaded);
        }
      });
    }
  }

  for (final target in ['card', 'recording']) {
    test('a $target deleted while its upload waits its turn is not sent', () async {
      await splitCapture();
      await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
      Future<void>? deletion;
      await reopen(dispatchHeld: () {
        deletion ??= target == 'card'
            ? SharedPreferencesUtil().recordConfirmedConversationDelete('first')
            : sync.discardRecording('recording-1');
        return false;
      });
      final posts = await peer({s1c1, s2c2});
      await sync.syncAll();
      await deletion;
      expect(posts.map((p) => p.pair), [if (target == 'card') s2c2]);
      await sync.syncAll();
      expect(posts.map((p) => p.pair), [if (target == 'card') s2c2]);
      expect(pairs(), target == 'card' ? [s1c1, s2c2] : isEmpty);
    });
  }

  for (final scenario in ['missing', 'cross-start', 'cross-end', 'stale', 'wrong-card', 'other-root', 'conflict']) {
    test('an unproven file goes out as before, with the capture session and its card: $scenario', () async {
      var current = true;
      final early = !['missing', 'cross-start'].contains(scenario);
      await firstWindow(split: early, current: () => current);
      if (scenario == 'cross-start') {
        capture(3, 1);
        listen('second-session', 'second');
      }
      capture(4, 2, root: scenario == 'other-root' ? 'foreign-root' : 'capture-root');
      if (scenario == 'cross-end') {
        listen('second-session', 'second', open: false);
        capture(6, 1);
      }
      if (scenario == 'stale') current = false;
      if (scenario == 'conflict') listen('contradiction', 'second');
      final snapshot = await cutPastEdge();
      final wal = sync.testWals.last;
      final card = scenario == 'wrong-card' ? 'other' : 'second';
      final ordinary = wal.toJson()..['conversation_id'] = card;
      await sync.stampConversationSnapshot(snapshot, card);
      expect(jsonEncode(wal.toJson()), jsonEncode(ordinary));
      final stored = (await WalFileManager.loadIndexedWals()).last;
      expect((stored.uploadSessionId, stored.conversationId, stored.holdForUser), ('recording-1', card, false));
      expect(stored.toJson().containsKey('source_recording_session_id'), isFalse);
      expect(isAutoUploadEligible(stored), isTrue);
    });
  }

  for (final manual in [false, true]) {
    test('a refused unproven file stays on the phone until removed: ${manual ? 'manual' : 'automatic'} upload',
        () async {
      await firstWindow();
      tick();
      capture(3, 4);
      await sync.stampConversationSnapshot(await cut(), 'second');
      await reopen();
      final posts = await peer({s1c1});
      final row = sync.testWals.last;
      final file = File((await Wal.getFilePath(row.filePath))!);
      final bytes = await file.readAsBytes();
      await sendAll(manual: manual);
      expect(posts.map((p) => (p.pair, p.taken)), unorderedEquals([(s1c1, true), (s1c2, false)]));
      expect((row.status, row.jobId, row.holdForUser), (WalStatus.miss, null, false));
      expect(await file.readAsBytes(), bytes);
      posts.clear();
      await sync.deleteWal(row);
      expect(await file.exists(), isFalse);
      await reopen();
      await sendAll(manual: manual);
      expect(posts, isEmpty);
      expect(sync.testWals.single.conversationId, 'first');
    });
  }

  test('repeated original event keeps the ordinary unsplit metadata byte-for-byte', () async {
    await firstWindow();
    listen('recording-1', 'first');
    capture(3, 2);
    final snapshot = await cut();
    final wal = sync.testWals.last;
    final expected = wal.toJson()..['conversation_id'] = 'first';
    await sync.stampConversationSnapshot(snapshot, 'first');
    expect(utf8.encode(jsonEncode(wal.toJson())), utf8.encode(jsonEncode(expected)));
    expect(wal.uploadSessionId, 'recording-1');
  });

  test('a failed pair write blocks both upload paths until the identical cut is durable', () async {
    await firstWindow(split: true);
    capture(3, 2);
    final snapshot = await cutPastEdge();
    final wal = sync.testWals.last;
    failuresRemaining = 1;
    await expectLater(sync.stampConversationSnapshot(snapshot, 'second'), throwsA(isA<FileSystemException>()));
    expect(wal.awaitingSplitSave, isTrue);
    expect(isAutoUploadEligible(wal), isFalse);
    expect((await WalFileManager.loadIndexedWals()).last.conversationId, isNull);
    await sync.stampConversationSnapshot(snapshot, 'second');
    expect(wal.awaitingSplitSave, isFalse);
    expect((await WalFileManager.loadIndexedWals()).last.uploadSessionId, 'second-session');
  });

  test('a dispatched file cannot be regrouped when its outcome is unknown', () async {
    await firstWindow(split: true);
    capture(3, 2);
    final snapshot = await cutPastEdge();
    final waiting = sync.testWals.last..noteUploadStarted();
    final ordinary = waiting.toJson()..['conversation_id'] = 'second';
    await sync.stampConversationSnapshot(snapshot, 'second');
    expect(jsonEncode(waiting.toJson()), jsonEncode(ordinary));
  });

  test('park boundaries split ingress without reassigning the live tail or dropping frames', () async {
    capture(0, 3);
    sync.changeParkRecordingSession(null);
    capture(3, 2);
    sync.changeParkRecordingSession('recording-2');
    capture(5, 4);
    await sync.finalizeCurrentSession();
    final disk = await WalFileManager.loadIndexedWals();
    expect(disk.map((wal) => (wal.totalFrames, wal.recordingSessionId)),
        [(3, 'recording-1'), (2, null), (4, 'recording-2')]);
  });

  test('a later conversation close cannot claim detached Dart safety WALs after four hours in park', () async {
    final start = getStart();
    capture(0, 3);
    sync.changeParkRecordingSession(null);
    scheduler.clock.advanceTo(scheduler.clock.now().add(const Duration(hours: 4)));
    capture(3, 2);
    sync.changeParkRecordingSession('recording-2');
    capture(5, 4);

    final snapshot =
        await sync.finalizeAndSnapshotSession(sessionStartSeconds: start, recordingSessionId: 'recording-2');
    await sync.stampConversationSnapshot(snapshot!, 'next');
    await sync.stampConversationId(start, 'legacy');
    final disk = await WalFileManager.loadIndexedWals();
    expect(disk.map((wal) => (wal.totalFrames, wal.conversationId)), [(3, null), (2, null), (4, 'next')]);
    expect(disk.map((wal) => wal.parkedWithoutSession), [false, true, false]);
  });

  const parkedPair = (null, null);

  /// One recording in two cards. Inside the second card the phone records one file under a park. Files: the
  /// first card, before the park, in the park, before Listen names the card again, after that.
  /// Not [parked]: the same files with the connection kept.
  Future<void> parkInsideSplitCard({required bool parked}) async {
    await firstWindow(split: true);
    tick();
    capture(3, 4);
    await seal();
    if (parked) sync.changeParkRecordingSession(null);
    capture(7, 5);
    await seal();
    if (parked) sync.changeParkRecordingSession('recording-1');
    listen('second-session', 'second');
    filler();
    await seal();
    capture(12, 6);
    await sync.stampConversationSnapshot(await cutPastEdge(), 'second');
  }

  List<(String?, String?)> parkedPairs(bool parked) => [
        s1c1,
        if (parked) ...[s1c2, parkedPair, s1c2, s2c2] else ...[s2c2, s2c2, s2c2, s2c2]
      ];

  for (final session in ['recording-1', null, '']) {
    test('only a file with a capture session takes a pair: $session', () {
      final wal = Wal(
          timerStart: 1,
          seconds: 1,
          codec: BleAudioCodec.opus,
          recordingSessionId: session,
          parkedWithoutSession: session == null);
      final before = jsonEncode(wal.toJson());
      expect(wal.bindSplitUpload('second', 'second-session'), session == 'recording-1');
      expect(wal.awaitingSplitSave, session == 'recording-1');
      expect(jsonEncode(wal.toJson()) == before, session != 'recording-1');
    });
  }

  for (final parked in [false, true]) {
    // An earlier version drops the fields it does not know when it writes the index.
    for (final then in ['same run', 'restart', 'earlier version, then this one']) {
      test('a file parked inside a split card never takes its pair: parked $parked, $then', () async {
        final start = getStart();
        await parkInsideSplitCard(parked: parked);
        expect(pairs(), parkedPairs(parked));
        expect([for (final w in sync.testWals) w.parkedWithoutSession], [false, false, parked, false, false]);
        expect(sync.testWals.every(isAutoUploadEligible), isTrue);
        final sent = [for (final wal in sync.testWals) (name: wal.filePath!, audio: await audioOf(wal))];

        final rolledBack = then.startsWith('earlier');
        if (rolledBack) {
          await sync.stop();
          final rows = [
            for (final wal in await WalFileManager.loadIndexedWals())
              (jsonDecode(jsonEncode(wal.toJson())) as Map<String, dynamic>)
                ..remove('source_recording_session_id')
                ..remove('parked_without_session')
          ];
          expect([for (final r in rows) (r['recording_session_id'], r['conversation_id'])], parkedPairs(parked));
          expect(await WalFileManager.saveWals([for (final row in rows) Wal.fromJson(row)]), isTrue);
        }
        if (then != 'same run') await reopen();

        // The next recording closes with a window that reaches back over all of it.
        sync.setActiveRecordingSessionId('recording-2');
        capture(40, 4);
        final next =
            await sync.finalizeAndSnapshotSession(sessionStartSeconds: start, recordingSessionId: 'recording-2');
        await sync.stampConversationSnapshot(next!, 'third');
        await sync.stampConversationId(start, 'third');
        // Without its mark the file is an ordinary one without a session: linked by time, still without a pair.
        final expected = [
          for (final pair in parkedPairs(parked)) pair == parkedPair && rolledBack ? (null, 'third') : pair,
        ];
        expect(pairs(), [...expected, ('recording-2', 'third')]);

        await reopen();
        expect(pairs(), [...expected, ('recording-2', 'third')]);
        final posts = await peer({...expected, ('recording-2', 'third')});
        await sendAll(manual: false);
        await sendAll(manual: true);
        for (final (i, file) in sent.indexed) {
          final post = posts.singleWhere((post) => post.body.contains(file.name));
          expect((post.pair, post.body.contains(file.audio)), (expected[i], true));
        }
      });
    }

    test('a park between the close and its link changes no pair: $parked', () async {
      await firstWindow(split: true);
      tick();
      capture(3, 4);
      final snapshot = await cutPastEdge();
      if (parked) sync.changeParkRecordingSession(null);
      capture(7, 5);
      await sync.stampConversationSnapshot(snapshot, 'second');
      expect(pairs(), [s1c1, s2c2]);
    });

    test('deleting a split card whose time is unknown holds only its linked files: parked $parked', () async {
      await parkInsideSplitCard(parked: parked);
      await deleteCard('second');
      await reopen();
      final posts = await peer({s1c1, s1c2, s2c2, parkedPair});
      await sendAll(manual: false);
      await sendAll(manual: true);
      expect(posts.map((p) => p.pair), unorderedEquals([s1c1, if (parked) parkedPair]));
    });
  }

  /// A deleted card's time, from [before] seconds before [wal] to [after] seconds after it.
  DeletedConversationTime around(Wal wal, {num before = 5, num after = 5}) => (
        start: wal.timerStart - before.toDouble(),
        end: wal.timerStart + wal.seconds + after.toDouble(),
        after: 0,
        before: double.infinity,
      );

  Wal parkedRow() => sync.testWals.singleWhere((w) => w.parkedWithoutSession);

  /// Sends everything twice in each way; the parked file and its audio must stay on the phone, listed.
  Future<void> expectParkedFileHeld(String audio, List<(String?, String?)> sent) async {
    final posts = await peer({s1c1, s1c2, s2c2, s1c3, parkedPair});
    for (var pass = 0; pass < 2; pass++) {
      await sendAll(manual: false);
      await sendAll(manual: true);
      await sync.syncWal(wal: parkedRow());
      tick(const Duration(days: 1));
      await reopen();
    }
    expect(posts.map((p) => p.pair), unorderedEquals(sent));
    final row = parkedRow();
    expect((row.status, row.jobId, row.conversationId), (WalStatus.synced, null, null));
    expect((walListedSynced(row), await audioOf(row)), (true, audio));
  }

  for (final restart in [false, true]) {
    test('a parked file in a deleted card is held with its linked files: restart $restart', () async {
      await parkInsideSplitCard(parked: true);
      final audio = await audioOf(parkedRow());
      await deleteCard('second', time: around(parkedRow()));
      final saved = (await WalFileManager.loadIndexedWals()).singleWhere((w) => w.parkedWithoutSession);
      expect((saved.status, saved.onDeviceUploadFailure), (WalStatus.synced, 'conversation_deleted_unsent'));
      if (restart) await reopen();
      await expectParkedFileHeld(audio, [s1c1]);
    });
  }

  test('a parked file is held when no file is linked to the deleted card any more', () async {
    await parkInsideSplitCard(parked: true);
    final time = around(parkedRow()), audio = await audioOf(parkedRow());
    for (final wal in sync.testWals.where((w) => w.conversationId == 'second').toList()) {
      await sync.deleteWal(wal);
    }
    await deleteCard('second', time: time);
    await reopen();
    await expectParkedFileHeld(audio, [s1c1]);
  });

  test('a parked file belongs to the account that deleted the card', () async {
    await parkInsideSplitCard(parked: true);
    final time = around(parkedRow());
    final prefs = SharedPreferencesUtil();
    prefs.uid = 'owner-b';
    await deleteCard('second', time: time);
    expect((await WalFileManager.loadIndexedWals()).map(isAutoUploadEligible), everyElement(isTrue));
    prefs.uid = 'owner-a';
    await reopen();
    final posts = await peer({s1c1, s1c2, s2c2, parkedPair});
    await sendAll(manual: false);
    expect(posts.map((p) => p.pair), contains(parkedPair));
  });

  test('a restart before the parked file is marked: the saved time holds it, then it is marked', () async {
    await parkInsideSplitCard(parked: true);
    final audio = await audioOf(parkedRow());
    await SharedPreferencesUtil().recordConfirmedConversationDelete('second', time: around(parkedRow()));
    await reopen();
    expect(parkedRow().onDeviceUploadFailure, isNull);
    await expectParkedFileHeld(audio, [s1c1]);
    expect(parkedRow().onDeviceUploadFailure, 'conversation_deleted_unsent');
  });

  // The card is deleted while the file is still being written, so its row does not exist yet.
  for (final restart in [false, true]) {
    test('a parked file that closes after the deletion is held: restart $restart', () async {
      await firstWindow(split: true);
      tick(const Duration(minutes: 5));
      sync.changeParkRecordingSession(null);
      if (!restart) capture(7, 5);
      final now = scheduler.clock.now().millisecondsSinceEpoch / 1000;
      await deleteCard('second', time: (start: now - 60, end: now + 1, after: 0, before: double.infinity));
      if (restart) {
        await reopen();
        sync.changeParkRecordingSession(null);
        capture(7, 5);
      }
      await seal();
      final audio = await audioOf(parkedRow());
      await expectParkedFileHeld(audio, [s1c1]);
    });
  }

  /// A native file of [seconds] in the ledger. It never has `parked_without_session`.
  Future<Wal Function()> nativeFile(String device, {String? recording, int seconds = 150}) async {
    await parkInsideSplitCard(parked: true);
    final source = parkedRow();
    final name = 'audio_${device}_opus_16000_1_fs160_${source.timerStart}.bin';
    await (await fileOf(source)).copy('${tempDir.path}/$name');
    await sync.stop();
    final rows = await WalFileManager.loadIndexedWals();
    final native =
        (jsonDecode(jsonEncode(rows.singleWhere((w) => w.parkedWithoutSession).toJson())) as Map<String, dynamic>)
          ..remove('parked_without_session')
          ..addAll({
            'device': device,
            'file_path': name,
            'recording_session_id': recording,
            'seconds': seconds,
            'total_frames': seconds * 100,
          });
    expect(await WalFileManager.saveWals([...rows, Wal.fromJson(native)]), isTrue);
    await reopen();
    return () => sync.testWals.singleWhere((w) => w.filePath == name);
  }

  for (final (device, recording, held) in [
    ('omibatchpark', null, true),
    ('omibatchpark', 'recording-1', false), // The server refuses it by the card of its recording.
    ('omimobilebatch', null, true),
    ('omi', null, false),
  ]) {
    test('a native file $device in a deleted card, recording $recording: held $held', () async {
      final row = await nativeFile(device, recording: recording);
      expect((row().parkedWithoutSession, isAutoUploadEligible(row())), (false, true));
      await deleteCard('second', time: around(row()));
      await reopen();
      expect(isAutoUploadEligible(row()), !held);
      final posts = await peer({s1c1, parkedPair, (recording, null)});
      await sendAll(manual: false);
      expect(posts.where((p) => p.body.contains(row().filePath!)), hasLength(held ? 0 : 1));
    });
  }

  // Seconds from the start of a 150 s file: the deleted card and the cards kept around it.
  for (final (name, start, end, after, before, held) in [
    ('starts before the first word', 40, 400, null, null, true),
    ('ends after the last word', -400, 110, null, null, true),
    ('holds the whole card', 40, 110, null, null, true),
    ('ends where the card starts', 150, 400, null, null, false),
    ('starts where the card ends', -400, 0, null, null, false),
    ('lies right after the card', -400, -1, null, null, false),
    ('ends before a card 121 s later', -400, 40, null, 161, true),
    ('reaches a card 121 s later', -400, 20, null, 141, false),
    ('starts after the card before', 40, 400, -81, null, true),
    ('reaches back into the card before', 130, 400, 9, null, false),
    ('reaches back 1 s, which can be rounding', 1, 400, 1, null, true),
    ('reaches back 2 s', 2, 400, 2, null, false),
    ('reaches on 1 s', -400, 149, null, 149, true),
    ('reaches on 2 s', -400, 148, null, 148, false),
    ('reaches back 1 s and ends long after the deleted card', 1, 60, 1, null, true),
    ('lies in the deleted card where a kept one shares its time', -10, 400, 20, null, true),
    ('lies in the deleted card with a kept one around it', -10, 400, 500, null, false),
  ]) {
    test('a native file that $name: held $held', () async {
      final row = await nativeFile('omibatchpark');
      final zero = row().timerStart.toDouble();
      await deleteCard('second', time: (
        start: zero + start,
        end: zero + end,
        after: after == null ? 0 : zero + after,
        before: before == null ? double.infinity : zero + before,
      ));
      await reopen();
      final posts = await peer({s1c1, parkedPair});
      await sendAll(manual: false);
      await sendAll(manual: true);
      expect(posts.where((p) => p.body.contains(row().filePath!)), hasLength(held ? 0 : 1));
      expect(row().onDeviceUploadFailure, held ? 'conversation_deleted_unsent' : null);
    });
  }

  // Seconds from the start of a 150 s file: the deleted card and a card that loads only after the deletion.
  for (final (name, start, end, from, to, released) in [
    ('ends inside the file, before the deleted card', 40, 400, -300, 10, true),
    ('shares time with the file and the deleted card', 40, 400, -300, 60, true),
    ('starts inside the file, after the deleted card', -400, 110, 120, 500, true),
    ('starts inside the deleted card and outlasts the file', -400, 110, 100, 500, true),
    ('reaches the file by 1 s, which can be rounding', 1, 400, -300, 1, false),
    ('reaches the file by 2 s', 2, 400, -300, 2, true),
    ('reaches the end of the file by 1 s', -400, 149, 149, 500, false),
    ('reaches the end of the file by 2 s', -400, 148, 148, 500, true),
    ('reaches the file by 1 s, long before its end', 1, 60, -300, 1, false),
    ('shares 89 % of the deleted card', 40, 140, -300, 129, true),
    ('shares 90 % of the deleted card, so it may be that card again', 40, 140, -300, 130, false),
    ('is the deleted card again, a little wider', 3, 147, 2.5, 147.5, false),
    ('is around the deleted card', 40, 110, -300, 500, false),
    ('ends at a deleted card without length', 40, 40, -300, 40, true),
    ('ends before the file', 40, 400, -300, -5, false),
    ('starts after the file', -400, 110, 160, 500, false),
    ('shares the start of a file wholly inside the deleted card', -10, 400, -300, 100, false),
    ('shares the end of a file wholly inside the deleted card', -400, 160, 100, 500, false),
    ('lies inside the deleted card', 10, 140, 50, 60, false),
    ('has the time of the deleted card', 40, 110, 40, 110, false),
  ]) {
    for (final restart in [false, true]) {
      test('a held file and a loaded card that $name: sent $released, restart $restart', () async {
        final row = await nativeFile('omibatchpark');
        final zero = row().timerStart.toDouble();
        await deleteCard('second', time: (start: zero + start, end: zero + end, after: 0, before: double.infinity));
        if (restart) await reopen();
        expect((row().status, row().onDeviceUploadFailure), (WalStatus.synced, 'conversation_deleted_unsent'));
        final audio = await audioOf(row());

        await SharedPreferencesUtil().keepConversationsNextToDeleted({'living': (start: zero + from, end: zero + to)});
        final disk = (await WalFileManager.loadIndexedWals()).singleWhere((w) => w.filePath == row().filePath);
        for (final wal in [row(), disk]) {
          expect((wal.status, wal.onDeviceUploadFailure, wal.syncedAt > 0),
              released ? (WalStatus.miss, null, false) : (WalStatus.synced, 'conversation_deleted_unsent', true));
        }
        final posts = await peer({s1c1, parkedPair});
        for (var pass = 0; pass < 2; pass++) {
          await sendAll(manual: false);
          await sendAll(manual: true);
          await SharedPreferencesUtil()
              .keepConversationsNextToDeleted({'living': (start: zero + from, end: zero + to)});
          if (restart) await reopen();
        }
        final sent = posts.where((p) => p.body.contains(row().filePath!)).toList();
        expect(sent.map((p) => (p.pair, p.body.contains(audio))), [if (released) (parkedPair, true)]);
        expect((row().status, await audioOf(row())), (released ? WalStatus.uploaded : WalStatus.synced, audio));
      });
    }
  }

  // Seconds from the start of a 150 s file: the deleted cards and the one that is kept.
  for (final (name, cards, living, released) in [
    ('lies where the deleted two meet', [(-90, 10), (10, 210)], (5, 15), false),
    ('lies where the deleted two meet 1 s apart', [(-90, 10), (11, 210)], (5, 15), false),
    ('lies where the deleted two meet 2 s apart', [(-90, 10), (12, 210)], (5, 15), true),
    ('lies where the first two of three meet', [(-90, 10), (10, 60), (60, 210)], (5, 15), false),
    ('lies before the deleted two', [(40, 90), (90, 210)], (-300, 40), true),
    ('lies after the deleted two', [(-90, 60), (60, 110)], (110, 500), true),
    ('lies between the deleted two', [(-90, 10), (100, 210)], (10, 100), true),
    ('lies before a deleted one and around an earlier one', [(-2000, -1990), (139, 400)], (-3461, 139), true),
    ('lies after a deleted one and around a later one', [(-400, 11), (2000, 2010)], (11, 3611), true),
  ]) {
    for (final backwards in [false, true]) {
      for (final known in ['at the deletion', 'later', 'before the file joins']) {
        test('deleted cards and a kept one that $name: sent $released, backwards $backwards, known $known', () async {
          final row = await nativeFile('omibatchpark');
          final zero = row().timerStart, name = row().filePath!;
          final audio = await audioOf(row()), late = <Wal>[];
          if (known == 'before the file joins') {
            await sync.stop();
            final rows = await WalFileManager.loadIndexedWals();
            late.addAll(rows.where((w) => w.filePath == name));
            expect(await WalFileManager.saveWals([...rows.where((w) => w.filePath != name)]), isTrue);
            await reopen();
          }
          final loaded = [...cards, if (known == 'at the deletion') living];
          for (final card in backwards ? cards.reversed : cards) {
            loaded.remove(card);
            final (start, end) = card;
            // The edges that ConversationProvider saves with a deletion.
            var after = 0.0, before = double.infinity;
            for (final (from, to) in loaded) {
              from <= start ? after = max(after, zero + to.toDouble()) : before = min(before, zero + from.toDouble());
            }
            await deleteCard(['first', 'second', 'third'][cards.indexOf(card)],
                time: (start: zero + start.toDouble(), end: zero + end.toDouble(), after: after, before: before));
          }
          await SharedPreferencesUtil().keepConversationsNextToDeleted(
              {'living': (start: zero + living.$1.toDouble(), end: zero + living.$2.toDouble())});
          if (late.isNotEmpty) {
            await sync.stop();
            expect(await WalFileManager.saveWals([...await WalFileManager.loadIndexedWals(), ...late]), isTrue);
            await reopen();
          }
          final posts = await peer({s1c1, parkedPair});
          for (var pass = 0; pass < 2; pass++) {
            await sendAll(manual: false);
            await sendAll(manual: true);
            await reopen();
          }
          expect(posts.where((p) => p.body.contains(name)).map((p) => (p.pair, p.body.contains(audio))),
              [if (released) (parkedPair, true)]);
          expect((row().status, row().ofDeletedConversation, await audioOf(row())),
              (released ? WalStatus.uploaded : WalStatus.synced, !released, audio));
        });
      }
    }
  }

  test('a held file stays when a deleted card comes back under a new id next to another deleted one', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble();
    await deleteCard('first', time: (start: zero + 5, end: zero + 60, after: 0, before: double.infinity));
    await deleteCard('second', time: (start: zero + 60, end: zero + 210, after: 0, before: double.infinity));
    await SharedPreferencesUtil().keepConversationsNextToDeleted({'again': (start: zero, end: zero + 60)});
    expect((row().status, row().onDeviceUploadFailure), (WalStatus.synced, 'conversation_deleted_unsent'));
  });

  test('a held file is released by a kept card that loads with a deleted one under a new id', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble();
    await deleteCard('second', time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));
    await SharedPreferencesUtil().keepConversationsNextToDeleted(
        {'again': (start: zero + 40, end: zero + 400), 'living': (start: zero - 300, end: zero + 40)});
    expect((row().status, row().onDeviceUploadFailure), (WalStatus.miss, null));
  });

  for (final pass in [false, true]) {
    test('a file the server took is not sent again when its job is gone and a card loads: send pass between $pass',
        () async {
      final row = await nativeFile('omibatchpark');
      final zero = row().timerStart.toDouble();
      final posts = await peer({s1c1, parkedPair});
      int sent() => posts.where((p) => p.body.contains(row().filePath!)).length;
      await sendAll(manual: false);
      expect((sent(), row().status), (1, WalStatus.uploaded));
      await deleteCard('second', time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));

      await reopen(jobStatus: (_) async => const SyncJobFetch(SyncJobFetchOutcome.notFound));
      for (var read = 0; read < 2; read++) {
        await sync.reconcileUploadedWals();
        tick(const Duration(minutes: 6));
      }
      expect((row().status, row().jobId), (WalStatus.miss, null));
      if (pass) await sendAll(manual: false);
      await SharedPreferencesUtil().keepConversationsNextToDeleted({'living': (start: zero - 300, end: zero + 60)});
      expect(row().onDeviceUploadFailure, 'conversation_deleted');
      tick(const Duration(days: 1));
      await sendAll(manual: false);
      await sendAll(manual: true);
      expect((sent(), row().status), (1, WalStatus.synced));
    });
  }

  test('a file without a session that names its card is not held by a time next to it', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble();
    row().conversationId = 'living';
    await sync.persistRetryMetadata(row());
    await deleteCard('second', time: (start: zero - 5, end: zero + 400, after: 0, before: double.infinity));
    expect((row().status, row().onDeviceUploadFailure), (WalStatus.miss, null));
    final posts = await peer({s1c1, parkedPair, (null, 'living')});
    await sendAll(manual: false);
    expect(posts.where((p) => p.body.contains(row().filePath!)).map((p) => p.pair), [(null, 'living')]);
  });

  test('a release that waits its turn does nothing once the account has changed', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble(), held = row();
    await deleteCard('second', time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));
    final barrier = Completer<void>();
    final queued = sync.testQueueWalIo(barrier.future);
    final release =
        SharedPreferencesUtil().keepConversationsNextToDeleted({'living': (start: zero - 300, end: zero + 60)});
    await pumpEventQueue();
    sync.clearUserData();
    SharedPreferencesUtil().uid = 'owner-b';
    barrier.complete();
    await queued;
    await release;
    expect((held.status, held.onDeviceUploadFailure), (WalStatus.synced, 'conversation_deleted_unsent'));
  });

  test('a card that loads next to a deleted one releases no file linked to the deleted card', () async {
    await parkInsideSplitCard(parked: true);
    final time = around(parkedRow(), before: -1);
    await deleteCard('second', time: time);
    await SharedPreferencesUtil().keepConversationsNextToDeleted({
      'living': (start: time.start - 60, end: time.start + 1),
      'second': (start: time.start - 60, end: time.end + 60),
    });
    expect(parkedRow().onDeviceUploadFailure, isNull);
    expect(
        [for (final w in sync.testWals.where((w) => w.conversationId == 'second')) (w.status, w.ofDeletedConversation)],
        [for (var i = 0; i < 3; i++) (WalStatus.synced, true)]);
    final posts = await peer({s1c1, s1c2, s2c2, parkedPair});
    for (var pass = 0; pass < 2; pass++) {
      await sendAll(manual: false);
      await sendAll(manual: true);
      await reopen();
    }
    expect(posts.map((p) => p.pair), unorderedEquals([s1c1, parkedPair]));
  });

  for (final (name, status, jobId) in [
    ('in a job', WalStatus.uploaded, 'job'),
    ('at once', WalStatus.synced, null),
  ]) {
    test('a file the server took $name before the deletion is not sent again when a card loads', () async {
      final row = await nativeFile('omibatchpark');
      final zero = row().timerStart.toDouble();
      row()
        ..status = status
        ..jobId = jobId
        ..syncedAt = jobId == null ? 1 : 0;
      await sync.persistRetryMetadata(row());
      // A second deletion there does not make it look unsent.
      for (final id in ['second', 'another']) {
        await deleteCard(id, time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));
      }
      await SharedPreferencesUtil().keepConversationsNextToDeleted({'living': (start: zero - 300, end: zero + 60)});
      expect((row().status, row().onDeviceUploadFailure), (status, 'conversation_deleted'));
      final posts = await peer({s1c1, parkedPair});
      await sendAll(manual: false);
      expect(posts.where((p) => p.body.contains(row().filePath!)), isEmpty);
    });
  }

  test('a held file stays while another deletion holds it, and for the account that deleted the card', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble(), prefs = SharedPreferencesUtil();
    final living = {'living': (start: zero - 300, end: zero + 60)};
    final time = (start: zero + 40, end: zero + 400, after: 0.0, before: double.infinity);
    await deleteCard('second', time: time);
    await deleteCard('whole', time: (start: zero - 5, end: zero + 200, after: 0, before: double.infinity));
    await prefs.keepConversationsNextToDeleted(living);
    expect(row().status, WalStatus.synced);

    prefs.uid = 'owner-b';
    await deleteCard('other', time: time);
    await prefs.keepConversationsNextToDeleted(living);
    prefs.uid = 'owner-a';
    expect((await WalFileManager.loadIndexedWals()).singleWhere((w) => w.filePath == row().filePath).status,
        WalStatus.synced);
  });

  test('a held file is still released after a second deletion there', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble();
    for (final id in ['second', 'another']) {
      await deleteCard(id, time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));
    }
    await SharedPreferencesUtil().keepConversationsNextToDeleted({'living': (start: zero - 300, end: zero + 60)});
    expect((row().status, row().onDeviceUploadFailure), (WalStatus.miss, null));
  });

  test('a held file stays when only the deleted card itself loads, or its saved time is gone', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble(), prefs = SharedPreferencesUtil();
    await deleteCard('second', time: (start: zero + 40, end: zero + 110, after: 0, before: double.infinity));
    await prefs.keepConversationsNextToDeleted({'second': (start: zero - 300, end: zero + 500)});
    expect(row().status, WalStatus.synced);
    for (var i = 0; i < 200; i++) {
      await prefs.recordConfirmedConversationDelete('later-$i', time: (start: 1, end: 2, after: 0, before: 3));
    }
    expect(prefs.deletedConversationTimes('owner-a'), isNot(contains('second')));
    await prefs.keepConversationsNextToDeleted({'living': (start: zero - 300, end: zero + 60)});
    expect((row().status, row().onDeviceUploadFailure), (WalStatus.synced, 'conversation_deleted_unsent'));
  });

  for (final (name, change, status) in [
    ('was removed from the phone', (Wal wal) => wal.markAudioReclaimed(), WalStatus.synced),
    ('is gone', (Wal wal) => wal.markCorrupted(), WalStatus.corrupted),
  ]) {
    test('a held file whose audio $name is not offered again when a card loads', () async {
      final row = await nativeFile('omibatchpark');
      final zero = row().timerStart.toDouble(), held = row();
      await deleteCard('second', time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));
      change(held);
      await SharedPreferencesUtil().keepConversationsNextToDeleted({'living': (start: zero - 300, end: zero + 60)});
      expect((held.status, held.ofDeletedConversation), (status, true));
    });
  }

  test('a card that loads while the ledger is closed releases the file at the next load', () async {
    final row = await nativeFile('omibatchpark');
    final zero = row().timerStart.toDouble(), prefs = SharedPreferencesUtil();
    final living = {'living': (start: zero - 300, end: zero + 60)};
    await deleteCard('second', time: (start: zero + 40, end: zero + 400, after: 0, before: double.infinity));
    await sync.stop();
    await prefs.keepConversationsNextToDeleted(living);
    await reopen();
    expect(row().status, WalStatus.synced);
    await prefs.keepConversationsNextToDeleted(living);
    expect((row().status, row().onDeviceUploadFailure), (WalStatus.miss, null));
  });

  test('retrying a failed close keeps its exact audio, including after a second failure', () async {
    capture(0, 3);
    failuresRemaining = 2;
    await expectLater(cut(), throwsA(isA<FileSystemException>()));
    capture(3, 2);
    await expectLater(cut(), throwsA(isA<FileSystemException>()));
    await sync.stampConversationSnapshot(await cut(), 'first');
    expect(sync.testFrames, hasLength(2));
    await sync.stampConversationSnapshot(await cut(), 'next');
    final disk = await WalFileManager.loadIndexedWals();
    expect(disk.map((wal) => (wal.totalFrames, wal.conversationId)), [(3, 'first'), (2, 'next')]);
  });

  test('a failed link write is retried with the same snapshot and conversation', () async {
    capture(0, 3);
    final snapshot = await cut();
    failuresRemaining = 1;
    await expectLater(sync.stampConversationSnapshot(snapshot, 'linked'), throwsA(isA<FileSystemException>()));
    expect((await WalFileManager.loadIndexedWals()).single.conversationId, isNull);
    await sync.stampConversationSnapshot(snapshot, 'linked');
    expect((await WalFileManager.loadIndexedWals()).single.conversationId, 'linked');
  });

  test('queued close seals at admission and excludes frames received behind its barrier', () async {
    final barrier = Completer<void>();
    final queued = sync.testQueueWalIo(barrier.future);
    capture(0, 3);

    final snapshot = cut();
    expect(sync.testFrames, isEmpty, reason: 'the cut must seal before waiting for queued I/O');
    expect(sync.testWals.single.totalFrames, 3);
    capture(3, 2);
    expect(sync.testFrames, hasLength(2));

    barrier.complete();
    await queued;
    await sync.stampConversationSnapshot(await snapshot, 'conversation-1');
    expect(sync.testWals.single.conversationId, 'conversation-1');
    expect(sync.testWals.single.totalFrames, 3);
    expect(sync.testFrames, hasLength(2), reason: 'the old close cannot drain later ingress');

    await sync.stampConversationSnapshot(await cut(), 'conversation-2');
    expect(sync.testWals.map((wal) => wal.totalFrames), [3, 2]);
    expect(sync.testWals.map((wal) => wal.conversationId), ['conversation-1', 'conversation-2']);
    expect(sync.testWals.map((wal) => wal.sourceFrameStart), [0, 3]);
  });

  test('a cut stays exclusive while persistence awaits and responses finish out of order', () async {
    capture(0, 4);
    persistBarrier = Completer<void>();
    persistStarted = Completer<void>();
    final first = cut();
    await persistStarted!.future;

    capture(4, 5);
    final second = cut();
    expect(sync.testWals.map((wal) => wal.totalFrames), [4, 5]);
    persistBarrier!.complete();

    await sync.stampConversationSnapshot(await second, 'conversation-2');
    expect(sync.testWals.map((wal) => wal.conversationId), [null, 'conversation-2']);
    await sync.stampConversationSnapshot(await first, 'conversation-1');
    expect(sync.testWals.map((wal) => wal.conversationId), ['conversation-1', 'conversation-2']);
    expect(sync.testWals.every((wal) => wal.storage == WalStorage.disk), isTrue);
  });

  test('an unknown earlier close is not absorbed by a later cut in the same second and recording', () async {
    capture(0, 6);
    final unknownResult = await cut();
    capture(6, 7);
    final later = await cut();
    await sync.stampConversationSnapshot(later, 'conversation-2');

    expect(sync.testWals.map((wal) => wal.totalFrames), [6, 7]);
    expect(sync.testWals.map((wal) => wal.conversationId), [null, 'conversation-2']);
    await sync.stampConversationSnapshot(unknownResult, 'conversation-1');
    await sync.stampConversationSnapshot(later, 'wrong-second-id');
    expect(sync.testWals.map((wal) => wal.conversationId), ['conversation-1', 'conversation-2']);
  });

  for (final evidence in [false, true]) {
    test('a queued chunk cannot extend a reserved ${evidence ? 'evidence' : 'legacy'} memory WAL', () async {
      // The chunk and close share a second-rounded start. A chunk already
      // queued before close must make a distinct row for post-cut ingress.
      sync.setDeviceInfo('external-audio', 'External Audio');
      final old = Wal(
        codec: BleAudioCodec.opus,
        timerStart: scheduler.clock.now().millisecondsSinceEpoch ~/ 1000 + 59,
        data: [
          [1],
          [2],
          [3],
        ],
        storage: WalStorage.mem,
        status: WalStatus.miss,
        device: 'external-audio',
        totalFrames: 3,
        seconds: 0,
        ownerUid: 'owner-a',
        recordingSessionId: 'recording-1',
        captureRoot: evidence ? 'capture-root' : null,
        sourceFrameStart: evidence ? 0 : null,
        sourceClockEpoch: evidence ? 0 : null,
      );
      sync.testWals = [old];
      final barrier = Completer<void>();
      final queued = sync.testQueueWalIo(barrier.future);
      scheduler.elapse(const Duration(seconds: 75));
      final snapshot = cut();
      capture(3, 1600, root: evidence ? 'capture-root' : null);
      barrier.complete();
      await queued;
      await scheduler.waitForCallbackIo();
      await sync.stampConversationSnapshot(await snapshot, 'conversation-1');

      expect(old.totalFrames, 3, reason: 'closed row identities must also freeze their admitted payload extent');
      expect(old.conversationId, 'conversation-1');
      expect(sync.testWals, hasLength(2));
      expect(sync.testWals.last.totalFrames, 100);
      expect(sync.testWals.last.conversationId, isNull);
      expect(sync.testFrames, hasLength(1500));
    });
  }

  test('an account reset invalidates a queued cut without draining successor frames', () async {
    final barrier = Completer<void>();
    final queued = sync.testQueueWalIo(barrier.future);
    capture(0, 3);
    final stale = sync.finalizeAndSnapshotSession(sessionStartSeconds: getStart(), recordingSessionId: 'recording-1');
    sync.clearUserData();
    SharedPreferencesUtil().uid = 'owner-b';
    sync.setActiveRecordingSessionId('recording-2');
    capture(3, 2);

    barrier.complete();
    await queued;
    expect(await stale, isNull);
    expect(sync.testFrames, hasLength(2));
    expect(sync.testWals, isEmpty);
    expect(sync.testRetiredWals.single.conversationId, isNull);
    await sync.stampConversationSnapshot(await cut(recording: 'recording-2'), 'owner-b-conversation');
    expect(sync.testWals.single.ownerUid, 'owner-b');
    expect(sync.testWals.single.conversationId, 'owner-b-conversation');
    expect(sync.testRetiredWals.single.conversationId, isNull);
  });

  test('a snapshot cannot stamp another ledger or an identity reconstructed from its metadata', () async {
    capture(0, 3);
    final snapshot = await cut();
    final original = sync.testWals.single;
    final replacement = Wal.fromJson(original.toJson());
    final other = LocalWalSyncImpl(_Listener());
    other.testWals = [replacement];
    await other.stampConversationSnapshot(snapshot, 'wrong-ledger');
    expect(replacement.conversationId, isNull);

    sync.testWals = [replacement];
    await sync.stampConversationSnapshot(snapshot, 'reconstructed-row');
    expect(replacement.conversationId, isNull);
    expect(original.conversationId, isNull);
  });

  test('a snapshot does not cross an owner change or overwrite an existing conversation', () async {
    capture(0, 3);
    final snapshot = await cut();
    SharedPreferencesUtil().uid = 'owner-b';
    await sync.stampConversationSnapshot(snapshot, 'wrong-owner');
    expect(sync.testWals.single.conversationId, isNull);
    SharedPreferencesUtil().uid = 'owner-a';
    sync.testWals.single.conversationId = 'existing-conversation';
    await sync.stampConversationSnapshot(snapshot, 'replacement-conversation');
    expect(sync.testWals.single.conversationId, 'existing-conversation');
  });

  test('a recording match covers backdated chunks while unrelated and confirmed rows stay intact', () async {
    Wal row(String? recording, int start, {String owner = 'owner-a', String? conversation}) => Wal(
          codec: BleAudioCodec.opus,
          timerStart: start,
          seconds: 1,
          totalFrames: 100,
          storage: WalStorage.disk,
          status: WalStatus.miss,
          ownerUid: owner,
          recordingSessionId: recording,
          conversationId: conversation,
        );
    final through = scheduler.clock.now().millisecondsSinceEpoch ~/ 1000;
    final backdated = row('recording-1', through - 600);
    final unlinked = row(null, through - 1);
    final unrelated = row('other-recording', through - 1);
    final foreign = row('recording-1', through - 1, owner: 'other-owner');
    final linked = row('recording-1', through - 1, conversation: 'existing-conversation');
    sync.testWals = [backdated, unlinked, unrelated, foreign, linked];

    await sync.stampConversationSnapshot(await cut(), 'conversation-1');
    expect(backdated.conversationId, 'conversation-1');
    expect(unlinked.conversationId, 'conversation-1');
    expect(unrelated.conversationId, isNull);
    expect(foreign.conversationId, isNull);
    expect(linked.conversationId, 'existing-conversation');
    expect(
      [...sync.testWals, ...sync.testForeignWals, ...sync.testRetiredWals],
      containsAll([backdated, unlinked, unrelated, foreign, linked]),
      reason: 'foreign-account rows may be parked by native intake, but no source row is removed',
    );
  });

  test('transport-only safety copies retain coverage metadata and wait for transcript confirmation', () async {
    capture(0, 100, transportSynced: true);
    final snapshot = await cut();
    final wal = sync.testWals.single;
    await sync.stampConversationSnapshot(snapshot, 'conversation-1');

    expect(wal.status, WalStatus.synced);
    expect(wal.syncedAt, 0, reason: 'linkage alone is not durable transcript coverage');
    expect(wal.syncedFrameOffset, 100);
    expect(wal.captureRoot, 'capture-root');
    expect(wal.sourceFrameStart, 0);
    expect(wal.sourceClockEpoch, 0);
    expect(wal.recordingSessionId, 'recording-1');
    expect(wal.ownerUid, 'owner-a');
    expect(wal.conversationId, 'conversation-1');
    expect(wal.storage, WalStorage.disk);
    expect(await File((await Wal.getFilePath(wal.filePath!))!).exists(), isTrue);
    expect((await WalFileManager.loadWals()).single.conversationId, 'conversation-1');
  });
}
