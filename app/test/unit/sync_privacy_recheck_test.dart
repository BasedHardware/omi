import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_privacy_check.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/pendant_journal/runtime.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../helpers/home_fixture_env.dart';

SyncUploadHttpException refused(String code, {String? disabled = 'account', int status = 409}) =>
    SyncUploadHttpException.refused(http.Response(jsonEncode({'code': code}), status,
        headers: {if (disabled != null) 'x-omi-sync-disabled': disabled}));

class _NoJournal extends PendantJournal {
  @override
  Future<bool> hasReplayWork(String owner) async => false;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const owner = 'first';
  const privacy = 'record_capture_privacy_blocked';
  const batch = 'sync_batch_privacy_blocked';
  late File file;
  late RecordingWaitDeferrals waits;
  late SyncUploadGate gate;
  late DateTime now;
  late int checks, posts;
  SyncUploadHttpException? answer;
  Future<bool> Function()? check;

  void restart() {
    waits = RecordingWaitDeferrals(() => now, persist: true);
    gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      recordingWaits: waits,
      privacyCheck: (conversation, session, current) async {
        checks++;
        expect(current(), isTrue);
        expect([conversation, session], ['target', 'session']);
        return await check?.call() ?? true;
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
        posts++;
        if (answer != null) throw answer!;
        return UploadFilesResult.queued('accepted');
      },
    );
  }

  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': owner});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    final dir = await Directory.systemTemp.createTemp('optout');
    addTearDown(() => dir.delete(recursive: true));
    file = await File('${dir.path}/original.bin').writeAsString('original');
    now = DateTime.now();
    checks = posts = 0;
    check = null;
    answer = refused(privacy);
    restart();
  });

  Future<UploadFilesResult> upload({String? conversation = 'target', String? session = 'session', List<File>? files}) =>
      gate.upload(files ?? [file], conversationId: conversation, recordingSessionId: session);

  final held = throwsA(isA<SyncRecordingWaitException>());
  final rejected = throwsA(isA<SyncUploadHttpException>().having((e) => e.statusCode, 'status', 409));

  test('only the two exact privacy codes plus explicit opt-out qualify', () {
    for (final code in [privacy, batch]) {
      expect(refused(code).accountSyncDisabled, isTrue);
      for (final marker in [null, 'Account', 'account ', 'account, account']) {
        expect(refused(code, disabled: marker).accountSyncDisabled, isFalse);
      }
      expect(refused(code, status: 503).accountSyncDisabled, isFalse);
    }
    for (final code in ['record_capture_byok_conflict', 'record_capture_conflict', 'other']) {
      expect(refused(code).accountSyncDisabled, isFalse);
    }
  });

  test('recheck sends only recording identity and requires a positive 200', () async {
    for (final (status, body) in [
      (200, '{"allowed":true}'),
      (201, '{"allowed":true}'),
      (200, '{"allowed":"true"}'),
      (200, '{"allowed":false}'),
      (200, '{"allowed":false,"allowed":true}'),
      (200, '{"allowed":true,"unexpected":0}'),
      (200, '!'),
      (503, '{"allowed":true}')
    ]) {
      final allowed = await checkSyncPrivacy('target', 'session', () => true, send: (request) async {
        expect(request.method, 'POST');
        expect(request.url, endsWith('/v2/sync-local-files/privacy-check'));
        expect(jsonDecode(request.body), {'conversation_id': 'target', 'recording_session_id': 'session'});
        return http.Response(body, status);
      });
      expect(allowed, status == 200 && body == '{"allowed":true}');
    }
  });

  for (final code in [batch, privacy]) {
    test('$code parks through restart, then checks permission once before resuming', () async {
      answer = refused(code);
      await expectLater(upload(), rejected);
      now = now.add(const Duration(days: 31));
      restart();
      await expectLater(upload(), held);
      expect(gate.blocksFileRecovery(file.path), isTrue);
      expect(waits.confirmAccountSync('other', true), isFalse);
      await expectLater(upload(), held);
      expect([checks, posts], [0, 1]);
      answer = null;
      waits.confirmAccountSync(owner, true);
      expect((await upload()).jobId, 'accepted');
      expect([checks, posts], [1, 2]);
      restart();
      expect(gate.blocksFileRecovery(file.path), isFalse);
      expect(await file.readAsString(), 'original');
    });
  }

  test('only a confirmed cloud setting wakes tagged files in the production gate', () async {
    await expectLater(upload(), rejected);
    final shared = SyncUploadGate.instance;
    var confirmed = false;
    final provider = UserProvider(
        pendantJournal: _NoJournal(),
        privateCloudSyncFetcher: () async => false,
        privateCloudSyncSetter: (_) async => confirmed);
    addTearDown(provider.dispose);
    await provider.loadPrivateCloudSyncStatus();
    expect(shared.isRecordingWaiting(filePath: file.path), isTrue);
    await expectLater(provider.setPrivateCloudSync(true), throwsException);
    expect(shared.isRecordingWaiting(filePath: file.path), isTrue);
    confirmed = true;
    expect(await provider.setPrivateCloudSync(true), isTrue);
    expect(shared.isRecordingWaiting(filePath: file.path), isFalse);
    expect(await provider.setPrivateCloudSync(false), isTrue);
    expect(shared.isRecordingWaiting(filePath: file.path), isTrue);
  });

  test('legacy privacy, BYOK and missing identity never wake', () async {
    for (final (error, session) in [
      (refused(privacy, disabled: null), 'session'),
      (refused(batch, disabled: null), 'session'),
      (refused('record_capture_byok_conflict'), 'session'),
      (refused(privacy), null)
    ]) {
      final sibling = await file.copy('${file.path}.$posts');
      answer = error;
      await expectLater(upload(files: [sibling], session: session), rejected);
      restart();
      waits.confirmAccountSync(owner, true);
      await expectLater(upload(files: [sibling]), held);
    }
    expect([posts, checks], [4, 0]);
  });

  test('a changed file or target cannot inherit a permission', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(conversation: 'other'), held);
    now = now.add(const Duration(hours: 1));
    await expectLater(upload(session: 'other'), held);
    now = now.add(const Duration(hours: 1));
    await file.writeAsString('replaced');
    await expectLater(upload(), held);
    expect([posts, checks], [1, 0]);
  });

  test('coverage recovery also waits, failed checks survive restart and defer the next probe', () async {
    await expectLater(upload(), rejected);
    final prefs = SharedPreferencesUtil();
    await WalCoverageWaits(() => now.subtract(const Duration(days: 2)), prefs.getString, prefs.saveString).remember(
        owner,
        [
          {'name': 'original.bin', 'sha256': 'a' * 64}
        ],
        'test',
        null,
        30);
    await expectLater(upload(), held);
    waits.confirmAccountSync(owner, true);
    check = () async => false;
    await expectLater(upload(), held);
    restart();
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(), held);
    expect([checks, posts], [1, 1]);
    now = now.add(const Duration(minutes: 15));
    check = null;
    answer = null;
    expect((await upload()).jobId, 'accepted');
    expect([checks, posts], [2, 2]);
  });

  test('revocation while checking cannot send the audio', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    check = () async {
      waits.confirmAccountSync(owner, false);
      return true;
    };
    await expectLater(upload(), held);
    expect([checks, posts], [1, 1]);
  });

  test('switching accounts during the probe cannot authorize the next account', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    check = () async {
      await SharedPreferencesUtil().saveString('uid', 'other');
      return true;
    };
    await expectLater(upload(), held);
    expect([checks, posts], [1, 1]);
  });

  test('replacing a sealed file while the check runs cannot upload new bytes', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    check = () async {
      await file.writeAsString('replacement');
      return true;
    };
    await expectLater(upload(), held);
    expect([checks, posts], [1, 1]);
  });

  test('two files keep separate holds when retried individually', () async {
    final second = await file.copy('${file.path}-other');
    await expectLater(upload(files: [file, second]), rejected);
    waits.confirmAccountSync(owner, true);
    answer = null;
    expect((await upload()).jobId, 'accepted');
    restart();
    expect(gate.blocksFileRecovery(second.path), isTrue);
    expect(gate.blocksFileRecovery(file.path), isFalse);
    expect([checks, posts], [1, 2]);
  });

  test('permanent refusal after positive metadata overrides the opt-out', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    answer = refused(privacy, disabled: null);
    await expectLater(upload(), rejected);
    now = now.add(const Duration(days: 30));
    restart();
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(), held);
    expect([checks, posts], [1, 2]);
  });
}
