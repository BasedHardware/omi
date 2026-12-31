import 'dart:async';
import 'dart:collection';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_privacy_check.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/recording_park_preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal_coverage_waits.dart';
import 'package:omi/utils/off_ui_isolate.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../helpers/home_fixture_env.dart';

SyncUploadHttpException refused(String code, {String? disabled = 'account', int status = 409}) =>
    SyncUploadHttpException.refused(http.Response(jsonEncode({'code': code}), status,
        headers: {if (disabled != null) 'x-omi-sync-disabled': disabled}));

class _OneRead implements File {
  _OneRead(this.file);
  final File file;
  int reads = 0;
  @override
  String get path => file.path;
  @override
  Future<int> length() => file.length();
  @override
  Stream<List<int>> openRead([int? start, int? end]) async* {
    if (++reads > 1) fail('the original cannot be reopened after refusal');
    yield* file.openRead(start, end);
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => throw UnimplementedError(invocation.memberName.toString());
}

/// A body that can be sent but not hashed.
class _Unhashable extends _OneRead {
  _Unhashable(super.file, this.size, this.onHash);
  final int size;
  final void Function()? onHash;
  @override
  Stream<List<int>> openRead([int? start, int? end]) => Stream.value(_UnhashableBytes(size, onHash));
}

class _UnhashableBytes extends ListBase<int> {
  _UnhashableBytes(this.length, this.onHash);
  final void Function()? onHash;
  @override
  int length;
  @override
  int operator [](int index) {
    onHash?.call();
    throw StateError('unhashable');
  }

  @override
  void operator []=(int index, int value) => throw UnsupportedError('read only');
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
  Future<UploadFilesResult> Function()? respond;
  var readBody = true;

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
        if (readBody) {
          for (final item in files) {
            await item.openRead().drain<void>();
          }
        }
        if (respond != null) return respond!();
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
    readBody = true;
    respond = null;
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
    var saved = false;
    final provider =
        UserProvider(privateCloudSyncFetcher: () async => saved, privateCloudSyncSetter: (_) async => confirmed);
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
    // Saved, but answered with an error.
    confirmed = false;
    saved = true;
    expect(await provider.setPrivateCloudSync(true), isTrue);
    expect(shared.isRecordingWaiting(filePath: file.path), isFalse);
  });

  test('legacy privacy and missing identity never wake', () async {
    for (final (error, session) in [
      (refused(privacy, disabled: null), 'session'),
      (refused(batch, disabled: null), 'session'),
      (refused(privacy), null)
    ]) {
      final sibling = await file.copy('${file.path}.$posts');
      answer = error;
      await expectLater(upload(files: [sibling], session: session), rejected);
      restart();
      waits.confirmAccountSync(owner, true);
      await expectLater(upload(files: [sibling]), held);
    }
    expect([posts, checks], [3, 0]);
  });

  test('an own-key refusal is asked again once a day, also after a restart, and keeps the file', () async {
    answer = refused('record_capture_byok_conflict', disabled: null);
    await expectLater(upload(), rejected);
    now = now.add(const Duration(hours: 23));
    restart();
    await expectLater(upload(), held);
    now = now.add(const Duration(hours: 1));
    await expectLater(upload(), rejected);
    await expectLater(upload(), held);
    answer = null; // The owner turned their own key off.
    now = now.add(const Duration(hours: 24));
    expect((await upload()).jobId, 'accepted');
    expect([posts, checks], [3, 0]);
    expect(await file.readAsString(), 'original');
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

  test('Sign Out keeps only opaque parks through another account and a cold start', () async {
    await expectLater(upload(), rejected);
    final permanent = await file.copy('${file.path}-other');
    answer = refused(privacy, disabled: null);
    await expectLater(upload(files: [permanent]), rejected);
    waits.confirmAccountSync(owner, true);
    await clearPreferencesForSignOut();
    final prefs = await SharedPreferences.getInstance();
    await prefs.reload();
    final records = prefs.getKeys().where((key) => key.startsWith('recordingCustodyWaits')).toList();
    expect(records, hasLength(1));
    for (final secret in [owner, 'original.bin', 'target', 'session']) {
      expect('${records.single} ${prefs.getString(records.single)}', isNot(contains(secret)));
    }
    final settings = SharedPreferencesUtil();
    await settings.saveString('uid', 'second');
    expect(gate.blocksFileRecovery(file.path), isFalse);
    await settings.clear();
    await settings.saveString('uid', owner);
    restart();
    answer = null;
    await expectLater(upload(), held);
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(files: [permanent]), held);
    expect((await upload()).jobId, 'accepted');
    expect([posts, checks], [3, 1]);
  });

  test('old unmarked parks survive sign out even when the legacy value included a raw uid', () async {
    answer = refused(privacy, disabled: null);
    await expectLater(upload(), rejected);
    final prefs = await SharedPreferences.getInstance();
    final key = prefs.getKeys().singleWhere((key) => key.startsWith('recordingCustodyWaitsV2.'));
    final legacy = jsonDecode(prefs.getString(key)!) as Map;
    await prefs.setString(key, jsonEncode({'owner': owner, 'waits': legacy['waits']}));
    await clearPreferencesForSignOut();
    await prefs.reload();
    expect(prefs.getString(key), isNot(contains(owner)));
    await SharedPreferencesUtil().saveString('uid', owner);
    restart();
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(), held);
    expect([posts, checks], [1, 0]);
  });

  for (final back in [false, true]) {
    test('queued upload cannot adopt the replacement login, return to first owner = $back', () async {
      await expectLater(upload(), rejected);
      final sibling = await file.copy('${file.path}-other');
      final started = Completer<void>();
      final blocked = Completer<UploadFilesResult>();
      respond = () {
        if (!started.isCompleted) started.complete();
        return blocked.future;
      };
      final busy = upload(files: [sibling]);
      await started.future;
      final queued = expectLater(upload(), held);
      await SharedPreferencesUtil().saveString('uid', 'second');
      if (back) {
        await SharedPreferencesUtil().saveString('uid', owner);
        waits.confirmAccountSync(owner, true);
      }
      blocked.complete(UploadFilesResult.queued('other-job'));
      await busy;
      await queued;
      expect([posts, checks], [2, 0]);
    });
  }

  test('a generic conflict after opt-in requires a fresh check after the daily wait', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    answer = refused('record_capture_conflict', disabled: null);
    await expectLater(upload(), rejected);
    answer = null;
    restart();
    waits.confirmAccountSync(owner, true);
    now = now.add(const Duration(hours: 23));
    await expectLater(upload(), held);
    waits.confirmAccountSync(owner, false);
    now = now.add(const Duration(hours: 2));
    await expectLater(upload(), held);
    expect([posts, checks], [2, 1]);
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(session: 'different'), held);
    now = now.add(const Duration(minutes: 15));
    expect((await upload()).jobId, 'accepted');
    expect([posts, checks], [3, 2]);
  });

  test('a kept-on-device response is not acceptance and cannot release an account hold', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    respond = () async => UploadFilesResult.kept();
    expect((await upload()).keptOnDevice, isTrue);
    restart();
    now = now.add(const Duration(days: 2));
    await expectLater(upload(), held);
    expect([posts, checks], [2, 1]);
  });

  test('a backwards clock step cannot release permanent or account holds after restart', () async {
    await expectLater(upload(), rejected);
    final permanent = await file.copy('${file.path}-other');
    answer = refused(privacy, disabled: null);
    await expectLater(upload(files: [permanent]), rejected);
    now = now.subtract(const Duration(seconds: 1));
    restart();
    answer = null;
    await expectLater(upload(), held);
    waits.confirmAccountSync(owner, true);
    await expectLater(upload(files: [permanent]), held);
    expect((await upload()).jobId, 'accepted');
    expect([posts, checks], [3, 1]);
  });

  test('a temporary server failure after a daily conflict keeps both daily pacing and the permission check', () async {
    await expectLater(upload(), rejected);
    waits.confirmAccountSync(owner, true);
    answer = refused('record_capture_conflict', disabled: null);
    await expectLater(upload(), rejected);
    await clearPreferencesForSignOut();
    await SharedPreferencesUtil().saveString('uid', owner);
    now = now.add(const Duration(hours: 24));
    waits.confirmAccountSync(owner, true);
    answer = const SyncUploadHttpException(503, 'temporary');
    await expectLater(
        upload(), throwsA(isA<SyncUploadHttpException>().having((e) => e.message, 'message', 'temporary')));
    restart();
    waits.confirmAccountSync(owner, true);
    answer = null;
    now = now.add(const Duration(hours: 23));
    await expectLater(upload(), held);
    now = now.add(const Duration(hours: 1));
    expect((await upload()).jobId, 'accepted');
    expect([checks, posts], [3, 4]);
  });

  test('a stale sync setting cannot re-enable after A to B to A', () async {
    await expectLater(upload(), rejected);
    final fetched = Completer<bool>();
    final provider = UserProvider(privateCloudSyncFetcher: () => fetched.future);
    addTearDown(provider.dispose);
    final loading = provider.loadPrivateCloudSyncStatus();
    final prefs = SharedPreferencesUtil();
    await prefs.saveString('uid', 'other');
    await prefs.saveString('uid', owner);
    fetched.complete(true);
    await loading;
    expect(SyncUploadGate.instance.blocksFileRecovery(file.path), isTrue);
  });

  test('a manual upload rechecks identity at each actual send, including a replay', () async {
    final prefs = SharedPreferencesUtil();
    final guarded = SyncUploadGate(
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
          fail('manual send missing its owner guard'),
      abortableUploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation,
          canResume,
          required abortTrigger}) async {
        expect(canResume!(), isTrue);
        await prefs.saveString('uid', 'other');
        expect(canResume(), isFalse);
        await prefs.saveString('uid', owner);
        expect(canResume(), isFalse);
        throw const SyncRecordingWaitException();
      },
    );
    await expectLater(guarded.upload([file], heldForUser: true), held);
  });

  test('a marked refusal without a completed file read is permanent', () async {
    readBody = false;
    await expectLater(upload(), rejected);
    restart();
    waits.confirmAccountSync(owner, true);
    answer = null;
    await expectLater(upload(), held);
    expect([posts, checks], [1, 0]);
  });

  // The small body is hashed inline, the large one on a worker.
  for (final size in [8, 8192]) {
    test('a refusal is parked on disk before a $size byte hash that throws', () async {
      bool? parkedFirst;
      void onHash() => parkedFirst ??= RecordingWaitDeferrals(() => now, persist: true).isParked('wal:original.bin');
      final fallbacks = offUiIsolateFallbacks;
      await expectLater(upload(files: [_Unhashable(file, size, size == 8 ? onHash : null)]), rejected);
      expect(offUiIsolateFallbacks, fallbacks);
      if (size == 8) expect(parkedFirst, isTrue);
      restart();
      expect(gate.blocksFileRecovery(file.path), isTrue);
      waits.confirmAccountSync(owner, true);
      answer = null;
      await expectLater(upload(), held);
      expect([posts, checks], [1, 0]);
    });
  }

  test('proof joins only the park it was computed for, and wakes a row sync already allows', () async {
    final proof = {'wal:a': 'a' * 64, 'wal:b': 'b' * 64};
    await waits.parkRefusal(owner, {'wal:a'});
    final parked = await waits.parkRefusal(owner, {'wal:a', 'wal:b'}, fingerprints: const {});
    expect(parked, {'wal:b'}, reason: 'wal:a was refused for good');
    waits.confirmAccountSync(owner, true);
    final releases = waits.releases;
    await waits.attachProof(owner, parked, proof);
    expect(waits.releases, greaterThan(releases));
    restart();
    waits.confirmAccountSync(owner, true);
    expect(waits.isWaiting('wal:a'), isTrue);
    expect(waits.isWaiting('wal:b'), isFalse);
    await waits.clear({'wal:b'});
    await waits.attachProof(owner, parked, proof);
    expect(waits.isParked('wal:b'), isFalse, reason: 'proof never creates a park');
  });

  for (final logout in [false, true]) {
    test('the first refusal binds only what was sent, even with a late response, logout = $logout', () async {
      final original = _OneRead(file);
      respond = () async {
        if (logout) {
          await clearPreferencesForSignOut();
          await SharedPreferencesUtil().saveString('uid', 'other');
        }
        await file.writeAsString('replaced');
        throw refused(privacy);
      };
      await expectLater(upload(files: [original]), rejected);
      expect(original.reads, 1);
      if (logout) await SharedPreferencesUtil().saveString('uid', owner);
      restart();
      respond = null;
      answer = null;
      waits.confirmAccountSync(owner, true);
      await expectLater(upload(), held);
      expect([posts, checks], [1, 0]);
      await file.writeAsString('original');
      now = now.add(const Duration(minutes: 16));
      expect((await upload()).jobId, 'accepted');
      expect([posts, checks], [2, 1]);
    });
  }

  for (final (code, tagged) in [(batch, true), (privacy, false)]) {
    test('a late $code response is recorded for the original owner after sign out', () async {
      final started = Completer<void>();
      final late = Completer<UploadFilesResult>();
      respond = () {
        started.complete();
        return late.future;
      };
      final uploading = expectLater(upload(), rejected);
      await started.future;
      await clearPreferencesForSignOut();
      final prefs = SharedPreferencesUtil();
      await prefs.saveString('uid', 'other');
      late.completeError(refused(code, disabled: tagged ? 'account' : null));
      await uploading;
      expect(gate.blocksFileRecovery(file.path), isFalse);
      final raw = await SharedPreferences.getInstance();
      await raw.reload();
      final key = raw.getKeys().singleWhere((key) => key.startsWith('recordingCustodyWaitsV2.'));
      expect(raw.getString(key), isNot(contains(owner)));
      await prefs.saveString('uid', owner);
      restart();
      respond = null;
      answer = null;
      await expectLater(upload(), held);
      waits.confirmAccountSync(owner, true);
      if (tagged) {
        expect((await upload()).jobId, 'accepted');
      } else {
        await expectLater(upload(), held);
      }
      expect([posts, checks], tagged ? [2, 1] : [1, 0]);
    });
  }

  test('sign-out processes large recording histories off the UI isolate', () async {
    await waits.defer({for (var i = 0; i < 2000; i++) 'wal:file-$i'}, null, park: true);
    final workers = offUiIsolateWorkerCompletions;
    final fallbacks = offUiIsolateFallbacks;
    await clearPreferencesForSignOut();
    expect(offUiIsolateWorkerCompletions, greaterThan(workers));
    expect(offUiIsolateFallbacks, fallbacks);
    await SharedPreferencesUtil().saveString('uid', owner);
    restart();
    expect(waits.isParked('wal:file-1999'), isTrue);
  });

  for (final initialPark in [true, false]) {
    test('a stale sign-out snapshot cannot replace or remove a newer park, existing park = $initialPark', () async {
      await waits.defer({'wal:old'}, null, park: initialPark);
      final raw = await SharedPreferences.getInstance();
      final workers = offUiIsolateWorkerCompletions;
      final cleanup = retainRecordingParks(raw);
      await waits.defer({'wal:new'}, null, park: true);
      await cleanup;
      expect(offUiIsolateWorkerCompletions - workers, greaterThanOrEqualTo(2));
      await raw.reload();
      restart();
      expect(waits.isParked('wal:new'), isTrue);
      expect(waits.isParked('wal:old'), initialPark);
      final key = raw.getKeys().singleWhere(isRecordingWaitsKey);
      expect(raw.getString(key), isNot(contains(owner)));
    });
  }
}
