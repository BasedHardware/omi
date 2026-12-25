import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/services/wals/own_provider_hold.dart';
import 'package:omi/services/wals/recording_inventory.dart' show serverSyncLookbackSeconds;
import 'package:omi/services/wals/wal.dart';

/// The server transcribes audio up to this many days old, by recording time: the same lookback
/// orphan recovery derives from ([serverSyncLookbackSeconds]), so the two cannot drift.
const int phoneOnlyMaxAgeDays = serverSyncLookbackSeconds ~/ Duration.secondsPerDay;

/// Whole days since [r] was recorded.
int phoneOnlyAgeDays(LocalRecording r, DateTime now) => now.difference(r.startedAt).inDays;

/// Whether [r] is past the server's age limit, so it can only be saved or deleted. A recording kept
/// for on-device transcription only is never sent, so the limit does not apply to it.
bool phoneOnlyTooOld(LocalRecording r, DateTime now) =>
    !r.onDeviceOnly && phoneOnlyAgeDays(r, now) >= phoneOnlyMaxAgeDays;

/// Lifecycle of a local recording captured in batch/offline mode.
enum LocalRecordingState {
  /// On disk, not yet uploaded. The user can transcribe it.
  pending,

  /// Upload in flight (multipart POST to custody upload).
  uploading,

  /// Uploaded; the server is transcribing in the background (job reconciling).
  processing,

  /// The last upload attempt failed; the file is intact and can be retried.
  failed,
}

/// A Home view of a user-held custody WAL.
class LocalRecording {
  /// The `.bin` file name. Doubles as the stable id and the relative path that
  /// `AudioPlayerUtils`/`Wal.getFilePath` resolve against the app documents dir.
  final String fileName;

  /// Absolute path on disk.
  final String filePath;

  /// Recording start time, unix seconds (parsed from the filename).
  final int timerStart;

  final BleAudioCodec codec;
  final int frameSize;
  final int sizeBytes;

  /// Estimated duration in seconds (the backend computes the exact value).
  final int seconds;

  /// Canonical start-location snapshot copied beside the native batch file.
  final Geolocation? geolocation;

  /// Server job id once uploaded (HTTP 202); null while [LocalRecordingState.pending].
  final String? jobId;

  final LocalRecordingState state;

  /// When the server accepted the upload; null until then.
  final DateTime? uploadedAt;

  /// Whether sending it again can change a [LocalRecordingState.failed] outcome. False for a terminal
  /// refusal (too large, outside the recovery window, unsupported audio, on-device only):
  /// [walRetryCanHelp].
  final bool retryCanHelp;

  /// Kept for on-device transcription only (no cloud upload): it cannot be sent, so the server's
  /// age limit does not apply to it.
  final bool onDeviceOnly;

  /// Recorded with the user's own transcription provider: sending it to Omi asks first.
  final bool ownProvider;

  const LocalRecording({
    required this.fileName,
    required this.filePath,
    required this.timerStart,
    required this.codec,
    required this.frameSize,
    required this.sizeBytes,
    required this.seconds,
    required this.state,
    this.geolocation,
    this.jobId,
    this.uploadedAt,
    this.retryCanHelp = true,
    this.onDeviceOnly = false,
    this.ownProvider = false,
  });

  factory LocalRecording.fromWal(Wal wal, {required String filePath, required int sizeBytes}) => LocalRecording(
        fileName: wal.filePath!,
        filePath: filePath,
        timerStart: wal.timerStart,
        codec: wal.codec,
        frameSize: wal.frameSize,
        sizeBytes: sizeBytes,
        seconds: wal.seconds,
        geolocation: wal.geolocation,
        jobId: wal.jobId,
        retryCanHelp: walRetryCanHelp(wal),
        onDeviceOnly: wal.onDeviceOnly,
        ownProvider: OwnProviderHold.holds(wal),
        uploadedAt: wal.status == WalStatus.uploaded && wal.uploadedAt > 0
            ? DateTime.fromMillisecondsSinceEpoch(wal.uploadedAt * 1000)
            : null,
        state: wal.isSyncing
            ? LocalRecordingState.uploading
            : wal.status == WalStatus.uploaded
                ? LocalRecordingState.processing
                : wal.retryCount > 0 || wal.status != WalStatus.miss
                    ? LocalRecordingState.failed
                    : LocalRecordingState.pending,
      );

  String get id => fileName;

  DateTime get startedAt => DateTime.fromMillisecondsSinceEpoch(timerStart * 1000);

  /// True while uploading or processing — playback/delete stay allowed, but a
  /// second upload must not start.
  bool get isBusy => state == LocalRecordingState.uploading || state == LocalRecordingState.processing;
}
