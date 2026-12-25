import 'package:omi/backend/schema/gen/subscription_usage_wire.g.dart' as wire;

/// Client view of S16's one allowance answer.
///
/// Modes match `resolve_transcription_allowance`: `managed`, `on_device`, `blocked`.
/// This type does not re-derive the answer. It only carries what the snapshot said.
class TranscriptionAllowanceSnapshot {
  static const modeManaged = 'managed';
  static const modeOnDevice = 'on_device';
  static const modeBlocked = 'blocked';

  final String mode;
  final String reason;
  final int? remainingSeconds;

  /// False: the free plan has no monthly cloud minutes, so a "N of 300 min" total would be false.
  /// Older servers omit it; true then.
  final bool monthlyCloudMinutes;

  /// False: uploaded or kept recordings are refused and stay on the phone, whatever minutes remain.
  final bool uploadsUseCloudMinutes;

  /// Unix seconds; null while unknown.
  final int? pairingCloudWindowEndsAt;

  const TranscriptionAllowanceSnapshot({
    required this.mode,
    required this.reason,
    this.remainingSeconds,
    this.monthlyCloudMinutes = true,
    this.uploadsUseCloudMinutes = true,
    this.pairingCloudWindowEndsAt,
  });

  bool get isManaged => mode == modeManaged;
  bool get isOnDevice => mode == modeOnDevice;
  bool get isBlocked => mode == modeBlocked;

  factory TranscriptionAllowanceSnapshot.fromGenerated(wire.GeneratedTranscriptionAllowanceSnapshot generated) {
    return TranscriptionAllowanceSnapshot(
      mode: generated.mode,
      reason: generated.reason,
      remainingSeconds: generated.remainingSeconds,
      monthlyCloudMinutes: generated.monthlyCloudMinutes,
      uploadsUseCloudMinutes: generated.uploadsUseCloudMinutes,
      pairingCloudWindowEndsAt: generated.pairingCloudWindowEndsAt,
    );
  }

  wire.GeneratedTranscriptionAllowanceSnapshot toGenerated() {
    return wire.GeneratedTranscriptionAllowanceSnapshot(
      mode: mode,
      reason: reason,
      remainingSeconds: remainingSeconds,
      monthlyCloudMinutes: monthlyCloudMinutes,
      uploadsUseCloudMinutes: uploadsUseCloudMinutes,
      pairingCloudWindowEndsAt: pairingCloudWindowEndsAt,
    );
  }

  factory TranscriptionAllowanceSnapshot.fromJson(Map<String, dynamic> json) {
    return TranscriptionAllowanceSnapshot.fromGenerated(wire.GeneratedTranscriptionAllowanceSnapshot.fromJson(json));
  }

  Map<String, dynamic> toJson() => toGenerated().toJson();
}
