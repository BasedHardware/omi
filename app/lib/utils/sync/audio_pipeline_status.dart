import 'package:omi/backend/preferences.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// What the audio pipeline is doing, in the words a user is shown. One derivation that the device
/// stat tile, On the Way, the Offline Sync card and Activity all read (ruling David 2026-11-29):
///
/// - "Catching up" only while audio is moving from the pendant to this phone;
/// - upload backlogs and failures are a plain status or an error, never catching up;
/// - copies of conversations the server already has, audio kept after the server confirmed it,
///   pendant playback copies, server processing, on-device transcription queues and Transcribe
///   Later holds never count here.
enum AudioPipelineState {
  /// Audio is moving from the pendant to the phone right now.
  catchingUp,

  /// Uploads keep failing (server or account error); the audio is safe on the phone.
  notUploading,

  /// Automatic upload is off and phone audio waits for the user's Sync; nothing uploads by itself.
  autoUploadOff,

  /// Phone audio waits for a connection.
  waitingForInternet,

  /// Phone audio is uploading normally.
  uploading,

  /// Audio waits on the pendant; nothing is moving it right now.
  onDevice,

  /// Nothing the user needs to know about.
  calm,
}

class AudioPipelineStatus {
  const AudioPipelineStatus({
    required this.state,
    this.deviceSeconds = 0,
    this.phoneSeconds = 0,
    this.phoneRecordings = 0,
    this.transferring = false,
  });

  static const calm = AudioPipelineStatus(state: AudioPipelineState.calm);

  final AudioPipelineState state;

  /// Audio still on the pendant (SD card, flash pages, ring).
  final int deviceSeconds;

  /// Phone audio that no conversation holds yet and that uploads automatically.
  final int phoneSeconds;

  /// Recordings behind [phoneSeconds]: the error line names a count, never a bare number.
  final int phoneRecordings;

  /// Audio is moving from the pendant right now. Usually the state is [AudioPipelineState.catchingUp];
  /// when uploads are failing at the same time the failure wins the state and this says the
  /// transfer still runs, so neither hides the other.
  final bool transferring;

  bool get isCatchingUp => state == AudioPipelineState.catchingUp;

  /// [rows] are the collapsed pending-work rows (`derivedWals.pendingWork`). [transferActive] is
  /// true only while a pendant download (ring, SD card, flash pages) is running; [ringSeconds] is
  /// ring audio announced by the pendant and not yet indexed as rows. [manualSyncOnly] is
  /// `autoUploadOffShown() != null`: phone audio then waits for the user's Sync. Otherwise audio
  /// held for its provider ([OwnProviderHold]) is reported only when nothing else is pending; with
  /// that provider still selected, a Sync takes all of it.
  static AudioPipelineStatus of(
    Iterable<Wal> rows, {
    required bool transferActive,
    required bool uploadsFailing,
    required bool online,
    bool manualSyncOnly = false,
    int ringSeconds = 0,
    int? nowSeconds,
  }) {
    final now = nowSeconds ?? DateTime.now().millisecondsSinceEpoch ~/ 1000;
    // Sync progress notifies with the same row list; a per-minute memo on its identity and length
    // keeps a progress tick from rescanning recording history on the UI isolate.
    final key = (
      rows is List<Wal> ? rows.length : -1,
      now ~/ 60,
      transferActive,
      uploadsFailing,
      online,
      manualSyncOnly,
      ringSeconds,
      OwnProviderHold.revision,
      SharedPreferencesUtil().useCustomStt
    );
    if (rows is List<Wal>) {
      final memo = _memo[rows];
      if (memo != null && memo.$1 == key) return memo.$2;
    }
    final result = _compute(rows,
        transferActive: transferActive,
        uploadsFailing: uploadsFailing,
        online: online,
        manualSyncOnly: manualSyncOnly,
        ringSeconds: ringSeconds,
        now: now);
    if (rows is List<Wal>) _memo[rows] = (key, result);
    return result;
  }

  static final Expando<(Object, AudioPipelineStatus)> _memo = Expando('AudioPipelineStatus');

  static AudioPipelineStatus _compute(
    Iterable<Wal> rows, {
    required bool transferActive,
    required bool uploadsFailing,
    required bool online,
    required bool manualSyncOnly,
    required int ringSeconds,
    required int now,
  }) {
    final holdApart = !manualSyncOnly && !SharedPreferencesUtil().useCustomStt;
    var device = 0, phone = 0, recordings = 0, held = 0, heldRecordings = 0, waitsForSync = false;
    for (final wal in rows) {
      if (!walCountsTowardPipeline(wal, nowSeconds: now)) continue;
      final seconds = wal.seconds > 0 ? wal.seconds : 0;
      if (walIsOnDevice(wal)) {
        device += seconds;
      } else if (holdApart && OwnProviderHold.holds(wal)) {
        held += seconds;
        heldRecordings++;
      } else {
        phone += seconds;
        recordings++;
        waitsForSync = waitsForSync || (manualSyncOnly && walWaitsForManualSync(wal));
      }
    }
    if (ringSeconds > 0) device += ringSeconds;
    final AudioPipelineState state;
    if (phone > 0 && online && uploadsFailing) {
      // A failure is never hidden behind a transfer: it wins, and [transferring] keeps the transfer.
      state = AudioPipelineState.notUploading;
    } else if (transferActive) {
      state = AudioPipelineState.catchingUp;
    } else if (waitsForSync) {
      // Before "Waiting for internet": a connection would not start these uploads either.
      state = AudioPipelineState.autoUploadOff;
    } else if (phone > 0 && !online) {
      state = AudioPipelineState.waitingForInternet;
    } else if (phone > 0) {
      state = AudioPipelineState.uploading;
    } else if (device > 0) {
      state = AudioPipelineState.onDevice;
    } else if (held > 0) {
      state = AudioPipelineState.autoUploadOff;
      phone = held;
      recordings = heldRecordings;
    } else {
      state = AudioPipelineState.calm;
    }
    return AudioPipelineStatus(
      state: state,
      deviceSeconds: device,
      phoneSeconds: phone,
      phoneRecordings: recordings,
      transferring: transferActive,
    );
  }

  @override
  bool operator ==(Object other) =>
      other is AudioPipelineStatus &&
      other.state == state &&
      other.deviceSeconds == deviceSeconds &&
      other.phoneSeconds == phoneSeconds &&
      other.phoneRecordings == phoneRecordings &&
      other.transferring == transferring;

  @override
  int get hashCode => Object.hash(state, deviceSeconds, phoneSeconds, phoneRecordings, transferring);
}

/// Whether a recording is pipeline audio: on the pendant, or on the phone waiting for an
/// automatic upload. Everything the server already has or that waits on something other than an
/// upload is left out: backup copies of known conversations, server processing (`uploaded`),
/// confirmed and playback copies (`synced`), Transcribe Later holds, on-device transcription,
/// refused and failed recordings (those belong to the bell and Offline Sync).
bool walCountsTowardPipeline(Wal wal, {required int nowSeconds}) {
  if (wal.status != WalStatus.miss) return false;
  if (!wal.countsAsPendingWork(nowSeconds: nowSeconds)) return false;
  if (wal.holdForUser || wal.onDeviceOnly) return false;
  if (walIsConversationCopy(wal)) return false;
  return true;
}
