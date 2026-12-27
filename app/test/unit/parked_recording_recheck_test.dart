// Files an earlier build parked without a reason: one permission check decides, never a guess.
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_privacy_check.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/experiments/parked_recording_recheck.dart';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import '../helpers/home_fixture_env.dart';

class _FullStorage extends InMemorySharedPreferencesStore {
  _FullStorage() : super.empty();
  @override
  Future<bool> setValue(String valueType, String key, Object value) async => false;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const owner = 'first';
  late Directory dir;
  late DateTime now;
  late RecordingWaitDeferrals waits;
  late SyncUploadGate gate;
  late List<String> asked;
  late List<String> events;
  late int posts;
  SyncUploadHttpException? refusal;
  late Future<SyncPrivacyAnswer> Function(String recording) answer;
  var current = true;

  String id(String value) => sha256.convert(utf8.encode(value)).toString();
  String path(String name) => '${dir.path}/$name';
  String row(String account) => 'recordingCustodyWaitsV2.${id(account)}';

  ParkInterval? checkedInterval;

  void restart({bool confirmed = true}) {
    waits = RecordingWaitDeferrals(() => now, persist: true);
    gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      recordingWaits: waits,
      telemetryEmitter: (name, properties) {
        if (name == RecordingUploadTelemetry.heldEvent) events.add('${properties['reason']}:${properties['hold']}');
      },
      privacyCheck: (_, __, ___) async => fail('no account hold in these tests'),
      parkCheck: (conversation, session, valid, {interval}) {
        expect(valid(), isTrue);
        checkedInterval = interval;
        asked.add('$conversation/$session');
        return answer(conversation);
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
        if (refusal != null) throw refusal!;
        return UploadFilesResult.queued('accepted');
      },
    );
    if (confirmed) waits.confirmAccountSync(SharedPreferencesUtil().uid, true);
  }

  /// The exact row earlier builds left: a park with an ordinary wait length and nothing else.
  Future<void> parkedByOldBuild(Iterable<String> names, {String account = owner}) async {
    for (final name in names) {
      await File(path(name)).writeAsString(name);
    }
    await SharedPreferencesUtil().saveString(
      row(account),
      jsonEncode({
        'owner': account,
        'waits': {
          for (final name in names) id('wal:$name'): [-1, 30, now.millisecondsSinceEpoch - 1000]
        },
      }),
    );
  }

  ParkedRecordingFile file(String name, [String? recording, bool askable = true]) => (
        path: path(name),
        conversationId: recording ?? name,
        recordingSessionId: 's',
        askable: askable,
        interval: (startMs: 1000, endMs: 2000)
      );
  Future<void> recheck(List<ParkedRecordingFile> files) =>
      gate.recheckParkedRecordings(() => files, current: () => current);
  Future<UploadFilesResult> upload(String name) =>
      gate.upload([File(path(name))], conversationId: name, recordingSessionId: 's');
  bool parked(String name) => waits.isParked('wal:$name');
  bool waiting(String name) => waits.isWaiting('wal:$name');
  final held = throwsA(isA<SyncRecordingWaitException>());

  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': owner});
    await SharedPreferencesUtil.init();
    SyncRateLimiter.instance.clear();
    dir = await Directory.systemTemp.createTemp('parked');
    now = DateTime(2026, 12, 29, 12);
    asked = [];
    events = [];
    posts = 0;
    refusal = null;
    current = true;
    answer = (_) async => SyncPrivacyAnswer.allowed;
    addTearDown(() async {
      ParkedRecordingRecheck.readFlag = null;
      await dir.delete(recursive: true);
    });
  });

  test('1927 session-only wait needs a positive answer before any audio leaves', () async {
    await File(path('a')).writeAsString('keep');
    await SharedPreferencesUtil().saveString(
      row(owner),
      jsonEncode({
        'owner': owner,
        'waits': {
          id('wal:a'): [-1, 120, 1796083200000]
        },
      }),
    );
    restart();
    answer = (_) async => SyncPrivacyAnswer.none;
    await recheck([file('a', '')]);
    await gate.retry503([path('a')]);
    await expectLater(upload('a'), held);
    expect(posts, 0);
    expect(await File(path('a')).readAsString(), 'keep');
    now = now.add(const Duration(hours: 2));
    restart();
    answer = (_) async => SyncPrivacyAnswer.allowed;
    await recheck([file('a', '')]);
    expect(asked, ['/s', '/s']);
    expect(posts, 0);
    await gate.upload([File(path('a'))], recordingSessionId: 's');
    expect(posts, 1);
  });

  test('a known refusal protects a sibling even if one of them lost its card ID', () async {
    await parkedByOldBuild(['a']);
    restart();
    await waits.parkRefusal(owner, {'wal:b'});
    await recheck([file('a', ''), file('b', 'c')]);
    now = now.add(const Duration(days: 2));
    await recheck([file('a', 'c'), file('b', '')]);
    expect(asked, isEmpty);
    expect(parked('a'), isTrue);
  });

  test('a session without a binding does not block checks for another recording', () async {
    await parkedByOldBuild(['a', 'b']);
    restart();
    answer = (id) async => id.isEmpty ? SyncPrivacyAnswer.none : SyncPrivacyAnswer.allowed;
    await recheck([
      file('a', ''),
      (
        path: path('b'),
        conversationId: 'b',
        recordingSessionId: 'other',
        askable: true,
        interval: (startMs: 1000, endMs: 2000)
      )
    ]);
    expect(asked, ['b/other', '/s']);
    expect([parked('a'), parked('b')], [true, false]);
  });

  test('a denial earlier in the same batch also prevents a session-only question', () async {
    await parkedByOldBuild(['a', 'b']);
    restart();
    answer = (id) async => id.isEmpty ? SyncPrivacyAnswer.allowed : SyncPrivacyAnswer.refused;
    await recheck([file('a', ''), file('b', 'card')]);
    expect(asked, ['card/s']);
    expect([parked('a'), parked('b')], [true, true]);
  });

  test('ten inconclusive bindings rotate across restart, with known cards served first', () async {
    final names = List.generate(12, (i) => 'f$i');
    await parkedByOldBuild([...names, 'known']);
    restart();
    final batch = [
      for (final name in names)
        (
          path: path(name),
          conversationId: '',
          recordingSessionId: name,
          askable: true,
          interval: (startMs: 1000, endMs: 2000)
        ),
      file('known'),
    ];
    answer = (id) async => id.isNotEmpty || asked.last == '/f11' ? SyncPrivacyAnswer.allowed : SyncPrivacyAnswer.none;
    await recheck(batch);
    expect(asked.first, 'known/s');
    expect(asked, hasLength(10));
    expect(parked('known'), isFalse);
    now = now.add(const Duration(hours: 1));
    restart();
    await recheck(batch);
    expect(asked.sublist(10, 13), ['/f9', '/f10', '/f11']);
    expect(parked('f11'), isFalse);
    expect(parked('f0'), isTrue);
    expect(posts, 0);
  });

  test('one answer must cover the whole unbound group, and an unknown clock keeps it parked', () async {
    await parkedByOldBuild(['a', 'b']);
    restart();
    ParkedRecordingFile last(ParkInterval? span) =>
        (path: path('b'), recordingSessionId: 's', conversationId: '', askable: true, interval: span);
    await recheck([file('a', ''), last(null)]);
    expect(asked, isEmpty);
    now = now.add(const Duration(days: 2));
    answer = (_) async => SyncPrivacyAnswer.none;
    await recheck([file('a', ''), last((startMs: 3000, endMs: 6000))]);
    expect(checkedInterval, (startMs: 1000, endMs: 6000));
    expect([parked('a'), parked('b')], [true, true]);
  });

  test('an ambiguous rollover response never sends the unnamed recording, even after manual Sync', () async {
    await parkedByOldBuild(['a']);
    restart();
    final requests = <Object?>[];
    answer = (id) => askUnexplainedPark(id, 's', () => true, interval: checkedInterval, send: (request) async {
          requests.add(jsonDecode(request.body));
          return http.Response('{"detail":"Sync privacy check unavailable"}', 503);
        });
    await recheck([
      (
        path: path('a'),
        conversationId: '',
        recordingSessionId: 's',
        askable: true,
        interval: (startMs: 2100000, endMs: 2200000)
      )
    ]);
    expect(requests, [
      {'recording_session_id': 's', 'no_stored_reason': true, 'audio_start_ms': 2100000, 'audio_end_ms': 2200000}
    ]);
    restart();
    await gate.retry503([path('a')]);
    await expectLater(gate.upload([File(path('a'))], recordingSessionId: 's'), held);
    expect(posts, 0);
    expect(parked('a'), isTrue);
    expect(await File(path('a')).exists(), isTrue);
  });

  test('a denied session-only check survives restart and manual sync', () async {
    await parkedByOldBuild(['a']);
    restart();
    answer = (_) async => SyncPrivacyAnswer.refused;
    await recheck([file('a', '')]);
    now = now.add(const Duration(days: 10));
    restart();
    await gate.retry503([path('a')]);
    await recheck([file('a', '')]);
    await expectLater(upload('a'), held);
    expect(asked, ['/s']);
    expect(posts, 0);
  });

  test('a manual sync advances a general 503 after Retry-After, never a conflict or privacy refusal', () async {
    restart();
    for (final name in ['a', 'b', 'c']) {
      await File(path(name)).writeAsString(name);
    }
    for (final hours in [0, 73]) {
      now = now.add(Duration(hours: hours));
      await waits.defer({'wal:a', 'wal:b', 'wal:c'}, 120);
    }
    await waits.parkRefusal(owner, {'wal:b'});
    await waits.defer({'wal:c'}, null, park: true, allowDailyRetry: true);
    restart();
    final paths = [path('a'), path('b'), path('c')];
    await gate.retry503(paths);
    await expectLater(upload('a'), held);
    now = now.add(const Duration(seconds: 120));
    expect(gate.canRetry503(path('a')), isTrue);
    await gate.retry503(paths);
    await expectLater(upload('b'), held);
    await expectLater(upload('c'), held);
    await upload('a');
    expect(posts, 1);
    expect(await File(path('a')).readAsString(), 'a');
  });

  test('allowed: one check covers every parked file of the recording, then the daily retry applies', () async {
    await parkedByOldBuild(['a1', 'a2']);
    restart();
    await expectLater(upload('a1'), held);
    await recheck([file('a1', 'a'), file('a2', 'a')]);
    expect(asked, ['a/s']);
    expect(posts, 0, reason: 'the check itself never sends audio');
    expect([parked('a1'), parked('a2'), waiting('a1'), waiting('a2')], everyElement(isFalse));
    expect(events, ['recheck:daily_retry']);

    refusal = SyncUploadHttpException.refused(http.Response(jsonEncode({'code': 'record_capture_conflict'}), 409));
    await expectLater(upload('a1'), throwsA(isA<SyncUploadHttpException>()));
    restart();
    expect([parked('a1'), waiting('a1')], [false, true]);
    now = now.add(const Duration(hours: 24, seconds: 1));
    expect(waiting('a1'), isFalse);
    expect(File(path('a1')).existsSync() && File(path('a2')).existsSync(), isTrue);
  });

  test('refused: stays parked across restarts and is never asked about again', () async {
    await parkedByOldBuild(['a']);
    restart();
    answer = (_) async => SyncPrivacyAnswer.refused;
    await recheck([file('a')]);
    for (var day = 0; day < 3; day++) {
      now = now.add(const Duration(days: 2));
      restart();
      await recheck([file('a')]);
      await expectLater(upload('a'), held);
    }
    expect(asked, ['a/s']);
    expect([posts, parked('a'), File(path('a')).existsSync()], [0, true, true]);
    expect(events, ['recheck:parked']);
  });

  test('no answer: the batch stops, every file stays parked, and the check runs again an hour later', () async {
    await parkedByOldBuild(['a', 'b']);
    for (final failure in [() async => SyncPrivacyAnswer.none, () async => throw const SocketException('offline')]) {
      restart();
      asked.clear();
      answer = (_) => failure();
      await recheck([file('a'), file('b')]);
      expect(asked, ['a/s']);
      expect([parked('a'), parked('b')], [true, true]);
      restart();
      now = now.add(const Duration(minutes: 59));
      await recheck([file('a'), file('b')]);
      expect(asked, ['a/s']);
      now = now.add(const Duration(minutes: 1));
    }
    answer = (_) async => SyncPrivacyAnswer.allowed;
    await recheck([file('a'), file('b')]);
    expect([parked('a'), parked('b')], [false, false]);
  });

  test('app killed while waiting for an answer: still parked, and the allowance is already spent', () async {
    await parkedByOldBuild(['a']);
    restart();
    final never = Completer<SyncPrivacyAnswer>();
    answer = (_) => never.future;
    unawaited(recheck([file('a')]));
    await pumpEventQueue();
    expect(asked, ['a/s']);
    restart();
    answer = (_) async => SyncPrivacyAnswer.allowed;
    await recheck([file('a')]);
    expect([asked.length, parked('a')], [1, true]);
    now = now.add(RecordingWaitDeferrals.parkCheckGap);
    await recheck([file('a')]);
    expect([asked.length, parked('a')], [2, false]);
  });

  test('account switch while waiting: the answer changes neither account', () async {
    await parkedByOldBuild(['a']);
    await parkedByOldBuild(['a'], account: 'other');
    restart();
    final late = Completer<SyncPrivacyAnswer>();
    answer = (_) => late.future;
    final checking = recheck([file('a')]);
    await pumpEventQueue();
    expect(asked, ['a/s']);
    await SharedPreferencesUtil().saveString('uid', 'other');
    late.complete(SyncPrivacyAnswer.allowed);
    await checking;
    expect(parked('a'), isTrue);
    await SharedPreferencesUtil().saveString('uid', owner);
    restart();
    expect(parked('a'), isTrue);
    expect(events, isEmpty);
  });

  test('a later privacy refusal parks the reopened file for good, also after sign-out', () async {
    await parkedByOldBuild(['a']);
    restart();
    await recheck([file('a')]);
    refusal =
        SyncUploadHttpException.refused(http.Response(jsonEncode({'code': 'record_capture_privacy_blocked'}), 409));
    await expectLater(upload('a'), throwsA(isA<SyncUploadHttpException>()));
    expect(parked('a'), isTrue);
    await clearPreferencesForSignOut();
    await SharedPreferencesUtil().saveString('uid', owner);
    now = now.add(const Duration(days: 2));
    restart();
    refusal = null;
    await recheck([file('a')]);
    await expectLater(upload('a'), held);
    expect([posts, asked.length], [1, 1]);
  });

  test('a revoked account hold becomes an explained park', () async {
    await parkedByOldBuild([]);
    restart();
    await waits.parkRefusal(owner, {'wal:a'}, fingerprints: {'wal:a': id('proof')});
    expect(waits.isUnexplainedPark('wal:a'), isFalse);
    await waits.parkRefusal(owner, {'wal:a'});
    expect([parked('a'), waits.isUnexplainedPark('wal:a')], [true, false]);
  });

  test('a refusal still waiting for its proof, or that never gets one, is never asked about', () async {
    await parkedByOldBuild(['old']);
    restart();
    expect(await waits.parkRefusal(owner, {'wal:new', 'wal:old'}, fingerprints: const {}), {'wal:new'});
    // The app can die here, before the hash ends: the stored rows alone must already say the reason is known.
    for (var start = 0; start < 2; start++) {
      expect([waits.isExplainedPark('wal:new'), waits.isExplainedPark('wal:old')], [true, true]);
      await recheck([file('new'), file('old')]);
      now = now.add(const Duration(days: 2));
      restart();
    }
    await waits.attachProof(owner, {'wal:new'}, {'wal:new': id('proof')});
    restart();
    expect([waits.isExplainedPark('wal:new'), waiting('new')], [true, false], reason: 'the proof allows its own check');
    await recheck([file('new'), file('old')]);
    expect(asked, isEmpty);
  });

  test('an allowed answer tells a running drain to look again; a refused one does not', () async {
    for (final reply in [SyncPrivacyAnswer.refused, SyncPrivacyAnswer.allowed]) {
      await parkedByOldBuild(['a']);
      restart();
      answer = (_) async => reply;
      final before = gate.recordingWaitReleases;
      await recheck([file('a')]);
      expect(gate.recordingWaitReleases > before, reply == SyncPrivacyAnswer.allowed);
    }
  });

  test('nothing is asked before cloud sync is confirmed on, while held, or with the switch off', () async {
    await parkedByOldBuild(['a']);
    restart(confirmed: false);
    await recheck([file('a')]);
    waits.confirmAccountSync(owner, false);
    await recheck([file('a')]);
    waits.confirmAccountSync(owner, true);
    current = false;
    await recheck([file('a')]);
    current = true;
    ParkedRecordingRecheck.readFlag = (flag) => flag == ParkedRecordingRecheck.killSwitchFlag;
    await recheck([file('a')]);
    expect([asked.length, parked('a')], [0, true]);
    ParkedRecordingRecheck.readFlag = null;
    await recheck([file('a')]);
    expect([asked.length, parked('a')], [1, false]);
  });

  test('20,000 parked recordings: 10 at a time, 100 in any 24 hours, however often the app restarts', () async {
    final names = [for (var i = 0; i < 20000; i++) 'f$i'];
    await SharedPreferencesUtil().saveString(
      row(owner),
      jsonEncode({
        'owner': owner,
        'waits': {
          for (final name in names) id('wal:$name'): [-1, 30, now.millisecondsSinceEpoch - 1000]
        },
      }),
    );
    final files = [for (final name in names) file(name)];
    restart();
    await recheck(files);
    expect(asked, [for (var i = 0; i < 10; i++) 'f$i/s'], reason: 'most urgent first');
    final start = now;
    while (now.difference(start) < const Duration(hours: 24) - const Duration(minutes: 5)) {
      now = now.add(const Duration(minutes: 5));
      if (now.minute == 0) restart();
      await recheck(files);
    }
    expect(asked.length, RecordingWaitDeferrals.parkChecksPerDay);
    now = start.add(const Duration(hours: 24));
    await recheck(files);
    expect(asked.length, RecordingWaitDeferrals.parkChecksPerDay + 10);
    expect(asked.toSet().length, asked.length);
  });

  test('checks late in one day still count early in the next, and a clock moved back frees nothing', () async {
    final names = [for (var i = 0; i < 400; i++) 'f$i'];
    await parkedByOldBuild(names);
    final files = [for (final name in names) file(name)];
    final sent = <DateTime>[];
    answer = (_) async {
      sent.add(now);
      return SyncPrivacyAnswer.refused;
    };
    restart();
    await recheck(files);
    now = now.add(const Duration(hours: 22));
    for (var i = 0; i < 30; i++) {
      await recheck(files);
      now = now.add(RecordingWaitDeferrals.parkCheckGap);
      restart();
    }
    for (final time in sent) {
      final window = sent.where((t) => !t.isBefore(time) && t.difference(time) < const Duration(hours: 24));
      expect(window.length, lessThanOrEqualTo(RecordingWaitDeferrals.parkChecksPerDay));
    }

    // The daily allowance is spent. A clock set back must not hand out another, nor block for longer than a day.
    final spent = asked.length;
    now = now.subtract(const Duration(days: 400));
    for (var i = 0; i < 95; i++) {
      restart();
      await recheck(files);
      now = now.add(RecordingWaitDeferrals.parkCheckGap);
    }
    expect(asked.length, spent);
    now = now.add(const Duration(hours: 1));
    restart();
    await recheck(files);
    expect(asked.length, spent + 10);
  });

  test('a 503 park made while the 503 retry is switched off is never asked about', () async {
    WalTemporary503Retry.readFlag = (flag) => flag == WalTemporary503Retry.killSwitchFlag;
    addTearDown(() => WalTemporary503Retry.readFlag = null);
    await parkedByOldBuild([]);
    restart();
    await waits.defer({'wal:a'}, 30);
    now = now.add(const Duration(days: 4));
    await waits.defer({'wal:a'}, 30);
    restart();
    await recheck([file('a')]);
    expect([parked('a'), waits.isUnexplainedPark('wal:a'), asked.length], [true, false, 0]);
  });

  test('one file with a known privacy refusal keeps its whole recording from being asked about', () async {
    for (final askable in [true, false]) {
      await parkedByOldBuild(['a1', 'b']);
      restart();
      asked.clear();
      await waits.parkRefusal(owner, {'wal:a2'});
      await recheck([file('a1', 'a'), file('a2', 'a', askable), file('b')]);
      expect(asked, ['b/s']);
      expect([parked('a1'), parked('a2'), parked('b')], [true, true, false]);
    }
  });

  test('nothing is asked when the allowance cannot be stored', () async {
    await parkedByOldBuild(['a']);
    restart();
    final store = SharedPreferencesStorePlatform.instance;
    SharedPreferencesStorePlatform.instance = _FullStorage();
    addTearDown(() => SharedPreferencesStorePlatform.instance = store);
    await recheck([file('a')]);
    expect([asked.length, parked('a')], [0, true]);
  });

  test('with nothing left to ask about, the backlog is not scanned again for a day', () async {
    await parkedByOldBuild(['no-recording-id']);
    restart();
    var scans = 0;
    Future<void> pass() => gate.recheckParkedRecordings(() {
          scans++;
          return const [];
        }, current: () => true);
    await pass();
    now = now.add(const Duration(hours: 23));
    await pass();
    expect(scans, 1);
    now = now.add(const Duration(hours: 1));
    await pass();
    expect([scans, asked.length], [2, 0]);
  });

  test('only a park without a reason says so, and an older server that rejects the field is no answer', () async {
    final bodies = <Object?>[];
    Future<http.Response> olderServer(ApiRequest request) async {
      final body = jsonDecode(request.body) as Map<String, dynamic>;
      bodies.add(body);
      return http.Response(body.containsKey('no_stored_reason') ? '{"detail":[]}' : '{"allowed":false}',
          body.containsKey('no_stored_reason') ? 422 : 200);
    }

    expect(await askUnexplainedPark('c', 's', () => true, send: olderServer), SyncPrivacyAnswer.none);
    expect(await askUnexplainedPark('', 's', () => true, send: olderServer), SyncPrivacyAnswer.none);
    expect(await askUnexplainedPark('', 's', () => true, interval: (startMs: 1000, endMs: 2000), send: olderServer),
        SyncPrivacyAnswer.none);
    expect(await checkSyncPrivacy('c', 's', () => true, send: olderServer), isFalse);
    expect(bodies, [
      {'conversation_id': 'c', 'recording_session_id': 's', 'no_stored_reason': true},
      {'recording_session_id': 's', 'no_stored_reason': true, 'audio_start_ms': 1000, 'audio_end_ms': 2000},
      {'conversation_id': 'c', 'recording_session_id': 's'},
    ]);
  });

  test('cloud sync turned off after a file was reopened: the upload is refused and the file parks again', () async {
    await parkedByOldBuild(['a']);
    restart();
    await recheck([file('a')]);
    expect(parked('a'), isFalse);
    refusal = SyncUploadHttpException.refused(http.Response(jsonEncode({'code': 'record_capture_privacy_blocked'}), 409,
        headers: {'x-omi-sync-disabled': 'account'}));
    await expectLater(upload('a'), throwsA(isA<SyncUploadHttpException>()));
    expect([parked('a'), waits.isUnexplainedPark('wal:a')], [true, false]);
    now = now.add(const Duration(days: 2));
    restart();
    await recheck([file('a')]);
    expect([posts, asked.length, File(path('a')).existsSync()], [1, 1, true]);
  });

  test('only an exact reply is an answer', () async {
    Future<SyncPrivacyAnswer> ask(int status, String body) =>
        askUnexplainedPark('c', 's', () => true, send: (_) async => http.Response(body, status));
    expect(await ask(200, '{"allowed":true}'), SyncPrivacyAnswer.allowed);
    expect(await ask(200, ' { "allowed" : false }\n'), SyncPrivacyAnswer.refused);
    for (final (status, body) in [
      (200, ''),
      (200, '{}'),
      (200, '{"allowed":null}'),
      (200, '{"allowed":true,"allowed":false}'),
      (200, '{"allowed":false,"extra":1}'),
      (404, '{"allowed":false}'),
      (429, '{"allowed":false}'),
      (503, '{"allowed":false}'),
    ]) {
      expect(await ask(status, body), SyncPrivacyAnswer.none, reason: '$status $body');
    }
  });
}
