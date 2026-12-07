import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// A phone copy the server keeps answering with the record wait is a backup copy being checked,
/// not audio waiting its turn (2026-12-06: "Nov 23 marked Next, nothing moved in 11 days").

const _now = 1796600000;

Wal _wal({int seconds = 600, WalStorage storage = WalStorage.disk, WalStatus status = WalStatus.miss}) => Wal(
      timerStart: _now - 3600,
      codec: BleAudioCodec.opus,
      seconds: seconds,
      status: status,
      storage: storage,
      device: 'omi',
      filePath: 'audio.bin',
    );

void main() {
  test('a record-wait recording counts as a backup copy, a plain waiting one does not', () {
    final refused = _wal(seconds: 600)..noteRecordWait(nowSeconds: _now, longestServerHint: false);
    final waiting = _wal(seconds: 120);

    expect(walIsConversationCopy(waiting), isFalse);
    expect(walIsConversationCopy(refused), isTrue);

    final amounts = SyncPipelineAmounts.fromPending([refused, waiting]);
    expect(amounts.checkingSeconds, 600);
    expect(amounts.waitingOnPhoneSeconds, 120);
    expect(amounts.onPhoneSeconds, 720, reason: 'storage and support totals still count the copy');

    expect(walCountsTowardPipeline(refused, nowSeconds: _now), isFalse);
    expect(walCountsTowardPipeline(waiting, nowSeconds: _now), isTrue);
  });

  test('another answer puts the recording back under waiting', () {
    final wal = _wal()..noteRecordWait(nowSeconds: _now, longestServerHint: true);
    wal.clearRecordWait();
    expect(walIsConversationCopy(wal), isFalse);
    expect(SyncPipelineAmounts.fromPending([wal]).waitingOnPhoneSeconds, 600);
  });

  test('audio still on the pendant is never a backup copy', () {
    final onDevice = _wal(storage: WalStorage.sdcard)..noteRecordWait(nowSeconds: _now, longestServerHint: true);
    expect(walIsConversationCopy(onDevice), isFalse);
  });

  test('the long wait starts with the fourth answer in a row at the longest server hint', () {
    final wal = _wal();
    for (var i = 0; i < walRecordWaitLongAfterAnswers; i++) {
      wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
      expect(wal.recordWaitHolds(_now), isFalse);
    }
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    expect(wal.recordWaitAnswers, 4);
    expect(wal.recordWaitHolds(_now), isTrue);
    expect(wal.recordWaitHolds(_now + walRecordWaitLongSeconds - 1), isTrue);
    expect(wal.recordWaitHolds(_now + walRecordWaitLongSeconds), isFalse);
    // A clock that moved back must not hold the recording longer than the wait itself.
    expect(wal.recordWaitHolds(_now - 3600), isFalse);

    // A fresh server check (short hint) ends the hold; the streak stays.
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: false);
    expect(wal.recordWaitHolds(_now), isFalse);
    expect(wal.recordWaitAnswers, 4, reason: 'the count stops once it is past the third');
  });

  test('the streak is saved with the recording and ends when it leaves the phone queue', () {
    final wal = _wal();
    for (var i = 0; i < 4; i++) {
      wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    }
    final restored = Wal.fromJson(wal.toJson());
    expect(restored.recordWaitAnswers, 4);
    expect(restored.recordWaitHolds(_now + 60), isTrue);

    expect(_wal().toJson().containsKey('record_wait_answers'), isFalse);

    wal.status = WalStatus.uploaded;
    expect(wal.recordWaitAnswers, 0);
    expect(wal.recordWaitUntil, 0);
    final uploaded = Wal.fromJson({...restored.toJson(), 'status': 'uploaded'});
    expect(uploaded.recordWaitAnswers, 0);
  });
}
