// Derive local packet identities from committed WAL evidence for offline review only.
// A local identity cannot authorize socket dispatch or cleanup.
part of 'local_wal_sync.dart';

/// Local identity only. Neither a replay receipt nor permission to remove audio.
/// Keep identifiers and hashes out of diagnostics.
final class LocalMonoInput {
  LocalMonoInput._(this.key, this.packetDigest, this.channel, this.startSample, this.endSample);
  final String key;
  final String packetDigest;
  final int channel;
  final int startSample;
  final int endSample;
}

enum MonoDeferral { refused, pendingCommit, missingPosition, missingRecordingGeneration }

extension MonoInputReview on LocalWalSyncImpl {
  /// Synchronous, zero queue. No socket permission can be issued by today's
  /// index: sourceClockEpoch and sessionGeneration are not owner generations.
  MonoDeferral reviewMonoSend(WalFrame? frame, {required bool accepted}) {
    if (!accepted) return MonoDeferral.refused;
    if (frame == null ||
        frame.captureRoot == null ||
        frame.sourceFramePosition == null ||
        frame.sourceClockEpoch == null) {
      return MonoDeferral.missingPosition;
    }
    if (!isFrameDurable(frame)) return MonoDeferral.pendingCommit;
    return MonoDeferral.missingRecordingGeneration;
  }

  /// Offline review, outside the capture callback. Borrow the existing authorized
  /// WAL buffer. Validate the whole file including its final packet before
  /// exposing any local keys. No filesystem access or audio retained.
  List<LocalMonoInput>? reviewCommittedMono(Wal wal, Uint8List bytes, {required int generation}) {
    if (!_isCurrent(generation) ||
        !_wals.contains(wal) ||
        wal.storage != WalStorage.disk ||
        !_confirmedDurableWalKeys.contains(_durableKey(wal)) ||
        wal.data.isNotEmpty ||
        wal.ownerUid != _currentWalOwnerUid() ||
        wal.ownerUid == 'legacy' ||
        wal.onDeviceOnly ||
        wal.capturedOnDeviceOnly != false ||
        LocalSttCustody.keepsPhoneAudio ||
        OnDeviceTranscriptionController.instance.shouldKeepAudioLocal ||
        wal.holdForUser ||
        wal.audioReclaimed ||
        wal.playbackCopy ||
        _discardedRecordingSessionIds.contains(wal.recordingSessionId)) {
      return null;
    }
    // Idle launch and a later capture both leave this row bound to its original recording.
    final recording = wal.recordingSessionId;
    final root = wal.captureRoot;
    final first = wal.sourceFrameStart;
    final epoch = wal.sourceClockEpoch;
    final mic = wal.device == 'phone-mic';
    final start = mic ? wal.micSampleStart : null;
    if (recording == null ||
        recording.isEmpty ||
        root == null ||
        root.isEmpty ||
        first == null ||
        first < 0 ||
        first > 0xffffffff ||
        epoch == null ||
        epoch < 0 ||
        wal.channel != 1 ||
        wal.sampleRate != 16000 ||
        !wal.codec.isOpusSupported() ||
        wal.frameSize != wal.codec.getFrameSize() ||
        (mic &&
            (start == null ||
                start < 0 ||
                start > 0x1fffffffffffff ||
                (wal.micEpoch ?? '').isEmpty ||
                wal.frameSize != 160)) ||
        wal.totalFrames < 1 ||
        wal.totalFrames > 16384 ||
        bytes.length > 8 * 1024 * 1024 ||
        sha256.convert(bytes).toString() != wal.fileSha256) {
      return null;
    }

    // Pendant offsets are relative to the source clock epoch. Microphone
    // offsets are relative to the persisted mic epoch. Neither is wall time.
    final base = start ?? first * wal.frameSize;
    final view = ByteData.sublistView(bytes);
    final inputs = <LocalMonoInput>[];
    var offset = 0;
    for (var i = 0; i < wal.totalFrames; i++) {
      if (offset + 4 > bytes.length) return null;
      final size = view.getUint32(offset, Endian.little);
      offset += 4;
      if (size == 0 || size > 65536 || offset + size > bytes.length) return null;
      final digest = sha256.convert(Uint8List.sublistView(bytes, offset, offset + size)).toString();
      offset += size;
      final from = base + i * wal.frameSize;
      final to = from + wal.frameSize;
      final identity = [
        wal.ownerUid,
        recording,
        root,
        epoch,
        first + i,
        wal.micEpoch,
        wal.channel,
        wal.codec.name,
        wal.sampleRate,
        from,
        to,
        digest
      ];
      final key = sha256.convert(utf8.encode(jsonEncode(identity))).toString();
      inputs.add(LocalMonoInput._(key, digest, wal.channel, from, to));
    }
    return offset == bytes.length ? inputs : null;
  }
}
