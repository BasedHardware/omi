import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart' show orphanRecoveryWindowSeconds, serverSyncLookbackSeconds;
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// #28256: a recording the server answers with 409 `sync_batch_privacy_blocked` was posted
/// again every 5 to 60 seconds for good. Its row now carries a wait: 15 minutes, then twice
/// as long each time up to six hours. The audio stays `miss`, on the phone and in the queue,
/// and every other answer keeps the retry behaviour it had.

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

const _privacyBlocked =
    SyncUploadHttpException(409, 'Upload failed unexpectedly', serverCode: 'sync_batch_privacy_blocked');

http.Response _response(int status, String body, {Map<String, String> headers = const {}}) =>
    http.Response(body, status, headers: headers);

void main() {
  late DateTime now;
  int nowSeconds() => now.millisecondsSinceEpoch ~/ 1000;

  Wal row(String name, {int ageSeconds = 300, WalStatus status = WalStatus.miss}) => Wal(
        timerStart: nowSeconds() - ageSeconds,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: status,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: name,
      );

  /// One refusal with no cutoff in reach.
  void refuse(Wal wal, {int? retryAfterSeconds}) => wal.noteRefusalWait(
        nowSeconds: nowSeconds(),
        retryAfterSeconds: retryAfterSeconds,
        latestRetrySeconds: nowSeconds() + 365 * 86400,
      );

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().saveString('uid', 'refusal-owner');
    SyncRateLimiter.instance.clear();
    now = DateTime.utc(2026, 12, 12, 12);
  });

  group('which refusals are paced', () {
    test('only 409 sync_batch_privacy_blocked', () {
      expect(isPacedUploadRefusal(_privacyBlocked), isTrue);
      final blocked = SyncUploadHttpException.unhandled(_response(
        409,
        '{"code":"sync_batch_privacy_blocked","detail":"Capture is unavailable for server processing"}',
      ));
      expect(isPacedUploadRefusal(blocked), isTrue);
      expect(blocked.reasonCode, isNull, reason: 'the ledger and the cooldown read only closed tokens');
      expect(blocked.toString(), isNot(contains('Capture is unavailable')));
    });

    test('every other answer is not, whatever its status or code', () {
      for (final error in <Object>[
        const SyncUploadHttpException(409, 'no code'),
        const SyncUploadHttpException(409, 'other', serverCode: 'sync_content_retry_later'),
        const SyncUploadHttpException(409, 'other', serverCode: 'sync_repair_bundle_changed'),
        const SyncUploadHttpException(409, 'other', serverCode: 'end_checkpoint_owner_mismatch'),
        const SyncUploadHttpException(422, 'other', serverCode: 'capture_manifest_mismatch'),
        const SyncUploadHttpException(422, 'wrong status', serverCode: 'sync_batch_privacy_blocked'),
        const SyncUploadHttpException(400, 'wrong status', serverCode: 'sync_batch_privacy_blocked'),
        const SyncUploadHttpException(425, 'too early'),
        const SyncUploadHttpException(423, 'locked'),
        const SyncUploadHttpException(404, 'gone'),
        const SyncUploadHttpException(503, 'busy'),
        SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, statusCode: 409),
        const SocketException('offline'),
      ]) {
        expect(isPacedUploadRefusal(error), isFalse, reason: '$error');
      }
      final unknownCode = SyncUploadHttpException.unhandled(_response(409, '{"code":"something_new"}'));
      expect(isPacedUploadRefusal(unknownCode), isFalse);
    });
  });

  group('the wait on one row', () {
    test('starts at 15 minutes, doubles, and stays at six hours', () {
      final wal = row('blocked.bin');
      for (final minutes in [15, 30, 60, 120, 240, 360, 360, 360]) {
        refuse(wal);
        expect(wal.refusalWaitSeconds, minutes * 60);
        now = now.add(Duration(minutes: minutes) - const Duration(seconds: 1));
        expect(wal.refusalWaitHolds(nowSeconds()), isTrue, reason: 'held until the last second of $minutes min');
        now = now.add(const Duration(seconds: 1));
        expect(wal.refusalWaitHolds(nowSeconds()), isFalse, reason: 'due again after $minutes min');
      }
    });

    test('the first wait is the server Retry-After, kept between 30 seconds and six hours', () {
      final expected = {60: 60, 1: 30, 7 * 86400: 6 * 3600, 0: 15 * 60, -5: 15 * 60};
      for (final entry in expected.entries) {
        final wal = row('file.bin');
        refuse(wal, retryAfterSeconds: entry.key);
        expect(wal.refusalWaitSeconds, entry.value, reason: 'Retry-After ${entry.key}');
      }
      final wal = row('later.bin');
      for (final seconds in [60, 120, 240, 480, 960, 1920, 3840, 7680, 15360, 21600, 21600]) {
        refuse(wal, retryAfterSeconds: 60);
        expect(wal.refusalWaitSeconds, seconds, reason: 'the same answer still grows the wait');
        now = now.add(Duration(seconds: seconds));
      }
    });

    test('a refusal inside the wait (a deliberate upload) keeps the deadline and the step', () {
      final wal = row('file.bin');
      refuse(wal);
      final until = wal.refusalWaitUntil;
      now = now.add(const Duration(minutes: 5));
      refuse(wal);
      refuse(wal, retryAfterSeconds: 3600);
      expect(wal.refusalWaitUntil, until);
      expect(wal.refusalWaitSeconds, 15 * 60);
    });

    test('clearing it starts the next refusal from 15 minutes again', () {
      final wal = row('file.bin');
      for (var i = 0; i < 4; i++) {
        refuse(wal);
        now = now.add(const Duration(hours: 6));
      }
      expect(wal.refusalWaitSeconds, 2 * 3600);
      wal.clearRefusalWait();
      expect(wal.refusalWaitUntil, 0);
      expect(wal.refusalWaitSeconds, 0);
      refuse(wal);
      expect(wal.refusalWaitSeconds, 15 * 60);
    });

    test('a status change ends it', () {
      for (final status in [WalStatus.uploaded, WalStatus.synced, WalStatus.uploadRejected, WalStatus.corrupted]) {
        final wal = row('file.bin');
        refuse(wal);
        wal.status = status;
        expect(wal.refusalWaitUntil, 0, reason: '$status');
        expect(wal.refusalWaitSeconds, 0, reason: '$status');
        wal.status = WalStatus.miss;
        expect(wal.refusalWaitHolds(nowSeconds()), isFalse, reason: 'back to miss after $status');
      }
    });

    test('the wait ends at the latest retry time, and none is set once that has passed', () {
      final wal = row('old.bin');
      wal.noteRefusalWait(nowSeconds: nowSeconds(), latestRetrySeconds: nowSeconds() + 600);
      expect(wal.refusalWaitUntil, nowSeconds() + 600, reason: 'ten minutes, not fifteen');
      expect(wal.refusalWaitHolds(nowSeconds() + 599), isTrue);
      expect(wal.refusalWaitHolds(nowSeconds() + 600), isFalse);

      now = now.add(const Duration(minutes: 10));
      wal.noteRefusalWait(nowSeconds: nowSeconds(), latestRetrySeconds: nowSeconds());
      expect(wal.refusalWaitUntil, 0);
      expect(wal.refusalWaitSeconds, 0);
      expect(wal.refusalWaitHolds(nowSeconds()), isFalse);
    });

    test('a clock that moved back does not stretch the wait; one that moved forward ends it', () {
      final wal = row('file.bin');
      refuse(wal);
      now = now.subtract(const Duration(hours: 1));
      expect(wal.refusalWaitHolds(nowSeconds()), isFalse,
          reason: 'the deadline is 75 minutes away on a 15 minute wait');
      now = now.add(const Duration(hours: 1, minutes: 14));
      expect(wal.refusalWaitHolds(nowSeconds()), isTrue, reason: 'the clock came back inside the wait');

      now = now.add(const Duration(days: 1));
      expect(wal.refusalWaitHolds(nowSeconds()), isFalse);
      refuse(wal);
      expect(wal.refusalWaitSeconds, 30 * 60, reason: 'the next refusal still doubles');
    });
  });

  group('the wait lives on the WAL row', () {
    test('a restart restores the deadline and how far the wait had grown', () {
      final wal = row('kept.bin');
      refuse(wal);
      now = now.add(const Duration(minutes: 15));
      refuse(wal);

      final json = wal.toJson();
      expect(json['refusal_wait_until'], nowSeconds() + 30 * 60);
      expect(json['refusal_wait_seconds'], 30 * 60);
      final restarted = Wal.fromJson(json);
      expect(restarted.refusalWaitHolds(nowSeconds()), isTrue);
      now = now.add(const Duration(minutes: 30));
      expect(restarted.refusalWaitHolds(nowSeconds()), isFalse);
      refuse(restarted);
      expect(restarted.refusalWaitSeconds, 60 * 60);
    });

    test('a row with no wait writes neither key, and a change of either reaches the index', () {
      final wal = row('file.bin');
      expect(wal.toJson().keys, isNot(contains('refusal_wait_until')));
      expect(wal.toJson().keys, isNot(contains('refusal_wait_seconds')));
      final before = wal.persistentFingerprint;
      refuse(wal);
      final held = wal.persistentFingerprint;
      expect(held, isNot(before));
      wal.clearRefusalWait();
      expect(wal.persistentFingerprint, before);
    });

    test('stored values on a row that is not pending, or half a pair, are dropped', () {
      final json = (row('file.bin')..noteRefusalWait(nowSeconds: nowSeconds(), latestRetrySeconds: nowSeconds() + 9999))
          .toJson();
      for (final status in ['uploaded', 'synced', 'uploadRejected']) {
        final loaded = Wal.fromJson({...json, 'status': status});
        expect(loaded.refusalWaitUntil, 0, reason: status);
        expect(loaded.refusalWaitSeconds, 0, reason: status);
      }
      for (final broken in [
        {...json}..remove('refusal_wait_seconds'),
        {...json}..remove('refusal_wait_until'),
        {...json, 'refusal_wait_until': 'soon'},
        {...json, 'refusal_wait_seconds': -1},
      ]) {
        final loaded = Wal.fromJson(broken);
        expect(loaded.refusalWaitHolds(nowSeconds()), isFalse, reason: '$broken');
        expect(loaded.refusalWaitUntil, 0);
        expect(loaded.refusalWaitSeconds, 0);
      }
    });

    test('a new file with the same name, or the row of another account, inherits nothing', () async {
      final wal = row('reused.bin')..ownerUid = 'refusal-owner';
      refuse(wal);
      expect(wal.refusalWaitHolds(nowSeconds()), isTrue);

      expect(row('reused.bin').refusalWaitHolds(nowSeconds()), isFalse);
      expect((row('reused.bin')..ownerUid = 'someone-else').refusalWaitHolds(nowSeconds()), isFalse);
      final preferences = await SharedPreferences.getInstance();
      expect(preferences.getKeys().where((key) => key.toLowerCase().contains('refusal')), isEmpty);
    });
  });

  group('Recording Upload Failed', () {
    Map<String, dynamic> payload({String failureClass = 'refused', String? serverCode}) =>
        RecordingUploadTelemetry.failedPayload(
          attemptId: 'attempt',
          recordingId: null,
          fileCount: 1,
          totalBytes: 10,
          claimsLiveCapture: false,
          durationSeconds: 1,
          failureClass: failureClass,
          serverCode: serverCode,
        );

    test('a 4xx the server answered is refused; a rate limit never is', () {
      expect(RecordingUploadTelemetry.failureClass(_privacyBlocked), 'refused');
      for (final status in [400, 402, 404, 409, 413, 422, 425]) {
        expect(RecordingUploadTelemetry.failureClass(SyncUploadHttpException(status, 'no')), 'refused',
            reason: '$status');
      }
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(429, 'slow down')), 'rate_limited');
      expect(
        RecordingUploadTelemetry.failureClass(SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle)),
        'rate_limited',
      );
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(401, 'auth')), 'authentication');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(403, 'auth')), 'authentication');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(408, 'slow')), 'unknown');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(503, 'busy')), 'server');
      expect(RecordingUploadTelemetry.failureClass(StateError('anything else')), 'unknown');
    });

    test('server_code is sent for a known code and omitted for anything else', () {
      for (final code in ['sync_batch_privacy_blocked', 'audio_decode_failed', 'capture_manifest_mismatch']) {
        expect(payload(serverCode: code), containsPair('server_code', code));
      }
      for (final code in [null, '', 'patient_alice_123', 'something_new', 'Audio could not be decoded', 'UPPER']) {
        expect(payload(serverCode: code).containsKey('server_code'), isFalse, reason: '$code');
      }
      expect(payload(failureClass: 'made_up'), containsPair('failure_class', 'unknown'));
    });

    test('a body code outside the list never leaves the response parser', () {
      for (final body in [
        '{"detail":{"code":"patient_alice_123"}}',
        '{"code":"patient_alice_123"}',
        '{"code":"Capture is unavailable for server processing"}',
        '{"code":42}',
        '{"detail":"no code at all"}',
        'not json',
      ]) {
        expect(SyncUploadHttpException.unhandled(_response(409, body)).serverCode, isNull, reason: body);
      }
      expect(
        SyncUploadHttpException.unhandled(_response(422, '{"detail":{"code":"capture_manifest_mismatch"}}')).serverCode,
        'capture_manifest_mismatch',
        reason: 'a FastAPI detail object carries the same code',
      );
      const decodeFailed = SyncUploadRefusalBody(code: 'audio_decode_failed', detail: 'Audio could not be decoded');
      expect(decodeFailed.reasonCode, 'server_refused', reason: 'the ledger token of a 400 is unchanged');
      expect(decodeFailed.serverCode, 'audio_decode_failed');
    });

    test('every listed code is one the backend upload routes answer with', () {
      final source = File('../backend/utils/sync/upload_response_attribution.py').readAsStringSync();
      final list = RegExp(r'BODY_CODES = frozenset\(\s*\{(.*?)\}\s*\)', dotAll: true).firstMatch(source)!.group(1)!;
      final backend = RegExp(r"'([a-z0-9_]+)'").allMatches(list).map((match) => match.group(1)!).toSet();
      expect(backend, contains('sync_batch_privacy_blocked'));
      expect(syncUploadServerCodes.difference(backend), isEmpty);
    });

    test('the gate reports the refusal with its class and code', () async {
      final events = <({String name, Map<String, dynamic> properties})>[];
      final gate = SyncUploadGate(
        limiter: SyncRateLimiter.instance,
        fairUseStatusLoader: () async => null,
        clock: () => now,
        attemptIdFactory: () => 'attempt',
        telemetryEmitter: (name, properties) => events.add((name: name, properties: properties)),
        uploader: (files,
                {onUploadProgress,
                conversationId,
                captureEvidence,
                recordingSessionId,
                audioStartSeconds,
                audioEndSeconds,
                claimLiveCapture = false,
                geolocation}) async =>
            throw _privacyBlocked,
      );
      await expectLater(
        gate.upload([File('/wals/blocked.bin')], conversationId: 'recording-1'),
        throwsA(same(_privacyBlocked)),
      );
      expect(events.map((event) => event.name), [
        RecordingUploadTelemetry.startedEvent,
        RecordingUploadTelemetry.failedEvent,
      ]);
      expect(events[1].properties, {
        'upload_attempt_id': 'attempt',
        'recording_id': 'recording-1',
        'file_count': 1,
        'total_bytes': 0,
        'claims_live_capture': false,
        'held_for_user': false,
        'upload_source': 'offline_audio_queue',
        'duration_seconds': 0.0,
        'failure_class': 'refused',
        'server_code': 'sync_batch_privacy_blocked',
      });
      expect(SyncRateLimiter.instance.isLimited, isFalse, reason: 'never an account cooldown');
    });
  });

  group('the drain and the ledger against a simulated server', () {
    late Directory tempDir;
    late List<List<String>> posts;
    late List<bool> claims;
    late Object? Function(List<String> names) answer;

    LocalWalSyncImpl ledger() => LocalWalSyncImpl(
          _Listener(),
          now: () => now,
          sleep: (_) async {},
          uploadGate: SyncUploadGate(
            limiter: SyncRateLimiter.instance,
            fairUseStatusLoader: () async => null,
            clock: () => now,
            uploader: (files,
                {onUploadProgress,
                conversationId,
                captureEvidence,
                recordingSessionId,
                audioStartSeconds,
                audioEndSeconds,
                claimLiveCapture = false,
                geolocation}) async {
              final names = files.map((file) => file.uri.pathSegments.last).toList();
              posts.add(names);
              claims.add(claimLiveCapture);
              final refusal = answer(names);
              if (refusal != null) throw refusal;
              return UploadFilesResult.queued('accepted');
            },
          ),
        );

    Future<Wal> seed(String name, {int ageSeconds = 300, String? conversationId, String? session}) async {
      await File('${tempDir.path}/$name').writeAsBytes([1, 0, 0, 0, 42]);
      return row(name, ageSeconds: ageSeconds)
        ..conversationId = conversationId
        ..recordingSessionId = session;
    }

    setUp(() async {
      tempDir = await Directory.systemTemp.createTemp('refusal_wait_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      await WalFileManager.init();
      posts = [];
      claims = [];
      answer = (names) => names.contains('blocked.bin') ? _privacyBlocked : null;
    });

    tearDown(() async {
      if (tempDir.existsSync()) await tempDir.delete(recursive: true);
    });

    test('a privacy-blocked recording is posted again after 15, 30, 60 minutes, not every pass', () async {
      final sync = ledger();
      final blocked = await seed('blocked.bin');
      final fresh = await seed('fresh.bin', ageSeconds: 200, session: 'other');
      sync.testWals = [blocked, fresh];

      final first = await sync.syncAll();
      expect(first!.localUploadFailures, 1);
      expect(blocked.status, WalStatus.miss, reason: 'never marked refused');
      expect(fresh.status, WalStatus.uploaded, reason: 'another recording is not delayed');
      expect(File('${tempDir.path}/blocked.bin').existsSync(), isTrue);
      final blockedPosts = <int>[];
      void count() => blockedPosts.add(posts.where((names) => names.contains('blocked.bin')).length);
      count();

      // The transfer coordinator re-runs a failed pass after 5, 10, 20 and then every 60 seconds.
      for (final seconds in [5, 10, 20, for (var i = 0; i < 14; i++) 60, 24]) {
        now = now.add(Duration(seconds: seconds));
        await sync.syncAll();
      }
      count();
      now = now.add(const Duration(seconds: 1));
      await sync.syncAll();
      count();
      now = now.add(const Duration(minutes: 29, seconds: 59));
      await sync.syncAll();
      count();
      now = now.add(const Duration(seconds: 1));
      await sync.syncAll();
      count();
      expect(blockedPosts, [1, 1, 2, 2, 3], reason: 'one post, then one each after 15 and 30 more minutes');
      expect(blocked.refusalWaitSeconds, 60 * 60);
      expect(blocked.status, WalStatus.miss);
      expect(blocked.retryCount, 0);
      expect(blocked.syncDisplayState, WalSyncDisplayState.waiting, reason: 'shown exactly as before');
      expect(blocked.recordWaitCopy, isFalse);
      expect(File('${tempDir.path}/blocked.bin').existsSync(), isTrue);

      answer = (_) => null;
      now = now.add(const Duration(hours: 1));
      await sync.syncAll();
      expect(blocked.status, WalStatus.uploaded, reason: 'a changed server answer is taken at the next due post');
      expect(blocked.refusalWaitUntil, 0);
    });

    for (final refusal in const [
      SyncUploadHttpException(425, 'Upload failed unexpectedly'),
      SyncUploadHttpException(423, 'Upload failed unexpectedly'),
      SyncUploadHttpException(409, 'Upload failed unexpectedly'),
      SyncUploadHttpException(409, 'Upload failed unexpectedly', serverCode: 'sync_content_retry_later'),
    ]) {
      test(
          'a ${refusal.statusCode} ${refusal.serverCode ?? 'with no listed code'} sets no wait and is retried as before',
          () async {
        final sync = ledger();
        // Ten minutes inside the server's lookback: any wait would carry it past the cutoff.
        final cutoff = now.add(const Duration(minutes: 10));
        final wal = await seed('old.bin', ageSeconds: serverSyncLookbackSeconds - 600);
        sync.testWals = [wal];
        answer = (_) => posts.length == 1
            ? refusal
            : now.isBefore(cutoff)
                ? null
                : const SyncRecoveryWindowExceededException();

        final first = await sync.syncAll();
        expect(first!.localUploadFailures, 1);
        expect(wal.refusalWaitUntil, 0);
        now = now.add(const Duration(seconds: 5));
        final second = await sync.syncAll();
        expect(posts, hasLength(2), reason: 'posted again on the next pass');
        expect(second!.localUploadFailures, 0);
        expect(wal.status, WalStatus.uploaded);
      });
    }

    test('near the recovery cutoff the wait ends early, and inside the margin there is none', () async {
      final sync = ledger();
      // Ten minutes before the last moment the automatic drain waits for (58 days after capture).
      final nearMargin = await seed('blocked.bin', ageSeconds: orphanRecoveryWindowSeconds - 600);
      sync.testWals = [nearMargin];
      await sync.syncAll();
      expect(nearMargin.refusalWaitUntil, nearMargin.timerStart + orphanRecoveryWindowSeconds);
      expect(nearMargin.refusalWaitUntil - nowSeconds(), 600);

      now = now.add(const Duration(minutes: 9, seconds: 59));
      expect((await sync.syncAll())!.localUploadHeldOnly, isTrue);
      expect(posts, hasLength(1));
      now = now.add(const Duration(seconds: 1));
      await sync.syncAll();
      expect(posts, hasLength(2), reason: 'posted again two days before the server stops taking it');
      expect(nearMargin.refusalWaitUntil, 0, reason: 'inside the margin a refusal sets no wait');

      // From here to the server cutoff every pass posts it, as before this change.
      now = now.add(const Duration(seconds: 5));
      await sync.syncAll();
      expect(posts, hasLength(3));
      answer = (_) => null;
      now = now.add(const Duration(seconds: 10));
      await sync.syncAll();
      expect(nearMargin.status, WalStatus.uploaded, reason: 'taken as soon as the server takes it');
    });

    test('a refused recording is never retired by its wait', () async {
      final sync = ledger();
      final cutoff = now.add(const Duration(minutes: 10));
      final wal = await seed('blocked.bin', ageSeconds: serverSyncLookbackSeconds - 600);
      sync.testWals = [wal];
      // Blocked for five minutes, then taken until the lookback cutoff.
      final unblocked = now.add(const Duration(minutes: 5));
      answer = (_) => now.isBefore(unblocked)
          ? _privacyBlocked
          : now.isBefore(cutoff)
              ? null
              : const SyncRecoveryWindowExceededException();
      await sync.syncAll();
      expect(wal.refusalWaitUntil, 0);
      now = now.add(const Duration(minutes: 5));
      await sync.syncAll();
      expect(wal.status, WalStatus.uploaded);
      expect(posts, hasLength(2));
    });

    test('only the refused file waits: a sibling gets its own answer, without the live-capture claim', () async {
      final sync = ledger();
      final a = await seed('blocked.bin', ageSeconds: 180, conversationId: 'same', session: 'one');
      final b = await seed('sibling.bin', ageSeconds: 90, conversationId: 'same', session: 'one');
      sync.testWals = [a, b];

      await expectLater(sync.syncWal(wal: a), throwsA(same(_privacyBlocked)));
      expect(claims, [false], reason: 'a deliberate upload counts the pending sibling');
      expect(a.refusalWaitHolds(nowSeconds()), isTrue);
      expect(b.refusalWaitUntil, 0, reason: 'the server may still take a file it was not asked about');

      await sync.syncAll();
      expect(posts, [
        ['blocked.bin'],
        ['sibling.bin']
      ]);
      expect(claims, [false, false], reason: 'blocked.bin is still pending for this conversation');
      expect(b.status, WalStatus.uploaded);
      expect(a.status, WalStatus.miss);
      expect(a.refusalWaitHolds(nowSeconds()), isTrue, reason: 'an accepted sibling does not end its wait');
    });

    test('files refused in one request of one conversation wait together and come due together', () async {
      final sync = ledger();
      final a = await seed('blocked.bin', ageSeconds: 180, conversationId: 'same', session: 'one');
      final b = await seed('sibling.bin', ageSeconds: 90, conversationId: 'same', session: 'one');
      sync.testWals = [a, b];

      await sync.syncAll();
      expect(posts, hasLength(1), reason: 'one known conversation is not split');
      expect(posts.single, unorderedEquals(['blocked.bin', 'sibling.bin']));
      expect(b.refusalWaitUntil, a.refusalWaitUntil);
      expect(a.refusalWaitHolds(nowSeconds()), isTrue);

      answer = (_) => null;
      now = now.add(const Duration(minutes: 15));
      await sync.syncAll();
      expect(posts.last, unorderedEquals(['blocked.bin', 'sibling.bin']));
      expect(claims.last, isTrue, reason: 'the whole conversation goes out in one request');
      expect(a.status, WalStatus.uploaded);
      expect(b.status, WalStatus.uploaded);
    });

    test('a file is never sent with the live-capture claim while a sibling is left out by a wait', () async {
      final sync = ledger();
      final a = await seed('blocked.bin', ageSeconds: 180, conversationId: 'same', session: 'one');
      sync.testWals = [a];
      await expectLater(sync.syncWal(wal: a), throwsA(same(_privacyBlocked)));
      expect(claims, [true], reason: 'the only file of a live conversation claims it');

      // Captured after the refusal, so the wait does not cover it.
      final later = await seed('later.bin', ageSeconds: 30, conversationId: 'same', session: 'one');
      sync.testWals = [a, later];
      expect(later.refusalWaitHolds(nowSeconds()), isFalse);
      await sync.syncAll();
      expect(posts.last, ['later.bin']);
      expect(claims.last, isFalse, reason: 'blocked.bin still belongs to this conversation');
      expect(later.status, WalStatus.uploaded);
      expect(a.status, WalStatus.miss);
      expect(a.refusalWaitHolds(nowSeconds()), isTrue, reason: 'an accepted sibling does not end its wait');
    });

    test('the same holds for a sibling left out by the long record wait', () async {
      final sync = ledger();
      final a = await seed('waiting.bin', ageSeconds: 180, conversationId: 'same', session: 'one');
      for (var i = 0; i < 4; i++) {
        a.noteRecordWait(nowSeconds: nowSeconds(), longestServerHint: true);
      }
      expect(a.recordWaitHolds(nowSeconds()), isTrue);
      final later = await seed('later.bin', ageSeconds: 30, conversationId: 'same', session: 'one');
      sync.testWals = [a, later];

      await sync.syncAll();
      expect(posts, [
        ['later.bin']
      ]);
      expect(claims, [false]);
    });

    test('unrelated recordings refused in one request are each tried alone; only the refused one waits', () async {
      final sync = ledger();
      // Legacy rows carry no conversation or recording id, so two recordings share a request.
      final blocked = await seed('blocked.bin', ageSeconds: 180);
      final fine = await seed('fine.bin', ageSeconds: 90);
      sync.testWals = [blocked, fine];

      final result = await sync.syncAll();
      expect(posts.first, unorderedEquals(['blocked.bin', 'fine.bin']), reason: 'they do share a request');
      expect(
          posts.skip(1),
          unorderedEquals([
            ['blocked.bin'],
            ['fine.bin']
          ]));
      expect(fine.status, WalStatus.uploaded);
      expect(fine.refusalWaitUntil, 0);
      expect(blocked.status, WalStatus.miss);
      expect(blocked.refusalWaitHolds(nowSeconds()), isTrue);
      expect(result!.localUploadFailures, 1);

      now = now.add(const Duration(minutes: 1));
      await sync.syncAll();
      expect(posts, hasLength(3), reason: 'the refused one waits on its own');
    });

    test('a different answer to a deliberate upload ends the wait, and a held-only pass says so', () async {
      final sync = ledger();
      final wal = await seed('blocked.bin');
      sync.testWals = [wal];
      final refused = await sync.syncAll();
      expect(refused!.localUploadFailures, 1);
      expect(refused.localUploadHeldOnly, isFalse);

      now = now.add(const Duration(seconds: 5));
      final held = await sync.syncAll();
      expect(posts, hasLength(1));
      expect(held!.localUploadHeldOnly, isTrue, reason: 'nothing was posted and nothing is finished');
      expect(held.localUploadFailures, 0);

      answer = (_) => const SyncUploadHttpException(503, 'Server is temporarily unavailable');
      await expectLater(sync.syncWal(wal: wal), throwsA(isA<SyncUploadHttpException>()));
      expect(wal.refusalWaitUntil, 0, reason: 'the server no longer says the recording is blocked');
      expect(wal.refusalWaitSeconds, 0);

      answer = (_) => null;
      now = now.add(const Duration(minutes: 1));
      SyncRateLimiter.instance.clear();
      final recovered = await sync.syncAll();
      expect(posts, hasLength(3), reason: 'the next automatic pass posts it');
      expect(wal.status, WalStatus.uploaded);
      expect(recovered!.localUploadHeldOnly, isFalse);
    });

    test('a different 4xx does not inherit how far the wait had grown', () async {
      final sync = ledger();
      final wal = await seed('blocked.bin');
      sync.testWals = [wal];
      await sync.syncAll();
      now = now.add(const Duration(minutes: 15));
      await sync.syncAll();
      expect(wal.refusalWaitSeconds, 30 * 60);

      now = now.add(const Duration(minutes: 30));
      answer = (_) => const SyncUploadHttpException(409, 'Upload failed unexpectedly', serverCode: 'something_else');
      await sync.syncAll();
      expect(wal.refusalWaitUntil, 0);
      expect(wal.refusalWaitSeconds, 0);

      now = now.add(const Duration(seconds: 5));
      answer = (_) => _privacyBlocked;
      await sync.syncAll();
      expect(wal.refusalWaitSeconds, 15 * 60);
    });

    test('a thousand refused recordings all stay held, and the wait is written nowhere but their rows', () async {
      final sync = ledger();
      final wals = [
        for (var i = 0; i < 1000; i++)
          await seed('wal_$i.bin', ageSeconds: 7200 + i * 61, conversationId: 'conversation-$i', session: 'rec-$i'),
      ];
      sync.testWals = wals;
      answer = (_) => _privacyBlocked;

      await sync.syncAll();
      expect(posts, hasLength(1000));
      expect(wals.where((wal) => wal.refusalWaitHolds(nowSeconds())), hasLength(1000));

      now = now.add(const Duration(minutes: 14));
      final held = await sync.syncAll();
      expect(posts, hasLength(1000), reason: 'no recording became eligible early');
      expect(held!.localUploadHeldOnly, isTrue);
      expect(wals.every((wal) => wal.status == WalStatus.miss), isTrue);
      final preferences = await SharedPreferences.getInstance();
      expect(
        preferences.getKeys().where((key) => key.toLowerCase().contains('refusal')),
        isEmpty,
        reason: 'no history-sized map is encoded under the upload mutex',
      );
    });
  });
}
