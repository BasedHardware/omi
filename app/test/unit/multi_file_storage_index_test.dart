import 'dart:async';
import 'dart:io';
import 'dart:math' as math;

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/wals/device_file_log.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/storage_download_checkpoint.dart';
import 'package:omi/services/wals/storage_packet_spool.dart';
import 'package:omi/services/wals/storage_sync.dart';

import '../support/wals/multi_file_pendant.dart';

/// A walk replays a whole sync for every point of it.
const _long = Timeout(Duration(minutes: 4));

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const paths = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  late Directory folder;
  late MultiFilePendant pendant;
  late PhoneStore phone;
  late StorageSyncImpl sync;
  // Oldest first, as the pendant lists them; the last is the longest.
  final day = DateTime.now().millisecondsSinceEpoch ~/ 1000 - 86400;
  final recorded = [Recording(day, 200, 1), Recording(day + 1000, 220, 2), Recording(day + 2000, 400, 3)];
  final everything = {
    for (final r in recorded) r.start: {r.sample: r.packets * 10}
  };

  /// The app as it starts and connects.
  StorageSyncImpl open() {
    final device = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40, firmwareRevision: '3.0.19');
    return StorageSyncImpl(phone)
      ..testDevice = device
      ..testConnection = OmiDeviceConnection(device, pendant.connect())
      ..setLocalSync(phone);
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    folder = await Directory.systemTemp.createTemp('multi_file_index_');
    messenger.setMockMethodCallHandler(paths, (_) async => folder.path);
    pendant = MultiFilePendant([...recorded]);
    phone = PhoneStore();
    sync = open();
    await sync.refreshWalsFromDevice();
  });

  tearDown(() async {
    DeviceFileLog.now = DateTime.now;
    messenger.setMockMethodCallHandler(paths, null);
    if (folder.existsSync()) folder.deleteSync(recursive: true);
  });

  test('the end byte that follows the last packet is not the reply to DELETE', () async {
    pendant.ownDeleteTime = const Duration(milliseconds: 300);
    await sync.syncAll();
    expect(await phone.audio(recorded), everything);
    expect(pendant.files, isEmpty);
    expect(pendant.deletes, isEmpty, reason: 'the pendant deletes what it has sent; a DELETE could hit the next file');
  });

  test('a DELETE without a reply does not make the next read take another recording', () async {
    pendant = MultiFilePendant([...recorded], recording: recorded.first)..loseNextDeleteReply = true;
    sync = open();
    await sync.refreshWalsFromDevice();
    await sync.syncAll();
    expect(await phone.audio(recorded), everything);
    expect(pendant.files, isEmpty);
  });

  test('one recording at a time: the others keep naming their own files', () async {
    pendant.loseNextDeleteReply = true;
    await sync.syncWal(wal: (await sync.getMissingWals()).first);
    for (final wal in await sync.getMissingWals()) {
      await sync.syncWal(wal: wal);
    }
    expect(await phone.audio(recorded), everything);
  });

  /// Runs [body] with every wait 50 times shorter, on both sides.
  Future<void> quickly(Future<void> Function() body) => runZoned(body,
      zoneSpecification: ZoneSpecification(
          createTimer: (self, parent, zone, delay, callback) => parent.createTimer(zone, delay ~/ 50, callback),
          print: (self, parent, zone, line) {}));

  final errors = <Object>[];

  /// What the app does later on its own: it starts, connects and syncs again.
  Future<void> syncUntilDone({int rounds = 8}) async {
    for (var round = 0; round < rounds; round++) {
      while (pendant.link?.up != true) {
        await Future<void>.delayed(const Duration(milliseconds: 100));
      }
      await sync.start();
      await sync.refreshWalsFromDevice();
      try {
        await sync.syncAll();
      } catch (e) {
        errors.add(e);
        continue;
      }
      if (pendant.files.isEmpty) return;
    }
  }

  /// The killed app may still run a little in this process, so the next one
  /// works on a copy of what was on disk at this moment.
  void killApp() {
    pendant.link?.die();
    phone = phone.restarted();
    final next = Directory.systemTemp.createTempSync('multi_file_index_');
    final old = folder;
    addTearDown(() {
      if (old.existsSync()) old.deleteSync(recursive: true);
    });
    for (final entry in old.listSync(recursive: true)) {
      final path = '${next.path}${entry.path.substring(old.path.length)}';
      if (entry is Directory) Directory(path).createSync(recursive: true);
      if (entry is File) {
        File(path).parent.createSync(recursive: true);
        entry.copySync(path);
      }
    }
    folder = next;
    sync = open();
  }

  /// A read that breaks inside a recording's last block keeps the part that arrived, and
  /// the next read brings that block whole: [repeats] times at most, never a frame too few.
  Future<void> expectNothingLost({int repeats = 0}) async {
    if (repeats == 0) expect(await phone.audio(recorded), everything);
    for (final file in recorded) {
      expect(await phone.numbers(file), {for (var i = 0; i < file.packets * 10; i++) i});
      expect(phone.framesOf(file), lessThanOrEqualTo((file.packets + repeats) * 10));
    }
    final left = [await for (final entry in folder.list(recursive: true)) entry.path];
    expect(left.where((path) => path.contains('.spool')), isEmpty);
  }

  // MTU 23, 185 and 247, and one byte short of a whole block.
  for (final chunk in [20, 178, 240, 439]) {
    test('a link that carries $chunk audio bytes per packet loses no frame', () async {
      pendant.chunk = chunk;
      await sync.syncAll();
      expect(await phone.audio(recorded), everything);
      expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames), 8200, reason: 'and invents none');
      expect(pendant.files, isEmpty);
    });
  }

  test('a small-packet read that was interrupted goes on at a whole block', () async {
    await quickly(() async {
      final long = Recording(day, 1000, 7);
      pendant = MultiFilePendant([long], chunk: 240);
      sync = open();
      var packets = 0;
      pendant.at = (point) {
        if (point == 'packet' && ++packets == 16) pendant.link?.drop();
      };
      await sync.refreshWalsFromDevice();
      await sync.syncAll().then((_) {}, onError: (_) {});
      expect(phone.saved, isNotEmpty);
      await syncUntilDone();
      expect((await phone.audio([long]))[day], {7: 10000});
      expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames), 10000);
    });
  });

  test('a pendant that restarts between two recordings is listed again', () async {
    await quickly(() async {
      pendant.at = (point) {
        if (point != 'end') return;
        pendant
          ..at = null
          ..restart();
      };
      await syncUntilDone();
      await expectNothingLost();
    });
  });

  test('a slow pendant: a late DELETE never takes the next recording', () async {
    await quickly(() async {
      // Longer than the phone waits for the answer to a DELETE.
      pendant.ownDeleteTime = const Duration(seconds: 8);
      final early = <Recording>[];
      pendant.onPhoneDelete = (file) {
        if (phone.framesOf(file) < file.packets * 10) early.add(file);
      };
      await syncUntilDone();
      expect(early, isEmpty, reason: 'deleted before the phone had them');
      await expectNothingLost();
    });
  });

  test('a pendant slower than the phone waits for: it is not read again until it answers', () async {
    await quickly(() async {
      pendant.ownDeleteTime = const Duration(seconds: 50);
      await syncUntilDone();
      await expectNothingLost();
    });
  });

  test('the app is killed after the pendant deleted a recording that is not saved yet', () async {
    await quickly(() async {
      pendant.at = (point) {
        if (point != 'own delete') return;
        pendant.at = null;
        killApp();
      };
      unawaited(sync.syncAll().then((_) {}, onError: (_) {}));
      while (pendant.at != null) {
        await Future<void>.delayed(const Duration(milliseconds: 50));
      }
      expect(pendant.files, hasLength(2));
      await sync.start();
      expect((await phone.audio(recorded))[recorded.first.start], everything[recorded.first.start],
          reason: 'saved without the pendant');
      await syncUntilDone();
      await expectNothingLost();
    });
  });

  test('the disk fills up while the pendant deletes a recording', () async {
    await quickly(() async {
      pendant.at = (point) {
        if (point == 'packet') phone.diskFull = true;
      };
      await expectLater(sync.syncAll(), throwsA(anything));
      expect(pendant.files, hasLength(2), reason: 'nothing more is read while a recording waits for room');
      await sync.refreshWalsFromDevice();
      await expectLater(sync.syncAll(), throwsA(anything));
      expect(pendant.files, hasLength(2));
      pendant.at = null;
      phone.diskFull = false;
      await syncUntilDone();
      await expectNothingLost();
    });
  });

  test('audio left over at sign-out waits for its owner and goes with a deleted account', () async {
    await quickly(() async {
      pendant.at = (point) {
        // Before the last packet: once that is here, the phone saves at once.
        if (point == 'packet') phone.diskFull = true;
      };
      await expectLater(sync.syncAll(), throwsA(anything));
      pendant.at = null;
      phone.diskFull = false;
      await SharedPreferencesUtil.rawPreferences!.setString('uid', 'someone else');
      sync = open();
      await sync.start();
      expect(phone.saved, isEmpty);
      await SharedPreferencesUtil.rawPreferences!.setString('uid', 'owner');
      expect(await StorageSpoolFile.leftBy('owner'), hasLength(1));
      await StorageSpoolFile.purge({'owner'});
      expect(await StorageSpoolFile.leftBy('owner'), isEmpty);
      final left = [await for (final entry in folder.list(recursive: true)) entry.path];
      expect(left.where((path) => path.contains('.spool')), isEmpty);
    });
  });

  test('a packet of another recording stops the read at once', () async {
    final wal = (await sync.getMissingWals()).first;
    // The pendant renumbers after the phone listed the files.
    pendant.files = recorded.sublist(1);
    pendant.command([0x10]);
    await Future<void>.delayed(const Duration(milliseconds: 50));
    await expectLater(sync.syncWal(wal: wal), throwsException);
    expect(phone.saved, isEmpty);
    expect(pendant.files, recorded.sublist(1));
  });

  test('deleting recordings by hand: numbers come from a new list and stop at the first silence', () async {
    await quickly(() async {
      final extra = Recording(day - 1000, 200, 9);
      pendant.files = [extra, ...pendant.files]; // Every number moved by one.
      pendant.loseNextDeleteReply = true;
      await expectLater(sync.deleteAllPendingWals(), throwsStateError);
      expect(pendant.deletes, [recorded.last]);
      expect(await sync.getMissingWals(), hasLength(2));
      await sync.deleteAllPendingWals();
      expect(pendant.files, [extra]);
    });
  });

  test('undated recordings that look alike are both saved, and neither is deleted by guess', () async {
    await quickly(() async {
      final alike = [Recording(0, 200, 4), Recording(0, 200, 5)];
      pendant = MultiFilePendant([...alike]);
      sync = open();
      await syncUntilDone();
      expect(pendant.deletes, isEmpty);
      expect(pendant.files, isEmpty);
      expect(phone.saved.map((wal) => wal.totalFrames), [2000, 2000]);
    });
  });

  test('an undated twin beyond the end of the list is not deleted for the one that was read', () async {
    await quickly(() async {
      final alike = [Recording(0, 200, 4), Recording(0, 200, 5)];
      pendant = MultiFilePendant([...alike], recording: alike.last)..listLimit = 1;
      final early = <Recording>[];
      pendant.onPhoneDelete = (file) {
        if (phone.saved.length < 2) early.add(file);
      };
      sync = open();
      await syncUntilDone();
      expect(early, isEmpty, reason: 'deleted before the phone had them');
      expect(phone.saved.map((wal) => wal.totalFrames), [2000, 2000]);
    });
  });

  test('removals that overlap each take their own recording, and one taken twice goes once', () async {
    await quickly(() async {
      final [first, second, _] = await sync.getMissingWals();
      await Future.wait([sync.deleteWal(first), sync.deleteWal(first), sync.deleteWal(second)]);
      expect(pendant.deletes, [recorded[0], recorded[1]]);
      expect(pendant.files, [recorded[2]]);
    });
  });

  test('a removal and a sync do not run into each other', () async {
    await quickly(() async {
      final first = (await sync.getMissingWals()).first;
      final removal = sync.deleteWal(first);
      await sync.syncAll();
      await removal;
      expect(pendant.deletes, [recorded.first]);
      expect(await phone.audio(recorded), {...everything}..remove(recorded.first.start));
    });
  });

  test('the ownerless spool of an earlier app version is left alone and goes with a deleted account', () async {
    await quickly(() async {
      final left = File('${folder.path}/littlefs_download.spool')
        ..writeAsBytesSync([1, 184, ...recorded.first.bytes.sublist(0, 440)]);
      await SharedPreferencesUtil.rawPreferences!.setStringList('pairedDeviceIds:owner', ['PENDANT-1']);
      pendant.files = [];
      sync = open();
      await sync.start();
      await sync.refreshWalsFromDevice();
      expect(phone.saved, isEmpty);
      expect(left.existsSync(), isTrue);
      await StorageSpoolFile.purge({'someone else'});
      expect(left.existsSync(), isFalse, reason: 'it may be the deleted account\'s');
    });
  });

  group('a read that goes on where an earlier one stopped', () {
    final file = recorded.first;

    Future<void> stoppedAt(Object position) async => StorageDownloadCheckpoint.replaceFile(
        (await StorageDownloadCheckpoint.forWal((await sync.getMissingWals()).first))!, position);

    test('starts at zero for a position an older app saved inside a block', () async {
      // Its digest is of half the last block, which was all that had arrived.
      final half = file.bytes.sublist(file.size - 440, file.size - 220);
      await stoppedAt([file.size - 440, 5, 1995, StoragePacketSpool.digestPacket(half)]);
      pendant
        ..files = [file]
        ..chunk = 220;
      // That app had saved everything up to there.
      await phone.persistDeviceChunk(
          source: (await sync.getMissingWals()).first,
          frames: [
            for (var i = 0; i < 1995; i++) [0xb8, i >> 8, i & 0xff, ...List.filled(36, file.sample)]
          ],
          timerStart: file.start,
          admittedGeneration: 1,
          nextCollisionSequence: () => 0,
          stampFileDigest: true);
      await quickly(syncUntilDone);
      expect(phone.framesOf(file), 2000, reason: 'nothing is saved twice');
      expect(await phone.numbers(file), {for (var i = 0; i < 2000; i++) i});
      expect(pendant.files, isEmpty);
    });

    // In the last block the pendant is done before a STOP can reach it.
    for (final block in [100, 199]) {
      test('keeps what arrives when block $block is not the same, and starts at zero next', () async {
        await stoppedAt([2, block * 440, 10, (block + 1) * 10, 'another block']);
        pendant = MultiFilePendant([file], recording: block == 199 ? file : null);
        sync = open();
        await quickly(() async {
          await sync.refreshWalsFromDevice();
          await expectLater(sync.syncAll(), throwsException);
          expect(await phone.numbers(), contains(block * 10));
          expect(pendant.files, [file]);
          await syncUntilDone();
        });
        expect(await phone.numbers(), {for (var i = 0; i < 2000; i++) i});
        expect(pendant.files, isEmpty);
      });
    }
  });

  group('a file that keeps failing', () {
    // It really holds the same block twice in a row, so no read of it can be trusted. The pendant
    // still records to it, and without a date it comes before all others.
    late Recording bad;

    setUp(() async {
      bad = Recording(0, 400, 9);
      bad.bytes.setRange(100 * 440, 101 * 440, bad.bytes, 99 * 440);
      pendant = MultiFilePendant([bad, ...recorded], recording: bad);
      sync = open();
    });

    Future<bool> syncOnce() async {
      await sync.refreshWalsFromDevice();
      return sync.syncAll().then((_) => true, onError: (_) => false);
    }

    int reads() => pendant.reads.where((file) => identical(file, bad)).length;

    test('does not hold up the others, is saved once, and is read three times, then once a day', () async {
      await quickly(() async {
        expect(await syncOnce(), isFalse);
        expect(pendant.files, [bad]);
        expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames), 4000 + 8200);
        for (var i = 0; i < 5; i++) {
          await syncOnce();
        }
        expect(reads(), 3);

        sync = open(); // The app starts again.
        expect(await syncOnce(), isTrue, reason: 'nothing to retry, so the app does not come back every minute');
        expect(await sync.getMissingWals(), hasLength(1), reason: 'still there for the person');
        expect(reads(), 3);

        for (final day in [1, 2]) {
          DeviceFileLog.now = () => DateTime.now().add(Duration(days: day, minutes: day));
          for (var i = 0; i < 3; i++) {
            await syncOnce();
          }
          expect(reads(), 3 + day);
        }
        expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames), 4000 + 8200, reason: 'saved once');
        expect(pendant.deletes, isEmpty);
      });
    });

    test('is read three times, then once a day, also when the phone cannot note that', () async {
      await quickly(() async {
        await sync.refreshWalsFromDevice();
        final wal = (await sync.getMissingWals()).firstWhere((wal) => wal.timerStart == 0);
        // Nothing can be appended to a folder.
        final log = Directory('${(await StorageDownloadCheckpoint.fileFor('owner', wal)).path}.log')
          ..createSync(recursive: true);
        for (var i = 0; i < 5; i++) {
          await syncOnce();
        }
        expect(reads(), 3);

        log.deleteSync(); // It can be noted again, and the earlier tries still count.
        for (final day in [1, 2]) {
          DeviceFileLog.now = () => DateTime.now().add(Duration(days: day, minutes: day));
          for (var i = 0; i < 3; i++) {
            await syncOnce();
          }
          expect(reads(), 3 + day);
        }
      });
    });

    test('and is finished is saved whole before the pendant deletes it by itself', () async {
      await quickly(() async {
        for (final start in [0, day]) {
          final finished = Recording(start, 400, 9);
          finished.bytes.setRange(100 * 440, 101 * 440, finished.bytes, 99 * 440);
          pendant = MultiFilePendant([finished]);
          sync = open();
          final before = phone.saved.fold(0, (total, wal) => total + wal.totalFrames);
          await syncOnce();
          expect(pendant.files, isEmpty);
          expect(pendant.deletes, isEmpty);
          expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames) - before, 4000);
        }
      });
    });

    test('with a date is saved once, also when the phone cannot note that', () async {
      await quickly(() async {
        final dated = Recording(day, 400, 9);
        dated.bytes.setRange(100 * 440, 101 * 440, dated.bytes, 99 * 440);
        pendant = MultiFilePendant([dated], recording: dated);
        sync = open();
        await sync.refreshWalsFromDevice();
        final wal = (await sync.getMissingWals()).single;
        Directory('${(await StorageDownloadCheckpoint.fileFor('owner', wal)).path}.log').createSync(recursive: true);
        for (var i = 0; i < 5; i++) {
          await syncOnce();
        }
        expect(pendant.reads, hasLength(3));
        expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames), 4000);
      });
    });

    test('is tried again for another account, when it changed, and when the person asks', () async {
      await quickly(() async {
        for (var i = 0; i < 4; i++) {
          await syncOnce();
        }
        expect(reads(), 3);
        await expectLater(sync.syncWal(wal: (await sync.getMissingWals()).single), throwsException);
        expect(reads(), 4);
        await sync.refreshWalsFromDevice();
        await expectLater(sync.syncAll(manual: true), throwsException);
        expect(reads(), 5, reason: 'Sync reads it as well');
        await SharedPreferencesUtil.rawPreferences!.setString('uid', 'someone else');
        await syncOnce();
        expect(reads(), 6);
        await SharedPreferencesUtil.rawPreferences!.setString('uid', 'owner');
        await syncOnce();
        expect(reads(), 6);
        final longer = Recording(0, 600, 9);
        pendant = MultiFilePendant([longer]);
        sync = open();
        expect(await syncOnce(), isTrue);
        expect(pendant.files, isEmpty);
      });
    });

    test('is not one that a weak link only lets come further each time', () async {
      await quickly(() async {
        final long = Recording(0, 1000, 7);
        pendant = MultiFilePendant([long]);
        sync = open();
        for (var reached = 100; reached < 1000; reached += 100) {
          var sent = 0;
          pendant.onAir = (packet) {
            if (++sent == reached) pendant.link?.drop();
            return [packet];
          };
          expect(await syncOnce(), isFalse);
          while (pendant.link?.up != true) {
            await Future<void>.delayed(const Duration(milliseconds: 100));
          }
        }
        pendant.onAir = null;
        expect(await syncOnce(), isTrue);
        expect(await phone.numbers(), {for (var i = 0; i < 10000; i++) i});
        expect(phone.saved.fold(0, (total, wal) => total + wal.totalFrames), 10000, reason: 'saved once');
      });
    });
  });

  group('the phone deletes only after the pendant said the read is over', () {
    final file = recorded.first;
    final foreign = [0, 0, 0, 9, ...file.bytes.sublist(0, 440)];
    final faults = <String, void Function()>{
      'a packet of another file comes before the end byte': () => pendant
        ..ownDeleteTime = const Duration(seconds: 8)
        ..at = (point) {
          if (point == 'sent') Timer(const Duration(seconds: 4), () => pendant.send(foreign));
        },
      'the end byte never comes': () => pendant.losesEnd = true,
      for (final status in [3, 6])
        'status $status comes after the last packet and before the end byte': () => pendant
          ..ownDeleteTime = const Duration(seconds: 8)
          ..at = (point) {
            if (point == 'sent') Timer(const Duration(seconds: 4), () => pendant.send([status]));
          },
    };
    for (final MapEntry(key: name, value: fault) in faults.entries) {
      test(name, () async {
        // The one it records to, so only the phone deletes it.
        pendant = MultiFilePendant([file], recording: file);
        fault();
        sync = open();
        await quickly(() async {
          await sync.refreshWalsFromDevice();
          await expectLater(sync.syncAll(), throwsException);
          expect(phone.framesOf(file), 2000);
          expect(pendant.deletes, isEmpty);
          pendant
            ..at = null
            ..losesEnd = false;
          await syncUntilDone();
        });
        expect(pendant.files, isEmpty);
        expect(phone.framesOf(file), 2000, reason: 'saved once');
      });
    }
  });

  group('a file that is not what was listed is saved, and not deleted before a read that is', () {
    final file = recorded.first;
    final faults = <String, List<List<int>> Function(List<int> packet, List<int> before)>{
      'the last block is lost and the one before it comes twice': (packet, before) => [before],
      'the last block comes twice': (packet, before) => [packet, packet],
      'an earlier block comes again after the last': (packet, before) => [packet, before],
    };
    for (final MapEntry(key: name, value: fault) in faults.entries) {
      test(name, () async {
        // The one it records to, so only the phone deletes it.
        pendant = MultiFilePendant([file], recording: file);
        var before = <int>[], sent = 0;
        pendant.onAir = (packet) {
          final last = ++sent == file.packets;
          final arrives = last ? fault(packet, before) : [packet];
          before = packet;
          return arrives;
        };
        final savedAtDelete = <int>[];
        pendant.onPhoneDelete = (_) => savedAtDelete.add(sent);
        sync = open();
        await sync.refreshWalsFromDevice();
        await quickly(() async {
          await expectLater(sync.syncAll(), throwsException);
          expect(phone.framesOf(file), greaterThanOrEqualTo(1990));
          expect(pendant.deletes, isEmpty);
          await syncUntilDone();
        });
        expect(savedAtDelete.single, greaterThan(file.packets), reason: 'read again before it was deleted');
        final numbers = await phone.numbers();
        expect(numbers, {for (var i = 0; i < 2000; i++) i});
      });
    }
  });

  // Every point of a sync, with everything that can go wrong at it. The pendant
  // records to its last file, so that one needs a DELETE from the phone.
  final faults = <String, void Function()>{
    'the link drops': () => pendant.link?.drop(),
    'the pendant restarts': () => pendant.restart(),
    'the app is killed': killApp,
    'the disk is full': () => phone.diskFull = true,
    'the reply to DELETE is lost': () => pendant.loseNextDeleteReply = true,
    'the pendant is slow': () => pendant
      ..ownDeleteTime = const Duration(seconds: 8)
      ..deleteTime = const Duration(seconds: 8),
    'the user cancels': () => sync.cancelSync(),
  };

  Future<int> walk(Map<int, void Function()> events, {int chunk = 440}) async {
    if (folder.existsSync()) folder.deleteSync(recursive: true);
    folder = Directory.systemTemp.createTempSync('multi_file_index_');
    errors.clear();
    phone = PhoneStore();
    pendant = MultiFilePendant([...recorded], recording: recorded.last, chunk: chunk);
    final early = <Recording>[];
    pendant.onPhoneDelete = (file) {
      if (phone.framesOf(file) < file.packets * 10) early.add(file);
    };
    sync = open();
    await sync.refreshWalsFromDevice();
    var points = 0;
    void at(String _) => events[points++]?.call();
    pendant.at = at;
    phone.at = at;
    final first = sync.syncAll().then((_) => true, onError: (_) => false);
    final app = sync;
    while (identical(app, sync) && app.isSyncing) {
      await Future<void>.delayed(const Duration(milliseconds: 100));
    }
    if (identical(app, sync)) await first;
    pendant.at = null;
    phone
      ..at = null
      ..diskFull = false;
    await syncUntilDone();
    expect(early, isEmpty, reason: 'deleted before the phone had them');
    expect(pendant.files, isEmpty);
    await expectNothingLost(repeats: chunk == 440 ? 0 : events.length);
    return points;
  }

  for (final MapEntry(key: name, value: fault) in faults.entries) {
    test('no recording is lost when $name, at any point of a sync', () async {
      await quickly(() async {
        final points = await walk({});
        expect(points, greaterThan(30));
        for (var point = 0; point < points; point++) {
          try {
            await walk({point: fault});
          } catch (e) {
            fail('at point $point: $e\n$errors ${pendant.files.map((file) => file.sample)} '
                '${phone.saved.map((wal) => (wal.timerStart - day, wal.totalFrames))}');
          }
        }
      });
    }, timeout: _long);
  }

  test('no recording is lost when several things go wrong in one sync', () async {
    await quickly(() async {
      for (var seed = 0; seed < 40; seed++) {
        final random = math.Random(seed);
        final all = faults.values.toList();
        try {
          await walk({for (var i = 0; i < 3; i++) random.nextInt(35): all[random.nextInt(all.length)]},
              chunk: [440, 240, 178][seed % 3]);
        } catch (e) {
          fail('with seed $seed: $e\n$errors');
        }
      }
    });
  }, timeout: _long);
}
