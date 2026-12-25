import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:crypto/crypto.dart';
import 'package:flutter/services.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/audio_sources/audio_source.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/recording_inventory.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:path/path.dart' as p;
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

class _IdleTimer implements Timer {
  @override
  bool isActive = true;
  @override
  int get tick => 0;
  @override
  void cancel() => isActive = false;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const now = 1794873600, day = 86400;
  const stopKey = 'orphanRecoveryStop';
  final good = List.generate(50, (_) => [1, 0, 0, 0, 7]).expand((v) => v).toList();
  const bad = [9, 0, 0, 0, 7];
  late Directory dir;

  String name(int seconds) => 'audio_pendant_opus_fs320_16000_1_fs320_$seconds.bin';
  Future<File> lost(int seconds, {List<int>? bytes, int? modified}) async {
    final file = await File('${dir.path}/${name(seconds)}').writeAsBytes(bytes ?? good);
    await file.setLastModified(DateTime.fromMillisecondsSinceEpoch((modified ?? seconds + 60) * 1000));
    return file;
  }

  Map<String, Object?> row(String file, [String? owner = 'owner-a']) => {
        'file_path': file,
        'timer_start': now,
        'codec': 'opus_fs320',
        'storage': 'disk',
        'status': 'synced',
        'owner_uid': owner,
        'seconds': 1,
        'total_frames': 50,
      };
  Future<void> list(List<Map<String, Object?>> rows, [String file = 'wals.json']) =>
      File('${dir.path}/$file').writeAsString(jsonEncode({'wals': rows}));

  Future<OrphanShortPassResult> pass({
    int want = 200,
    Duration readFor = const Duration(minutes: 1),
    OrphanStop? from,
    int at = now,
  }) async =>
      (await captureRecordingCensus(
        documents: dir.path,
        memoryBuckets: {'active': []},
        phoneSeconds: at,
        currentOwner: 'owner-a',
        shortPass: OrphanShortPass(want: want, readFor: readFor, from: from),
      ))
          .shortPass!;
  List<String> names(OrphanShortPassResult result) => [for (final f in result.files) p.basename(f.filePath)];

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-a'});
    await SharedPreferencesUtil.init();
    LiveWalReceipt.syncDirectoryForTesting = (_) async {};
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    dir = await Directory.systemTemp.createTemp('orphan-short-pass-');
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (_) async => dir.path,
    );
    await WalFileManager.init();
    await list([row('existing.bin')..['on_device_only'] = true]);
  });
  tearDown(() async {
    LiveWalReceipt.syncDirectoryForTesting = null;
    LiveWalReceipt.resetDirectorySyncCircuitForTesting();
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(seconds: 30);
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      null,
    );
    await dir.delete(recursive: true);
  });

  group('what a short pass opens', () {
    test('the oldest lost recordings, and no more than it may return', () async {
      for (var i = 1; i <= 60; i++) {
        await lost(now - i * day ~/ 2);
      }
      await lost(now - 29 * day - 1, bytes: bad);
      await list([row(name(now - 30 * day))]);
      final result = await pass(want: 5);
      expect(names(result), [59, 58, 57, 56, 55].map((i) => name(now - i * day ~/ 2)));
      expect(result.opened, 6, reason: 'five that return and the damaged one among them');
      expect(result.ended, isFalse);
    });

    test('nothing that a recording, another account, an unreadable list or a live writer may own', () async {
      await lost(now - 2 * day);
      await list([row(name(now - 2 * day))], 'wals_backup.json');
      expect((await pass()).opened, 0, reason: 'a backup of the list still names it');
      await list([row('other.bin', 'owner-b')], 'wals_backup.json');
      expect((await pass()).opened, 0, reason: 'another account used this phone');
      await File('${dir.path}/wals_backup.json').delete();
      final unreadable = await File('${dir.path}/wals.json.corrupt-1').writeAsString('{');
      expect((await pass()).opened, 0, reason: 'the list may name it');
      await unreadable.delete();
      await lost(now - orphanRecoveryWindowSeconds - 1);
      for (final working in [
        '${name(now - 3 * day)}.part',
        '${name(now - 3 * day)}.torn',
        'audio_omibatch_opus_fs320_16000_1_fs320_${now - 3 * day}.bin'
      ]) {
        await File('${dir.path}/$working').writeAsBytes(good);
      }
      final managed = LiveWalReceipt.uniqueName(name(now - 3 * day), LiveWalReceipt.newId());
      await File('${dir.path}/$managed').writeAsBytes(good);
      final result = await pass();
      expect(names(result), [name(now - 2 * day)]);
      expect(result.opened, 1);
    });

    test('a file written within the last hour may still get its row, so it waits for a later round', () async {
      await lost(now - 5 * day, modified: now - orphanSettledSeconds + 1);
      await lost(now - 4 * day, modified: now - orphanSettledSeconds);
      final first = await pass();
      expect(names(first), [name(now - 4 * day)]);
      final later = await pass(from: first.unusable, at: now + day);
      expect(names(later), [name(now - 5 * day), name(now - 4 * day)]);
    });
  });

  group('where the next short pass goes on', () {
    late OrphanStop stop;
    setUp(() async {
      for (var i = 0; i < 10; i++) {
        await lost(now - 20 * day + i, bytes: bad);
      }
      await lost(now - 10 * day);
      // The same capture second twice: the name decides the order.
      await lost(now - 9 * day);
      const twin = 'audio_zpendant_opus_fs320_16000_1_fs320_${now - 9 * day}.bin';
      await File('${dir.path}/${name(now - 9 * day)}').copy('${dir.path}/$twin');
      await File('${dir.path}/$twin').setLastModified(DateTime.fromMillisecondsSinceEpoch((now - 9 * day) * 1000));
      final first = await pass(want: 1);
      expect(names(first), [name(now - 10 * day)]);
      expect(first.opened, 11);
      stop = first.unusable!;
      expect((stop.name, stop.passed, stop.since), (name(now - 20 * day + 9), 10, now));
    });

    test('behind the damaged files, and behind a returned one once it is in the list', () async {
      expect((await pass(want: 1, from: stop)).opened, 1);
      final first = await pass(want: 1);
      await list([row(name(now - 10 * day))]);
      final next = await pass(want: 1, from: first.reached);
      expect(next.opened, 1);
      expect(names(next), [name(now - 9 * day)]);
      await list([row(name(now - 10 * day)), row(name(now - 9 * day))]);
      final last = await pass(want: 5, from: next.reached);
      expect(names(last).single, startsWith('audio_zpendant'));
      expect(last.ended, isTrue);
    });

    test('deleted files change nothing, an older recording that got lost meanwhile starts it over', () async {
      for (var i = 0; i < 4; i++) {
        await File('${dir.path}/${name(now - 20 * day + i)}').delete();
      }
      expect((await pass(want: 1, from: stop)).opened, 1);
      for (var i = 0; i < 5; i++) {
        await lost(now - 30 * day + i);
      }
      final result = await pass(want: 1, from: stop);
      expect(names(result), [name(now - 30 * day)]);
      expect(result.reached!.since, now);
    });

    test('from the oldest again after a day, and after the clock went back', () async {
      expect((await pass(want: 1, from: stop, at: now + day - 1)).opened, 1);
      final result = await pass(want: 1, from: stop, at: now + day);
      expect(result.opened, 11);
      expect(result.reached!.since, now + day);
      expect((await pass(want: 1, from: stop, at: now - 1)).opened, 11);
    });

    test('at the same place when there was no time to read', () async {
      final result = await pass(readFor: Duration.zero, from: stop);
      expect((result.opened, result.ended), (0, false));
      expect((result.reached!.name, result.reached!.passed, result.reached!.since), (stop.name, 10, now));
    });
  });

  group('the ledger', () {
    late List<Map<String, Object?>> events;
    var seconds = now;
    setUp(() {
      events = [];
      seconds = now;
    });
    Future<LocalWalSyncImpl> ledger({
      Future<bool> Function()? off,
      bool Function()? foreground,
      Future<RecordingOrphanCensus> Function()? scan,
    }) async {
      final sync = LocalWalSyncImpl(
        _Listener(),
        now: () => DateTime.fromMillisecondsSinceEpoch(seconds * 1000),
        orphanCensus: scan,
        orphanRecoveryOff: off ?? () async => false,
        orphanReclaimOff: () async => true,
        orphanForeground: foreground ?? () => true,
        periodic: (_, __) => _IdleTimer(),
        orphanTelemetry: events.add,
        persistWals: WalFileManager.saveWals,
      );
      sync.start();
      await sync.walReady;
      addTearDown(() async {
        await sync.stop();
        (await sync.indexWorkerForTesting)?.close();
      });
      return sync;
    }

    List<String> returned(LocalWalSyncImpl sync) =>
        [for (final w in sync.testWals.where((w) => w.recoveredOrphan)) w.filePath!];
    Future<Map?> savedStop() async {
      final raw = (await SharedPreferences.getInstance()).getString(stopKey);
      return raw == null ? null : jsonDecode(raw) as Map;
    }

    test('new audio and a new save of the list during the pass do not stop it', () async {
      await lost(now - 2 * day);
      var reads = 0;
      final sync = await ledger(off: () async {
        // The third read follows the search and the reservation.
        if (++reads == 3) {
          await lost(now - 1);
          await list([row('existing.bin'), row(name(now - 1))]);
        }
        return false;
      });
      await sync.recoverOrphanAudio(short: true);
      expect(reads, 3);
      expect(events.single['result'], 'completed');
      expect(returned(sync), [name(now - 2 * day)]);
      expect((await savedStop())!['passed'], 0);
      expect(jsonEncode(await savedStop()), isNot(contains('owner-a')));
      await sync.recoverOrphanAudio(short: true);
      expect(returned(sync), [name(now - 2 * day)], reason: 'the list names it now');
    });

    test('a file that changed or got its row meanwhile does not return, and the stop does not pass it', () async {
      await lost(now - 4 * day, bytes: bad);
      final changed = await lost(now - 3 * day);
      await lost(now - 2 * day);
      await lost(now - day);
      var reads = 0;
      late LocalWalSyncImpl sync;
      sync = await ledger(off: () async {
        if (++reads == 3) {
          await changed.writeAsBytes([...good, ...good]);
          sync.testWals.add(Wal(
            timerStart: now - 2 * day,
            codec: BleAudioCodec.opusFS320,
            seconds: 1,
            storage: WalStorage.disk,
            status: WalStatus.miss,
            ownerUid: 'owner-a',
            filePath: name(now - 2 * day),
          ));
        }
        return false;
      });
      await sync.recoverOrphanAudio(short: true);
      final counts = events.single['counts'] as Map;
      expect((counts['adopted'], counts['changed'], counts['referenced']), (1, 1, 1));
      expect(returned(sync), [name(now - day)]);
      final stop = (await savedStop())!;
      expect((stop['name'], stop['passed']), (name(now - 4 * day), 1));
    });

    test('leaving the app costs nothing and keeps the place behind the damaged files', () async {
      for (var i = 0; i < 5; i++) {
        await lost(now - 9 * day + i, bytes: bad);
      }
      await lost(now - 2 * day);
      var reads = 0, foreground = true;
      final sync = await ledger(
        foreground: () => foreground,
        off: () async {
          if (++reads == 3) foreground = false;
          return false;
        },
      );
      await sync.recoverOrphanAudio(short: true);
      expect(events.single['result'], 'background');
      expect(returned(sync), isEmpty);
      expect((await savedStop())!['passed'], 5);
      final budget = await File('${dir.path}/orphan_audio_recovery_budget.json').readAsString();
      expect((jsonDecode(budget) as Map).values.expand((v) => v as List), isEmpty);
      foreground = true;
      await sync.recoverOrphanAudio(short: true);
      expect(returned(sync), [name(now - 2 * day)]);
      expect(events.last['opened'], 1);
    });

    for (final (kind, stop) in [
      ('of another account', {'account': 'someone', 'at': now, 'name': 'z.bin', 'passed': 9, 'since': now}),
      ('that nobody can read', '{'),
      ('of an unknown shape', {'account': sha256.convert(utf8.encode('owner-a')).toString(), 'at': 'late'}),
    ]) {
      test('a stop $kind starts from the oldest recording', () async {
        await lost(now - 2 * day);
        final prefs = await SharedPreferences.getInstance();
        await prefs.setString(stopKey, stop is String ? stop : jsonEncode(stop));
        final sync = await ledger();
        await sync.recoverOrphanAudio(short: true);
        expect(returned(sync), [name(now - 2 * day)]);
      });
    }

    test('the search is skipped when nothing may return today', () async {
      await lost(now - 2 * day);
      await File('${dir.path}/orphan_audio_recovery_budget.json').writeAsString(jsonEncode({
        '*': [
          {'at': now - 60, 'count': orphanRecoveryDailyCap}
        ]
      }));
      var scans = 0;
      final sync = await ledger(scan: () {
        scans++;
        throw StateError('no search expected');
      });
      await sync.recoverOrphanAudio(short: true);
      expect((scans, events.length), (0, 0));
    });

    test('one wake returns 200 at most, oldest first, before the full search', () async {
      for (var i = 0; i < 230; i++) {
        await lost(now - 5 * day + i);
      }
      final sync = await ledger();
      sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
      for (var i = 0; i < 3000 && events.length < 2; i++) {
        await Future<void>.delayed(const Duration(milliseconds: 10));
      }
      expect([
        for (final e in events) (e['short_pass'], (e['counts'] as Map)['adopted'] ?? 0)
      ], [
        (true, orphanRecoveryPassCap),
        (false, 0),
      ]);
      expect(returned(sync), [for (var i = 0; i < 200; i++) name(now - 5 * day + i)]);
    });

    test('a pass that ran out of time goes on in 15 minutes beside a recording, a finished one in two hours', () async {
      await lost(now - 2 * day);
      var readFor = Duration.zero;
      final sync = await ledger(
        scan: () => captureRecordingCensus(
          documents: dir.path,
          memoryBuckets: {'active': []},
          phoneSeconds: seconds,
          currentOwner: 'owner-a',
          shortPass: OrphanShortPass(want: 200, readFor: readFor),
        ),
      );
      Future<bool> dueInQuarter() async {
        events.clear();
        sync.didChangeAppLifecycleState(AppLifecycleState.resumed);
        for (var i = 0; i < 1000 && events.length < 2; i++) {
          await Future<void>.delayed(const Duration(milliseconds: 10));
        }
        expect(events.length, 2);
        seconds += 15 * 60;
        sync.onFrameCaptured(WalFrame(payload: const [0xAA], syncKey: FrameSyncKey([seconds & 0xff])));
        return sync.orphanRecoveryDueNow;
      }

      expect(await dueInQuarter(), isTrue);
      readFor = const Duration(minutes: 1);
      expect(await dueInQuarter(), isFalse);
      seconds += orphanRecoveryStreamingInterval.inSeconds;
      sync.onFrameCaptured(WalFrame(payload: const [0xBB], syncKey: FrameSyncKey([1])));
      expect(sync.orphanRecoveryDueNow, isTrue);
    });
  });
}
