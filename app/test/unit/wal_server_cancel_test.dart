import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/server_cancel_pause.dart';
import 'package:omi/services/wals/sync_job_poller.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_cold_history.dart' show walRowKey;
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _TestEnvFields implements EnvFields {
  @override
  String? get apiBaseUrl => 'http://127.0.0.1:1/';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Listener implements IWalSyncListener {
  final synced = <String>[];
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) => synced.add(wal.id);
}

class _MemoryStore implements WalServerCancelStore {
  List<WalServerCancelTombstone> rows = [];
  bool failSaves = false;
  void Function()? onSave;
  final events = <String>[];

  @override
  Future<List<WalServerCancelTombstone>> load() async => List.of(rows);

  @override
  Future<bool> save(List<WalServerCancelTombstone> tombstones) async {
    if (failSaves) return false;
    events.add('save:${tombstones.map((t) => t.jobId).join(',')}');
    rows = List.of(tombstones);
    onSave?.call();
    return true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  var now = DateTime.utc(2026, 11, 18, 12);

  setUp(() async {
    now = DateTime.utc(2026, 11, 18, 12);
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    SyncJobPoller.instance.resetForTesting(clock: () => now);
    dir = await Directory.systemTemp.createTemp('wal_server_cancel_');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => dir.path,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    SyncRateLimiter.instance.clear();
    SyncJobPoller.instance.resetForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  Future<Wal> uploaded(String name,
      {String jobId = 'bp_job', int offset = 0, WalStatus status = WalStatus.uploaded}) async {
    await File('${dir.path}/$name.bin').writeAsBytes([1, 2, 3, 4]);
    return Wal(
      timerStart: now.millisecondsSinceEpoch ~/ 1000 - 3600 + offset,
      codec: BleAudioCodec.opus,
      seconds: 30,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: '$name.bin',
    )..jobId = status == WalStatus.uploaded ? jobId : null;
  }

  setUpAll(() => Env.init(_TestEnvFields()));

  group('server answer mapping', () {
    test('every server answer maps to one phone action', () async {
      Future<SyncJobCancelResult> answer(int status, String body) => cancelSyncJob(
            'bp_job',
            send: (request) async {
              expect(request.method, 'DELETE');
              expect(request.url, endsWith('v2/sync-local-files/bp_job'));
              return http.Response(body, status);
            },
          );
      Future<SyncJobCancelOutcome> outcome(int status, String body) async => (await answer(status, body)).outcome;
      expect(await outcome(200, '{"outcome":"cancelled","erasure":"complete"}'), SyncJobCancelOutcome.cancelled);
      expect(await outcome(200, '{"outcome":"cancelled","erasure":"pending"}'), SyncJobCancelOutcome.erasurePending);
      expect(await outcome(200, '{"outcome":"not_found"}'), SyncJobCancelOutcome.notFound);
      final processed = await answer(200, '{"outcome":"already_processed","conversation_ids":["c1"]}');
      expect(processed.outcome, SyncJobCancelOutcome.alreadyProcessed);
      expect(processed.conversationIds, ['c1']);
      expect(await outcome(409, '{"code":"sync_job_processing","detail":"sync_job_processing"}'),
          SyncJobCancelOutcome.retryLater);
      expect(await outcome(409, '{"code":"sync_job_not_cancellable","detail":"sync_job_not_cancellable"}'),
          SyncJobCancelOutcome.notCancellable);
      expect(await outcome(409, '{"detail":"Account busy"}'), SyncJobCancelOutcome.retryLater);
      for (final status in [403, 404]) {
        for (final body in ['', '{"detail":"not_found"}', '{"outcome":"not_found"}']) {
          final result = await answer(status, body);
          expect(result.outcome, SyncJobCancelOutcome.retryLater, reason: '$status $body');
          expect(result.settled, isFalse);
          expect(result.serverAnswered, isFalse);
          expect(result.fenced, isFalse);
        }
      }
      expect(await outcome(503, '{"code":"sync_job_cancel_disabled","detail":"sync_job_cancel_disabled"}'),
          SyncJobCancelOutcome.paused);
      for (final status in [429, 500, 503]) {
        expect(await outcome(status, ''), SyncJobCancelOutcome.retryLater, reason: '$status');
      }
      expect(await outcome(200, 'not json'), SyncJobCancelOutcome.retryLater);
      expect(await outcome(200, '[]'), SyncJobCancelOutcome.retryLater);
      expect(await outcome(200, '{"outcome":"something_new"}'), SyncJobCancelOutcome.retryLater);
      expect(syncJobCancelResultFrom(const ApiFailure(ApiProblem(ApiProblemKind.transport))).outcome,
          SyncJobCancelOutcome.retryLater);
    });
  });

  for (final (failure, receipt) in [
    (403, '{"job_id":"bp_job","outcome":"cancelled","erasure":"complete"}'),
    (404, '{"job_id":"bp_job","outcome":"not_found"}'),
  ]) {
    test('DELETE $failure survives restart and backs off until the owner receives a receipt', () async {
      PlatformManager.initializeForLocalHarness();
      final previous = HttpOverrides.current;
      HttpOverrides.global = null;
      addTearDown(() => HttpOverrides.global = previous);
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
      addTearDown(Env.clearApiBaseUrlOverrideForTesting);
      var status = failure;
      final calls = <String>[];
      server.listen((request) async {
        calls.add('${request.method} ${request.uri.path}');
        await request.drain<void>();
        request.response
          ..statusCode = status
          ..headers.contentType = ContentType.json
          ..write(status == 200 ? receipt : '{"job_id":"bp_job","outcome":"not_found"}');
        await request.response.close();
      });

      LocalWalSyncImpl phone() => LocalWalSyncImpl(_Listener(), now: () => now, persistWals: (_) async {});
      await SharedPreferencesUtil().saveString('uid', 'owner');
      final wal = await uploaded('deleted')
        ..ownerUid = 'owner';
      final first = phone()..testWals = [wal];
      final result = await first.deleteWal(wal);
      await first.stop();
      expect(calls, ['DELETE /v2/sync-local-files/bp_job']);
      expect(first.testWals, isEmpty);
      expect(File('${dir.path}/deleted.bin').existsSync(), isFalse);

      // Rebuild the queue from persisted preferences with no local WAL left to drive it.
      SharedPreferences.resetStatic();
      await SharedPreferencesUtil.init();
      final sync = phone();
      addTearDown(sync.stop);
      final store = PreferencesWalServerCancelStore();
      expect(await store.load(), hasLength(1));
      expect(result?.outcome, SyncJobCancelOutcome.retryLater);
      const delays = [Duration(minutes: 5), Duration(minutes: 30), Duration(hours: 6), Duration(hours: 6)];
      for (var i = 0; i < delays.length; i++) {
        final pending = (await store.load()).single;
        final due = now.add(delays[i]);
        expect(pending.jobId, 'bp_job');
        expect(pending.ownerUid, 'owner');
        expect(pending.targetWalIds, {wal.id});
        expect(pending.fenced, isFalse);
        expect(pending.attempts, i + 1);
        expect(pending.nextAttemptAt, due.millisecondsSinceEpoch ~/ 1000);
        now = due.subtract(const Duration(minutes: 1));
        await sync.reconcileUploadedWals();
        expect(calls, hasLength(i + 1));

        now = due;
        if (i == 0) {
          await SharedPreferencesUtil().saveString('uid', 'other');
          await sync.reconcileUploadedWals();
          expect(calls, hasLength(1));
          expect((await store.load()).single.toJson(), pending.toJson());
          await SharedPreferencesUtil().saveString('uid', 'owner');
          now = now.add(LocalWalSyncImpl.reconcilePassInterval);
        }
        if (i == delays.length - 1) status = 200;
        await sync.reconcileUploadedWals();
        expect(calls, hasLength(i + 2));
        expect(calls.last, 'DELETE /v2/sync-local-files/bp_job');
      }
      expect(await store.load(), isEmpty);
      expect(sync.testWals, isEmpty);
    });
  }

  test('deleting a legacy-owned uploaded recording writes the tombstone before sending it', () async {
    await SharedPreferencesUtil().saveString('uid', 'current-owner');
    final store = _MemoryStore();
    final calls = <String>[];
    late File file;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (jobId) async {
          calls.add(jobId);
          // The tombstone is durable and the local copy is already gone when the server is asked.
          expect(store.rows.map((t) => t.jobId), ['bp_job']);
          expect(store.rows.single.ownerUid, 'current-owner');
          expect(file.existsSync(), isFalse);
          return const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
        });
    final wal = await uploaded('a')
      ..ownerUid = 'legacy';
    file = File('${dir.path}/a.bin');
    sync.testWals = [wal];

    final result = await sync.deleteWal(wal);

    expect(result?.outcome, SyncJobCancelOutcome.cancelled);
    expect(calls, ['bp_job']);
    expect(store.rows, isEmpty);
    expect(sync.testWals, isEmpty);
    await sync.stop();
  });

  test('a confirmed cancel returns the upload siblings that were not deleted to local custody', () async {
    final store = _MemoryStore();
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => const SyncJobCancelResult(SyncJobCancelOutcome.erasurePending));
    final deleted = await uploaded('a');
    final sibling = await uploaded('b', offset: 30);
    final other = await uploaded('c', jobId: 'bp_other', offset: 60);
    sync.testWals = [deleted, sibling, other];

    final result = await sync.deleteWal(deleted);

    expect(result?.outcome, SyncJobCancelOutcome.erasurePending);
    expect(sibling.status, WalStatus.miss);
    expect(sibling.jobId, isNull);
    expect(File('${dir.path}/b.bin').existsSync(), isTrue);
    expect(other.status, WalStatus.uploaded);
    // Erasure is unfinished: the tombstone stays, marked fenced, for a later call.
    expect(store.rows.single.jobId, 'bp_job');
    expect(store.rows.single.fenced, isTrue);
    await sync.stop();
  });

  for (final outcome in [SyncJobCancelOutcome.cancelled, SyncJobCancelOutcome.erasurePending]) {
    test('a same-second sibling of the cancelled file keeps its bytes ($outcome)', () async {
      final store = _MemoryStore();
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          serverCancelStore: store,
          serverCancel: (_) async => SyncJobCancelResult(outcome));
      addTearDown(sync.stop);
      final selected = await uploaded('selected');
      final other = await uploaded('other');
      final bytes = await File('${dir.path}/other.bin').writeAsBytes([22, 23]);
      expect(other.id, selected.id);
      sync.testWals = [other, selected];

      expect((await sync.deleteWal(selected))?.outcome, outcome);
      expect(File('${dir.path}/selected.bin').existsSync(), isFalse);
      expect(sync.testWals, [other]);
      expect(other.status, WalStatus.miss);
      expect(other.jobId, isNull);
      expect(await bytes.readAsBytes(), [22, 23]);
    });
  }

  test('after a restart the pending delete still names only the selected file', () async {
    await SharedPreferencesUtil().saveString('uid', 'alice');
    final store = PreferencesWalServerCancelStore();
    final original = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => const SyncJobCancelResult(SyncJobCancelOutcome.retryLater));
    final selected = await uploaded('selected')
      ..ownerUid = 'alice';
    final other = await uploaded('other')
      ..ownerUid = 'alice';
    original.testWals = [other, selected];
    await original.deleteWal(selected);
    expect((await store.load()).single.targetWalKeys, {walRowKey(selected)});
    await original.stop();

    // The selected row can still be present if the process died before saving the index.
    final recovered = await uploaded('selected')
      ..ownerUid = 'alice';
    final sibling = await uploaded('other')
      ..ownerUid = 'alice';
    final restarted = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: PreferencesWalServerCancelStore(),
        serverCancel: (_) async => const SyncJobCancelResult(SyncJobCancelOutcome.cancelled));
    addTearDown(restarted.stop);
    restarted.testWals = [sibling, recovered];
    now = now.add(const Duration(hours: 1));
    await restarted.reconcileUploadedWals();

    expect(restarted.testWals, [sibling]);
    expect(sibling.status, WalStatus.miss);
    expect(sibling.jobId, isNull);
    expect(await File('${dir.path}/other.bin').readAsBytes(), [1, 2, 3, 4]);
    expect(File('${dir.path}/selected.bin').existsSync(), isFalse);
    expect(await store.load(), isEmpty);
  });

  test('a legacy id alone cannot authorize deletion or re-upload of the last remaining sibling', () async {
    final remaining = await uploaded('remaining');
    final store = _MemoryStore()
      ..rows = [
        WalServerCancelTombstone.fromJson({
          'job_id': 'bp_job',
          'target_wal_ids': [remaining.id],
        })!
      ];
    var attempts = 0;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        jobStatusFetcher: (_) async => fail('the file needs a new explicit selection'),
        serverCancel: (_) async {
          attempts++;
          return const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
        });
    addTearDown(sync.stop);
    sync.testWals = [remaining];
    await sync.reconcileUploadedWals();
    store.rows = [WalServerCancelTombstone.fromJson(store.rows.single.toJson())!];
    now = now.add(const Duration(days: 1));
    await sync.reconcileUploadedWals();
    expect(attempts, 1);
    expect(sync.testWals, [remaining]);
    expect(remaining.status, WalStatus.uploaded);
    expect(await File('${dir.path}/remaining.bin').readAsBytes(), [1, 2, 3, 4]);
    expect(store.rows.single.waitingForSelection, isTrue);

    // The owner can still select the real file later.
    await sync.deleteWal(remaining);
    expect(sync.testWals, isEmpty);
    expect(File('${dir.path}/remaining.bin').existsSync(), isFalse);
    expect(store.rows, isEmpty);
  });

  test('a matching stored path cannot authorize removing a file belonging to another owner', () async {
    await SharedPreferencesUtil().saveString('uid', 'alice');
    final expected = await uploaded('shared')
      ..ownerUid = 'legacy';
    final actual = await uploaded('shared')
      ..ownerUid = 'alice';
    final store = _MemoryStore()
      ..rows = [
        WalServerCancelTombstone(jobId: 'bp_job', ownerUid: 'alice', createdAt: 1, targetWalKeys: {walRowKey(expected)})
      ];
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => const SyncJobCancelResult(SyncJobCancelOutcome.cancelled));
    addTearDown(sync.stop);
    sync.testWals = [actual];
    await sync.reconcileUploadedWals();
    expect(sync.testWals, [actual]);
    expect(await File('${dir.path}/shared.bin').readAsBytes(), [1, 2, 3, 4]);
  });

  for (final grouped in [false, true]) {
    test('a detached selection must match the whole stored path (grouped $grouped)', () async {
      final sync = LocalWalSyncImpl(_Listener(),
          now: () => now,
          persistWals: (_) async {},
          serverCancelStore: _MemoryStore(),
          serverCancel: (_) async => fail('the stored path is different'));
      addTearDown(sync.stop);
      final current = await uploaded('audio');
      final stale = await uploaded('audio')
        ..filePath = 'previous/audio.bin';
      sync.testWals = [current];
      if (grouped) {
        await sync.deleteUploadedJobWals([stale], 'bp_job');
      } else {
        await sync.deleteWal(stale);
      }
      expect(sync.testWals, [current]);
      expect(await File('${dir.path}/audio.bin').readAsBytes(), [1, 2, 3, 4]);
    });
  }

  test('changing paths during the tombstone write cannot redirect a delete', () async {
    final selected = await uploaded('selected');
    await File('${dir.path}/replacement.bin').writeAsBytes([22]);
    final store = _MemoryStore()..onSave = () => selected.filePath = 'replacement.bin';
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => fail('the selected file changed'));
    addTearDown(sync.stop);
    sync.testWals = [selected];
    await sync.deleteWal(selected);
    expect(store.rows, isEmpty);
    expect(sync.testWals, [selected]);
    expect(await File('${dir.path}/replacement.bin').readAsBytes(), [22]);
    expect(await File('${dir.path}/selected.bin').readAsBytes(), [1, 2, 3, 4]);
  });

  test('an ambiguous stored key does not delete either row or cancel the job', () async {
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: _MemoryStore(),
        serverCancel: (_) async => fail('two rows name the same file'));
    addTearDown(sync.stop);
    final selected = await uploaded('audio');
    final other = await uploaded('audio');
    sync.testWals = [selected, other];
    await sync.deleteWal(selected);
    expect(sync.testWals, [selected, other]);
    expect(await File('${dir.path}/audio.bin').readAsBytes(), [1, 2, 3, 4]);
  });

  test('a late job answer cannot acknowledge a sibling re-uploaded after cancellation', () async {
    final listener = _Listener();
    final sibling = await uploaded('kept');
    final deleted = await uploaded('removed', offset: 30);
    late final LocalWalSyncImpl sync;
    sync = LocalWalSyncImpl(
      listener,
      now: () => now,
      persistWals: (_) async {},
      serverCancelStore: _MemoryStore(),
      serverCancel: (_) async => const SyncJobCancelResult(SyncJobCancelOutcome.cancelled),
      uploadGate: SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => null,
        uploader: (files,
                {onUploadProgress,
                conversationId,
                captureEvidence,
                recordingSessionId,
                audioStartSeconds,
                audioEndSeconds,
                claimLiveCapture = false,
                geolocation}) async =>
            UploadFilesResult.queued('bp_new'),
      ),
      jobStatusFetcher: (id) async {
        if (id == 'bp_job') {
          expect((await sync.deleteWal(deleted))?.outcome, SyncJobCancelOutcome.cancelled);
          expect(sibling.status, WalStatus.miss);
          await sync.syncWal(wal: sibling);
          expect(sibling.jobId, 'bp_new');
        }
        return SyncJobFetch(
            SyncJobFetchOutcome.ok,
            SyncJobStatusResponse(
                jobId: id,
                status: 'completed',
                result: SyncLocalFilesResponse(newConversationIds: [id], updatedConversationIds: [])));
      },
    );
    addTearDown(sync.stop);
    sync.testWals = [sibling, deleted];

    final stale = await sync.reconcileUploadedWals();
    expect(sibling.status, WalStatus.uploaded);
    expect(sibling.jobId, 'bp_new');
    expect(sibling.syncedAt, 0);
    expect(sibling.needsAudioProofForCleanup, isTrue);
    expect(listener.synced, isEmpty);
    expect(stale.newConversationIds, isEmpty);
    expect(await File('${dir.path}/kept.bin').readAsBytes(), [1, 2, 3, 4]);

    now = now.add(const Duration(minutes: 5));
    final current = await sync.reconcileUploadedWals();
    expect(current.newConversationIds, ['bp_new']);
    expect(sibling.status, WalStatus.synced);
    expect(listener.synced, [sibling.id]);
  });

  test('an already transcribed recording clears the tombstone and its siblings are acknowledged by the poll', () async {
    final store = _MemoryStore();
    final listener = _Listener();
    final polled = <String>[];
    final sync = LocalWalSyncImpl(listener,
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async =>
            const SyncJobCancelResult(SyncJobCancelOutcome.alreadyProcessed, conversationIds: ['conv-1']),
        jobStatusFetcher: (jobId) async {
          polled.add(jobId);
          return SyncJobFetch(
            SyncJobFetchOutcome.ok,
            SyncJobStatusResponse.fromJson({
              'job_id': jobId,
              'status': 'completed',
              'total_segments': 2,
              'processed_segments': 2,
              'successful_segments': 2,
              'result': {
                'new_memories': ['conv-1'],
                'updated_memories': [],
                'failed_segments': 0,
                'total_segments': 2
              },
            }),
          );
        });
    final deleted = await uploaded('a');
    final sibling = await uploaded('b', offset: 30);
    sync.testWals = [deleted, sibling];

    final result = await sync.deleteWal(deleted);
    expect(result?.outcome, SyncJobCancelOutcome.alreadyProcessed);
    expect(result?.conversationIds, ['conv-1']);
    expect(store.rows, isEmpty);
    expect(sibling.status, WalStatus.uploaded);

    await sync.reconcileUploadedWals();
    expect(polled, ['bp_job']);
    expect(sibling.status, WalStatus.synced);
    await sync.stop();
  });

  test('offline: the tombstone survives, the job is not polled, and a later pass finishes the cancel', () async {
    final store = _MemoryStore();
    final polled = <String>[];
    var answer = const SyncJobCancelResult(SyncJobCancelOutcome.retryLater);
    final asked = <String>[];
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (jobId) async {
          asked.add(jobId);
          return answer;
        },
        jobStatusFetcher: (jobId) async {
          polled.add(jobId);
          return const SyncJobFetch(SyncJobFetchOutcome.transient);
        });
    final deleted = await uploaded('a');
    final sibling = await uploaded('b', offset: 30);
    sync.testWals = [deleted, sibling];

    expect((await sync.deleteWal(deleted))?.outcome, SyncJobCancelOutcome.retryLater);
    expect(sync.testWals, [sibling]);
    expect(File('${dir.path}/a.bin').existsSync(), isFalse);
    expect(store.rows.single.jobId, 'bp_job');
    expect(store.rows.single.fenced, isFalse);

    // Inside the backoff window nothing is asked, and the shared job is never polled.
    await sync.reconcileUploadedWals();
    expect(asked, ['bp_job']);
    expect(polled, isEmpty);
    expect(sibling.status, WalStatus.uploaded);

    now = now.add(const Duration(days: 61));
    answer = const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
    await sync.reconcileUploadedWals();
    expect(asked, ['bp_job', 'bp_job']);
    expect(store.rows, isEmpty);
    expect(sibling.status, WalStatus.miss);
    expect(sibling.jobId, isNull);
    expect(polled, isEmpty);
    // The deleted recording is gone for good: nothing can re-upload it.
    expect(sync.testWals.map((w) => w.filePath), ['b.bin']);
    await sync.stop();
  });

  test('a failed local delete rolls back a new tombstone without cancelling the job', () async {
    final store = _MemoryStore();
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => fail('must not ask the server after a failed local delete'));
    final wal = await uploaded('a');
    await File('${dir.path}/a.bin').delete();
    await Directory('${dir.path}/a.bin').create();
    sync.testWals = [wal];

    expect((await sync.deleteWal(wal))?.outcome, SyncJobCancelOutcome.retryLater);
    expect(store.events, ['save:bp_job', 'save:']);
    expect(store.rows, isEmpty);
    expect(sync.testWals, [wal]);
    expect(wal.status, WalStatus.uploaded);
    expect(wal.jobId, 'bp_job');
    await sync.stop();
  });

  test('a fenced cancel only returns siblings, even if a delete target is still tracked', () async {
    final target = await uploaded('a');
    final sibling = await uploaded('b', offset: 30);
    await File('${dir.path}/a.bin').delete();
    await Directory('${dir.path}/a.bin').create();
    final store = _MemoryStore()
      ..rows = [
        WalServerCancelTombstone(jobId: 'bp_job', ownerUid: 'legacy', createdAt: 1, targetWalIds: {target.id})
      ];
    await SharedPreferencesUtil().saveString('uid', 'current-owner');
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        jobStatusFetcher: (_) async => fail('the delete target must stay out of status reconciliation'),
        serverCancel: (_) async => const SyncJobCancelResult(SyncJobCancelOutcome.cancelled));
    sync.testWals = [target, sibling];

    await sync.reconcileUploadedWals();

    expect(target.status, WalStatus.uploaded);
    expect(target.jobId, 'bp_job');
    expect(sibling.status, WalStatus.miss);
    expect(sibling.jobId, isNull);
    expect(store.rows.single.fenced, isTrue);
    await sync.stop();
  });

  test('a tombstone that cannot be saved keeps the recording instead of orphaning its server job', () async {
    final store = _MemoryStore()..failSaves = true;
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => fail('must not ask the server without a durable tombstone'));
    final wal = await uploaded('a');
    sync.testWals = [wal];
    expect((await sync.deleteWal(wal))?.outcome, SyncJobCancelOutcome.retryLater);
    expect(sync.testWals, [wal]);
    expect(File('${dir.path}/a.bin').existsSync(), isTrue);
    await sync.stop();
  });

  test('the server kill switch pauses the erase copy until the endpoint answers again', () async {
    ServerCancelPause.instance.reset();
    ServerCancelPause.instance.now = () => now;
    addTearDown(ServerCancelPause.instance.reset);
    final store = _MemoryStore();
    var answer = const SyncJobCancelResult(SyncJobCancelOutcome.paused);
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now, persistWals: (_) async {}, serverCancelStore: store, serverCancel: (_) async => answer);
    final wal = await uploaded('a');
    sync.testWals = [wal];
    expect((await sync.deleteWal(wal))?.outcome, SyncJobCancelOutcome.paused);
    expect(ServerCancelPause.instance.paused, isTrue);
    expect(store.rows.single.jobId, 'bp_job', reason: 'a paused cancel is retried once the switch is back on');
    // An outage says nothing about the switch.
    answer = const SyncJobCancelResult(SyncJobCancelOutcome.retryLater);
    now = now.add(const Duration(minutes: 10));
    await sync.reconcileUploadedWals();
    expect(ServerCancelPause.instance.paused, isTrue);
    // The endpoint answers again: the switch is on, and the erase copy returns.
    answer = const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
    now = now.add(const Duration(hours: 7));
    await sync.reconcileUploadedWals();
    expect(ServerCancelPause.instance.paused, isFalse);
    expect(store.rows, isEmpty);
    await sync.stop();
  });

  test('recordings that never reached the server delete locally without a server call', () async {
    final store = _MemoryStore();
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => fail('nothing to cancel'));
    final pending = await uploaded('a', status: WalStatus.miss);
    final synced = await uploaded('b', status: WalStatus.synced, offset: 30);
    sync.testWals = [pending, synced];
    expect(await sync.deleteWal(pending), isNull);
    expect(await sync.deleteWal(synced), isNull);
    expect(sync.testWals, isEmpty);
    expect(store.events, isEmpty);
    await sync.stop();
  });

  test('another account\'s tombstone is never sent with this account\'s credentials', () async {
    await SharedPreferencesUtil().saveString('uid', 'current-owner');
    final store = _MemoryStore()
      ..rows = [
        WalServerCancelTombstone(
            jobId: 'bp_foreign', ownerUid: 'previous-owner', createdAt: now.millisecondsSinceEpoch ~/ 1000)
      ];
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (_) async => fail('foreign tombstone'),
        jobStatusFetcher: (_) async => const SyncJobFetch(SyncJobFetchOutcome.transient));
    sync.testWals = [];
    await sync.reconcileUploadedWals();
    expect(store.rows.single.jobId, 'bp_foreign');
    await sync.stop();
  });

  test('tombstones persist across restarts in preferences', () async {
    final store = PreferencesWalServerCancelStore();
    expect(await store.load(), isEmpty);
    const tombstone = WalServerCancelTombstone(
        jobId: 'bp_job', ownerUid: 'u', createdAt: 5, attempts: 2, fenced: true, targetWalIds: {'deleted-recording'});
    expect(await store.save([tombstone]), isTrue);
    final loaded = (await PreferencesWalServerCancelStore().load()).single;
    expect(loaded.toJson(), tombstone.toJson());
  });

  test('grouped uploaded deletion records all selected targets before cancel so fenced replies never requeue them',
      () async {
    final store = _MemoryStore();
    final calls = <String>[];
    final sync = LocalWalSyncImpl(_Listener(),
        now: () => now,
        persistWals: (_) async {},
        serverCancelStore: store,
        serverCancel: (jobId) async {
          calls.add(jobId);
          return const SyncJobCancelResult(SyncJobCancelOutcome.erasurePending);
        });
    final first = await uploaded('a');
    final second = await uploaded('b', offset: 10);
    final unselectedSibling = await uploaded('c', offset: 20);
    sync.testWals = [first, second, unselectedSibling];

    final result = await sync.deleteUploadedJobWals([first, second], 'bp_job');

    expect(result?.outcome, SyncJobCancelOutcome.erasurePending);
    expect(calls, ['bp_job']);
    expect(sync.testWals, [unselectedSibling]);
    expect(File('${dir.path}/a.bin').existsSync(), isFalse);
    expect(File('${dir.path}/b.bin').existsSync(), isFalse);
    expect(File('${dir.path}/c.bin').existsSync(), isTrue);
    expect(first.status, WalStatus.uploaded);
    expect(second.status, WalStatus.uploaded);
    expect(unselectedSibling.status, WalStatus.miss);
    expect(unselectedSibling.jobId, isNull);
    expect(store.rows.single.jobId, 'bp_job');
    expect(store.rows.single.fenced, isTrue);
    expect(store.rows.single.targetWalKeys, {walRowKey(first), walRowKey(second)});
    expect(store.rows.single.targetWalIds, isEmpty);
    await sync.stop();
  });
}
