import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// #28256: an upload the server answered with a 4xx was reported as
/// `failure_class = unknown` with no reason. `Recording Upload Failed` now says
/// `refused` and carries the server's body code as `server_code`. Telemetry only:
/// what the upload path throws, retries and keeps is unchanged.

class _Env implements EnvFields {
  @override
  String get apiBaseUrl => 'https://api.omi.me/';
  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

const _privacyBlocked =
    SyncUploadHttpException(409, 'Upload failed unexpectedly', serverCode: 'sync_batch_privacy_blocked');

http.Response _response(int status, String body) => http.Response(body, status);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() => Env.init(_Env()));

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
  });

  group('failure_class', () {
    test('a 4xx the server answered is refused', () {
      expect(RecordingUploadTelemetry.failureClass(_privacyBlocked), 'refused');
      for (final status in [400, 402, 404, 409, 413, 422, 425]) {
        expect(RecordingUploadTelemetry.failureClass(SyncUploadHttpException(status, 'no')), 'refused',
            reason: '$status');
      }
    });

    test('authentication, a timeout and a rate limit never are', () {
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(401, 'auth')), 'authentication');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(403, 'auth')), 'authentication');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(408, 'slow')), 'unknown');
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(429, 'slow down')), 'rate_limited');
      expect(
        RecordingUploadTelemetry.failureClass(SyncRateLimitedException(kind: SyncRateLimitKind.edgeThrottle)),
        'rate_limited',
      );
      expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(503, 'busy')), 'server');
      expect(RecordingUploadTelemetry.failureClass(const SocketException('offline')), 'network');
      expect(RecordingUploadTelemetry.failureClass(StateError('anything else')), 'unknown');
    });
  });

  group('server_code', () {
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

    test('the payload sends a listed code and omits anything else', () {
      for (final code in ['sync_batch_privacy_blocked', 'audio_decode_failed', 'capture_manifest_mismatch']) {
        expect(payload(serverCode: code), containsPair('server_code', code));
      }
      for (final code in [null, '', 'patient_alice_123', 'something_new', 'Audio could not be decoded', 'UPPER']) {
        expect(payload(serverCode: code).containsKey('server_code'), isFalse, reason: '$code');
      }
      expect(payload(failureClass: 'made_up'), containsPair('failure_class', 'unknown'));
    });

    test('the response parser keeps a listed code and drops anything else', () {
      expect(
        syncUploadRefusalServerCode(_response(
          409,
          '{"code":"sync_batch_privacy_blocked","detail":"Capture is unavailable for server processing"}',
        )),
        'sync_batch_privacy_blocked',
      );
      expect(
        syncUploadRefusalServerCode(_response(422, '{"detail":{"code":"capture_manifest_mismatch"}}')),
        'capture_manifest_mismatch',
        reason: 'a FastAPI detail object carries the same code',
      );
      for (final body in [
        '{"detail":{"code":"patient_alice_123"}}',
        '{"code":"patient_alice_123"}',
        '{"code":"Capture is unavailable for server processing"}',
        '{"code":42}',
        '{"detail":"no code at all"}',
        'not json',
      ]) {
        expect(syncUploadRefusalServerCode(_response(409, body)), isNull, reason: body);
      }
    });

    test('a 400 keeps its ledger token and also says what the server called it', () {
      const decodeFailed = SyncUploadRefusalBody(code: 'audio_decode_failed', detail: 'Audio could not be decoded');
      expect(decodeFailed.reasonCode, 'server_refused');
      expect(decodeFailed.serverCode, 'audio_decode_failed');
      expect(const SyncUploadRefusalBody(detail: 'Invalid sync file format').serverCode, isNull);
    });

    test('every listed code is one the backend upload routes answer with', () {
      final source = File('../backend/utils/sync/upload_response_attribution.py').readAsStringSync();
      final list = RegExp(r'BODY_CODES = frozenset\(\s*\{(.*?)\}\s*\)', dotAll: true).firstMatch(source)!.group(1)!;
      final backend = RegExp(r"'([a-z0-9_]+)'").allMatches(list).map((match) => match.group(1)!).toSet();
      expect(backend, contains('sync_batch_privacy_blocked'));
      expect(syncUploadServerCodes.difference(backend), isEmpty);
    });
  });

  group('the upload request', () {
    late File file;
    late int status;
    late String body;
    late Map<String, String> headers;

    setUp(() async {
      PlatformManager.initializeForLocalHarness();
      final previous = HttpOverrides.current;
      HttpOverrides.global = null;
      addTearDown(() => HttpOverrides.global = previous);
      final server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      addTearDown(() => server.close(force: true));
      final dir = await Directory.systemTemp.createTemp('refusal-telemetry');
      addTearDown(() => dir.delete(recursive: true));
      file = File('${dir.path}/audio_fixture_1790000000.bin');
      await file.writeAsBytes(List.generate(4096, (i) => i % 256));
      Env.overrideApiBaseUrl('http://127.0.0.1:${server.port}/');
      addTearDown(Env.clearApiBaseUrlOverrideForTesting);
      headers = {};
      server.listen((request) async {
        await request.drain<void>();
        request.response.statusCode = status;
        headers.forEach(request.response.headers.set);
        request.response.write(body);
        await request.response.close();
      });
    });

    Future<SyncUploadHttpException> refusal() async {
      try {
        await uploadLocalFilesV2([file]);
      } on SyncUploadHttpException catch (error) {
        return error;
      }
      fail('the upload was not refused');
    }

    test('a privacy 409 retains local audio and carries the server code', () async {
      status = 409;
      body = '{"code":"sync_batch_privacy_blocked","detail":"Capture is unavailable for server processing"}';
      headers = {'Retry-After': '60'};
      final error = await refusal();
      expect(error.statusCode, 409);
      expect(error.serverCode, 'sync_batch_privacy_blocked');
      expect(error.message, 'Upload failed unexpectedly');
      expect(error.reasonCode, 'retain_local_audio');
      expect(error.retryAfterSeconds, isNull, reason: 'a 4xx Retry-After is not read');
      expect(error.recordingWaitSeconds, isNull);
      expect(error.toString(), isNot(contains('Capture is unavailable')));
    });

    test('only a record conflict or an explicitly pending job allows daily probes', () async {
      status = 409;
      headers = {'X-Omi-Record-Retry': 'missing-jobs-v1'};
      for (final code in [
        'record_capture_privacy_blocked',
        'sync_batch_privacy_blocked',
        'record_capture_byok_conflict'
      ]) {
        body = '{"code":"$code"}';
        final error = await refusal();
        expect(error.allowDailyRetry, isFalse);
        expect(error.reasonCode, 'retain_local_audio');
      }
      headers = {};
      body = '{"code":"record_capture_conflict","retryable":false}';
      expect((await refusal()).allowDailyRetry, isTrue);
      status = 503;
      body = '{"code":"record_capture_pending"}';
      expect((await refusal()).allowDailyRetry, isFalse);
      headers = {'X-Omi-Record-Retry': 'missing-jobs-v1'};
      expect((await refusal()).allowDailyRetry, isTrue);
      body = '{"code":"sync_dispatch_unavailable"}';
      expect(SyncUploadHttpException.server(http.Response(body, status, headers: headers)).allowDailyRetry, isFalse);
    });

    test('409 retention is limited to permanent custody conflicts', () async {
      status = 409;
      for (final code in [
        'record_capture_conflict',
        'record_capture_byok_conflict',
        'record_capture_privacy_blocked'
      ]) {
        body = '{"code":"$code"}';
        expect((await refusal()).reasonCode, 'retain_local_audio');
      }
      body = '{"code":"sync_repair_bundle_changed"}';
      expect((await refusal()).reasonCode, isNull);
    });

    test('a code outside the list is dropped', () async {
      status = 409;
      body = '{"detail":{"code":"patient_alice_123"}}';
      expect((await refusal()).serverCode, isNull);
    });

    test('a 400 carries the code next to its unchanged ledger token', () async {
      status = 400;
      body = '{"code":"audio_decode_failed","detail":"Audio could not be decoded"}';
      final error = await refusal();
      expect(error.statusCode, 400);
      expect(error.reasonCode, 'server_refused');
      expect(error.serverCode, 'audio_decode_failed');
    });
  });

  test('the gate reports a refusal once, with its class and code, and sets no cooldown', () async {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      clock: () => DateTime.utc(2026, 12, 12, 12),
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
      'http_status': 409,
      'first_refusal_age': 'first',
      'new_file_count': 1,
    });
    expect(SyncRateLimiter.instance.isLimited, isFalse);
    expect(gate.hasActiveRecordingWaits, isFalse);
  });
}
