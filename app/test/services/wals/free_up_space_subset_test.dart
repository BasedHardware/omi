import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/wals/storage_clear.dart';
import 'package:omi/services/wals/wal.dart';

const _now = 1800000000;
const _cutoff = _now - 60 * 86400;

// Frozen decision from the released version. Deliberately independent of the
// current policy, including the inclusive cutoff at the end of a recording.
bool _releasedWouldFree(Wal wal) {
  if (wal.storage != WalStorage.disk || wal.status != WalStatus.synced) return false;
  if (wal.playbackCopy) return true;
  if (wal.onDeviceConversation != null) return false;
  if (wal.audioEvidence == WalAudioEvidence.serverAudio) return true;
  if (wal.timerStart > 0 && wal.timerStart + wal.seconds <= _cutoff) return true;
  if (wal.onDeviceOnly || wal.audioEvidence == WalAudioEvidence.transcriptOnly || wal.releasedByTranscriptOnly) {
    return false;
  }
  return wal.syncedAt > 0 && wal.uploadedAt > 0;
}

void main() {
  test('Free up space never expands the set of files the released app could delete', () {
    var retained = 0;
    var removed = 0;
    var protected = 0;
    for (final storage in WalStorage.values) {
      for (final status in WalStatus.values) {
        for (final start in [0, _cutoff - 61, _cutoff - 60, _cutoff - 59, _now - 60]) {
          for (final owner in <String?>[null, 'legacy', 'other', 'me']) {
            for (final copy in [false, true]) {
              for (final evidence in <WalAudioEvidence?>[null, ...WalAudioEvidence.values]) {
                for (final mode in ['ordinary', 'uploaded', 'local', 'result']) {
                  final row = Wal(
                    storage: storage,
                    status: status,
                    timerStart: start,
                    seconds: 60,
                    codec: BleAudioCodec.opus,
                    ownerUid: owner,
                    filePath: copy ? 'omi_playback/audio.bin' : 'audio.bin',
                    playbackCopy: copy,
                    audioEvidence: evidence,
                    syncedAt: mode == 'uploaded' ? 10 : 0,
                    uploadedAt: mode == 'uploaded' ? 9 : 0,
                    onDeviceOnly: mode == 'local',
                    onDeviceConversation: mode == 'result' ? {'id': 'local'} : null,
                  );
                  final before = _releasedWouldFree(row);
                  final after = walSafeForFreeUpSpace(row, ownerUid: 'me', nowSeconds: _now);
                  if (after) {
                    expect(before, isTrue);
                    expect(row.isPlaybackCopyOf('me'), isTrue);
                    removed++;
                  } else if (before) {
                    protected++;
                  } else {
                    retained++;
                  }
                }
              }
            }
          }
        }
      }
    }
    expect(removed, greaterThan(0));
    expect(protected, greaterThan(0));
    expect(retained, greaterThan(0));
  });
}
