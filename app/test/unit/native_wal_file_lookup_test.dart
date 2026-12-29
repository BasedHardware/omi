// nativeWalForFileName answers from a map keyed by file path. It must give the row the full scan gave.
import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _Listener implements IWalSyncListener {
  @override
  void onWalUpdated() {}
  @override
  void onWalSynced(Wal wal, {ServerConversation? conversation}) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('the lookup by file name equals the scan over active, foreign and retired rows', () async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    final random = Random(7);
    final ledger = LocalWalSyncImpl(_Listener(), persistWals: (_) async {});
    final names = [for (var i = 0; i < 40; i++) 'audio_omibatch_$i.bin'];
    var created = 0;
    Wal row() => Wal(
        timerStart: 1700000000 + created++,
        codec: BleAudioCodec.opus,
        seconds: 15,
        storage: WalStorage.disk,
        // Some rows share a path and some have none, as a duplicate or a memory row would.
        filePath: random.nextInt(8) == 0 ? null : names[random.nextInt(names.length)]);

    // The scan this lookup replaced, word for word.
    Wal? scan(String name) {
      for (final wal in [...ledger.testWals, ...ledger.testForeignWals, ...ledger.testRetiredWals]) {
        if (wal.filePath == name) return wal;
      }
      return null;
    }

    void check(String step) {
      for (final name in [...names, 'audio_omibatch_missing.bin']) {
        expect(identical(ledger.nativeWalForFileName(name), scan(name)), isTrue, reason: '$step: $name');
      }
    }

    ledger.testWals = [for (var i = 0; i < 30; i++) row()];
    ledger.testForeignWals.addAll([for (var i = 0; i < 10; i++) row()]);
    ledger.testRetiredWals.addAll([for (var i = 0; i < 10; i++) row()]);
    check('start');
    for (var step = 0; step < 400; step++) {
      final lists = [ledger.testWals, ledger.testForeignWals, ledger.testRetiredWals];
      final list = lists[random.nextInt(3)];
      switch (random.nextInt(7)) {
        case 0:
          list.add(row());
        case 1:
          if (list.isNotEmpty) list.removeAt(random.nextInt(list.length));
        case 2:
          if (list.isNotEmpty) list[random.nextInt(list.length)].filePath = names[random.nextInt(names.length)];
        case 3:
          if (list.isNotEmpty) list[random.nextInt(list.length)].filePath = null;
        case 4:
          if (list.isNotEmpty) list.insert(0, list.removeAt(random.nextInt(list.length)));
        case 5:
          // A row moves between custody buckets, as on sign-out.
          if (list.isNotEmpty) lists[random.nextInt(3)].add(list.removeAt(random.nextInt(list.length)));
        case 6:
          if (step % 50 == 6) ledger.testWals = [for (var i = 0; i < 20; i++) row()];
      }
      check('step $step');
    }
  });
}
