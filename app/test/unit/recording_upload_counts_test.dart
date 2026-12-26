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
        // The whole body goes out before the server answers; only sent bytes can prove an account opt-out.
        for (final file in files) {
          await file.readAsBytes();
        }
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

  /// A report the server accepted.
  Future<Map<String, int>> take(List<String> names) async {
    final report = gate.uploadCounts(names.map(path), const []);
    await report.delivered();
    return report.counts;
  }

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
          'too_old',
          'unsupported_audio',
          'unreadable',
          'rejected_retrying',
          'rejected_final',
          'retries_used_up',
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

  test('each stop keeps its reason across a restart, and a sent file is not counted', () async {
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

    await waits.clear({'wal:own'});
    restart();
    expect(await take(files), {...stops}..remove('stopped_own_key'));

    await clearPreferencesForSignOut();
    expect(stored().containsKey('counts'), isFalse);
    await SharedPreferencesUtil().saveString('uid', owner);
    restart();
    expect(await take(files), {'stopped_sync_off': 1, 'stopped_refused_unlabelled': 2},
        reason: 'sign-out drops the counts; the proof that sync was off belongs to the stop itself');
  });

  group('refusals', () {
    test('a refused batch does not count under 400, 413 and 422, its single files do', () async {
      for (final status in [400, 413, 422]) {
        now = now.add(RecordingWaitDeferrals.saveWindow);
        final names = [for (var i = 0; i < 20; i++) '$status-$i'];
        await upload(names, _http(status));
        expect(await take([]), isEmpty);
        await upload([names.first]);
        await upload([names.last], _http(status));
        expect(await take([]), {'refused_$status': 1});
      }
      await upload(['old', 'older'], const SyncRecoveryWindowExceededException());
      expect(await take([]), isEmpty);
      await upload(['a', 'b'], _http(503));
      expect(await take([]), {'refused_503': 2}, reason: 'an outage is about every file of the request');
    });

    test('a file counts once per status, and each count is reported once', () async {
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

    test('refusals wait for a report the server accepted, also across a restart', () async {
      await upload(['a'], _http(500));
      expect(gate.uploadCounts([], []).counts, {'refused_500': 1});
      restart();
      final report = gate.uploadCounts([], []);
      expect(report.counts, {'refused_500': 1}, reason: 'the first report failed');
      now = now.add(RecordingWaitDeferrals.saveWindow);
      await upload(['b', 'c'], _http(500));
      await report.delivered();
      restart();
      expect(await take([]), {'refused_500': 2}, reason: 'refused while the report was on its way');
      expect(await take([]), isEmpty);
    });

    test('an accepted report that could not be stored is not sent again while the app runs', () async {
      await upload(['a'], _http(500));
      final store = SharedPreferencesStorePlatform.instance;
      SharedPreferencesStorePlatform.instance = _FullStorage();
      expect(await take([]), {'refused_500': 1});
      SharedPreferencesStorePlatform.instance = store;
      expect(await take([]), isEmpty);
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
      expect(loaded.unreported, {'refused_503': max, 'refused_413': max ~/ 2});
      final later = RecordingUploadCounts()
        ..load(jsonDecode(jsonEncode(counts.toJson())), const Duration(days: 61).inMilliseconds);
      expect(later.addRefusal(ids, 503, 3), max ~/ 2, reason: 'marks of files long gone make room');
    });

    test('no answer and a sign-in refusal are not counted', () async {
      await upload(['a'], const SocketException('offline'));
      await upload(['a'], _http(401));
      expect(await take(['a']), isEmpty);
    });
  });

  test('a late refusal for the previous account is not counted for the next one', () async {
    await File(path('a')).writeAsString('a');
    restart();
    final other = SyncUploadGate(
      limiter: SyncRateLimiter.instance,
      fairUseStatusLoader: () async => null,
      recordingWaits: waits,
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
    expect(await take(['a']), {'stopped_refused_unlabelled': 1}, reason: 'stopped, without a stored reason');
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

  group('analytics turned off', () {
    tearDown(AnalyticsManager.resetForTesting);

    test('nothing is stored, and a file still stops', () async {
      await AnalyticsManager().optOutTracking();
      await upload(['a'], _privacy);
      await upload(['b'], _http(413));
      WalTemporary503Retry.readFlag = (_) => true;
      await upload(['c'], _http(503));
      now = now.add(const Duration(days: 4));
      await upload(['c'], _http(503));
      expect(waits.isParked('wal:a') && waits.isParked('wal:c'), isTrue);
      expect(stored().containsKey('counts'), isFalse);

      AnalyticsManager().optInTracking();
      expect(await take(['a', 'b', 'c']), {'stopped_refused_unlabelled': 2});
      await upload(['b'], _http(413));
      expect(await take([]), {'refused_413': 1}, reason: 'counting starts again');
    });

    test('at launch the stored choice counts before the analytics state is loaded', () async {
      await SharedPreferencesUtil().saveBool('product_analytics_enabled', false);
      expect(AnalyticsManager.trackingEnabled, isTrue);
      await upload(['a'], _privacy);
      expect(stored().containsKey('counts'), isFalse);
    });

    test('turning it off erases what was counted', () async {
      await upload(['a'], _privacy);
      expect(stored().containsKey('counts'), isTrue);
      gate.eraseUploadCounts();
      expect(stored().containsKey('counts'), isFalse);
      expect(await take(['a']), {'stopped_refused_unlabelled': 1});
    });
  });

  test('the report covers files on this phone and stays inside what the server accepts', () async {
    final at = now.millisecondsSinceEpoch ~/ 1000;
    Wal wal(String name, WalStatus status,
            {bool local = false, WalStorage? storage, int retries = 0, String? reason, int days = 0}) =>
        Wal(
          timerStart: 1790000000,
          seconds: 60,
          codec: BleAudioCodec.opus,
          storage: storage ?? WalStorage.disk,
          status: status,
          filePath: name,
          onDeviceOnly: local,
          retryCount: retries,
        )
          ..uploadRejectionReason = reason
          ..uploadRejectedAt = reason == null ? 0 : at - days * 86400
          ..uploadRefusalLastAttemptAt = reason == null ? 0 : at - 3600;
    late List<String?> asked, askedExhausted;
    final report = uploadFileCounts([
      wal('waiting', WalStatus.miss),
      wal('spent', WalStatus.miss, retries: walMaxAutoRetries),
      wal('sent', WalStatus.synced),
      wal('processing', WalStatus.uploaded),
      wal('local', WalStatus.miss, local: true),
      wal('pendant', WalStatus.miss, storage: WalStorage.sdcard),
      wal('pendant old', WalStatus.outsideRecoveryWindow, storage: WalStorage.sdcard),
      wal('old', WalStatus.outsideRecoveryWindow),
      wal('older', WalStatus.outsideRecoveryWindow),
      wal('format', WalStatus.unsupportedAudio),
      wal('gone', WalStatus.corrupted),
      wal('today', WalStatus.uploadRejected, reason: WalUploadRejection.serverRefused, days: 1),
      wal('clock', WalStatus.uploadRejected, reason: WalUploadRejection.invalidCaptureTime, days: 30),
      wal('last day', WalStatus.uploadRejected, reason: WalUploadRejection.serverRefused, days: 7),
      wal('large', WalStatus.uploadRejected, reason: WalUploadRejection.tooLarge, days: 1),
    ], now, (paths, exhausted) {
      asked = paths.toList();
      askedExhausted = exhausted.toList();
      return (counts: {'stopped_age': 3, 'refused_503': maxReportedUploadFiles + 1}, delivered: () async {});
    });
    expect(asked, ['waiting', 'spent']);
    expect(askedExhausted, ['spent']);
    expect(report.counts, {
      'stopped_age': 3,
      'refused_503': maxReportedUploadFiles,
      'too_old': 2,
      'unsupported_audio': 1,
      'unreadable': 1,
      'rejected_retrying': 2,
      'rejected_final': 2,
    });
    final schema = jsonDecode(File('../backend/telemetry/fleet_schema.json').readAsStringSync());
    expect(jsonEncode(schema), contains('"maximum":$maxReportedUploadFiles'));
  });

  test('a file without automatic tries left counts once, as stopped when it is stopped', () async {
    await upload(['stopped'], _privacy);
    await take([]);
    final files = ['stopped', 'spent'].map(path);
    expect(gate.uploadCounts(files, files).counts, {'stopped_privacy_or_deleted': 1, 'retries_used_up': 1});
  });
}
