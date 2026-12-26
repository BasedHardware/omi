import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/pages/home/firmware_update.dart';
import 'package:omi/services/wals/wal.dart';

Wal _wal(String device) => Wal(
      timerStart: 1700000000,
      codec: BleAudioCodec.opus,
      seconds: 30,
      storage: WalStorage.sdcard,
      status: WalStatus.miss,
      device: device,
    );

void main() {
  test('counts only recordings from the pendant being updated', () {
    final wals = [_wal('pendant-a'), _wal('pendant-b'), _wal('pendant-a')];
    expect(unsyncedRecordingsOnPendant(wals, 'pendant-a'), 2);
    expect(unsyncedRecordingsOnPendant(wals, 'pendant-b'), 1);
  });

  test('recordings left from a previous pendant do not block the current one', () {
    expect(unsyncedRecordingsOnPendant([_wal('previous-pendant')], 'current-pendant'), 0);
  });

  test('only a newer release on ring storage keeps the recordings on the pendant', () {
    expect(updateKeepsPendantRecordings('3.0.20', isRollback: false), isTrue);
    expect(updateKeepsPendantRecordings('3.0.24', isRollback: false), isTrue);
    expect(updateKeepsPendantRecordings('3.0.24', isRollback: true), isFalse);
    for (final firmware in ['3.0.19', '3.0.17', '2.0.10', 'Unknown', '']) {
      expect(updateKeepsPendantRecordings(firmware, isRollback: false), isFalse, reason: firmware);
    }
  });
}
