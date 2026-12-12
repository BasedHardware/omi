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
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/upload_refusal_backoff.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';

/// #28256: a recording the server refuses with a 4xx this build has no handling for
/// (409 `sync_batch_privacy_blocked`) was posted again every 5 to 60 seconds for good.
/// It now waits 15 minutes, then twice as long each time up to six hours, on its own
/// clock: the audio stays `miss`, on the phone and in the queue, and nothing else waits.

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

  setUp(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    await SharedPreferencesUtil().saveString('uid', 'refusal-owner');
    SyncRateLimiter.instance.clear();
    now = DateTime.utc(2026, 12, 12, 12);
  });

  group('which answers are an unrecognised refusal', () {
    test('a 4xx with no handling of its own is one, typed or not', () {
      expect(isUnrecognisedUploadRefusal(_privacyBlocked), isTrue);
      for (final status in [402, 404, 409, 410, 422]) {
        expect(isUnrecognisedUploadRefusal(SyncUploadHttpException(status, 'refused')), isTrue, reason: '$status');
      }
    });

    test('the definitive 400/413, authentication, timeout, rate limit, 5xx and other errors are not', () {
      for (final status in [400, 401, 403, 408, 413, 429, 500, 502, 503, 504, 302]) {
        expect(isUnrecognisedUploadRefusal(SyncUploadHttpException(status, 'other')), isFalse, reason: '$status');
      }
      expect(isUnrecognisedUploadRefusal(const SocketException('offline')), isFalse);
      expect(
        isUnrecognisedUploadRefusal(SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, statusCode: 409)),
        isFalse,
        reason: 'sync_content_in_progress keeps its own path',
      );
    });

    test('the unhandled answer carries the server code and Retry-After, never the detail text', () {
      final blocked = SyncUploadHttpException.unhandled(_response(
        409,
        '{"code":"sync_batch_privacy_blocked","detail":"Capture is unavailable for server processing"}',
      ));
      expect(blocked.statusCode, 409);
      expect(blocked.serverCode, 'sync_batch_privacy_blocked');
      expect(blocked.reasonCode, isNull, reason: 'the ledger and the cooldown read only closed tokens');
      expect(blocked.retryAfterSeconds, isNull);
      expect(blocked.toString(), isNot(contains('Capture is unavailable')));

      final later = SyncUploadHttpException.unhandled(
        _response(409, '{"code":"sync_content_retry_later"}', headers: {'retry-after': '60'}),
      );
      expect(later.retryAfterSeconds, 60);
      expect(later.serverCode, 'sync_content_retry_later');
    });

    test('a body code that is not a short machine token is dropped', () {
      for (final body in [
        '{"code":"Capture is unavailable for server processing"}',
        '{"code":"https://example.com/a"}',
        '{"code":"UPPER_CASE"}',
        '{"code":"${'a' * 65}"}',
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
    });

    test('a 400 keeps its closed ledger token and also says what the server called it', () {
      const body = SyncUploadRefusalBody(code: 'audio_decode_failed', detail: 'Audio could not be decoded');
      expect(body.reasonCode, 'server_refused');
      expect(body.serverCode, 'audio_decode_failed');
      expect(const SyncUploadRefusalBody(detail: 'Invalid sync file format').serverCode, isNull);
    });
  });

  group('the wait of one file', () {
    test('starts at 15 minutes, doubles, and stays at six hours', () async {
      final backoff = UploadRefusalBackoff(() => now);
      for (final minutes in [15, 30, 60, 120, 240, 360, 360, 360]) {
        await backoff.defer(['/wals/blocked.bin']);
        expect(backoff.waitSeconds('blocked.bin'), minutes * 60);
        now = now.add(Duration(minutes: minutes) - const Duration(seconds: 1));
        expect(backoff.holds('/other/dir/blocked.bin'), isTrue, reason: 'held until the last second of $minutes min');
        now = now.add(const Duration(seconds: 1));
        expect(backoff.holds('blocked.bin'), isFalse, reason: 'due again after $minutes min');
      }
    });

    test('the first wait is the server Retry-After, and the same answer still grows it', () async {
      final backoff = UploadRefusalBackoff(() => now);
      for (final seconds in [60, 120, 240, 480, 960, 1920, 3840, 7680, 15360, 21600, 21600]) {
        await backoff.defer(['later.bin'], retryAfterSeconds: 60);
        expect(backoff.waitSeconds('later.bin'), seconds);
        now = now.add(Duration(seconds: seconds));
      }
    });

    test('Retry-After is kept between 30 seconds and six hours', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['short.bin'], retryAfterSeconds: 1);
      expect(backoff.waitSeconds('short.bin'), UploadRefusalBackoff.minHintSeconds);
      await backoff.defer(['long.bin'], retryAfterSeconds: 7 * 86400);
      expect(backoff.waitSeconds('long.bin'), UploadRefusalBackoff.maxSeconds);
      await backoff.defer(['zero.bin'], retryAfterSeconds: 0);
      expect(backoff.waitSeconds('zero.bin'), UploadRefusalBackoff.initialSeconds);
      await backoff.defer(['negative.bin'], retryAfterSeconds: -5);
      expect(backoff.waitSeconds('negative.bin'), UploadRefusalBackoff.initialSeconds);
    });

    test('a longer Retry-After than the wait reached is honoured', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['file.bin']);
      now = now.add(const Duration(minutes: 15));
      await backoff.defer(['file.bin'], retryAfterSeconds: 3 * 3600);
      expect(backoff.waitSeconds('file.bin'), 3 * 3600);
    });

    test('a refusal inside the wait (a deliberate retry) does not lengthen it', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['file.bin']);
      now = now.add(const Duration(minutes: 5));
      await backoff.defer(['file.bin']);
      await backoff.defer(['file.bin']);
      expect(backoff.waitSeconds('file.bin'), 15 * 60);
      now = now.add(const Duration(minutes: 10));
      expect(backoff.holds('file.bin'), isFalse, reason: 'still due 15 minutes after the first refusal');
    });

    test('an acceptance clears it: the next refusal starts from 15 minutes again', () async {
      final backoff = UploadRefusalBackoff(() => now);
      for (var i = 0; i < 4; i++) {
        await backoff.defer(['file.bin']);
        now = now.add(const Duration(hours: 6));
      }
      expect(backoff.waitSeconds('file.bin'), 2 * 3600);

      await backoff.clear(['/wals/file.bin']);
      expect(backoff.waitSeconds('file.bin'), isNull);
      expect(backoff.holds('file.bin'), isFalse);
      await backoff.defer(['file.bin']);
      expect(backoff.waitSeconds('file.bin'), 15 * 60);
    });

    test('a second recording is not delayed by the first one', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['first.bin']);
      expect(backoff.holds('first.bin'), isTrue);
      expect(backoff.holds('second.bin'), isFalse);
      expect(backoff.holds(null), isFalse);
      expect(backoff.holds(''), isFalse);

      now = now.add(const Duration(minutes: 15));
      await backoff.defer(['first.bin']);
      await backoff.defer(['second.bin']);
      expect(backoff.waitSeconds('first.bin'), 30 * 60);
      expect(backoff.waitSeconds('second.bin'), 15 * 60, reason: 'each file is on its own schedule');
    });

    test('the files of one refused batch wait together', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['a.bin', 'b.bin', '']);
      expect(backoff.holds('a.bin'), isTrue);
      expect(backoff.holds('b.bin'), isTrue);
    });

    test('a wait that ran out more than a day ago is forgotten', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['old.bin']);
      now = now.add(const Duration(minutes: 15));
      await backoff.defer(['old.bin']);
      expect(backoff.waitSeconds('old.bin'), 30 * 60);

      now = now.add(const Duration(minutes: 30, hours: 24, seconds: 1));
      await backoff.defer(['old.bin']);
      expect(backoff.waitSeconds('old.bin'), 15 * 60);
    });

    test('a deadline left by a clock that moved back does not hold the file', () async {
      final backoff = UploadRefusalBackoff(() => now);
      await backoff.defer(['file.bin']);
      now = now.subtract(const Duration(days: 2));
      expect(backoff.holds('file.bin'), isFalse);
    });
  });

  group('across restarts and accounts', () {
    test('the wait and how far it had grown survive a restart', () async {
      final first = UploadRefusalBackoff(() => now, persist: true);
      await first.defer(['kept.bin']);
      now = now.add(const Duration(minutes: 15));
      await first.defer(['kept.bin']);

      final restarted = UploadRefusalBackoff(() => now, persist: true);
      expect(restarted.holds('kept.bin'), isTrue);
      now = now.add(const Duration(minutes: 30));
      expect(restarted.holds('kept.bin'), isFalse);
      await restarted.defer(['kept.bin']);
      expect(restarted.waitSeconds('kept.bin'), 60 * 60);
    });

    test('an acceptance is persisted too', () async {
      final first = UploadRefusalBackoff(() => now, persist: true);
      await first.defer(['kept.bin']);
      await first.clear(['kept.bin']);
      expect(UploadRefusalBackoff(() => now, persist: true).holds('kept.bin'), isFalse);
    });

    test('another account does not inherit the waits', () async {
      final backoff = UploadRefusalBackoff(() => now, persist: true);
      await backoff.defer(['kept.bin']);
      await SharedPreferencesUtil().saveString('uid', 'someone-else');
      expect(backoff.holds('kept.bin'), isFalse);
      expect(UploadRefusalBackoff(() => now, persist: true).holds('kept.bin'), isFalse);
    });

    test('corrupt or out-of-range stored waits are ignored', () async {
      final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
      await SharedPreferencesUtil().saveString('uploadRefusalBackoffV1', 'not json');
      expect(UploadRefusalBackoff(() => now, persist: true).holds('a.bin'), isFalse);

      await SharedPreferencesUtil().saveString(
        'uploadRefusalBackoffV1',
        '{"owner":"refusal-owner","waits":{"far.bin":[${nowSeconds + 30 * 86400},900],'
            '"huge.bin":[${nowSeconds + 60},999999],"bad.bin":["x",1],"ok.bin":[${nowSeconds + 60},900]}}',
      );
      final loaded = UploadRefusalBackoff(() => now, persist: true);
      expect(loaded.holds('far.bin'), isFalse);
      expect(loaded.holds('huge.bin'), isFalse);
      expect(loaded.holds('bad.bin'), isFalse);
      expect(loaded.holds('ok.bin'), isTrue);
    });
  });

  group('the upload gate', () {
    late List<List<String>> posts;
    late Object? Function(List<String> names) answer;
    late List<({String name, Map<String, dynamic> properties})> events;

    SyncUploadGate gate() => SyncUploadGate(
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
              geolocation}) async {
            final names = files.map((file) => file.uri.pathSegments.last).toList();
            posts.add(names);
            final refusal = answer(names);
            if (refusal != null) throw refusal;
            return UploadFilesResult.queued('accepted');
          },
        );

    setUp(() {
      posts = [];
      events = [];
      answer = (_) => _privacyBlocked;
    });

    test('an unrecognised refusal holds its files from the automatic drain and nothing else', () async {
      final uploads = gate();
      await expectLater(uploads.upload([File('/wals/blocked.bin')]), throwsA(same(_privacyBlocked)));

      expect(uploads.refusalBackoffHolds('blocked.bin'), isTrue);
      expect(uploads.refusalBackoffHolds('fresh.bin'), isFalse);
      expect(uploads.hasActiveRecordingWaits, isFalse, reason: 'not a custody wait: the gate does not block the file');
      expect(SyncRateLimiter.instance.isLimited, isFalse, reason: 'never an account cooldown');
    });

    test('the gate itself still sends a held file, and an acceptance ends the wait', () async {
      final uploads = gate();
      await expectLater(uploads.upload([File('/wals/blocked.bin')]), throwsA(same(_privacyBlocked)));

      answer = (_) => null;
      final result = await uploads.upload([File('/wals/blocked.bin')]);
      expect(result.jobId, 'accepted');
      expect(posts, hasLength(2));
      expect(uploads.refusalBackoffHolds('blocked.bin'), isFalse);
    });

    test('the server Retry-After sets the first wait', () async {
      answer = (_) => const SyncUploadHttpException(409, 'later', retryAfterSeconds: 60);
      final uploads = gate();
      await expectLater(uploads.upload([File('/wals/later.bin')]), throwsA(isA<SyncUploadHttpException>()));
      now = now.add(const Duration(seconds: 59));
      expect(uploads.refusalBackoffHolds('later.bin'), isTrue);
      now = now.add(const Duration(seconds: 1));
      expect(uploads.refusalBackoffHolds('later.bin'), isFalse);
    });

    test('the definitive 400/413, authentication, 5xx, rate limits and network errors start no wait', () async {
      final uploads = gate();
      for (final error in <Object>[
        const SyncUploadHttpException(400, 'refused', reasonCode: 'server_refused', serverCode: 'audio_decode_failed'),
        const SyncUploadHttpException(413, 'too large', reasonCode: 'too_large'),
        const SyncUploadHttpException(401, 'auth'),
        const SyncUploadHttpException(403, 'auth'),
        const SyncUploadHttpException(503, 'busy'),
        SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle, reasonCode: 'sync_content_in_progress'),
        const SocketException('offline'),
      ]) {
        answer = (_) => error;
        await expectLater(uploads.upload([File('/wals/file.bin')]), throwsA(same(error)));
        expect(uploads.refusalBackoffHolds('file.bin'), isFalse, reason: '$error');
        SyncRateLimiter.instance.clear();
      }
    });

    test('a refusal under a replacement account starts no wait', () async {
      // The account changed while the request was in flight: the answer belongs to the old owner.
      answer = (_) {
        SharedPreferencesUtil().saveString('uid', 'someone-else');
        return _privacyBlocked;
      };
      final uploads = gate();
      await expectLater(uploads.upload([File('/wals/blocked.bin')]), throwsA(same(_privacyBlocked)));
      expect(SharedPreferencesUtil().uid, 'someone-else');
      expect(uploads.refusalBackoffHolds('blocked.bin'), isFalse);
    });

    test('Recording Upload Failed says refused and carries the server code', () async {
      final uploads = gate();
      await expectLater(
        uploads.upload([File('/wals/blocked.bin')], conversationId: 'recording-1'),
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
    });
  });

  group('Recording Upload Failed properties', () {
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

    test('a 4xx the server answered is refused, not unknown', () {
      expect(RecordingUploadTelemetry.failureClass(_privacyBlocked), 'refused');
      for (final status in [400, 402, 404, 409, 413, 422]) {
        expect(RecordingUploadTelemetry.failureClass(SyncUploadHttpException(status, 'no')), 'refused',
            reason: '$status');
      }
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(401, 'auth')), 'authentication');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(403, 'auth')), 'authentication');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(408, 'slow')), 'unknown');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(503, 'busy')), 'server');
      expect(
        RecordingUploadTelemetry.failureClass(SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle)),
        'rate_limited',
      );
      expect(RecordingUploadTelemetry.failureClass(StateError('anything else')), 'unknown');
    });

    test('server_code is present only as a short machine token', () {
      expect(payload(serverCode: 'audio_decode_failed'), containsPair('server_code', 'audio_decode_failed'));
      expect(payload(serverCode: 'audio_decode_failed'), containsPair('failure_class', 'refused'));
      for (final code in [null, '', 'Audio could not be decoded', 'has space', 'UPPER', 'a' * 65, '9lives']) {
        expect(payload(serverCode: code).containsKey('server_code'), isFalse, reason: '$code');
      }
    });

    test('an unlisted failure class still folds to unknown', () {
      expect(payload(failureClass: 'made_up'), containsPair('failure_class', 'unknown'));
    });
  });

  group('the automatic drain', () {
    late Directory tempDir;
    late List<List<String>> posts;
    late Object? Function(List<String> names) answer;

    LocalWalSyncImpl ledger() => LocalWalSyncImpl(
          _Listener(),
          now: () => now,
          sleep: (_) async {},
          uploadGate: SyncUploadGate(
            limiter: SyncRateLimiter.instance,
            refusalBackoff: UploadRefusalBackoff(() => now, persist: true),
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
              final refusal = answer(names);
              if (refusal != null) throw refusal;
              return UploadFilesResult.queued('accepted');
            },
          ),
        );

    Future<Wal> seed(String name, {required int ageSeconds, String? session}) async {
      await File('${tempDir.path}/$name').writeAsBytes([1, 0, 0, 0, 42]);
      return Wal(
        timerStart: now.millisecondsSinceEpoch ~/ 1000 - ageSeconds,
        codec: BleAudioCodec.opus,
        seconds: 60,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'omi',
        filePath: name,
      )..recordingSessionId = session;
    }

    setUp(() async {
      tempDir = await Directory.systemTemp.createTemp('refusal_backoff_');
      TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('plugins.flutter.io/path_provider'),
        (MethodCall call) async => call.method == 'getApplicationDocumentsDirectory' ? tempDir.path : null,
      );
      await WalFileManager.init();
      posts = [];
      answer = (names) => names.contains('blocked.bin') ? _privacyBlocked : null;
    });

    tearDown(() async {
      if (tempDir.existsSync()) await tempDir.delete(recursive: true);
    });

    test('a refused recording is posted once, then after 15, 30 and 60 minutes, never in between', () async {
      final sync = ledger();
      final blocked = await seed('blocked.bin', ageSeconds: 7 * 3600, session: 'blocked-session');
      sync.testWals = [blocked];

      var expected = 0;
      for (final minutes in [15, 30, 60, 120, 240, 360, 360]) {
        final result = await sync.syncAll();
        expect(posts, hasLength(++expected), reason: 'posted when the $minutes minute wait starts');
        expect(result?.localUploadFailures, 1);

        // The transfer coordinator re-runs the drain 5, 10, 20 and 60 seconds after a failed pass.
        for (final seconds in [5, 10, 20, 60, 60]) {
          now = now.add(Duration(seconds: seconds));
          final idle = await sync.syncAll();
          expect(posts, hasLength(expected), reason: 'not posted again inside the $minutes minute wait');
          expect(idle?.localUploadFailures ?? 0, 0, reason: 'a held recording does not report a failed pass');
        }
        now = now.add(Duration(minutes: minutes) - const Duration(seconds: 155));
      }

      expect(blocked.status, WalStatus.miss, reason: 'never marked refused');
      expect(blocked.retryCount, 0, reason: 'the transient budget is untouched');
      expect(blocked.syncDisplayState, WalSyncDisplayState.waiting, reason: 'shown exactly as before');
      expect(blocked.recordWaitCopy, isFalse);
      expect(File('${tempDir.path}/blocked.bin').existsSync(), isTrue, reason: 'the audio stays on the phone');
      expect(sync.testWals, [blocked], reason: 'and in the queue');
    });

    test('another recording uploads in the same pass and while the first one waits', () async {
      final sync = ledger();
      final blocked = await seed('blocked.bin', ageSeconds: 7 * 3600, session: 'blocked-session');
      final other = await seed('other.bin', ageSeconds: 8 * 3600, session: 'other-session');
      sync.testWals = [blocked, other];

      await sync.syncAll();
      expect(posts.expand((names) => names).toSet(), {'blocked.bin', 'other.bin'});
      expect(other.status, WalStatus.uploaded);
      expect(blocked.status, WalStatus.miss);

      final fresh = await seed('fresh.bin', ageSeconds: 60);
      sync.testWals = [blocked, other, fresh];
      posts.clear();
      now = now.add(const Duration(minutes: 1));
      await sync.syncAll();
      expect(posts, [
        ['fresh.bin']
      ]);
      expect(fresh.status, WalStatus.uploaded);
    });

    test('a later file of the same recording is not held by the refused one', () async {
      final sync = ledger();
      final blocked = await seed('blocked.bin', ageSeconds: 7 * 3600, session: 'one-session');
      sync.testWals = [blocked];
      await sync.syncAll();
      expect(posts, hasLength(1));

      final sibling = await seed('sibling.bin', ageSeconds: 7 * 3600 - 60, session: 'one-session');
      sync.testWals = [blocked, sibling];
      now = now.add(const Duration(minutes: 1));
      await sync.syncAll();
      expect(posts.last, ['sibling.bin']);
      expect(sibling.status, WalStatus.uploaded);
    });

    test('the wait survives a restart, and a deliberate single upload still goes out', () async {
      final sync = ledger();
      sync.testWals = [await seed('blocked.bin', ageSeconds: 7 * 3600, session: 'blocked-session')];
      await sync.syncAll();
      expect(posts, hasLength(1));

      final restarted = ledger()..testWals = await WalFileManager.loadWals();
      final restored = restarted.testWals.single;
      now = now.add(const Duration(minutes: 5));
      await restarted.syncAll();
      expect(posts, hasLength(1), reason: 'a relaunch does not post the refused recording again');

      await expectLater(restarted.syncWal(wal: restored), throwsA(isA<SyncUploadHttpException>()));
      expect(posts, hasLength(2), reason: 'the person can still send it');
      now = now.add(const Duration(minutes: 10));
      await restarted.syncAll();
      expect(posts, hasLength(3), reason: 'the deliberate attempt did not lengthen the 15 minute wait');
    });

    test('once the server takes it the recording uploads and the wait is gone', () async {
      final sync = ledger();
      final blocked = await seed('blocked.bin', ageSeconds: 7 * 3600, session: 'blocked-session');
      sync.testWals = [blocked];
      await sync.syncAll();
      now = now.add(const Duration(minutes: 15));
      await sync.syncAll();
      expect(posts, hasLength(2));

      answer = (_) => null;
      now = now.add(const Duration(minutes: 30));
      await sync.syncAll();
      expect(posts, hasLength(3));
      expect(blocked.status, WalStatus.uploaded);

      // Refused again later (a new job): the schedule starts from 15 minutes, not from an hour.
      blocked.status = WalStatus.miss;
      answer = (_) => _privacyBlocked;
      await sync.syncAll();
      expect(posts, hasLength(4));
      now = now.add(const Duration(minutes: 15));
      await sync.syncAll();
      expect(posts, hasLength(5));
    });

    test('a 400 keeps its own path: marked refused once, retried on the daily clock', () async {
      answer = (_) => const SyncUploadHttpException(400, 'Audio file could not be processed by server',
          reasonCode: 'server_refused', serverCode: 'audio_decode_failed');
      final sync = ledger();
      final undecodable = await seed('blocked.bin', ageSeconds: 7 * 3600, session: 'blocked-session');
      sync.testWals = [undecodable];

      await sync.syncAll();
      expect(posts, hasLength(1));
      expect(undecodable.status, WalStatus.uploadRejected);
      expect(File('${tempDir.path}/blocked.bin').existsSync(), isTrue);

      now = now.add(const Duration(hours: 23));
      await sync.syncAll();
      expect(posts, hasLength(1));
      now = now.add(const Duration(hours: 1, seconds: 1));
      await sync.syncAll();
      expect(posts, hasLength(2), reason: 'the existing daily retry, not the new backoff');
    });
  });
}
