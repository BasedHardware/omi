import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/pendant_ring_custody.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/wal_file_manager.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  late Directory dir;
  late Wal wal;
  late CustodyWalRef ref;
  late File receipt;
  late List<int> receiptBytes;
  File file(String name) => File('${dir.path}/$name');

  setUp(() async {
    dir = await Directory.systemTemp.createTemp('worker-index-');
    SharedPreferences.setMockInitialValues({'uid': 'owner'});
    await SharedPreferencesUtil.init();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger
        .setMockMethodCallHandler(const MethodChannel('plugins.flutter.io/path_provider'), (_) async => dir.path);
    await WalFileManager.init();
    WalFileManager.liveWalReceiptMaintenanceDelay = const Duration(days: 1);
    final id = LiveWalReceipt.newId();
    final name = LiveWalReceipt.uniqueName('audio_device_opus_16000_1_fs160_1.bin', id);
    wal = Wal(
        codec: BleAudioCodec.opus,
        timerStart: 1,
        seconds: 1,
        totalFrames: 1,
        status: WalStatus.synced,
        storage: WalStorage.disk,
        device: 'device',
        ownerUid: 'owner',
        liveRingId: 7,
        liveOrdinalStart: 0,
        liveOrdinalEnd: 1,
        liveDeviceId: 'device',
        filePath: name,
        liveFileWriteId: id,
        capturedOnDeviceOnly: false);
    wal.fileSha256 = await LiveWalReceipt.prepare(file(name), wal, id, [1, 2]);
    await file(name).writeAsBytes([1, 2]);
    ref = CustodyWalRef(
        fileName: name,
        bytes: 2,
        frames: 1,
        ownerUid: 'owner',
        liveDeviceId: 'device',
        liveRingId: 7,
        liveOrdinalStart: 0,
        liveOrdinalEnd: 1,
        fileSha256: wal.fileSha256);
    receipt = File('${LiveWalReceipt.directory(dir).path}/$name.json');
    receiptBytes = await receipt.readAsBytes();
  });
  tearDown(() async {
    custodyLookupOverride = null;
    WalFileManager.cancelLiveWalReceiptMaintenanceForTesting();
    await dir.delete(recursive: true);
  });

  Future<(bool, bool)> custody(bool projected) async {
    custodyLookupOverride = projected;
    final standalone = await walFileManagerCustodyValidator(ref);
    final snapshot = await PendantRingCustody().createReadValidator();
    return (standalone, await snapshot(ref));
  }

  test('successive writes serve pending retirement and both custody proofs without index reads', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    await worker.apply({0: wal.toJson()}, []);
    for (final i in [1, 2, 3, 4]) {
      final changed = <int, Map<String, dynamic>>{};
      if (i == 2) changed[1] = {...wal.toJson(), 'status': 'corrupted'};
      await worker.apply(
          changed,
          i == 3
              ? [1]
              : i == 4
                  ? [0]
                  : []);
      await receipt.writeAsBytes(receiptBytes);
      final reads = WalFileManager.indexReadsForTesting;
      final bindingReads = LiveWalReceipt.indexBindingReadsForTesting;
      final result = await custody(true);
      await WalFileManager.retireCommittedLiveWalReceipts();
      final retained = await receipt.exists();
      expect(WalFileManager.indexReadsForTesting, reads);
      expect(LiveWalReceipt.indexBindingReadsForTesting, bindingReads);
      expect(retained, i != 1);
      expect(result, (i != 4, i != 2 && i != 4));
      await receipt.writeAsBytes(receiptBytes);
      expect(await custody(false), result);
      await LiveWalReceipt.retireCommitted(file('wals.json'), file('wals_backup.json'));
      expect(await receipt.exists(), retained);
    }
  });

  test('foreign older main is copied exactly and only its backup bindings are read once', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    await worker.apply({0: wal.toJson()}, []);
    final foreign = jsonEncode({
      'wals': [
        {'timer_start': 1, 'codec': 'opus'}
      ]
    });
    await file('wals.json').writeAsString(foreign);
    await worker.apply({}, []);
    expect(await file('wals_backup.json').readAsString(), foreign);
    final before = LiveWalReceipt.indexBindingReadsForTesting;
    await WalFileManager.retireCommittedLiveWalReceipts();
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(LiveWalReceipt.indexBindingReadsForTesting, before + 1);
    expect(await receipt.exists(), isTrue);
    await worker.apply({}, []);
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isFalse);
    expect(LiveWalReceipt.indexBindingReadsForTesting, before + 1);
  });

  test('a row over the encoded cache budget still supplies custody and retirement projections', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    wal.deviceModel = 'x' * (4 * 1024 * 1024);
    await worker.apply({0: wal.toJson()}, []);
    await worker.apply({}, []);

    final persisted = jsonDecode(await file('wals.json').readAsString())['wals'] as List;
    expect(persisted.single['device_model'], wal.deviceModel);
    final reads = WalFileManager.indexReadsForTesting;
    final bindingReads = LiveWalReceipt.indexBindingReadsForTesting;
    expect(await custody(true), (true, true));
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isFalse);
    expect(WalFileManager.indexReadsForTesting, reads);
    expect(LiveWalReceipt.indexBindingReadsForTesting, bindingReads);
  });

  test('unreadable managed row remains ineligible and triggers ordinary custody repair', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    final invalid = {...wal.toJson(), 'total_frames': '1'};
    await worker.apply({0: invalid}, []);
    await worker.apply({}, []);
    final reads = WalFileManager.indexReadsForTesting;
    final bindingReads = LiveWalReceipt.indexBindingReadsForTesting;
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isTrue);
    expect(LiveWalReceipt.indexBindingReadsForTesting, bindingReads);
    expect(await custody(true), (false, false));
    expect(WalFileManager.indexReadsForTesting, greaterThan(reads));
    expect((jsonDecode(await file('wals.json').readAsString())['wals'] as List), isEmpty);
  });

  test('failed backup copy publishes neither generation despite a successful main write', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    await worker.apply({}, []);
    await worker.apply({0: wal.toJson()}, []);
    await Directory(file('wals_backup.json.tmp').path).create();
    await worker.apply({}, []);
    final reads = WalFileManager.indexReadsForTesting;
    expect(await custody(true), (true, true));
    expect(WalFileManager.indexReadsForTesting, reads + 1);
    final before = LiveWalReceipt.indexBindingReadsForTesting;
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isTrue);
    expect(LiveWalReceipt.indexBindingReadsForTesting, before + 1);
  });

  test('publication switch selects the expected source for both generations', () async {
    const enabled = bool.fromEnvironment('OMI_WORKER_INDEX_PROJECTIONS', defaultValue: true);
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    await worker.apply({0: wal.toJson()}, []);
    await worker.apply({}, []);
    final reads = WalFileManager.indexReadsForTesting;
    final bindingReads = LiveWalReceipt.indexBindingReadsForTesting;
    expect(await custody(true), (true, true));
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isFalse);
    expect(WalFileManager.indexReadsForTesting - reads, enabled ? 0 : 1);
    expect(LiveWalReceipt.indexBindingReadsForTesting - bindingReads, enabled ? 0 : 2);
  });

  test('a cold receipt pass supplies custody from its one read of main', () async {
    await WalFileManager.saveWals([wal]);
    await WalFileManager.saveWals([wal]);
    await WalFileManager.init();
    final reads = WalFileManager.indexReadsForTesting;
    final backupReads = LiveWalReceipt.indexBindingReadsForTesting;
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(await receipt.exists(), isFalse);
    expect(await custody(true), (true, true));
    expect(WalFileManager.indexReadsForTesting, reads + 1);
    expect(LiveWalReceipt.indexBindingReadsForTesting, backupReads + 1);
  });

  test('main write failure after backup publishes neither generation', () async {
    final worker = await WalFileManager.createIndexWorker();
    addTearDown(worker.close);
    await worker.apply({0: wal.toJson()}, []);
    await Directory(file('wals.json.tmp').path).create();
    await expectLater(worker.apply({}, [0]), throwsA(isA<FileSystemException>()));
    final reads = WalFileManager.indexReadsForTesting;
    final bindingReads = LiveWalReceipt.indexBindingReadsForTesting;
    expect(await custody(true), (true, true));
    await WalFileManager.retireCommittedLiveWalReceipts();
    expect(WalFileManager.indexReadsForTesting, reads + 1);
    expect(LiveWalReceipt.indexBindingReadsForTesting, bindingReads + 1);
    expect(await receipt.exists(), isFalse);
  });

  test('legacy write admitted during worker write revokes worker publication', () async {
    final paused = ReceivePort();
    addTearDown(paused.close);
    final worker = await WalFileManager.createIndexWorker(beforeWriteForTesting: paused.sendPort);
    addTearDown(worker.close);
    final write = worker.apply({0: wal.toJson()}, []);
    final resume = await paused.first as SendPort;
    final save = WalFileManager.saveWals([]);
    resume.send(null);
    await write;
    await save;
    final reads = WalFileManager.indexReadsForTesting;
    expect(await custody(true), (false, false));
    expect(WalFileManager.indexReadsForTesting, reads + 1);
  });
}
