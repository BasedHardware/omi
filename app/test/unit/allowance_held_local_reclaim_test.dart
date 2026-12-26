import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/capture/phone_transcription_choice.dart';
import 'package:omi/services/experiments/on_device_runner_gate.dart';
import 'package:omi/services/experiments/phone_first_gate.dart';
import 'package:omi/services/on_device/on_device_engine.dart';
import 'package:omi/services/on_device/on_device_overflow_intake.dart';
import 'package:omi/services/on_device/on_device_runner.dart';
import 'package:omi/services/on_device/on_device_settings.dart';
import 'package:omi/services/on_device/on_device_transcription_controller.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/wal_file_manager.dart';

import '../support/on_device_fakes.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _Auth implements AuthTokenGateway {
  @override
  AuthUserSnapshot? currentUser = const AuthUserSnapshot(uid: 'owner-a');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async => null;

  @override
  Future<void> signOut() async {}
}

class _MemoryCancelStore implements WalServerCancelStore {
  List<WalServerCancelTombstone> items = [];

  @override
  Future<List<WalServerCancelTombstone>> load() async => [...items];

  @override
  Future<bool> save(List<WalServerCancelTombstone> tombstones) async {
    items = [...tombstones];
    return true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late _Auth auth;
  final now = DateTime.utc(2026, 12, 13, 4);
  final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;

  setUp(() async {
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().uid = 'owner-a';
    AuthService.installLocalHarnessTokenGateway(auth = _Auth());
    AuthService.instance.markAuthenticatedUser('owner-a');
    OnDeviceRunnerGate.debugForce = true;
    PhoneFirstGate.debugForce = true;
    PhoneFirst.debugReset();
    resetOnDeviceOverflowIntakeForTesting();
    dir = await Directory.systemTemp.createTemp('allowance_reclaim_');
    await SharedPreferencesUtil().saveString('batchAudioDir', dir.path);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
    await WalFileManager.init();
  });

  tearDown(() async {
    LiveWalReceipt.syncDirectoryForTesting = null;
    OnDeviceRunnerGate.debugReset();
    PhoneFirstGate.debugReset();
    PhoneFirst.debugReset();
    AnalyticsManager.resetForTesting();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  File writePcmWal(String name, {int frames = 1000}) {
    final builder = BytesBuilder();
    for (var i = 0; i < frames; i++) {
      builder.add((ByteData(4)..setUint32(0, 320, Endian.little)).buffer.asUint8List());
      builder.add(Uint8List(320));
    }
    final file = File('${dir.path}/$name');
    file.writeAsBytesSync(builder.takeBytes());
    return file;
  }

  Wal heldUploadedWal(
    String name, {
    required String jobId,
    int? start,
    String ownerUid = 'owner-a',
    String? conversationId,
    bool serverHeld = false,
    bool keptForTranscriptRecovery = false,
    bool recordWaitCopy = false,
  }) =>
      Wal(
        timerStart: start ?? nowSeconds - 3600,
        codec: BleAudioCodec.pcm16,
        seconds: 10,
        status: WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: name,
        ownerUid: ownerUid,
        jobId: jobId,
        allowanceHeldUntil: nowSeconds + 86400,
        conversationId: conversationId,
        serverHeld: serverHeld,
        keptForTranscriptRecovery: keptForTranscriptRecovery,
        recordWaitCopy: recordWaitCopy,
      );

  test('reclaimedServerJobId persists through JSON and updates persistentFingerprint', () {
    final a = heldUploadedWal('a.bin', jobId: 'bp_1');
    final b = heldUploadedWal('a.bin', jobId: 'bp_1')..reclaimedServerJobId = 'bp_1';
    expect(b.persistentFingerprint, isNot(a.persistentFingerprint));
    final roundTrip = Wal.fromJson(b.toJson());
    expect(roundTrip.reclaimedServerJobId, 'bp_1');
    expect(a.toJson().containsKey('reclaimed_server_job_id'), isFalse);
  });

  test('reclaim moves allowance_held uploaded WALs, preserves bytes, enforces owner isolation, and is idempotent',
      () async {
    final fileA = writePcmWal('a.bin');
    final bytesBefore = fileA.readAsBytesSync();
    writePcmWal('b.bin');
    writePcmWal('live.bin');
    writePcmWal('server_held.bin');

    final mine = heldUploadedWal('a.bin', jobId: 'bp_mine', ownerUid: 'owner-a');
    final foreign = heldUploadedWal('b.bin', jobId: 'bp_foreign', ownerUid: 'owner-b');
    final liveLinked = heldUploadedWal('live.bin', jobId: 'bp_live', ownerUid: 'owner-a', conversationId: 'conv-17');
    final permanentlyHeld = heldUploadedWal('server_held.bin', jobId: 'bp_perm', ownerUid: 'owner-a', serverHeld: true);

    final cancelStore = _MemoryCancelStore();
    final cancelledJobs = <String>[];
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      persistWals: (_) async {},
      serverCancelStore: cancelStore,
      serverCancel: (jobId) async {
        cancelledJobs.add(jobId);
        return const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
      },
    )..testWals = [mine, foreign, liveLinked, permanentlyHeld];

    final count1 = await sync.reclaimAllowanceHeldForOnDevice();
    expect(count1, 1);

    // Owner's held WAL moved to local custody, server job preserved for post-confirm cancel.
    expect(mine.status, WalStatus.miss);
    expect(mine.jobId, isNull);
    expect(mine.reclaimedServerJobId, 'bp_mine');
    expect(mine.onDeviceOnly, isTrue);
    expect(mine.keptForAllowance, isTrue);
    expect(mine.capturedOnDeviceOnly, isFalse);
    expect(mine.allowanceHeldUntil, 0);
    expect(mine.processing, WalProcessing.phoneAllowance);
    // Bytes on disk and server job are both untouched before confirmation.
    expect(fileA.readAsBytesSync(), bytesBefore);
    expect(cancelStore.items, isEmpty);
    expect(cancelledJobs, isEmpty);

    // Cross-account, linked live-lane copy, and permanently held rows are untouched.
    expect(foreign.status, WalStatus.uploaded);
    expect(foreign.jobId, 'bp_foreign');
    expect(liveLinked.status, WalStatus.uploaded);
    expect(liveLinked.jobId, 'bp_live');
    expect(permanentlyHeld.status, WalStatus.uploaded);
    expect(permanentlyHeld.jobId, 'bp_perm');

    // Repeat call is idempotent.
    final count2 = await sync.reclaimAllowanceHeldForOnDevice();
    expect(count2, 0);

    // Releasing back to cloud before transcription clears reclaimedServerJobId with no cancel.
    final released = await sync.releaseKeptAudioForUpload();
    expect(released, 1);
    expect(mine.onDeviceOnly, isFalse);
    expect(mine.keptForAllowance, isFalse);
    expect(mine.reclaimedServerJobId, isNull);
    expect(cancelStore.items, isEmpty);
    expect(cancelledJobs, isEmpty);
    await sync.stop();
  });

  test('reclaims a hold the server reports by its reason alone, with no retry time', () async {
    final bytes = writePcmWal('held.bin').readAsBytesSync();
    writePcmWal('transcribing.bin');
    final held = heldUploadedWal('held.bin', jobId: 'bp_held')
      ..allowanceHeldUntil = 0
      ..allowanceHeld = true;
    final transcribing = heldUploadedWal('transcribing.bin', jobId: 'bp_busy', start: nowSeconds - 1800)
      ..allowanceHeldUntil = 0;
    final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [held, transcribing];

    expect(await sync.reclaimAllowanceHeldForOnDevice(), 1);
    expect((held.status, held.onDeviceOnly, held.keptForAllowance), (WalStatus.miss, true, true));
    expect((held.allowanceHeldByServer, held.reclaimedServerJobId), (false, 'bp_held'));
    expect(File('${dir.path}/held.bin').readAsBytesSync(), bytes);
    expect((transcribing.status, transcribing.jobId), (WalStatus.uploaded, 'bp_busy'));
  });

  test('after a reload takes only rows whose recorded owner is the signed-in account', () async {
    final owners = <String, String?>{'mine': 'owner-a', 'none': null, 'shared': 'legacy', 'foreign': 'owner-b'};
    final rows = <String, Wal>{};
    var start = nowSeconds - 7200;
    for (final MapEntry(key: kind, value: owner) in owners.entries) {
      writePcmWal('$kind.bin');
      rows[kind] = heldUploadedWal('$kind.bin', jobId: 'bp_$kind', start: start += 600)
        ..ownerUid = owner
        ..allowanceHeldUntil = 0
        ..allowanceHeld = true;
    }
    expect(await WalFileManager.saveWals(rows.values.toList()), isTrue);

    Future<Map<String, Wal>> stored() async =>
        {for (final wal in await WalFileManager.loadWals()) wal.filePath!.split('/').last.split('.').first: wal};
    final before = await stored();
    expect({for (final row in before.entries) row.key: row.value.ownerUid}, owners);

    final sync = LocalWalSyncImpl(_Listener(), now: () => now);
    await sync.loadForOnDeviceWorker();
    expect(await sync.reclaimAllowanceHeldForOnDevice(), 1);
    await sync.stop();

    final after = await stored();
    expect(after.keys.toSet(), owners.keys.toSet());
    expect((after['mine']!.status, after['mine']!.reclaimedServerJobId), (WalStatus.miss, 'bp_mine'));
    for (final kind in ['none', 'shared', 'foreign']) {
      expect(after[kind]!.toJson(), before[kind]!.toJson(), reason: kind);
      expect((after[kind]!.status, after[kind]!.jobId), (WalStatus.uploaded, 'bp_$kind'));
      expect(File('${dir.path}/$kind.bin').existsSync(), isTrue);
    }
  });

  for (final (name, unsettle) in <(String, void Function())>[
    ('nobody is signed in', () => SharedPreferencesUtil().uid = ''),
    ('only the remembered account is left', () => AuthService.instance.handleAuthUserChanged(null)),
    (
      'another account signed in and is not remembered yet',
      () {
        auth.currentUser = const AuthUserSnapshot(uid: 'owner-b');
        AuthService.instance.handleAuthUserChanged('owner-b');
      }
    ),
  ]) {
    test('leaves held audio for the next pass when $name', () async {
      final mine = heldUploadedWal('mine.bin', jobId: 'bp_mine');
      final shared = heldUploadedWal('shared.bin', jobId: 'bp_shared', ownerUid: 'legacy', start: nowSeconds - 1800);
      final before = [mine.toJson(), shared.toJson()];
      final sync = LocalWalSyncImpl(_Listener(), persistWals: (_) async {})..testWals = [mine, shared];
      unsettle();
      expect(await sync.reclaimAllowanceHeldForOnDevice(), 0);
      expect([mine.toJson(), shared.toJson()], before);

      SharedPreferencesUtil().uid = 'owner-a';
      auth.currentUser = const AuthUserSnapshot(uid: 'owner-a');
      AuthService.instance.handleAuthUserChanged('owner-a');
      expect(await sync.reclaimAllowanceHeldForOnDevice(), 1);
      expect((mine.status, shared.status), (WalStatus.miss, WalStatus.uploaded));
    });
  }

  test('server job is cancelled ONLY after ALL sibling WALs sharing that bp job commit confirmed transcripts',
      () async {
    writePcmWal('s1.bin');
    writePcmWal('s2.bin');
    final w1 = heldUploadedWal('s1.bin', jobId: 'bp_shared', start: nowSeconds - 7200);
    final w2 = heldUploadedWal('s2.bin', jobId: 'bp_shared', start: nowSeconds - 3600);

    final cancelStore = _MemoryCancelStore();
    final cancelledJobs = <String>[];
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      persistWals: (_) async {},
      serverCancelStore: cancelStore,
      serverCancel: (jobId) async {
        cancelledJobs.add(jobId);
        return const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
      },
    )..testWals = [w1, w2];

    expect(await sync.reclaimAllowanceHeldForOnDevice(), 2);

    // Confirm only w1 first: w2 is still pending, so server bytes for bp_shared MUST stay intact.
    final ok1 = await sync.persistOnDeviceConversation(
      w1,
      {
        'id': 'conv-1',
        'created_at': now.toIso8601String(),
        'structured': {'title': 'First'}
      },
      sync.sessionGeneration,
      serverConfirmed: true,
    );
    expect(ok1, isTrue);
    await Future<void>.delayed(Duration.zero);
    expect(cancelStore.items, isEmpty);
    expect(cancelledJobs, isEmpty);
    expect(w1.reclaimedServerJobId, 'bp_shared');

    // Confirm w2: now all siblings of bp_shared are confirmed, so server cancel fires once.
    final ok2 = await sync.persistOnDeviceConversation(
      w2,
      {
        'id': 'conv-2',
        'created_at': now.toIso8601String(),
        'structured': {'title': 'Second'}
      },
      sync.sessionGeneration,
      serverConfirmed: true,
    );
    expect(ok2, isTrue);
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(cancelledJobs, ['bp_shared']);
    expect(w1.reclaimedServerJobId, isNull);
    expect(w2.reclaimedServerJobId, isNull);
    // Local WAL files are preserved (tombstone targetWalIds is empty).
    expect(File('${dir.path}/s1.bin').existsSync(), isTrue);
    expect(File('${dir.path}/s2.bin').existsSync(), isTrue);
    await sync.stop();
  });

  test('OnDeviceRunner reclaims, renders confirmed Home conversation, cancels server job, and is idempotent on rerun',
      () async {
    final file = writePcmWal('held_sync.bin');
    final bytesBefore = file.readAsBytesSync();
    final wal = heldUploadedWal('held_sync.bin', jobId: 'bp_661');

    // Simulate user choosing local processing via existing PhoneTranscriptionChoice.
    await PhoneTranscriptionChoice.adopt(
      const CustomSttConfig(provider: SttProvider.onDeviceWhisper, sendRawAudioToOmi: false),
      SharedPreferencesUtil(),
    );

    final cancelStore = _MemoryCancelStore();
    final cancelledJobs = <String>[];
    final sync = LocalWalSyncImpl(
      _Listener(),
      now: () => now,
      persistWals: (_) async {},
      serverCancelStore: cancelStore,
      serverCancel: (jobId) async {
        cancelledJobs.add(jobId);
        return const SyncJobCancelResult(SyncJobCancelOutcome.cancelled);
      },
    );
    await sync.loadForOnDeviceWorker();
    sync.testWals = [wal];

    final controller = OnDeviceTranscriptionController(model: FakeOnDeviceModel(), power: FakePhonePowerSource());
    controller.debugActivate(
      settings: const OnDeviceSettings(enabled: false, keepEverythingOnDevice: false),
      storefront: false,
      phoneFirst: true,
    );

    final published = <ServerConversation>[];
    final postedSessions = <String>[];
    var failUpload = true;

    Future<http.Response> fakeSend(ApiRequest req) async {
      if (req.method == 'POST' && req.url.endsWith('v1/conversations/from-segments')) {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        postedSessions.add(body['client_session_id'] as String);
        if (failUpload) return http.Response('{"detail":"temporary error"}', 503);
        return http.Response(jsonEncode({'id': 'srv-conv-661'}), 200);
      }
      if (req.method == 'GET' && req.url.contains('v1/conversations/srv-conv-661')) {
        final cloud = ServerConversation(
          id: 'srv-conv-661',
          createdAt: now,
          startedAt: now,
          finishedAt: now.add(const Duration(seconds: 10)),
          structured: Structured('Recovered Dec 12 Conversation', 'Confirmed local transcript'),
          transcriptSegments: [
            TranscriptSegment(
              id: '0',
              text: 'Hello from recovered audio.',
              speaker: 'SPEAKER_00',
              isUser: false,
              personId: null,
              start: 0.0,
              end: 2.0,
              translations: const [],
              sttProvider: 'on_device:synthetic',
            ),
          ],
          source: ConversationSource.omi,
        );
        return http.Response(jsonEncode(cloud.toJson()), 200);
      }
      return http.Response('not found', 404);
    }

    final runner = OnDeviceRunner(
      sync: sync,
      controller: controller,
      publish: published.add,
      cloudBaseUrl: 'https://api.example.com/',
      send: fakeSend,
      transcribeChunk: (_, __) async => const OnDeviceBatchResult(
        engine: 'synthetic',
        text: 'Hello from recovered audio.',
        words: [OnDeviceWord('Hello from recovered audio.', 0, 2)],
      ),
    );

    // First run fails upload (503): bytes AND server job MUST remain preserved!
    await runner.run(transcribeNow: true);
    expect(published, isEmpty);
    expect(wal.onDeviceConversation, isNull);
    expect(wal.reclaimedServerJobId, 'bp_661');
    expect(cancelledJobs, isEmpty);
    expect(file.readAsBytesSync(), bytesBefore);

    // Second run succeeds: Home conversation renders, server job cancelled, idempotent session id.
    failUpload = false;
    await runner.run(transcribeNow: true);
    await Future<void>.delayed(const Duration(milliseconds: 20));
    expect(published.length, 1);
    expect(published.single.id, 'srv-conv-661');
    expect(published.single.structured.title, 'Recovered Dec 12 Conversation');
    expect(postedSessions.length, 2);
    expect(postedSessions[0], postedSessions[1]); // deterministic idempotent client_session_id
    expect(cancelledJobs, ['bp_661']);
    expect(wal.reclaimedServerJobId, isNull);

    // Third run is a no-op: no duplicate upload, no duplicate conversation, no second cancel.
    await runner.run(transcribeNow: true);
    expect(published.length, 1);
    expect(postedSessions.length, 2);
    expect(cancelledJobs, ['bp_661']);

    runner.dispose();
    controller.dispose();
    await sync.stop();
  });
}
