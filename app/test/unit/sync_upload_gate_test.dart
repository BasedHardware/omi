import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_upload_refusal.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';
import 'package:omi/services/phone_first/phone_first.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/utils/reliability_experiments.dart';
import 'package:shared_preferences/shared_preferences.dart';

SyncRateLimiter get limiter => SyncRateLimiter.instance;

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    limiter.clockForTesting = null;
    limiter.clear();
  });

  test('dispatch holds double Retry-After to one hour and clear resets the backoff', () {
    for (final seconds in [60, 120, 240, 480, 960, 1920, 3600, 3600]) {
      limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
      expect(limiter.activeRetryAfterSeconds, inInclusiveRange(seconds - 1, seconds));
    }

    // Successful uploads call clear() on the account limiter.
    limiter.clear();
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    expect(limiter.activeRetryAfterSeconds, inInclusiveRange(59, 60));
  });

  test('a hold right after the cooldown expires keeps growing the backoff', () {
    // Real flow: the next upload only runs once the cooldown has expired, so a
    // fence that is still held answers just after expiry.
    var now = DateTime(2026, 10, 26);
    limiter.clockForTesting = () => now;
    for (final seconds in [60, 120, 240, 480]) {
      limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
      expect(limiter.activeRetryAfterSeconds, seconds);
      now = now.add(Duration(seconds: seconds + 1));
    }
  });

  test('dispatch hold backoff resets after a quiet gap of twice the last cooldown', () {
    var now = DateTime(2026, 10, 26);
    limiter.clockForTesting = () => now;
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    now = now.add(const Duration(seconds: 61));
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    expect(limiter.activeRetryAfterSeconds, 120);

    now = now.add(const Duration(seconds: 120 + 241));
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    expect(limiter.activeRetryAfterSeconds, 60);
  });

  test('successful upload resets the dispatch hold backoff', () async {
    var now = DateTime(2026, 10, 26);
    limiter.clockForTesting = () => now;
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    expect(limiter.dispatchHoldBackoffLevelForTesting, 2);
    now = now.add(const Duration(seconds: 121));

    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (
        files, {
        onUploadProgress,
        conversationId,
        captureEvidence,
        recordingSessionId,
        audioStartSeconds,
        audioEndSeconds,
        claimLiveCapture = false,
        geolocation,
      }) async =>
          UploadFilesResult.queued('job-after-hold'),
    );

    await gate.upload([]);

    expect(limiter.dispatchHoldBackoffLevelForTesting, 0);
    limiter.markDispatchHoldLimited(retryAfterSeconds: 60);
    expect(limiter.activeRetryAfterSeconds, 60);
  });

  for (final on in [false, true]) {
    test(
        on
            ? 'keep_cooldown_after_upload on: upload success preserves a receipt poll cooldown installed while sending'
            : 'keep_cooldown_after_upload off (baseline): upload success clears a non-edge cooldown installed while sending',
        () async {
      ReliabilityExperiments.overrideForTesting(on ? {'keep_cooldown_after_upload'} : {});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final gate = SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => null,
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          limiter.markLimited(retryAfterSeconds: 60, reason: RateLimitReason.backendBusy);
          return UploadFilesResult.queued('accepted');
        },
      );
      expect((await gate.upload([])).jobId, 'accepted');
      expect(limiter.isLimited, on);
      expect(limiter.reason, on ? RateLimitReason.backendBusy : isNull);
      limiter.clear();
    });

    test(
        'keep_cooldown_after_upload ${on ? 'on' : 'off (baseline)'}: an edge throttle installed while sending survives',
        () async {
      ReliabilityExperiments.overrideForTesting(on ? {'keep_cooldown_after_upload'} : {});
      addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
      final gate = SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => null,
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          limiter.markLimited(retryAfterSeconds: 60, reason: RateLimitReason.edgeThrottle);
          return UploadFilesResult.queued('accepted');
        },
      );
      expect((await gate.upload([])).jobId, 'accepted');
      expect(limiter.reason, RateLimitReason.edgeThrottle);
      limiter.clear();
    });
  }

  group('a plan refusal', () {
    setUp(PhoneFirst.debugReset);
    tearDown(PhoneFirst.debugReset);

    Future<void> refuse() async {
      final gate = SyncUploadGate(
        limiter: limiter,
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
            throw SyncRateLimitedException(
                kind: SyncRateLimitKind.planRefused, retryAfterSeconds: 86400, statusCode: 429),
      );
      await expectLater(gate.upload([]), throwsA(isA<SyncRateLimitedException>()));
    }

    test('pauses every upload until the plan or the phone changes', () async {
      await refuse();
      expect(limiter.reason, RateLimitReason.planRefused);
      expect(limiter.activeRetryAfterSeconds, greaterThan(86000));
      var told = 0;
      void listener() => told++;
      limiter.addListener(listener);
      addTearDown(() => limiter.removeListener(listener));
      limiter.clearPlanRefusal();
      expect(limiter.isLimited, isFalse);
      expect(told, 1, reason: 'the sync provider starts the waiting uploads on this');
    });

    test('ends when this phone turns out able to keep recordings', () async {
      await refuse();
      PhoneFirst.update(active: true, capable: false);
      expect(limiter.isLimited, isTrue);
      PhoneFirst.update(active: true, capable: true);
      expect(limiter.isLimited, isFalse);
    });

    test('that arrives after the phone became able is a short pause, not a day', () async {
      PhoneFirst.update(active: true, capable: true);
      await refuse();
      expect(limiter.reason, RateLimitReason.edgeThrottle);
      expect(limiter.activeRetryAfterSeconds, lessThanOrEqualTo(15 * 60));
    });

    test('clearing it leaves every other pause alone', () {
      for (final reason in RateLimitReason.values.where((r) => r != RateLimitReason.planRefused)) {
        limiter.clear();
        limiter.markLimited(retryAfterSeconds: 60, reason: reason);
        limiter.clearPlanRefusal();
        expect(limiter.reason, reason);
      }
      limiter.clear();
    });
  });

  test('stale persisted fair-use cooldown self-heals before upload', () async {
    SharedPreferencesUtil().saveInt('syncRateLimitedUntilMs', DateTime.now().millisecondsSinceEpoch - 1000);
    SharedPreferencesUtil().saveString('syncRateLimitedReason', RateLimitReason.fairUse.name);
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => {'stage': 'none'},
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        return UploadFilesResult.queued('job-1');
      },
    );

    final result = await gate.upload([]);

    expect(result.jobId, 'job-1');
    expect(uploads, 1);
    expect(limiter.hasPersistedFairUseState, isFalse);
  });

  test('natural expiry normalized to throttle clears persisted hard restriction', () async {
    SharedPreferencesUtil().saveInt('syncRateLimitedUntilMs', DateTime.now().millisecondsSinceEpoch - 1000);
    SharedPreferencesUtil().saveString('syncRateLimitedReason', RateLimitReason.fairUse.name);
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => {'stage': 'throttle'},
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        return UploadFilesResult.queued('job-after-expiry');
      },
    );

    final result = await gate.upload([]);

    expect(result.jobId, 'job-after-expiry');
    expect(uploads, 1);
    expect(limiter.hasPersistedFairUseState, isFalse);
  });

  test('failed status fetch preserves and rearms an expired explicit restriction', () async {
    SharedPreferencesUtil().saveInt('syncRateLimitedUntilMs', DateTime.now().millisecondsSinceEpoch - 1000);
    SharedPreferencesUtil().saveString('syncRateLimitedReason', RateLimitReason.fairUse.name);
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        return UploadFilesResult.queued('unexpected');
      },
    );

    await expectLater(gate.upload([]), throwsA(isA<SyncRateLimitedException>()));

    expect(uploads, 0);
    expect(limiter.isFairUseLimited, isTrue);
  });

  test('unknown authoritative stage fails closed and preserves explicit restriction', () async {
    SharedPreferencesUtil().saveInt('syncRateLimitedUntilMs', DateTime.now().millisecondsSinceEpoch - 1000);
    SharedPreferencesUtil().saveString('syncRateLimitedReason', RateLimitReason.fairUse.name);
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => {'stage': 'future_stage'},
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        return UploadFilesResult.queued('unexpected');
      },
    );

    await expectLater(gate.upload([]), throwsA(isA<SyncRateLimitedException>()));

    expect(uploads, 0);
    expect(limiter.isFairUseLimited, isTrue);
  });

  test('legacy unclassified rateLimit state never blocks admission or becomes fair use offline', () async {
    SharedPreferencesUtil().saveInt(
      'syncRateLimitedUntilMs',
      DateTime.now().add(const Duration(hours: 1)).millisecondsSinceEpoch,
    );
    SharedPreferencesUtil().saveString('syncRateLimitedReason', 'rateLimit');
    var statusCalls = 0;
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async {
        statusCalls++;
        throw Exception('offline');
      },
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        return UploadFilesResult.queued('legacy-cleared');
      },
    );

    final result = await gate.upload([]);

    expect(result.jobId, 'legacy-cleared');
    expect(statusCalls, 0);
    expect(uploads, 1);
    expect(limiter.hasPersistedFairUseState, isFalse);
    expect(limiter.isLimited, isFalse);
    expect(limiter.reason, isNull);
  });

  test('real restriction is preserved and blocks upload after local expiry', () async {
    SharedPreferencesUtil().saveInt('syncRateLimitedUntilMs', DateTime.now().millisecondsSinceEpoch - 1000);
    SharedPreferencesUtil().saveString('syncRateLimitedReason', RateLimitReason.fairUse.name);
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => {'stage': 'restrict'},
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        return UploadFilesResult.queued('unexpected');
      },
    );

    await expectLater(
      gate.upload([]),
      throwsA(isA<SyncRateLimitedException>().having((error) => error.kind, 'kind', SyncRateLimitKind.fairUse)),
    );

    expect(uploads, 0);
    expect(limiter.isFairUseLimited, isTrue);
  });

  test('forwards recording identity and complete audio interval', () async {
    String? capturedSessionId;
    double? capturedStart;
    double? capturedEnd;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        capturedSessionId = recordingSessionId;
        capturedStart = audioStartSeconds;
        capturedEnd = audioEndSeconds;
        return UploadFilesResult.queued('job-range');
      },
    );

    await gate.upload(
      [],
      recordingSessionId: 'recording-1',
      audioStartSeconds: 1000,
      audioEndSeconds: 1030,
    );

    expect(capturedSessionId, 'recording-1');
    expect(capturedStart, 1000);
    expect(capturedEnd, 1030);
  });

  test('fair-use reconciliation is single-flight', () async {
    limiter.markLimited(retryAfterSeconds: 600, reason: RateLimitReason.fairUse);
    final response = Completer<Map<String, dynamic>?>();
    var statusCalls = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () {
        statusCalls++;
        return response.future;
      },
      uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async =>
          UploadFilesResult.queued('job'),
    );

    final first = gate.reconcileFairUseStatus();
    final second = gate.reconcileFairUseStatus();
    expect(statusCalls, 1);

    response.complete({'stage': 'none'});
    expect(await first, isTrue);
    expect(await second, isTrue);
    expect(limiter.hasPersistedFairUseState, isFalse);
  });

  test('fair-use clear preserves a distinct backend-capacity cooldown', () async {
    limiter.markLimited(retryAfterSeconds: 600, reason: RateLimitReason.fairUse);
    limiter.markLimited(retryAfterSeconds: 1200, reason: RateLimitReason.backendBusy);
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => {'stage': 'none'},
      uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async =>
          UploadFilesResult.queued('job'),
    );

    expect(await gate.reconcileFairUseStatus(), isFalse);
    expect(limiter.hasPersistedFairUseState, isFalse);
    expect(limiter.isBackendBusyLimited, isTrue);
    expect(limiter.reason, RateLimitReason.backendBusy);
  });

  SyncUploadGate failingGate(SyncUploadHttpException error) => SyncUploadGate(
        limiter: limiter,
        fairUseStatusLoader: () async => null,
        uploader: (files,
            {onUploadProgress,
            conversationId,
            captureEvidence,
            recordingSessionId,
            audioStartSeconds,
            audioEndSeconds,
            claimLiveCapture = false,
            geolocation}) async {
          throw error;
        },
      );

  test('a recording-scoped 503 wait never pauses the account drain', () async {
    final gate = failingGate(const SyncUploadHttpException(
      503,
      'Server is temporarily unavailable',
      retryAfterSeconds: 30,
      reasonCode: 'record_capture_pending',
    ));

    await Future.wait([
      expectLater(gate.upload([], recordingGroup: 'waiting'), throwsA(isA<SyncUploadHttpException>())),
      expectLater(gate.upload([], recordingGroup: 'waiting'), throwsA(isA<SyncRecordingWaitException>())),
    ]);

    expect(gate.isRecordingWaiting(recordingGroup: 'other'), isFalse);
    expect(limiter.isLimited, isFalse);
  });

  test('single-file coverage recovery preserves the sibling recording wait', () async {
    final prefs = SharedPreferencesUtil();
    await prefs.saveString('uid', 'recovery-test-owner');
    final now = DateTime.now();
    final file = File('due.bin');
    final waits = WalCoverageWaits(
      () => now.subtract(const Duration(days: 2)),
      prefs.getString,
      prefs.saveString,
    );
    await waits.remember(
        prefs.uid,
        [
          {'name': 'due.bin', 'sha256': 'a' * 64}
        ],
        'test',
        null,
        30);
    final recordingWaits = RecordingWaitDeferrals(() => now);
    await recordingWaits.defer({'group:shared', 'wal:due.bin'}, 16 * 3600);
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      recordingWaits: recordingWaits,
      uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async =>
          UploadFilesResult.queued('recovery-receipt'),
    );

    expect((await gate.upload([file], recordingGroup: 'shared')).jobId, 'recovery-receipt');
    await recordingWaits.defer({'wal:due.bin'}, null, park: true, allowDailyRetry: true);
    await expectLater(gate.upload([file], recordingGroup: 'shared'), throwsA(isA<SyncRecordingWaitException>()));
    await recordingWaits.defer({'wal:due.bin'}, null, park: true);
    await expectLater(gate.upload([file], recordingGroup: 'shared'), throwsA(isA<SyncRecordingWaitException>()));
    await expectLater(
      gate.upload([File('sibling.bin')], recordingGroup: 'shared'),
      throwsA(isA<SyncRecordingWaitException>()),
    );
  });

  test('only a typed retain-local 409 parks the refused WAL across account changes', () async {
    final prefs = SharedPreferencesUtil();
    await prefs.saveString('uid', 'first');
    var now = DateTime.utc(2026, 12, 1);
    final waits = RecordingWaitDeferrals(() => now, persist: true);
    final gate = SyncUploadGate(
      limiter: limiter,
      recordingWaits: waits,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        throw const SyncUploadHttpException(409, 'Conflict', reasonCode: 'retain_local_audio');
      },
    );
    await expectLater(gate.upload([File('park.bin')]), throwsA(isA<SyncUploadHttpException>()));
    now = now.add(const Duration(days: 10));
    await prefs.saveString('uid', 'second');
    expect(waits.isWaiting('wal:park.bin'), isFalse);
    await waits.defer({'wal:other.bin'}, 30);
    await prefs.saveString('uid', 'first');
    await expectLater(gate.upload([File('park.bin')]), throwsA(isA<SyncRecordingWaitException>()));
    expect(waits.isWaiting('wal:other.bin'), isFalse);
  });

  test('held files are counted by reason, once, and a daily conflict is not a park', () async {
    var now = DateTime.utc(2026, 12, 1);
    late SyncUploadHttpException error;
    final held = <Map<String, dynamic>>[];
    final gate = SyncUploadGate(
      limiter: limiter,
      clock: () => now,
      fairUseStatusLoader: () async => null,
      telemetryEmitter: (name, properties) {
        if (name == RecordingUploadTelemetry.heldEvent) held.add(properties);
      },
      uploader: (files,
              {onUploadProgress,
              conversationId,
              captureEvidence,
              recordingSessionId,
              audioStartSeconds,
              audioEndSeconds,
              claimLiveCapture = false,
              geolocation}) async =>
          throw error,
    );
    Future<void> refuse(String file, SyncUploadHttpException answer) async {
      error = answer;
      await expectLater(gate.upload([File(file)]), throwsA(same(answer)));
    }

    SyncUploadHttpException conflict(String code) =>
        SyncUploadHttpException.refused(http.Response('{"code":"$code"}', 409));
    await refuse('privacy.bin', conflict('sync_batch_privacy_blocked'));
    await refuse('own-key.bin', conflict('record_capture_byok_conflict'));
    await refuse('conflict.bin', conflict('record_capture_conflict'));
    for (final wait in [Duration.zero, const Duration(hours: 73), const Duration(hours: 24)]) {
      now = now.add(wait);
      await refuse('busy.bin', const SyncUploadHttpException(503, 'busy'));
    }
    WalTemporary503Retry.readFlag = (_) => true;
    addTearDown(() => WalTemporary503Retry.readFlag = null);
    for (final wait in [Duration.zero, const Duration(hours: 73)]) {
      now = now.add(wait);
      await refuse('switch-off.bin', const SyncUploadHttpException(503, 'busy'));
    }
    expect(held, [
      {'file_count': 1, 'hold': 'parked', 'reason': 'privacy'},
      {'file_count': 1, 'hold': 'parked', 'reason': 'own_key'},
      {'file_count': 1, 'hold': 'daily_retry', 'reason': 'temporary_503'},
      {'file_count': 1, 'hold': 'parked', 'reason': 'temporary_503'},
    ]);
  });

  test('an unscoped 503 with Retry-After still pauses the account', () async {
    final gate = failingGate(const SyncUploadHttpException(
      503,
      'Server is temporarily unavailable',
      retryAfterSeconds: 30,
    ));

    await expectLater(gate.upload([]), throwsA(isA<SyncUploadHttpException>()));

    expect(limiter.isLimited, isTrue);
    expect(limiter.reason, RateLimitReason.backendBusy);
  });

  test('only exact record_capture_pending scopes a wait, malformed diagnostics are discarded', () {
    expect(
      syncUploadServerWaitReasonCode(http.Response('{"code":"record_capture_pending","detail":"x"}', 503)),
      'record_capture_pending',
    );
    for (final code in ['bad text', 'record_capture_pending ', 'UID@example.com', 'x\\ny', 'a' * 65, 123, null]) {
      expect(syncUploadServerWaitReasonCode(http.Response(jsonEncode({'code': code}), 503)), isNull);
    }
    expect(syncUploadServerWaitReasonCode(http.Response('{"detail":{"code":"record_capture_pending"}}', 503)), isNull);
    expect(syncUploadServerWaitReasonCode(http.Response('Service Unavailable', 503)), isNull);
  });

  for (final code in ['sync_batch_unavailable', 'capture_clock_identity_required', 'sync_dispatch_unavailable']) {
    test('$code survives diagnostics and still pauses the whole account', () async {
      final response = http.Response('{"code":"$code","retry_after_seconds":90,"detail":"private"}', 503,
          headers: {'retry-after': '30'});
      final reason = syncUploadServerWaitReasonCode(response);
      expect(reason, code);
      expect(isRecordingScopedSyncWaitReasonCode(reason), isFalse);
      expect(syncUploadServerWaitSeconds(response), isNull);
      final error = SyncUploadHttpException.server(response);
      expect(error.reasonCode, code);
      expect(error.retryAfterSeconds, 30);
      expect(error.recordingWaitSeconds, isNull);
      expect(error.toString(), isNot(contains('private')));
      await expectLater(failingGate(error).upload([]), throwsA(same(error)));
      expect(limiter.reason, RateLimitReason.backendBusy);
    });
  }

  test('one generic 429 closes admission and caps capacity backoff at 24 hours', () async {
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        throw SyncRateLimitedException(kind: SyncRateLimitKind.backendCapacity, retryAfterSeconds: 40 * 24 * 60 * 60);
      },
    );

    final results = await Future.wait([
      gate.upload([]).then<Object>((value) => value).catchError((Object error) => error),
      gate.upload([]).then<Object>((value) => value).catchError((Object error) => error),
    ]);

    expect(uploads, 1);
    expect(results, everyElement(isA<SyncRateLimitedException>()));
    expect(limiter.reason, RateLimitReason.backendBusy);
    expect(limiter.hasPersistedFairUseState, isFalse);
    expect(limiter.activeRetryAfterSeconds, inInclusiveRange(24 * 60 * 60 - 2, 24 * 60 * 60));
  });

  test('explicit fair-use 429 persists and admits the full 30-day Retry-After', () async {
    var uploads = 0;
    var statusCalls = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async {
        statusCalls++;
        return {'stage': 'none'};
      },
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        throw SyncRateLimitedException(kind: SyncRateLimitKind.fairUse, retryAfterSeconds: 30 * 24 * 60 * 60);
      },
    );

    final results = await Future.wait([
      gate.upload([]).then<Object>((value) => value).catchError((Object error) => error),
      gate.upload([]).then<Object>((value) => value).catchError((Object error) => error),
    ]);

    expect(results, everyElement(isA<SyncRateLimitedException>()));
    expect(uploads, 1);
    expect(statusCalls, 0);
    expect(limiter.reason, RateLimitReason.fairUse);
    expect(limiter.hasPersistedFairUseState, isTrue);
    expect(limiter.activeRetryAfterSeconds, inInclusiveRange(30 * 24 * 60 * 60 - 2, 30 * 24 * 60 * 60));
  });

  test('the caller decides whether the batch claims a live capture', () async {
    final claims = <bool>[];
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        claims.add(claimLiveCapture);
        return UploadFilesResult.queued('job');
      },
    );

    await gate.upload([], claimLiveCapture: true);
    await gate.upload([]);

    expect(claims, [true, false]);
  });

  test('successful upload emits one joinable start and terminal outcome', () async {
    final events = <({String name, Map<String, dynamic> properties})>[];
    var now = DateTime.utc(2026, 8, 13, 12);
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        now = now.add(const Duration(milliseconds: 1250));
        return UploadFilesResult.queued('job-telemetry');
      },
      attemptIdFactory: () => 'attempt-1',
      clock: () => now,
      telemetryEmitter: (name, properties) => events.add((name: name, properties: properties)),
    );

    await gate.upload([], conversationId: 'recording-1', claimLiveCapture: true);

    expect(events.map((event) => event.name), [
      RecordingUploadTelemetry.startedEvent,
      RecordingUploadTelemetry.completedEvent,
    ]);
    expect(events[0].properties, {
      'upload_attempt_id': 'attempt-1',
      'recording_id': 'recording-1',
      'file_count': 0,
      'total_bytes': 0,
      'claims_live_capture': true,
      'held_for_user': false,
      'upload_source': 'offline_audio_queue',
    });
    expect(events[1].properties, {...events[0].properties, 'duration_seconds': 1.25, 'result': 'accepted'});
  });

  test('failed upload emits one bounded terminal failure without raw error data', () async {
    final events = <({String name, Map<String, dynamic> properties})>[];
    var now = DateTime.utc(2026, 8, 13, 12);
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        now = now.add(const Duration(milliseconds: 500));
        throw const SocketException('secret host and path');
      },
      attemptIdFactory: () => 'attempt-failed',
      clock: () => now,
      telemetryEmitter: (name, properties) => events.add((name: name, properties: properties)),
    );

    await expectLater(gate.upload([], conversationId: 'recording-2'), throwsA(isA<SocketException>()));

    expect(events.map((event) => event.name), [
      RecordingUploadTelemetry.startedEvent,
      RecordingUploadTelemetry.failedEvent,
    ]);
    expect(events[1].properties, {
      'upload_attempt_id': 'attempt-failed',
      'recording_id': 'recording-2',
      'file_count': 0,
      'total_bytes': 0,
      'claims_live_capture': false,
      'held_for_user': false,
      'upload_source': 'offline_audio_queue',
      'duration_seconds': 0.5,
      'failure_class': 'network',
    });
    expect(events[1].properties.toString(), isNot(contains('secret host')));
    expect(events[1].properties.keys, isNot(contains('error')));
  });

  test('a failed send of a Transcribe Later recording says it was held for the user', () async {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final gate = SyncUploadGate(
      limiter: limiter,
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
          throw const SocketException('offline'),
      attemptIdFactory: () => 'attempt-held',
      telemetryEmitter: (name, properties) => events.add((name: name, properties: properties)),
    );

    await expectLater(
        gate.upload([], conversationId: 'recording-3', heldForUser: true), throwsA(isA<SocketException>()));

    expect(events.map((event) => event.name),
        [RecordingUploadTelemetry.startedEvent, RecordingUploadTelemetry.failedEvent]);
    expect(events.map((event) => event.properties['held_for_user']), [true, true]);
  });

  test('classifies HTTP upload failures without reducing them to unknown', () {
    expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(401, 'auth')), 'authentication');
    expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(503, 'server')), 'server');
  });

  test('a connection dropped by a network switch is a network failure, not unknown', () {
    final uri = Uri.parse('https://api.omi.me/v2/sync-local-files');
    expect(
        RecordingUploadTelemetry.failureClass(http.ClientException("Can't assign requested address", uri)), 'network');
    expect(RecordingUploadTelemetry.failureClass(http.ClientException('Broken pipe', uri)), 'network');
    expect(RecordingUploadTelemetry.failureClass(const SyncUploadHttpException(400, 'refused')), 'refused');
  });

  test('telemetry failure never changes an accepted upload', () async {
    final gate = SyncUploadGate(
      limiter: limiter,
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
          UploadFilesResult.queued('job-after-telemetry-failure'),
      telemetryEmitter: (_, __) => throw StateError('analytics unavailable'),
    );

    final result = await gate.upload([]);

    expect(result.jobId, 'job-after-telemetry-failure');
  });

  test('a capacity cooldown does not persist across a restart', () async {
    // #10948: the retired backfill cooldown persisted, so a 30s server pause
    // outlived every relaunch the user tried.
    limiter.markLimited(retryAfterSeconds: 600, reason: RateLimitReason.backendBusy);
    expect(limiter.isLimited, isTrue);
    expect(limiter.reason, RateLimitReason.backendBusy);

    expect(SharedPreferencesUtil().getInt('syncRateLimitedUntilMs'), 0);
    expect(SharedPreferencesUtil().getInt('syncBackfillLimitedUntilMs'), 0);
  });

  test('a 5xx with Retry-After installs the account cooldown instead of failing every batch', () async {
    // Sync dispatch unavailable behind an account gate: the server scopes the
    // pause via Retry-After on an otherwise-unscoped 503. The next upload must
    // be refused client-side rather than re-sending the same doomed batch.
    var uploads = 0;
    final gate = SyncUploadGate(
      limiter: limiter,
      fairUseStatusLoader: () async => null,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        uploads++;
        throw const SyncUploadHttpException(503, 'Server is temporarily unavailable', retryAfterSeconds: 30);
      },
    );

    await expectLater(gate.upload([]), throwsA(isA<SyncUploadHttpException>()));
    expect(uploads, 1);
    expect(limiter.isLimited, isTrue);
    expect(limiter.reason, RateLimitReason.backendBusy);
    expect(limiter.activeRetryAfterSeconds, lessThanOrEqualTo(30));

    await expectLater(gate.upload([]), throwsA(isA<SyncRateLimitedException>()));
    expect(uploads, 1, reason: 'the cooldown stops the drain before another body upload');
  });

  test('a 5xx without Retry-After does not install a cooldown', () async {
    // Platform-generated 503s carry no pacing; the drain's own inter-batch
    // pause covers them, and the limiter must stay clear so the next batch
    // still gets a chance.
    final gate = SyncUploadGate(
      limiter: limiter,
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
          throw const SyncUploadHttpException(503, 'Server is temporarily unavailable'),
    );

    await expectLater(gate.upload([]), throwsA(isA<SyncUploadHttpException>()));

    expect(limiter.isLimited, isFalse);
  });
}
