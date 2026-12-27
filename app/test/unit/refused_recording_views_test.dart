import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart' show BleAudioCodec;
import 'package:omi/pages/conversations/offline_recordings.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/local_wal_sync.dart' show isAutoUploadEligible;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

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
  for (final count in [1, walMaxAutoRetries]) {
    test('saved wait restored after a retry count of $count does not mark a backup', () {
      final row = _wal(0)
        ..conversationId = null
        ..retryCount = count
        ..restoreFileWait(refused: false);
      expect(walIsConversationCopy(row), isFalse);
      expect(row.unresolvedFileWait, isFalse);
    });

    test('saved wait cannot mask a retry count of $count', () {
      final row = _wal(0)
        ..restoreFileWait(refused: false)
        ..retryCount = count;
      expect(row.syncDisplayState, count == 1 ? WalSyncDisplayState.retrying : WalSyncDisplayState.failed);
    });
  }

  test('saved wait leaves the ready list and Attention in step with retries', () {
    final row = _wal(0)
      ..conversationId = null
      ..restoreFileWait(refused: false);
    final views = WalDerivedViews([row]);
    addTearDown(views.dispose);
    expect(walIsConversationCopy(row), isTrue);
    row.retryCount = 1;
    views.refresh();
    expect(walIsConversationCopy(row), isFalse);
    expect(views.pendingWork.where(walWaitsForManualSync), [row]);
    expect(views.hasUnresolvedFileWait, isFalse);
    row.retryCount = walMaxAutoRetries;
    views.refresh();
    expect(views.attention, [row]);
    expect(views.retryable, [row]);
    expect(views.listedFailed, [row]);
    expect(walIsConversationCopy(row), isFalse);
  });

  test('a later upload answer clears an unresolved file wait', () {
    final row = _wal(0)..restoreFileWait(refused: false);
    expect(row.unresolvedFileWait, isTrue);
    row.clearRecordWait();
    expect(row.unresolvedFileWait, isFalse);
  });

  test('an unknown wait stops holding back the synced claim when the file succeeds or leaves', () {
    final first = _wal(0)..restoreFileWait(refused: false);
    final second = _wal(3600)..restoreFileWait(refused: false);
    final views = WalDerivedViews([first, second]);
    addTearDown(views.dispose);
    expect(views.hasUnresolvedFileWait, isTrue);
    first.status = WalStatus.uploaded;
    views.refresh();
    expect(views.hasUnresolvedFileWait, isTrue);
    views.sync([first]);
    expect(views.hasUnresolvedFileWait, isFalse);
  });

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

  test('stored audio metadata alone cannot hide an unverified refusal', () {
    // Not linked to a conversation, so nothing but the confirmation can hide it.
    final wal = _wal(0)
      ..conversationId = null
      ..clearRecordWait(refused: true);
    final views = WalDerivedViews([wal]);
    addTearDown(views.dispose);
    for (final evidence in [null, WalAudioEvidence.transcriptOnly, WalAudioEvidence.serverAudio]) {
      wal.audioEvidence = evidence;
      views.refresh();
      expect(views.listedFailed, [wal], reason: '$evidence without a digest is unknown');
    }

    wal.custodyDigest = 'a' * 64;
    views.refresh();
    expect(views.listedFailed, [wal]);
    final restored = Wal.fromJson(wal.toJson());
    expect(offlineSyncListWals([restored]), [restored]);
    restored.audioEvidence = null;
    expect(offlineSyncListWals([restored]), [restored]);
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

  test('a stored refusal counts only while the row is still waiting', () {
    final json = (_wal(0)..clearRecordWait(refused: true)).toJson();
    expect(Wal.fromJson(json).refusedByServer, isTrue);
    for (final status in WalStatus.values.where((s) => s != WalStatus.miss)) {
      expect(Wal.fromJson({...json, 'status': status.name}).refusedByServer, isFalse, reason: '$status');
    }
  });

  test('both pages count refused files as the same recordings', () {
    Wal refused(int start, String reason) => _wal(start, status: WalStatus.uploadRejected)
      ..conversationId = null
      ..uploadRejectionReason = reason;
    void same(List<Wal> newestFirst, List<List<Wal>> expected) {
      const now = 1796600000 + 7200;
      expect([for (final b in groupRecordingBlocks(newestFirst)) b.wals], expected);
      expect([for (final r in groupOfflineRecordings(newestFirst, nowSeconds: now)) r.members], expected);
    }

    final first = refused(0, WalUploadRejection.serverRefused), second = refused(60, WalUploadRejection.serverRefused);
    final large = refused(120, WalUploadRejection.tooLarge);
    final kept = _wal(180)..clearRecordWait(refused: true);
    same([
      second,
      first
    ], [
      [second, first]
    ]);
    same([
      kept,
      large,
      second,
      first
    ], [
      [kept],
      [large],
      [second, first]
    ]);
    // A date before the first device is no evidence that two files belong together.
    final undated = [refused(-1796600000 + 120, 'x'), refused(-1796600000 + 60, 'x')];
    same(undated, [
      [undated.first],
      [undated.last]
    ]);
  });

  test('a file that becomes refused leaves the row it shared with waiting files', () {
    final older = _wal(0)..conversationId = null, newer = _wal(60)..conversationId = null;
    final memo = RecordingBlocksMemo();
    expect(memo.of([newer, older]), hasLength(1));
    older.clearRecordWait(refused: true);
    expect([
      for (final b in memo.of([newer, older])) b.state
    ], [
      WalSyncDisplayState.waiting,
      WalSyncDisplayState.uploadRejected
    ]);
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
