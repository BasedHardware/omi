import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart' show isAutoUploadEligible;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';

/// A 409 leaves the row `miss`, because the upload gate may offer the file again. The lists show it as
/// refused, and the automatic passes must not lose it.
Wal _wal(int start, {WalStatus status = WalStatus.miss}) => Wal(
      timerStart: 1796600000 + start,
      codec: BleAudioCodec.opus,
      seconds: 60,
      status: status,
      storage: WalStorage.disk,
      device: 'omi',
      filePath: 'audio_$start.bin',
      conversationId: 'conv-$start',
    );

void main() {
  test('a refusal moves the row from Pending to Failed in place, without counting as attention', () {
    final wal = _wal(0), other = _wal(3600);
    final views = WalDerivedViews([wal, other]);
    addTearDown(views.dispose);
    expect(views.legacyPending, [other, wal]);
    expect(views.listedFailed, isEmpty);

    wal.clearRecordWait(refused: true);
    views.refresh();
    expect(views.legacyPending, [other]);
    expect(views.listedFailed, [wal]);
    expect(views.attention, isEmpty);
    expect(views.pendingWork, [other]);
    expect(views.refused, isEmpty, reason: 'reported refusals count only a definitive 400 or 413');

    wal.status = WalStatus.uploaded;
    views.refresh();
    expect(views.listedFailed, isEmpty);
    wal.status = WalStatus.miss;
    views.refresh();
    expect(views.legacyPending, [other, wal], reason: 'the old refusal ended with the acceptance');
  });

  test('a refused recording alone still wakes the automatic passes', () {
    final wal = _wal(0)..clearRecordWait(refused: true);
    final views = WalDerivedViews([wal]);
    addTearDown(views.dispose);
    expect(wal.movingToCloud, isFalse);
    expect(isAutoUploadEligible(wal), isTrue);
    expect(SyncProvider.hasTransferWork(views), isTrue);

    wal.holdForUser = true;
    views.refresh();
    expect(SyncProvider.hasTransferWork(views), isFalse, reason: 'audio kept for the owner is never sent by itself');
  });

  test('the record wait and phone-only custody replace a refusal', () {
    final wal = _wal(0)
      ..clearRecordWait(refused: true)
      ..clearRecordWait();
    expect(wal.syncDisplayState, WalSyncDisplayState.uploadRejected, reason: 'another error does not take it back');
    expect(Wal.fromJson(wal.toJson()).refusedByServer, isTrue);
    wal.onDeviceOnly = true;
    expect(wal.syncDisplayState, WalSyncDisplayState.waiting);
    wal
      ..onDeviceOnly = false
      ..noteRecordWait(nowSeconds: 1796600000, longestServerHint: false);
    expect(wal.refusedByServer, isFalse);
  });
}
