// Counts of refused recording files for the fleet summary. Counting never changes an upload decision.
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/sync_privacy_check.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/settings/sign_out.dart';
import 'package:omi/services/experiments/wal_temporary_503_retry.dart';
import 'package:omi/services/telemetry/sync_backlog_fleet.dart';
import 'package:omi/services/wals/recording_upload_counts.dart';
import 'package:omi/services/wals/recording_wait_deferrals.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:shared_preferences_platform_interface/shared_preferences_platform_interface.dart';

import '../helpers/home_fixture_env.dart';

class _FullStorage extends InMemorySharedPreferencesStore {
  _FullStorage() : super.empty();
  @override
  Future<bool> setValue(String valueType, String key, Object value) async => false;
}

SyncUploadHttpException _http(int status, {String? code, bool park = false, bool accountOff = false}) =>
    SyncUploadHttpException(status, 'refused',
        reasonCode: park ? 'retain_local_audio' : null, serverCode: code, accountSyncDisabled: accountOff);

final _privacy = _http(409, code: 'sync_batch_privacy_blocked', park: true);
final _ownKey = _http(409, code: 'record_capture_byok_conflict', park: true);
final _accountOff = _http(409, code: 'sync_batch_privacy_blocked', park: true, accountOff: true);

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const owner = 'first';
  late Directory dir;
  late DateTime now;
  late RecordingWaitDeferrals waits;
  late SyncUploadGate gate;
  late List<Map<String, dynamic>> failures;
  Object? refusal;
  var answer = SyncPrivacyAnswer.allowed;

  String id(String value) => sha256.convert(utf8.encode(value)).toString();
  String path(String name) => '${dir.path}/$name';
  String row(String account) => 'recordingCustodyWaitsV2.${id(account)}';

  void restart() {
    waits = RecordingWaitDeferrals(() => now, persist: true);
    gate = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      clock: () => now,
      recordingWaits: waits,
      telemetryEmitter: (name, properties) {
        if (name == RecordingUploadTelemetry.failedEvent) failures.add(properties);
      },
      privacyCheck: (_, __, ___) async => false,
      parkCheck: (_, __, ___) async => answer,
      uploader: (files,
          {onUploadProgress,
          conversationId,
          captureEvidence,
          recordingSessionId,
          audioStartSeconds,
          audioEndSeconds,
          claimLiveCapture = false,
          geolocation}) async {
        if (refusal case final error?) throw error;
        return UploadFilesResult.queued('accepted');
      },
    );
    waits.confirmAccountSync(SharedPreferencesUtil().uid, true);
  }

  Future<void> upload(List<String> names, [Object? error]) async {
    refusal = error;
    SyncRateLimiter.instance.clear();
    for (final name in names) {
      await File(path(name)).writeAsString(name);
    }
    final sent =
        gate.upload([for (final name in names) File(path(name))], conversationId: names.first, recordingSessionId: 's');
    error == null ? await sent : await expectLater(sent, throwsA(same(error)));
  }

  Future<Map<String, int>> take(List<String> names) => gate.takeUploadCounts(names.map(path));
  Future<void> store(Map<String, Object> value, {String account = owner}) =>
      SharedPreferencesUtil().saveString(row(account), jsonEncode({'owner': account, ...value}));
  Map<String, dynamic> stored([String account = owner]) =>
      jsonDecode(SharedPreferencesUtil().getString(row(account))) as Map<String, dynamic>;

  setUpAll(() => Env.init(HomeFixtureEnv()));
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': owner});
    await SharedPreferencesUtil.init();
    dir = await Directory.systemTemp.createTemp('upload-counts');
    now = DateTime(2026, 12, 29, 12);
    failures = [];
    refusal = null;
    answer = SyncPrivacyAnswer.allowed;
    restart();
    addTearDown(() async {
      WalTemporary503Retry.readFlag = null;
      await dir.delete(recursive: true);
    });
  });

  test('every state is one the server registered, and every registered state is used', () {
    final registry = jsonDecode(File('../backend/telemetry/fleet_registry.json').readAsStringSync()) as Map;
    expect(
        (registry['sync_backlog'] as Map)['upload_files'],
        unorderedEquals([
          for (final stop in UploadStop.values)
            if (stop != UploadStop.recheckNoAnswer) 'stopped_${stop.code}',
          'stopped_refused_unlabelled',
          'stopped_unknown',
          'daily_retry',
          'recheck_reopened',
          'recheck_no_answer',
          ...RecordingUploadCounts.refusalStates,
        ]));
  });

  group('files an earlier build stopped', () {
    test('a stored reason is used and anything else stays unknown', () async {
      final first = now.millisecondsSinceEpoch - 1000;
      await store({
        'waits': {
          id('wal:old'): [-1, 30, first],
          id('wal:answered'): [-1, 31, first],
          id('wal:off'): [-1, 31, first],
          id('wal:daily'): [now.millisecondsSinceEpoch + 60000, 86400, first],
          id('wal:waiting'): [now.millisecondsSinceEpoch + 60000, 30, first],
        },
        'accountDisabled': {
          id('wal:off'): [id('proof'), 0]
        },
        'daily': [id('wal:daily')],
      });
      restart();
      expect(await take(['old', 'answered', 'off', 'waiting', 'never refused']), {
        'stopped_unknown': 1,
        'stopped_refused_unlabelled': 1,
        'stopped_sync_off': 1,
      });
    });

    test('the permission check moves them between the counts', () async {
      final old = {
        'waits': {
          for (final name in ['a', 'b']) id('wal:$name'): [-1, 30, now.millisecondsSinceEpoch - 1000]
        }
      };
      Future<void> check(String name) => gate.recheckParkedRecordings(
          () => [(path: path(name), conversationId: name, recordingSessionId: 's', askable: true)],
          current: () => true);
      await store(old);
      restart();
      answer = SyncPrivacyAnswer.none;
      await check('a');
      restart();
      expect(await take(['a', 'b']), {'stopped_unknown': 2, 'recheck_no_answer': 1});

      now = now.add(const Duration(hours: 2));
      answer = SyncPrivacyAnswer.refused;
      await check('a');
      restart();
      expect(await take(['a', 'b']), {'stopped_recheck_refused': 1, 'stopped_unknown': 1});

      now = now.add(const Duration(hours: 2));
      answer = SyncPrivacyAnswer.allowed;
      await check('b');
      restart();
      expect(await take(['a', 'b']), {'stopped_recheck_refused': 1, 'daily_retry': 1, 'recheck_reopened': 1});
    });
  });

  test('each stop keeps its reason across a restart and sign-out, and a sent file is not counted', () async {
    await upload(['privacy'], _privacy);
    await upload(['own'], _ownKey);
    await upload(['off'], _accountOff);
    WalTemporary503Retry.readFlag = (_) => true;
    await upload(['aged'], _http(503));
    now = now.add(const Duration(days: 4));
    await upload(['aged'], _http(503));
    const files = ['privacy', 'own', 'off', 'aged'];
    const stops = {'stopped_privacy_or_deleted': 1, 'stopped_own_key': 1, 'stopped_sync_off': 1, 'stopped_age': 1};
    restart();
    expect(await take(files), {...stops, 'refused_409': 3, 'refused_503': 1});

    await clearPreferencesForSignOut();
    expect((stored()['counts'] as Map).keys, ['stops'], reason: 'sign-out keeps reasons, not the refusal marks');
    await SharedPreferencesUtil().saveString('uid', owner);
    restart();
    expect(await take(files), stops);

    await waits.clear({'wal:own'});
    restart();
    expect(await take(files), {...stops}..remove('stopped_own_key'));
  });

  group('refusals', () {
    test('a file counts once per status, and each count is handed out once', () async {
      await upload(['a', 'b'], _http(500));
      await upload(['a', 'b'], _http(500));
      restart();
      await upload(['a'], _http(500));
      for (final (name, error) in [
        ('a', _http(413)),
        ('c', _http(418)),
        ('d', const SyncInvalidCaptureTimeException(serverReason: 'invalid_capture_time')),
        ('e', const SyncRecoveryWindowExceededException()),
      ]) {
        now = now.add(RecordingWaitDeferrals.saveWindow);
        await upload([name], error);
      }
      restart();
      const counts = {'refused_500': 2, 'refused_413': 1, 'refused_other': 1, 'refused_400': 1, 'refused_422': 1};
      expect(await take([]), counts);
      expect(await take([]), isEmpty);
      restart();
      await upload(['a'], _http(413));
      expect(await take([]), isEmpty);

      await upload(['a']);
      await upload(['a'], _http(413));
      expect(await take([]), {'refused_413': 1}, reason: 'an accepted file starts over');
    });

    test('a count lost with the app before it was stored is counted at the next refusal', () async {
      await upload(['a'], _http(413));
      await upload(['b'], _http(413));
      restart();
      await upload(['b'], _http(413));
      expect(await take([]), {'refused_413': 2});
    });

    test('a count that could not be stored as sent waits for the next report', () async {
      await upload(['a'], _http(500));
      final store = SharedPreferencesStorePlatform.instance;
      SharedPreferencesStorePlatform.instance = _FullStorage();
      expect(await take([]), isEmpty);
      SharedPreferencesStorePlatform.instance = store;
      expect(await take([]), {'refused_500': 1});
    });

    test('a full list counts no further file instead of counting old ones again', () {
      final counts = RecordingUploadCounts();
      const max = RecordingUploadCounts.maxFiles;
      final ids = [for (var i = 0; i < max + 50; i++) id('$i')];
      expect(counts.addRefusal(ids, 503, 1), max ~/ 2, reason: 'an outage leaves room for the rest');
      expect(counts.addRefusal(ids.skip(max ~/ 2), 413, 1), max ~/ 2);
      expect(counts.addRefusal(ids, 503, 2), max ~/ 2, reason: 'files already marked still count per status');
      expect(counts.addRefusal(ids, 503, 2), 0);
      final loaded = RecordingUploadCounts()..load(jsonDecode(jsonEncode(counts.toJson())), 3);
      expect(loaded.addRefusal(ids, 503, 3), 0);
      expect(loaded.takeUnreported(), {'refused_503': max, 'refused_413': max ~/ 2});
      final later = RecordingUploadCounts()
        ..load(jsonDecode(jsonEncode(counts.toJson())), const Duration(days: 61).inMilliseconds);
      expect(later.addRefusal(ids, 503, 3), max ~/ 2, reason: 'marks of files long gone make room');
    });

    test('the event carries the exact status, the age and how many files are new', () async {
      Map<String, Object?> facts() => {
            for (final key in ['http_status', 'first_refusal_age', 'new_file_count'])
              if (failures.last.containsKey(key)) key: failures.last[key]
          };
      await upload(['a'], _http(413));
      expect(facts(), {'http_status': 413, 'first_refusal_age': 'first', 'new_file_count': 1});
      for (final (wait, age) in const [
        (Duration(minutes: 30), 'under_1h'),
        (Duration(hours: 2), 'under_1d'),
        (Duration(days: 1), 'under_3d'),
        (Duration(days: 3), 'under_7d'),
        (Duration(days: 4), 'over_7d'),
      ]) {
        now = now.add(wait);
        restart();
        await upload(['a'], _http(413));
        expect(facts(), {'http_status': 413, 'first_refusal_age': age, 'new_file_count': 0});
      }
      await upload(['a', 'b'], _http(418));
      expect(facts(), {'http_status': 418, 'first_refusal_age': 'over_7d', 'new_file_count': 2});
      for (final error in [const SocketException('offline'), _http(401)]) {
        await upload(['c'], error);
        expect(facts(), isEmpty, reason: 'the server did not refuse the file');
      }
      final sent = jsonEncode(failures);
      expect(sent, isNot(contains(id('wal:a'))));
      expect(sent, isNot(contains(path('a'))));
    });
  });

  test('a late refusal for the previous account is not counted for the next one', () async {
    await File(path('a')).writeAsString('a');
    restart();
    final other = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      recordingWaits: waits,
      telemetryEmitter: (name, properties) {
        if (name == RecordingUploadTelemetry.failedEvent) failures.add(properties);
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
        await SharedPreferencesUtil().saveString('uid', 'second');
        throw _privacy;
      },
    );
    await expectLater(other.upload([File(path('a'))]), throwsA(same(_privacy)));
    expect(await take(['a']), isEmpty);
    await SharedPreferencesUtil().saveString('uid', owner);
    expect(await take(['a']), {'stopped_privacy_or_deleted': 1});
  });

  test('unreadable counts are dropped and the stored waits still apply', () async {
    final stopped = [-1, 31, now.millisecondsSinceEpoch - 1000];
    for (final counts in [
      'text',
      ['list'],
      {'stops': 3, 'refused': 'x', 'unreported': [], 'reopened': 'many'},
      {
        'stops': {id('wal:a'): 'something new'},
        'refused': {
          'x': [],
          'y': [1, 'two'],
          'z': null
        },
        'unreported': {'refused_999': 4, 'refused_409': -1, 'wal': 2},
        'reopened': -5,
      },
    ]) {
      await store({
        'waits': {id('wal:a'): stopped},
        'counts': counts,
      });
      restart();
      expect(waits.isParked('wal:a'), isTrue);
      expect(await take(['a']), {'stopped_refused_unlabelled': 1});
    }
  });

  test('with tracking off no refusal is counted', () async {
    addTearDown(AnalyticsManager.resetForTesting);
    await AnalyticsManager().optOutTracking();
    await upload(['a'], _http(413));
    expect(failures.single.containsKey('new_file_count'), isFalse);
    expect(await take(['a']), isEmpty);
  });

  test('the report covers files waiting on this phone and stays inside what the server accepts', () async {
    Wal wal(String name, {WalStatus status = WalStatus.miss, bool local = false, WalStorage? storage}) => Wal(
          timerStart: 1790000000,
          seconds: 60,
          codec: BleAudioCodec.opus,
          storage: storage ?? WalStorage.disk,
          status: status,
          filePath: name,
          onDeviceOnly: local,
        );
    late List<String?> asked;
    final counts = await uploadFileCounts([
      wal('waiting'),
      wal('sent', status: WalStatus.synced),
      wal('local', local: true),
      wal('pendant', storage: WalStorage.sdcard),
    ], (paths) async {
      asked = paths.toList();
      return {'stopped_age': 3, 'refused_503': maxReportedUploadFiles + 1};
    });
    expect(asked, ['waiting']);
    expect(counts, {'stopped_age': 3, 'refused_503': maxReportedUploadFiles});
    final schema = jsonDecode(File('../backend/telemetry/fleet_schema.json').readAsStringSync());
    expect(jsonEncode(schema), contains('"maximum":$maxReportedUploadFiles'));
  });
}
