import 'dart:io';

import 'package:flutter_test/flutter_test.dart';

import 'multi_file_index.dart';
import 'multi_file_pendant.dart';

/// A walk replays a whole sync for every point of it.
const walkTimeout = Timeout(Duration(minutes: 4));

// Every point of a sync, with everything that can go wrong at it. The pendant
// records to its last file, so that one needs a DELETE from the phone.
final linkFaults = <String, void Function()>{
  'the link drops': () => pendant.link?.drop(),
  'the pendant restarts': () => pendant.restart(),
};

final storageFaults = <String, void Function()>{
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

void testEveryPoint(Map<String, void Function()> faults) {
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
    }, timeout: walkTimeout);
  }
}
