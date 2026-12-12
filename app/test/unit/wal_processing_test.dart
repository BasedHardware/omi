import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/local_wal_sync.dart';
import 'package:omi/services/wals/wal.dart';

void main() {
  test('a disk recording has at most one automatic processor across custody, result and hold changes', () {
    for (final status in WalStatus.values) {
      for (var bits = 0; bits < 256; bits++) {
        bool flag(int n) => (bits & (1 << n)) != 0;
        final w = Wal(
          timerStart: 1800000000,
          codec: BleAudioCodec.pcm16,
          seconds: 30,
          storage: WalStorage.disk,
          status: status,
          onDeviceOnly: flag(0),
          holdForUser: flag(1),
          capturedOnDeviceOnly: flag(2),
          keptForAllowance: flag(3),
          originalStorage: flag(4) ? WalStorage.flashPage : null,
          onDeviceConversation: flag(5) ? {'id': 'done'} : null,
          onDevicePreparedUpload: flag(6) ? {'id': 'prepared'} : null,
          playbackCopy: flag(7),
          ownerUid: 'owner',
          totalFrames: 3000,
          filePath: 'audio.bin',
        );
        final state = w.processing;
        final upload = isAutoUploadEligible(w, nowSeconds: 1800000300);
        final local = state.canRunLocally(overflowEnabled: true);
        final automaticLocal = state.canRunLocally(overflowEnabled: false);
        final reason = 'status=$status facts=$bits state=$state';
        expect(upload && local, isFalse, reason: reason);
        if (flag(0) || flag(1) || flag(5) || flag(6) || flag(7)) {
          expect(upload, isFalse, reason: reason);
        }
        if (flag(1) || flag(5) || flag(6) || flag(7) || status != WalStatus.miss) {
          expect(local || w.canReviewPhoneAudio, isFalse, reason: reason);
        }
        if (automaticLocal) {
          expect(flag(3) || (flag(2) && flag(4)), isTrue, reason: reason);
        }
        if (w.canReviewPhoneAudio) {
          expect(flag(0) && flag(2) && !flag(3) && !flag(4), isTrue, reason: reason);
        }
        expect(Wal.fromJson(w.toJson()).processing, state, reason: reason);
      }
    }
  });

  test('a linked backup with incomplete coverage cannot create a second conversation', () {
    final w = Wal(
        timerStart: 1800000000,
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        status: WalStatus.miss,
        storage: WalStorage.disk,
        onDeviceOnly: true,
        capturedOnDeviceOnly: true,
        conversationId: 'partial');
    expect(w.processing, WalProcessing.phoneBackup);
    expect(w.processing.isPhonePending, isTrue);
    expect(w.processing.canRunLocally(overflowEnabled: true), isFalse);
    expect(w.canReviewPhoneAudio, isFalse);
    expect(isAutoUploadEligible(w), isFalse);
  });

  test('transport, local result and server confirmation stay distinct', () {
    final w = Wal(
        timerStart: 1800000000,
        codec: BleAudioCodec.pcm16,
        seconds: 1,
        status: WalStatus.synced,
        storage: WalStorage.disk);
    expect(w.processing, WalProcessing.transportCopy);
    w.syncedAt = 1800000001;
    expect(w.processing, WalProcessing.settled);
    w.onDeviceConversation = {'id': 'saved'};
    expect(w.processing, WalProcessing.phoneResult);
  });
}
