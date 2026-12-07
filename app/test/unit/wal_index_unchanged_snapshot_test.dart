import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:omi/utils/wal_index_save_meter.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('wal-index-unchanged-');
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    await WalFileManager.init();
  });

  tearDown(() async {
    WalIndexSaveMeter.sinkForTesting = null;
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), null);
    await dir.delete(recursive: true);
  });

  test('an identical snapshot row is not rewritten and a real change still is', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    final wal = Wal(
      codec: BleAudioCodec.opus,
      timerStart: 1,
      seconds: 1,
      totalFrames: 1,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'device',
      filePath: 'audio_device_opus_16000_1_fs160_1.bin',
    );
    final index = File('${dir.path}/wals.json');
    await worker.apply({0: wal.toJson()}, []);
    final first = await index.readAsBytes();
    expect(File('${dir.path}/wals.journal').existsSync(), isFalse, reason: 'experiment off: no journal');

    final writes = <Map<String, Object?>>[];
    WalIndexSaveMeter.sinkForTesting = (_, fields) => writes.add(fields);
    await worker.apply({0: wal.toJson()}, []);
    expect(await index.readAsBytes(), first, reason: 'byte-identical rows must not rewrite the snapshot');
    expect(writes.map((w) => w['kind']), ['unchanged']);
    expect(worker.lastSaveJournaled, isFalse);

    await worker.apply({}, []);
    expect(await index.readAsBytes(), isNot(first), reason: 'an empty force-write still publishes a snapshot');
    expect(writes.last['kind'], 'snapshot');

    wal.seconds = 2;
    final beforeChange = await index.readAsBytes();
    await worker.apply({0: wal.toJson()}, []);
    expect(await index.readAsBytes(), isNot(beforeChange));
    expect(writes.last['kind'], 'snapshot');

    await worker.apply({}, [0]);
    final removed = await index.readAsBytes();
    expect(removed, isNot(beforeChange));
    expect(utf8.decode(removed), isNot(contains('audio_device_opus_16000_1_fs160_1.bin')));
    expect(File('${dir.path}/wals.journal').existsSync(), isFalse);
  });

  test(
    'SCA-7309: repeated unchanged saves verify the main by its stat, and a same-size edit still re-hashes',
    () async {
      final worker = await WalFileManager.createIndexWorker();
      addTearDown(worker.close);
      final wal = Wal(
        codec: BleAudioCodec.opus,
        timerStart: 1,
        seconds: 1,
        totalFrames: 1,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        device: 'device',
        filePath: 'audio_device_opus_16000_1_fs160_1.bin',
      );
      final index = File('${dir.path}/wals.json');
      await worker.apply({0: wal.toJson()}, []);
      final writes = <Map<String, Object?>>[];
      WalIndexSaveMeter.sinkForTesting = (_, fields) => writes.add(fields);

      await worker.apply({0: wal.toJson()}, []);
      expect(worker.mainRehashesForTesting, 1, reason: 'the first unchanged save reads the whole main once');
      for (var i = 0; i < 5; i++) {
        await worker.apply({0: wal.toJson()}, []);
      }
      expect(writes.map((w) => w['kind']), everyElement('unchanged'));
      expect(worker.mainRehashesForTesting, 1, reason: 'an unchanged stat needs no re-read and re-hash');
      expect(worker.mainStatHitsForTesting, 5);

      // Another writer edits the main in place, keeping its length, without advancing .writer.
      await Future<void>.delayed(const Duration(milliseconds: 20));
      final bytes = await index.readAsBytes();
      final edited = utf8.encode(utf8.decode(bytes).replaceFirst('"seconds":1', '"seconds":7'));
      expect(edited.length, bytes.length);
      await index.writeAsBytes(edited, flush: true);

      await worker.apply({0: wal.toJson()}, []);
      expect(worker.mainRehashesForTesting, 2, reason: 'a changed stat forces the full read');
      expect(writes.last['kind'], 'snapshot', reason: 'the foreign main is never acknowledged as unchanged');
    },
  );

  test('external wals.json replacement without advancing .writer bypasses unchanged shortcut', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    final original = Wal(
      codec: BleAudioCodec.opus,
      timerStart: 1,
      seconds: 1,
      totalFrames: 1,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'device',
      filePath: 'audio_device_opus_16000_1_fs160_1.bin',
    );
    final index = File('${dir.path}/wals.json');
    await worker.apply({0: original.toJson()}, []);

    // Another writer modifies wals.json without touching .writer.
    final foreignRow = Wal(
      codec: BleAudioCodec.opus,
      timerStart: 1,
      seconds: 99,
      totalFrames: 1,
      status: WalStatus.synced,
      storage: WalStorage.disk,
      device: 'device',
      filePath: 'audio_device_opus_16000_1_fs160_1.bin',
    );
    await index.writeAsString(jsonEncode({
      'version': 1,
      'timestamp': 9999999999999,
      'wals': [foreignRow.toJson()],
    }));

    final writes = <Map<String, Object?>>[];
    WalIndexSaveMeter.sinkForTesting = (_, fields) => writes.add(fields);
    await worker.apply({0: original.toJson()}, []);
    expect(writes.last['kind'], 'snapshot', reason: 'foreign on-disk snapshot must not ack unchanged');
    final decoded = jsonDecode(await index.readAsString()) as Map<String, dynamic>;
    final wals = decoded['wals'] as List;
    expect((wals.single as Map<String, dynamic>)['seconds'], 99, reason: 'foreign edit is preserved via rebase');
  });

  test('non-journal identical apply folds and removes leftover wals.journal', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    final wal = Wal(
      codec: BleAudioCodec.opus,
      timerStart: 1,
      seconds: 1,
      totalFrames: 1,
      status: WalStatus.miss,
      storage: WalStorage.disk,
      device: 'device',
      filePath: 'audio_device_opus_16000_1_fs160_1.bin',
    );
    final journalFile = File('${dir.path}/wals.journal');
    await worker.apply({0: wal.toJson()}, [], journal: true);
    wal.seconds = 2;
    await worker.apply({0: wal.toJson()}, [], journal: true);
    expect(journalFile.existsSync(), isTrue);

    // Journal kill-switch turns off; an identical non-journal apply must still
    // write the full snapshot and remove the leftover journal.
    final writes = <Map<String, Object?>>[];
    WalIndexSaveMeter.sinkForTesting = (_, fields) => writes.add(fields);
    await worker.apply({0: wal.toJson()}, [], journal: false);
    expect(writes.last['kind'], 'snapshot');
    expect(journalFile.existsSync(), isFalse);
    final decoded = jsonDecode(await File('${dir.path}/wals.json').readAsString()) as Map<String, dynamic>;
    final wals = decoded['wals'] as List;
    expect((wals.single as Map<String, dynamic>)['seconds'], 2);
  });
}
