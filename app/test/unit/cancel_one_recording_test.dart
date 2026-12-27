import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/http/api/sync_job_cancel.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/services/wals/wal_sqlite_mode.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}

  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _Store implements WalServerCancelStore {
  List<WalServerCancelTombstone> rows = [];

  @override
  Future<List<WalServerCancelTombstone>> load() async => List.of(rows);

  @override
  Future<bool> save(List<WalServerCancelTombstone> tombstones) async {
    rows = List.of(tombstones);
    return true;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const me = 'owner-a';
  const channel = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late Directory dir;
  late bool? oldMode;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('cancel-one-');
    SharedPreferences.setMockInitialValues({'uid': me, 'unlimitedLocalStorageEnabled': true});
    await SharedPreferencesUtil.init();
    messenger.setMockMethodCallHandler(channel, (_) async => dir.path);
    SyncRateLimiter.instance.clear();
    oldMode = walSqliteStoreOverride;
  });

  tearDown(() async {
    await WalFileManager.resetIndexStoreForTesting();
    walSqliteStoreOverride = oldMode;
    messenger.setMockMethodCallHandler(channel, null);
    await dir.delete(recursive: true);
  });

  Wal recording(String file, {int second = 0, String owner = me, String? job}) => Wal(
        timerStart: 1700000000 + second,
        codec: BleAudioCodec.opus,
        seconds: 60,
        totalFrames: 3000,
        status: job == null ? WalStatus.miss : WalStatus.uploaded,
        storage: WalStorage.disk,
        device: 'omi-1',
        ownerUid: owner,
        filePath: file,
      )..jobId = job;

  final cases = <({String name, String? job, int second, String owner, String? otherJob, WalStatus after})>[
    (name: 'same second, one upload', job: 'j1', second: 0, owner: me, otherJob: 'j1', after: WalStatus.miss),
    (name: 'another second, one upload', job: 'j1', second: 1, owner: me, otherJob: 'j1', after: WalStatus.miss),
    (name: 'unlisted, one upload', job: 'j1', second: 0, owner: 'owner-b', otherJob: 'j1', after: WalStatus.uploaded),
    (name: 'same second, two uploads', job: 'j1', second: 0, owner: me, otherJob: 'j2', after: WalStatus.uploaded),
    (name: 'same second, not uploaded', job: null, second: 0, owner: me, otherJob: null, after: WalStatus.miss),
    (name: 'unlisted, not uploaded', job: null, second: 0, owner: 'owner-b', otherJob: null, after: WalStatus.miss),
  ];

  for (final sqlite in [true, false]) {
    for (final reply in [SyncJobCancelOutcome.cancelled, SyncJobCancelOutcome.erasurePending]) {
      for (final c in cases) {
        test('cancelling one recording keeps the other: ${c.name} (sqlite $sqlite, ${reply.name})', () async {
          walSqliteStoreOverride = sqlite;
          await WalFileManager.resetIndexStoreForTesting();
          await WalFileManager.init();
          final selectedFile = await File('${dir.path}/selected.bin').writeAsBytes([41]);
          final otherFile = await File('${dir.path}/other.bin').writeAsBytes([42]);
          final selected = recording('selected.bin', job: c.job);
          final other = recording('other.bin', second: c.second, owner: c.owner, job: c.otherJob);
          final cancelled = <String>[];
          final sync = LocalWalSyncImpl(
            _Listener(),
            persistWals: (_) async {},
            serverCancelStore: _Store(),
            serverCancel: (job) async {
              cancelled.add(job);
              return SyncJobCancelResult(reply);
            },
          );
          addTearDown(sync.stop);
          final listed = c.owner == me;
          sync.testWals = [other, selected].where((w) => w.ownerUid == me).toList();
          if (!listed) sync.testForeignWals.add(other);

          await sync.deleteWal(selected);

          expect(selectedFile.existsSync(), isFalse);
          expect(sync.testWals, listed ? [other] : isEmpty);
          expect(sync.testForeignWals, listed ? isEmpty : [other]);
          expect(await otherFile.readAsBytes(), [42]);
          expect(other.status, c.after);
          expect(other.jobId, c.after == WalStatus.uploaded ? c.otherJob : isNull);
          expect(cancelled, [if (c.job != null) c.job]);
        });
      }
    }
  }
}
