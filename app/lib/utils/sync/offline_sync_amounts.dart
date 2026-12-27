import 'package:omi/models/sync_state.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/utils/debug_log_manager.dart';

/// Offline Sync measures work in seconds of audio, never in files.
///
/// Capture writes a file every 75 s and the device hands storage over in fixed
/// chunks, so a file count ("0/5914") says nothing a person can act on, and it
/// changed meaning at every step: device bytes, then upload files, then server
/// jobs. Every number on the page now comes from here, in one unit.

bool walIsOnDevice(Wal wal) => wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage;

/// Earliest plausible recording time, unix seconds: 2024-01-01T00:00:00Z, the
/// same floor the upload gate enforces on filename timestamps
/// (backend `utils/request_validation.parse_sync_filename_timestamp`).
const int walMinPlausibleTimerStartSeconds = 1704067200;

/// Whether a device clock value can name when a recording actually started.
/// Zero and negative values already read as "unknown"; a positive value before
/// the floor is a pendant that recorded before its clock was set — the server
/// refuses that time on upload, so display and range math must refuse it too.
bool walTimerStartPlausible(int timerStart) => timerStart >= walMinPlausibleTimerStartSeconds;

/// The same floor for server-provided starts (pending work, processing
/// conversations): a device clock that was never set also reached those records.
bool recordingStartPlausible(DateTime start) => start.millisecondsSinceEpoch >= walMinPlausibleTimerStartSeconds * 1000;

final Set<String> _reportedImplausibleStarts = {};

/// Logs that a display surface dropped an implausible recording time, once per
/// source per session — the "device clock was never set" diagnostic outlives the
/// screen that first noticed it.
void logImplausibleRecordingStart(String source, String id, int epochSeconds) {
  final key = '$source/$id';
  if (!_reportedImplausibleStarts.add(key)) return;
  if (_reportedImplausibleStarts.length > 500) _reportedImplausibleStarts.clear();
  DebugLogManager.logEvent('implausible_recording_time', {
    'source': source,
    'id': id,
    'timer_start': epochSeconds,
    'floor_seconds': walMinPlausibleTimerStartSeconds,
  });
}

int walSeconds(Iterable<Wal> wals) => wals.fold(0, (sum, w) => sum + (w.seconds > 0 ? w.seconds : 0));

/// Recordings that will still move forward on their own or with a tap. Terminal
/// states (too old, unreadable, refused) are excluded: they need the user, not time.
bool walIsSyncable(Wal wal) => switch (wal.syncDisplayState) {
      WalSyncDisplayState.waiting || WalSyncDisplayState.syncing || WalSyncDisplayState.retrying => true,
      WalSyncDisplayState.failed => true,
      _ => false,
    };

/// A phone copy of audio from a conversation the server already created: the
/// capture streamed live, the server opened the conversation, and the phone keeps
/// this copy until the server confirms nothing is missing (for example after the
/// live connection dropped mid-conversation). Lineage, not coverage: the stamp
/// says which conversation the audio belongs to, not that its transcript holds
/// every second, so these copies are shown as "being checked", never as saved,
/// and they still upload. Display only; custody and upload never read this.
///
/// A recording the server last answered with the record wait ([Wal.recordWaitCopy])
/// is the same thing without the stamp: the server's own record of that conversation
/// holds the audio, and it keeps the phone copy out until it can prove nothing is missing.
/// So is a refused recording (409) whose sound the server confirmed it holds.
bool walIsConversationCopy(Wal wal) =>
    !walIsOnDevice(wal) &&
    ((wal.status == WalStatus.uploadRejected && wal.verifiedRefusal) ||
        (wal.status == WalStatus.miss &&
            ((wal.conversationId?.isNotEmpty ?? false) ||
                wal.recordWaitCopy ||
                wal.unresolvedFileWait ||
                (wal.refusedByServer && wal.verifiedRefusal))));

/// Uploaded recordings still waiting for the server's result ("Uploaded files awaiting results").
/// A server-held recording ([Wal.serverHeld]) is not waiting for one.
int uploadsAwaitingResults(Iterable<Wal> uploaded) => uploaded.where((w) => !w.serverHeld).length;

/// Where unsynced audio is sitting right now. Drives the Sync details sheet.
class SyncPipelineAmounts {
  const SyncPipelineAmounts({
    required this.onDeviceSeconds,
    required this.onDeviceBytes,
    required this.onPhoneSeconds,
    required this.processingSeconds,
    this.checkingSeconds = 0,
    this.uploadedCount = 0,
    this.allowanceHeldCount = 0,
    this.allowanceHeldSeconds = 0,
  });

  factory SyncPipelineAmounts.of(Iterable<Wal> wals, {int? nowSeconds}) =>
      SyncPipelineAmounts.fromPending(pendingWorkRows(wals, nowSeconds: nowSeconds));

  factory SyncPipelineAmounts.fromPending(Iterable<Wal> wals) {
    var onDeviceSeconds = 0, onDeviceBytes = 0, onPhoneSeconds = 0, processingSeconds = 0, checkingSeconds = 0;
    var uploadedCount = 0, allowanceHeldCount = 0, allowanceHeldSeconds = 0;
    for (final w in wals) {
      final seconds = w.seconds > 0 ? w.seconds : 0;
      if (w.status == WalStatus.uploaded) {
        processingSeconds += seconds;
        uploadedCount++;
        if (w.allowanceHeldByServer) {
          allowanceHeldCount++;
          allowanceHeldSeconds += seconds;
        }
      } else if (w.status == WalStatus.miss && walIsSyncable(w)) {
        if (walIsOnDevice(w)) {
          onDeviceSeconds += seconds;
          final remaining = w.storageTotalBytes - w.storageOffset;
          if (remaining > 0) onDeviceBytes += remaining;
        } else {
          onPhoneSeconds += seconds;
          if (walIsConversationCopy(w)) checkingSeconds += seconds;
        }
      }
    }
    return SyncPipelineAmounts(
      onDeviceSeconds: onDeviceSeconds,
      onDeviceBytes: onDeviceBytes,
      onPhoneSeconds: onPhoneSeconds,
      processingSeconds: processingSeconds,
      checkingSeconds: checkingSeconds,
      uploadedCount: uploadedCount,
      allowanceHeldCount: allowanceHeldCount,
      allowanceHeldSeconds: allowanceHeldSeconds,
    );
  }

  final int onDeviceSeconds;
  final int onDeviceBytes;

  /// Every second recorded on the phone and waiting for its upload, copies included.
  /// Storage and support figures use this total.
  final int onPhoneSeconds;

  /// Every uploaded second, held or not.
  final int processingSeconds;

  final int uploadedCount;

  /// The uploads the server holds for the monthly allowance ([Wal.allowanceHeldByServer]),
  /// part of [uploadedCount] and [processingSeconds]. They wait; they are not transcribing.
  final int allowanceHeldCount;
  final int allowanceHeldSeconds;

  /// Uploaded audio the server is turning into conversations: everything uploaded but held audio.
  int get transcribingSeconds => processingSeconds - allowanceHeldSeconds;

  /// Uploads exist and the server holds every one of them for the allowance.
  bool get onlyAllowanceHeldUploads => uploadedCount > 0 && allowanceHeldCount == uploadedCount;

  /// The part of [onPhoneSeconds] that is copies of conversations the server already
  /// created ([walIsConversationCopy]), being checked.
  final int checkingSeconds;

  /// Phone audio no conversation holds yet: the part worth a user's attention.
  int get waitingOnPhoneSeconds => onPhoneSeconds - checkingSeconds;
}

/// The three steps of a sync, in order. The status card draws one bar segment
/// per step, so progress fills left to right and never restarts at 0%.
enum SyncStep { download, upload, transcribe }

/// Progress of the active step, in seconds of audio.
class SyncStepProgress {
  const SyncStepProgress({
    required this.step,
    required this.doneSeconds,
    required this.totalSeconds,
    SyncStep? barStep,
  }) : barStep = barStep ?? step;

  /// The step the provider is running, which the subtitle describes.
  final SyncStep step;

  /// The bar segment to draw as active. It never moves backwards within a run,
  /// and stays on [SyncStep.download] while audio is still waiting on the
  /// device: a sync uploads live-capture files before it drains the device.
  final SyncStep barStep;
  final int doneSeconds;
  final int totalSeconds;

  double get fraction => totalSeconds <= 0 ? 0 : (doneSeconds / totalSeconds).clamp(0.0, 1.0);
}

/// Remembers what an active sync set out to move, so its numbers hold still.
///
/// Totals are taken when a run or a step is first seen: a recording that
/// finishes uploading leaves the "waiting on this phone" set, and a live total
/// would shrink under the bar instead of the bar filling. Upload progress is
/// the seconds of that snapshot now uploaded, so a 40 min recording weighs
/// more than an 18 s one; the device reports only a byte fraction for its
/// drain, which is applied to the snapshot's seconds.
class SyncRunTracker {
  int? _runSeconds;
  SyncStep? _stepKey;
  Set<String> _stepIds = const {};
  int _stepSeconds = 0;
  int _doneHighWater = 0;
  SyncStep? _barStep;

  /// Seconds of audio the current run set out to sync; null when idle.
  int? get runSeconds => _runSeconds;

  static String _key(Wal w) => '${w.id}#${w.storage.name}';

  static SyncStep? _stepOf(SyncPhase phase) => switch (phase) {
        SyncPhase.downloadingFromDevice => SyncStep.download,
        SyncPhase.uploadingToCloud || SyncPhase.waitingForInternet => SyncStep.upload,
        SyncPhase.processingOnServer => SyncStep.transcribe,
        SyncPhase.idle => null,
      };

  /// Call on every build. Returns null when no sync is running.
  SyncStepProgress? update(SyncState state, List<Wal> wals, {List<Wal>? pendingWork}) {
    final pendingRows = pendingWork ?? pendingWorkRows(wals);
    final step = state.isFetchingConversations ? SyncStep.transcribe : _stepOf(state.phase);
    final active = state.isSyncing || state.isFetchingConversations;
    if (!active || step == null) {
      _runSeconds = null;
      _stepKey = null;
      _stepIds = const {};
      _stepSeconds = 0;
      _doneHighWater = 0;
      _barStep = null;
      return null;
    }

    // Grows when device discovery lands after the first frame; never shrinks
    // as recordings finish.
    final pending = walSeconds(pendingRows);
    if (_runSeconds == null || pending > _runSeconds!) _runSeconds = pending;

    if (step != _stepKey) {
      _stepKey = step;
      final members = switch (step) {
        SyncStep.download => pendingRows.where((w) => walIsOnDevice(w) && w.status == WalStatus.miss),
        SyncStep.upload =>
          pendingRows.where((w) => !walIsOnDevice(w) && w.status == WalStatus.miss && walIsSyncable(w)),
        SyncStep.transcribe => const <Wal>[],
      };
      _stepIds = members.map(_key).toSet();
      _stepSeconds = walSeconds(members);
      _doneHighWater = 0;
    }

    final deviceStillHolds = wals.any((w) => walIsOnDevice(w) && w.status == WalStatus.miss && walIsSyncable(w));
    final natural = step == SyncStep.upload && deviceStillHolds ? SyncStep.download : step;
    final barStep = _barStep == null || natural.index > _barStep!.index ? natural : _barStep!;
    _barStep = barStep;

    int done;
    switch (step) {
      case SyncStep.download:
        // The device restarts its fraction per file and per storage; keep the high-water mark.
        done = (state.progress.clamp(0.0, 1.0) * _stepSeconds).round();
      case SyncStep.upload:
        done = walSeconds(wals.where(
          (w) => _stepIds.contains(_key(w)) && (w.status == WalStatus.uploaded || w.status == WalStatus.synced),
        ));
      case SyncStep.transcribe:
        return SyncStepProgress(step: step, doneSeconds: 0, totalSeconds: 0, barStep: barStep);
    }
    if (done > _stepSeconds) done = _stepSeconds;
    if (done < _doneHighWater) done = _doneHighWater;
    _doneHighWater = done;
    return SyncStepProgress(step: step, doneSeconds: done, totalSeconds: _stepSeconds, barStep: barStep);
  }
}
