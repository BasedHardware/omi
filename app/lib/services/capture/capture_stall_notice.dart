// SCA-6567: the capture-stall notice a new payer sees on Home. Detection lives in
// CaptureWedgeMonitor (`captureStallNotice`); the Home prompt row only reads this model.

/// Which slow-burn, zero-progress condition fired (DESIGN on SCA-6567).
enum CaptureStallCondition {
  /// A: kept audio waiting on the phone with no upload progress for the stall window.
  phoneQueueNotUploading,

  /// B: audio still on a connected capture device with no drain progress for the stall window.
  audioStuckOnDevice,
}

/// The three states of the `capture-stall-nudge-v1` flag: `live` shows the row, `shadow` only
/// detects and records the day, `off` is today's behaviour.
enum CaptureStallNudgeMode { live, shadow, off }

/// One notice for Home: what is stuck, how much audio, and for how long nothing moved.
class CaptureStallNotice {
  const CaptureStallNotice({required this.condition, required this.pendingAudio, required this.stalledFor});

  final CaptureStallCondition condition;
  final Duration pendingAudio;
  final Duration stalledFor;

  @override
  bool operator ==(Object other) =>
      other is CaptureStallNotice &&
      other.condition == condition &&
      other.pendingAudio == pendingAudio &&
      other.stalledFor == stalledFor;

  @override
  int get hashCode => Object.hash(condition, pendingAudio, stalledFor);
}
