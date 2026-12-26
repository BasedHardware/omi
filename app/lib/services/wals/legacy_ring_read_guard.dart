import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/experiments/legacy_ring_resync_gate.dart';
import 'package:omi/services/wals/ring_custody_diagnostics.dart';
import 'package:omi/utils/debug_log_manager.dart';

/// One CV1 3.0.20/3.0.21 ring read's defence against a lost or repeated BLE
/// DATA notification (SCA-6838). Realigns the byte stream with
/// [LegacyRingRecordResync], ends the current chunk wherever bytes were
/// skipped or frames refused, and keeps anything that is not an encoder frame
/// out of the persist buffer. Diagnostics carry counts only, no identifiers.
class LegacyRingReadGuard {
  LegacyRingReadGuard._(this._diagnosticsDevice, int phoneNowSeconds)
      : _resync = LegacyRingRecordResync(phoneNowSeconds: phoneNowSeconds);

  /// The guard for a read, or null when the read keeps the plain reassembler:
  /// newer framing, another codec, or the kill switch is on. Decided once per
  /// read so one read never mixes parsers.
  static LegacyRingReadGuard? forRead(
      {required bool legacyFraming,
      required BleAudioCodec codec,
      required int phoneNowSeconds,
      required String diagnosticsDevice}) {
    if (!legacyFraming || codec != BleAudioCodec.opusFS320 || !LegacyRingResyncGate.enabled) return null;
    return LegacyRingReadGuard._(diagnosticsDevice, phoneNowSeconds);
  }

  static const _loggedResyncsPerRead = 5;

  final String _diagnosticsDevice;
  final LegacyRingRecordResync _resync;
  bool _breakNext = false;
  bool _truncatedPending = false;
  int _rejectedFrames = 0;
  int _logged = 0;

  int get pendingBytes => _resync.pendingBytes;

  /// Whether the read kept its original record alignment and admitted every frame.
  bool get clean => _resync.resyncs == 0 && _rejectedFrames == 0;

  List<LegacyRingRecord> drain(List<int> payload) {
    _resync.append(payload);
    return _resync.drainRecords();
  }

  /// The frames of [record] that may be persisted, or null when none may.
  /// Any refusal or skipped bytes before the record end the current chunk.
  List<List<int>>? admit(LegacyRingRecord record, List<List<int>> frames) {
    final skipped = record.skippedBefore;
    if (skipped > 0) {
      _breakNext = true;
      RingCustodyDiagnostics.shared.event(_diagnosticsDevice, RingDiagnosticEvent.readResync, skippedBytes: skipped);
      if (_logged < _loggedResyncsPerRead) {
        _logged++;
        DebugLogManager.logEvent('ring_resync', {'action': 'resync', 'skipped_bytes': skipped});
      }
    }
    final valid = LegacyRingFrames.validPrefixLength(frames);
    if (valid == frames.length) return frames;
    _rejectedFrames += frames.length - valid;
    if (valid == 0) {
      _breakNext = true;
      return null;
    }
    // Keep the valid prefix in this chunk and start the next record afresh.
    _truncatedPending = true;
    return frames.sublist(0, valid);
  }

  /// Whether the record being appended starts a new chunk. Call once per
  /// appended record, after [admit].
  bool takeChunkBreak() {
    final breaks = _breakNext;
    _breakNext = _truncatedPending;
    _truncatedPending = false;
    return breaks;
  }

  void logSummary(int records) {
    if (clean) return;
    DebugLogManager.logEvent('ring_resync', {
      'action': 'read_summary',
      'resyncs': _resync.resyncs,
      'skipped_bytes': _resync.skippedBytes,
      'rejected_frames': _rejectedFrames,
      'records': records,
    });
  }
}
