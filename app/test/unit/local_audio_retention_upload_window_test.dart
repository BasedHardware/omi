import 'dart:async';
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

  test('Always cancels a recent sweep waiting for its policy', () async {
    final started = Completer<void>(), resume = Completer<void>();
    final row = before();
    File('${docs.path}/${row.filePath}').writeAsBytesSync(_audio);
    final ledger = LocalWalSyncImpl(CustodyListener(),
        now: () => now,
        freeDiskBytes: () async => free,
        retentionPayload: () async {
          started.complete();
          await resume.future;
          return null;
        });
    ledger.testWals = [row];
    final sweep = ledger.enforceSyncedCopyRetentionForTesting();
    await started.future;
    SharedPreferencesUtil().unlimitedLocalStorageEnabled = true;
    resume.complete();
    expect(await sweep, 0);
    expect(onPhone(row), isTrue);
  });

  test('a longer rollback window cancels a recent sweep waiting for its policy', () async {
    final snapshot = <String, OmiFlag>{};
    await flags(snapshot);
    final started = Completer<void>(), resume = Completer<void>();
    final row = before();
    File('${docs.path}/${row.filePath}').writeAsBytesSync(_audio);
    final ledger = LocalWalSyncImpl(CustodyListener(),
        now: () => now,
        freeDiskBytes: () async => free,
        retentionPayload: () async {
          started.complete();
          await resume.future;
          return null;
        });
    ledger.testWals = [row];
    final sweep = ledger.enforceSyncedCopyRetentionForTesting();
    await started.future;
    snapshot[LocalAudioRetention.killSwitchFlag] = (enabled: true, variant: null, payloadJson: null);
    expect(await AnalyticsManager().reloadFeatureFlags(), isTrue);
    resume.complete();
    expect(await sweep, 0);
    expect(onPhone(row), isTrue);
  });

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

  /// Finished without proof that the server holds the sound, [daysAgo] days ago.
  Map<String, Wal> unproven(int daysAgo) {
    final time = now.subtract(Duration(days: daysAgo));
    Wal row(Map<String, dynamic> fields) => Wal.fromJson({
          ..._sent(time, time, bytes: 900 * _mb).toJson()
            ..remove('custody_sha256')
            ..remove('last_diagnostic_receipt')
            ..remove('audio_evidence'),
          'uploaded_at': 0,
          'conversation_id': 'conversation',
          ...fields,
        });
    return {
      'matched by its transcript': row({'audio_evidence': WalAudioEvidence.transcriptOnly.wireName}),
      'marked by an older app': row({}),
      'marked by an older app after a failed upload': row({'uploaded_at': _at(time)}),
      'marked by an older app, no conversation': row({'conversation_id': null}),
      'transcribed on the phone': row({'on_device_only': true}),
    };
  }

  const floor = LocalAudioRetention.uploadWindowFloorBytes;

  group('the keep rule itself, also where another condition already keeps the file', () {
    bool keeps(Wal wal, int? space) => LocalAudioRetention.keepsUploadWindow(wal, _at(now), space);

    test('no proof of the sound: kept at any age and however full the phone is', () {
      now = DateTime.utc(2027, 4, 1);
      for (final MapEntry(key: name, value: wal) in unproven(90).entries) {
        for (final space in [50 * 1024 * _mb, floor, floor - 1, 0, null]) {
          expect(keeps(wal, space), isTrue, reason: '$name, $space bytes free');
        }
        expect(LocalAudioRetention.existingInstallEligible(wal, _at(now)), isFalse, reason: name);
      }
      expect(unproven(1)['transcribed on the phone']!.onDeviceOnly, isTrue);
    });

    test('proven audio, playback copies and recordings still waiting are not its business', () {
      now = DateTime.utc(2027, 4, 1);
      final unsent = unproven(90)['marked by an older app']!..syncedAt = 0;
      final playback = Wal.fromJson({...unproven(90)['marked by an older app']!.toJson(), 'playback_copy': true});
      expect(playback.playbackCopy, isTrue);
      for (final wal in [_sent(recorded, uploaded), playback, unsent]) {
        expect(keeps(wal, null), isFalse);
      }
      expect(LocalAudioRetention.existingInstallEligible(_sent(recorded, uploaded), _at(now)), isTrue);
    });

    test('a proven recording of the window: until January 31 and down to 768 MB, in every clean-up', () {
      final wal = _sent(recorded, uploaded);
      now = DateTime.utc(2027, 1, 30, 23, 59, 59);
      expect([
        for (final space in [floor, null, floor - 1]) keeps(wal, space)
      ], [
        true,
        true,
        false
      ]);
      expect(LocalAudioRetention.existingInstallEligible(wal, _at(now)), isFalse);
      now = DateTime.utc(2027, 1, 31);
      expect(keeps(wal, floor), isFalse);
      expect(LocalAudioRetention.existingInstallEligible(wal, _at(now)), isTrue);
    });
  });

  for (final (name, setting) in [
    ('7-day', SharedPreferencesUtil.localAudioRecent),
    ('30-day', ''),
    ('upgraded installs', null),
  ]) {
    test('$name clean-up: audio without proof of the sound is never freed', () async {
      SharedPreferencesUtil().localAudioRetention = setting ?? '';
      if (setting == null) SharedPreferencesUtil().autoRemoveSyncedCopies = false;
      now = DateTime.utc(2027, 4, 1);
      // Past the age, past 60 days, over the 2 GB cap, and down to a full phone.
      for (final space in [50 * 1024 * _mb, 1024 * _mb, floor, floor - 1, 0, null]) {
        free = space;
        final rows = [
          for (final days in [90, 45, 31]) ...unproven(days).values
        ];
        final proven = before();
        if (setting != null) {
          await (await phone([...rows, proven])).enforceSyncedCopyRetentionForTesting();
        } else {
          for (final wal in [...rows, proven]) {
            File('${docs.path}/${wal.filePath}').writeAsBytesSync(_audio);
          }
          // This one runs only in an app opened normally, with its remote switch on.
          final ledger = LocalWalSyncImpl(CustodyListener(),
              now: () => now,
              freeDiskBytes: () async => free,
              loadWals: () async => [...rows, proven],
              persistWals: (_) async {},
              existingRetentionOff: () async => false)
            ..start();
          await ledger.walReady;
          await ledger.applySyncedCopyRetention();
          await ledger.stop();
        }
        expect([for (final wal in rows) onPhone(wal)], everyElement(isTrue), reason: '$space bytes free');
        expect(onPhone(proven), isFalse, reason: '$space bytes free');
      }
    });
  }

  test('a full phone refuses new audio, says so, and starts again once there is space', () async {
    now = DateTime.utc(2027, 4, 1);
    free = minFreeDiskReserveBytes - 1;
    final rows = unproven(90).values.toList();
    final ledger = await phone(rows);
    Future<bool> record() => ledger.ensureStorageAdmission(bytes: 1, admittedGeneration: ledger.sessionGeneration);
    expect(await record(), isFalse);
    // Home, the live screen and Activity show "Phone storage full" from this.
    expect((ledger.retentionRisk!.reason, ledger.retentionRisk!.refusesAudio), ('disk_reserve', true));
    await ledger.enforceSyncedCopyRetentionForTesting();
    expect([for (final wal in rows) onPhone(wal)], everyElement(isTrue));
    free = 50 * 1024 * _mb;
    expect(await record(), isTrue);
    expect(ledger.retentionRisk, isNull);
  });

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
