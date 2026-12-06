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
}
