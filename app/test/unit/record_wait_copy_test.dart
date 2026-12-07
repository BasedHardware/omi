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
    expect(wal.recordWaitLongAnswers, 4);
    expect(wal.recordWaitHolds(_now), isTrue);
    expect(wal.recordWaitHolds(_now + walRecordWaitLongSeconds - 1), isTrue);
    expect(wal.recordWaitHolds(_now + walRecordWaitLongSeconds), isFalse);
    // A clock that moved back must not hold the recording longer than the wait itself.
    expect(wal.recordWaitHolds(_now - 3600), isFalse);

    // The count stops once it is past the third: a later long answer renews the hold.
    wal.noteRecordWait(nowSeconds: _now + walRecordWaitLongSeconds, longestServerHint: true);
    expect(wal.recordWaitLongAnswers, 4);
    expect(wal.recordWaitHolds(_now + walRecordWaitLongSeconds), isTrue);

    // A fresh server check (short hint) ends the hold and starts the count again. Still a copy.
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: false);
    expect(wal.recordWaitHolds(_now), isFalse);
    expect(wal.recordWaitLongAnswers, 0);
    expect(walIsConversationCopy(wal), isTrue);
    for (var i = 0; i < walRecordWaitLongAfterAnswers; i++) {
      wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
      expect(wal.recordWaitHolds(_now), isFalse, reason: 'four long answers in a row are needed again');
    }
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    expect(wal.recordWaitHolds(_now), isTrue);
  });

  test('short hints never count toward the long wait', () {
    // The server's first answers while a conversation finishes carry a 30 second hint.
    final wal = _wal();
    for (var i = 0; i < 3; i++) {
      wal.noteRecordWait(nowSeconds: _now, longestServerHint: false);
    }
    expect(wal.recordWaitCopy, isTrue);
    expect(wal.recordWaitLongAnswers, 0);
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    expect(wal.recordWaitLongAnswers, 1);
    expect(wal.recordWaitUntil, 0);
    expect(wal.recordWaitHolds(_now), isFalse, reason: 'the first 30 minute hint must not start six hours');

    // A short hint between long ones starts the count again.
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: false);
    wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    expect(wal.recordWaitLongAnswers, 1);
    expect(wal.recordWaitHolds(_now), isFalse);
  });

  test('the streak is saved with the recording and ends when it leaves the phone queue', () {
    final wal = _wal();
    for (var i = 0; i < 4; i++) {
      wal.noteRecordWait(nowSeconds: _now, longestServerHint: true);
    }
    final restored = Wal.fromJson(wal.toJson());
    expect(restored.recordWaitCopy, isTrue);
    expect(restored.recordWaitLongAnswers, 4);
    expect(restored.recordWaitHolds(_now + 60), isTrue);

    final shortOnly = Wal.fromJson((_wal()..noteRecordWait(nowSeconds: _now, longestServerHint: false)).toJson());
    expect(walIsConversationCopy(shortOnly), isTrue, reason: 'a copy that only got short hints is still a copy');
    expect(shortOnly.recordWaitLongAnswers, 0);

    final plain = _wal().toJson();
    for (final key in ['record_wait_copy', 'record_wait_long_answers', 'record_wait_until']) {
      expect(plain.containsKey(key), isFalse);
    }

    wal.status = WalStatus.uploaded;
    expect(wal.recordWaitCopy, isFalse);
    expect(wal.recordWaitLongAnswers, 0);
    expect(wal.recordWaitUntil, 0);
    final uploaded = Wal.fromJson({...restored.toJson(), 'status': 'uploaded'});
    expect(uploaded.recordWaitCopy, isFalse);
    expect(uploaded.recordWaitLongAnswers, 0);
  });

  test('each saved record-wait field changes the index fingerprint by itself', () {
    final copy = {..._wal().toJson(), 'record_wait_copy': true};
    final held = {...copy, 'record_wait_long_answers': 4, 'record_wait_until': _now + 100};
    int print(Map<String, dynamic> json) => Wal.fromJson(json).persistentFingerprint;

    expect(print(copy), isNot(print(_wal().toJson())));
    expect(print({...held, 'record_wait_long_answers': 3}), isNot(print(held)));
    expect(print({...held, 'record_wait_until': _now + 101}), isNot(print(held)));
  });
}
