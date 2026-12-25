import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_audio_retention.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/analytics/adapters/posthog_adapter.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../support/custody_test_helpers.dart';

const _mb = 1024 * 1024;
const _owner = 'owner';
const _audio = [1, 0, 0, 0, 1];
final _number = 'bp_go_${'a1' * 32}';
int _at(DateTime time) => time.millisecondsSinceEpoch ~/ 1000;
int _row = 0;

/// A sent recording as the saved index holds it. It carries the server's proof of the original, so
/// the clean-up may take it and only the upload window decides.
Wal _sent(DateTime recorded, DateTime uploaded, {int bytes = 0}) {
  final start = _at(recorded) - _row++;
  return Wal.fromJson({
    'timer_start': start,
    'codec': 'opus',
    'seconds': 60,
    'status': 'synced',
    'storage': 'disk',
    'device': 'omi',
    'owner_uid': _owner,
    'last_diagnostic_receipt': _number,
    'uploaded_at': _at(uploaded),
    'synced_at': _at(uploaded),
    'storage_total_bytes': bytes,
    'audio_evidence': WalAudioEvidence.serverAudio.wireName,
    'custody_sha256': sha256.convert(_audio).toString(),
    'file_path': 'audio_omi_opus_16000_1_$start.bin',
  });
}

/// [wal] with the server's proof of the original, as above.
Wal _proven(Wal wal) => Wal.fromJson({
      ...wal.toJson(),
      'audio_evidence': WalAudioEvidence.serverAudio.wireName,
      'custody_sha256': sha256.convert(_audio).toString(),
    });

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final recorded = DateTime.utc(2026, 12, 17, 12);
  final uploaded = DateTime.utc(2026, 12, 17, 13);
  Wal before() => _sent(DateTime.utc(2026, 12, 13, 12), DateTime.utc(2026, 12, 13, 13));
  late Directory docs;
  late DateTime now;
  late int? free;

  setUp(() async {
    docs = await custodyDirectory();
    addTearDown(() => docs.delete(recursive: true));
    SharedPreferencesUtil().localAudioRetention = SharedPreferencesUtil.localAudioRecent;
    now = DateTime.utc(2026, 12, 26);
    free = 50 * 1024 * _mb;
  });
  tearDown(AnalyticsManager.resetForTesting);

  bool onPhone(Wal wal) => File('${docs.path}/${wal.filePath}').existsSync();

  Future<LocalWalSyncImpl> phone([List<Wal>? rows, bool? retentionOff]) async {
    final ledger = LocalWalSyncImpl(CustodyListener(),
        now: () => now,
        freeDiskBytes: () async => free,
        retentionV2Off: retentionOff == null ? null : () => retentionOff,
        walFileLength: (wal) async => wal.storageTotalBytes);
    await ledger.loadForOnDeviceWorker();
    if (rows != null) {
      for (final wal in rows) {
        File('${docs.path}/${wal.filePath}').writeAsBytesSync(_audio);
      }
      ledger.testWals = [...rows];
    }
    return ledger;
  }

  Future<List<bool>> cleanUp(List<Wal> rows) async {
    await (await phone(rows)).enforceSyncedCopyRetentionForTesting();
    return [for (final wal in rows) onPhone(wal)];
  }

  /// A cold launch with this flag answer; null is no answer (offline).
  Future<void> flags(Map<String, OmiFlag>? answer, {bool analyticsOn = true, bool reload = true}) async {
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
        const MethodChannel('posthog_flutter'),
        (call) async => call.method.toLowerCase().contains('distinctid') ? _owner : null);
    if (!analyticsOn) await (await SharedPreferences.getInstance()).setBool('product_analytics_enabled', false);
    AnalyticsManager.configure(PostHogAnalyticsAdapter(apiKey: 'test', omiFlags: () async => answer));
    await AnalyticsManager.init();
    AnalyticsManager().bindIdentity(_owner);
    for (var i = 0; i < 200 && analyticsOn && AnalyticsManager().settledDistinctId == null; i++) {
      await Future<void>.delayed(const Duration(milliseconds: 5));
    }
    if (reload) await AnalyticsManager().reloadFeatureFlags();
  }

  group('a recording of 8 days uploaded in the window stays, another one goes', () {
    final states = <String, Future<void> Function()>{
      'first clean-up, before the flags answer': () => flags({}, reload: false),
      'flags answered without a rule': () => flags({}),
      'a 7-day rule': () => flags({
            LocalAudioRetention.remoteFlag: (enabled: true, variant: null, payloadJson: '{"days": 7}'),
          }),
      'no network': () => flags(null),
      'analytics off': () => flags({}, analyticsOn: false),
    };
    for (final state in states.entries) {
      test(state.key, () async {
        await state.value();
        expect(await cleanUp([_sent(recorded, uploaded), before()]), [true, false]);
      });
    }

    test('after a restart from the saved index', () async {
      final kept = _sent(recorded, uploaded), other = before();
      await (await phone([kept, other])).persistRetryMetadata(kept);
      final restarted = await phone();
      expect(await restarted.getAllWals(), hasLength(2));
      expect(await restarted.enforceSyncedCopyRetentionForTesting(), 1);
      expect([onPhone(kept), onPhone(other)], [true, false]);
    });
  });

  test('confirmed from Dec 13 16:51, recorded until Dec 23 05:10 UTC', () async {
    now = DateTime.utc(2027, 1, 5);
    const second = Duration(seconds: 1);
    final first = DateTime.utc(2026, 12, 13, 16, 51), last = DateTime.utc(2026, 12, 23, 5, 10);
    final old = DateTime.utc(2026, 12, 10), late = DateTime.utc(2026, 12, 25);
    _row = 0;
    final atEnd = _sent(last, late);
    _row = 0;
    final afterEnd = _sent(last.add(second), late);
    expect(await cleanUp([_sent(old, first.subtract(second)), _sent(old, first), atEnd, afterEnd]),
        [false, true, true, false]);
  });

  test('a device clock ahead: uploaded in the window with a later recording time', () async {
    now = DateTime.utc(2027, 1, 5);
    final ahead = DateTime.utc(2026, 12, 24, 4);
    expect(
        await cleanUp([
          _sent(ahead, DateTime.utc(2026, 12, 23, 5, 10)),
          _sent(ahead, DateTime.utc(2026, 12, 23, 5, 10, 1)),
        ]),
        [true, false]);
  });

  test('uploaded just before the window and confirmed in it', () async {
    final wal = Wal.fromJson({
      ..._sent(DateTime.utc(2026, 12, 13, 12), DateTime.utc(2026, 12, 13, 16, 50)).toJson(),
      'synced_at': _at(DateTime.utc(2026, 12, 13, 16, 53)),
    });
    expect(await cleanUp([wal]), [true]);
  });

  group('what the phone stored about the upload does not matter', () {
    /// Sends one recording through the app's own upload code, one answer per attempt, then checks
    /// it 8 days after the last attempt, read back from the saved index.
    Future<(bool, Wal)> send(List<(DateTime, UploadFilesResult, String?)> attempts, {DateTime? at}) async {
      final wal = Wal.fromJson({..._sent(at ?? recorded, uploaded).toJson()}
        ..remove('last_diagnostic_receipt')
        ..addAll({'status': 'miss', 'uploaded_at': 0, 'synced_at': 0}));
      File('${docs.path}/${wal.filePath}').writeAsBytesSync(_audio);
      late UploadFilesResult answer;
      String? job;
      final ledger = LocalWalSyncImpl(CustodyListener(),
          now: () => now,
          freeDiskBytes: () async => free,
          uploadGate: SyncUploadGate(
              limiter: SyncRateLimiter.instance,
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
                  answer),
          jobStatusFetcher: (id) async => SyncJobFetch(
              SyncJobFetchOutcome.ok,
              SyncJobStatusResponse.fromJson({
                'job_id': id,
                'status': job,
                'total_files': 1,
                'total_segments': 1,
                if (job == 'failed') 'failed_segments': 1,
                if (job == 'completed')
                  'result': {
                    'new_memories': ['c'],
                    'updated_memories': []
                  },
              })));
      await ledger.loadForOnDeviceWorker();
      ledger.testWals = [wal];
      for (final (time, reply, status) in attempts) {
        (now, answer, job) = (time, reply, status);
        await ledger.syncWal(wal: wal);
        if (status == null) continue;
        now = now.add(const Duration(hours: 1));
        await ledger.reconcileUploadedWals();
        expect(wal.status, status == 'completed' ? WalStatus.synced : WalStatus.miss);
      }
      expect(wal.status, WalStatus.synced);
      final stored = _proven(wal);
      ledger.testWals = [stored];
      await ledger.persistRetryMetadata(stored);
      now = now.add(const Duration(days: 8));
      final restarted = await phone();
      final row = (await restarted.getAllWals()).single;
      await restarted.enforceSyncedCopyRetentionForTesting();
      return (onPhone(row), row);
    }

    UploadFilesResult covered() => UploadFilesResult.done(
        SyncLocalFilesResponse.fromJson({'new_memories': [], 'updated_memories': [], 'outcome': 'success'}));

    test('answered "already covered": no number and no upload time', () async {
      final (kept, row) = await send([(uploaded, covered(), null)]);
      expect((row.lastDiagnosticReceipt, row.uploadedAt), (null, 0));
      expect(kept, isTrue);
    });

    test('a second attempt after the window replaced number and time', () async {
      final (kept, row) = await send([
        (DateTime.utc(2026, 12, 22), UploadFilesResult.queued(_number), 'failed'),
        (DateTime.utc(2026, 12, 24), UploadFilesResult.queued('bp_wh_2'), 'completed'),
      ]);
      expect((row.lastDiagnosticReceipt, row.uploadedAt), ('bp_wh_2', _at(DateTime.utc(2026, 12, 24))));
      expect(kept, isTrue);
    });

    test('a second attempt was answered "already covered"', () async {
      final (kept, _) = await send([
        (DateTime.utc(2026, 12, 22), UploadFilesResult.queued(_number), 'failed'),
        (DateTime.utc(2026, 12, 24), covered(), null),
      ]);
      expect(kept, isTrue);
    });

    test('an ordinary upload before the window goes', () async {
      final (kept, _) = await send([(DateTime.utc(2026, 12, 13, 13), UploadFilesResult.queued(_number), 'completed')],
          at: DateTime.utc(2026, 12, 13, 12));
      expect(kept, isFalse);
    });

    test('sent in the background, noticed days later; index without number and upload time', () async {
      final noticed = _sent(DateTime.utc(2026, 12, 22), DateTime.utc(2026, 12, 25));
      final bare = Wal.fromJson({..._sent(recorded, uploaded).toJson()}
        ..remove('last_diagnostic_receipt')
        ..remove('uploaded_at'));
      now = DateTime.utc(2027, 1, 5);
      expect(await cleanUp([noticed, bare]), [true, true]);
    });
  });

  group('the older clean-up, 30 days after confirmation, keeps the window too', () {
    for (final (name, setting, off) in [
      ('on by default for installs between the two defaults', '', false),
      ('switched back on for new installs', SharedPreferencesUtil.localAudioRecent, true),
    ]) {
      test(name, () async {
        SharedPreferencesUtil().localAudioRetention = setting;
        expect(SharedPreferencesUtil().autoRemoveSyncedCopies, isTrue);
        Future<List<bool>> clean() async {
          final rows = [_sent(recorded, uploaded), before()];
          await (await phone(rows, off)).enforceSyncedCopyRetentionForTesting();
          return [for (final wal in rows) onPhone(wal)];
        }

        for (final day in [DateTime.utc(2027, 1, 17), DateTime.utc(2027, 1, 30, 23, 59, 59)]) {
          now = day;
          expect(await clean(), [true, false], reason: '$day');
        }
        free = LocalAudioRetention.uploadWindowFloorBytes - 1;
        expect(await clean(), [false, false]);
        free = 50 * 1024 * _mb;
        now = DateTime.utc(2027, 1, 31);
        expect(await clean(), [false, false]);
      });
    }
  });

  test('no upload and no confirmation time: neither clean-up takes it, inside or before the window', () async {
    Wal unsent(DateTime recorded) => Wal.fromJson({
          ..._sent(recorded, uploaded).toJson()..remove('last_diagnostic_receipt'),
          'uploaded_at': 0,
          'synced_at': 0,
        });
    now = DateTime.utc(2027, 1, 20);
    for (final setting in [SharedPreferencesUtil.localAudioRecent, '']) {
      SharedPreferencesUtil().localAudioRetention = setting;
      expect(await cleanUp([unsent(recorded), unsent(DateTime.utc(2026, 12, 1)), before()]), [true, true, false],
          reason: 'setting "$setting"');
    }
  });

  test('the ordinary clean-up is back on January 31', () async {
    now = DateTime.utc(2027, 1, 30, 23, 59, 59);
    expect(await cleanUp([_sent(recorded, uploaded)]), [true]);
    now = DateTime.utc(2027, 1, 31);
    expect(await cleanUp([_sent(recorded, uploaded)]), [false]);
  });

  for (final setting in [SharedPreferencesUtil.localAudioRecent, '']) {
    test('little space, ${setting.isEmpty ? '30-day' : '7-day'} clean-up: the other recordings go first', () async {
      SharedPreferencesUtil().localAudioRetention = setting;
      now = DateTime.utc(2027, 1, 20);
      const floor = LocalAudioRetention.uploadWindowFloorBytes;
      for (final (space, stays) in [
        (1024 * _mb, true),
        (floor, true),
        (null, true),
        (floor - 1, false),
        (400 * _mb, false),
      ]) {
        free = space;
        expect(await cleanUp([_sent(recorded, uploaded), before()]), [stays, false], reason: '$space bytes free');
      }
    });
  }

  test('1 GB free: recent recordings from after the window are freed too, the window stays', () async {
    free = 1024 * _mb;
    final recent = _sent(DateTime.utc(2026, 12, 24), DateTime.utc(2026, 12, 24, 1));
    expect(await cleanUp([_sent(recorded, uploaded), recent]), [true, false]);
  });

  test('the window is released before the phone refuses new recordings', () {
    expect(LocalAudioRetention.uploadWindowFloorBytes, greaterThan(minFreeDiskReserveBytes));
  });

  test('over the 2 GB cap the other recordings go and the window stays', () async {
    Wal recent(int hour) =>
        _sent(DateTime.utc(2026, 12, 24, hour), DateTime.utc(2026, 12, 24, hour, 30), bytes: 900 * _mb);
    final kept = [for (var i = 0; i < 3; i++) _sent(recorded, uploaded, bytes: 900 * _mb)];
    expect(await cleanUp([...kept, recent(1), recent(2), recent(3)]), [true, true, true, false, true, true]);
    expect(
        await cleanUp([for (var i = 0; i < 3; i++) _sent(recorded, uploaded, bytes: 900 * _mb)]), everyElement(isTrue));
  });

  /// Released because the transcript seems to cover it; null evidence is a row an older app wrote.
  Wal matched(int daysAgo, {bool explicit = true}) {
    final time = now.subtract(Duration(days: daysAgo));
    final json = _sent(time, time, bytes: 900 * _mb).toJson()
      ..remove('custody_sha256')
      ..remove('last_diagnostic_receipt')
      ..remove('audio_evidence');
    return Wal.fromJson({
      ...json,
      'uploaded_at': 0,
      'conversation_id': 'conversation',
      if (explicit) 'audio_evidence': WalAudioEvidence.transcriptOnly.wireName,
    });
  }

  for (final setting in [SharedPreferencesUtil.localAudioRecent, '']) {
    test('${setting.isEmpty ? '30-day' : '7-day'} clean-up: a transcript match alone never frees a file', () async {
      SharedPreferencesUtil().localAudioRetention = setting;
      now = DateTime.utc(2027, 4, 1);
      // Past the age, past 60 days, over the 2 GB cap, and with 1 GB free.
      for (final space in [50 * 1024 * _mb, 1024 * _mb, LocalAudioRetention.uploadWindowFloorBytes, null]) {
        free = space;
        final rows = [
          for (final days in [90, 45, 31])
            for (final explicit in [true, false]) matched(days, explicit: explicit)
        ];
        expect(rows.every((wal) => wal.releasedByTranscriptOnly), isTrue);
        expect(await cleanUp([...rows, before()]), [for (final _ in rows) true, false], reason: '$space bytes free');
      }
    });
  }

  group('a person\'s own delete works as before', () {
    final deletes = <String, Future<void> Function(LocalWalSyncImpl phone, Wal wal)>{
      'one recording': (phone, wal) => phone.deleteWal(wal),
      'Delete everything': (phone, wal) => phone.deleteAllSyncedWals(includeUnconfirmed: true),
      'Free up space': (phone, wal) => phone.deleteAllSyncedWals(),
      'account deletion': (phone, wal) => phone.purgeAccountWals(_owner),
    };
    for (final delete in deletes.entries) {
      test(delete.key, () async {
        final wal = _sent(recorded, uploaded);
        final ledger = await phone([wal]);
        await delete.value(ledger, wal);
        expect(onPhone(wal), isFalse);
        expect(await ledger.getAllWals(), isEmpty);
      });
    }
  });
}
