import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/wals/device_file_log.dart';
import 'package:omi/services/wals/storage_sync.dart';

import 'multi_file_pendant.dart';

// Each test file runs in its own isolate. Reset the store, device, and
// connection for every test, including each independently runnable fault walk.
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

void setUpStorageIndex() {
  TestWidgetsFlutterBinding.ensureInitialized();
  const paths = MethodChannel('plugins.flutter.io/path_provider');
  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;

  setUp(() async {
    errors.clear();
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
}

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
    expectFrameNumbers(await phone.numbers(file), file.packets * 10);
    expect(phone.framesOf(file), lessThanOrEqualTo((file.packets + repeats) * 10));
  }
  final left = [await for (final entry in folder.list(recursive: true)) entry.path];
  expect(left.where((path) => path.contains('.spool')), isEmpty);
}

// The generic Set matcher scans the set for every expected element. These
// walks check millions of integer IDs. Cardinality plus membership proves
// the same exact set, using constant-time lookup for each frame.
void expectFrameNumbers(Set<int> numbers, int count) {
  expect(numbers, hasLength(count));
  for (var i = 0; i < count; i++) {
    if (!numbers.contains(i)) fail('Missing frame $i of $count');
  }
}
