// Resolves recording status and retry state into the labels and actions shown
// in the local-recordings view. The public types remain part of the WAL library.
part of 'wal.dart';

/// Uploaded pieces past their display-only confirmation window ([Wal.countsAsPendingWork]) and
/// not held by the server: Offline Sync names them as waiting on the server, not transcribing.
/// One fresh upload in the same recording keeps the transcribing label. Display only.
bool walsAwaitServerConfirmation(Iterable<Wal> wals, {int? nowSeconds}) {
  var stalled = false;
  for (final w in wals) {
    if (w.status != WalStatus.uploaded || w.serverHeld) continue;
    if (w.countsAsPendingWork(nowSeconds: nowSeconds)) return false;
    stalled = true;
  }
  return stalled;
}

/// User-facing sync state for a single recording, derived from [Wal.status],
/// [Wal.isSyncing] and [Wal.retryCount]. This is what the sync UI renders so a
/// recording is never shown as an indistinct row — every state is explicit.
///
/// - [syncing]    — actively uploading right now
/// - [uploaded]   — uploaded; processing on Omi's servers (will finish in the background)
/// - [synced]     — safely backed up to the cloud
/// - [waiting]    — recorded, never attempted yet (will sync automatically)
/// - [retrying]   — a sync attempt failed; will be retried automatically
/// - [failed]     — auto-retries exhausted; needs a manual retry
/// - [corrupted]  — the underlying file is missing/unreadable
/// - [outsideRecoveryWindow] — too old for the server to accept; retrying
///                  cannot help, so the row explains that instead of offering
///                  a Retry the user would spend forever
/// - [unsupportedAudio] — the server could not read the audio; re-uploading the
///                  same bytes cannot change that, so the row offers deletion
///                  rather than a Retry that is guaranteed to fail
enum WalSyncDisplayState {
  syncing,
  uploaded,
  synced,
  waiting,
  retrying,
  failed,
  corrupted,
  outsideRecoveryWindow,
  unsupportedAudio,
  uploadRejected,
}

/// Worst user-facing sync outcome across a set of WALs, so an aggregate
/// indicator (the live-capture one) can name the state that matters instead
/// of always claiming a healthy local save. Ordering: a WAL that can no
/// longer upload on its own (failed/corrupted/outside the recovery window)
/// outranks one that is retrying, which outranks one that is uploading;
/// healthy/quiet states lose to everything.
WalSyncDisplayState? worstSessionSyncState(Iterable<Wal> wals) {
  WalSyncDisplayState? worst;
  for (final wal in wals) {
    final state = wal.syncDisplayState;
    if (worst == null || _syncOutcomeRank(state) > _syncOutcomeRank(worst)) {
      worst = state;
    }
  }
  return worst;
}

/// Whether the state is terminal for automatic uploads and a deliberate
/// retry can still help (the sync pages' "Failed — tap Retry" case, which
/// resets the auto-retry budget). Corrupted and out-of-window recordings
/// cannot be retried into success.
bool isRetryableSyncState(WalSyncDisplayState state) => state == WalSyncDisplayState.failed;

/// Whether the state is one the sync pages file under needs attention: the
/// server refused it, retries are exhausted, or audio is unreadable/too old.
/// Terminal for automatic uploads; SyncPendingWork.needsAttention and every
/// row/bulk action read this one set so they cannot drift apart.
bool isAttentionSyncState(WalSyncDisplayState state) =>
    state == WalSyncDisplayState.failed ||
    state == WalSyncDisplayState.corrupted ||
    state == WalSyncDisplayState.outsideRecoveryWindow ||
    state == WalSyncDisplayState.unsupportedAudio;

/// Whether a recording may be deleted where a block action found it: only a
/// member that is idle (not mid-upload) and already in a terminal,
/// needs-attention state. A block can mix a refused member with one still
/// uploading — the refusal label belongs to the former, so the latter's audio
/// is never deleted under it.
bool walDeletionAllowed(Wal wal) =>
    !wal.isSyncing && (isAttentionSyncState(wal.syncDisplayState) || wal.status == WalStatus.uploadRejected);

/// Whether a deliberate retry of this recording can change its outcome. A
/// `too_large` refusal (413) is deterministic — the same bytes are the same
/// size — so its row offers Delete only, never a Retry that is guaranteed to
/// fail. A local-only recording never joins a cloud drain. Every other
/// retryable state keeps its Retry.
bool walRetryCanHelp(Wal wal) =>
    !wal.onDeviceOnly &&
    !wal.refusalAuthPaused &&
    isRetryableSyncState(wal.syncDisplayState) &&
    wal.uploadRejectionReason != WalUploadRejection.tooLarge;

int _syncOutcomeRank(WalSyncDisplayState state) => switch (state) {
      WalSyncDisplayState.failed => 4,
      WalSyncDisplayState.corrupted => 4,
      WalSyncDisplayState.outsideRecoveryWindow => 4,
      WalSyncDisplayState.unsupportedAudio => 4,
      WalSyncDisplayState.uploadRejected => 1,
      WalSyncDisplayState.retrying => 3,
      WalSyncDisplayState.syncing => 2,
      WalSyncDisplayState.uploaded => 1,
      WalSyncDisplayState.synced => 1,
      WalSyncDisplayState.waiting => 1,
    };

/// Max automatic sync attempts before a recording is considered
/// [WalSyncDisplayState.failed]. This is the budget itself, not a display
/// mirror: `isAutoUploadEligible` in local_wal_sync.dart drops a recording that
/// has spent it from every automatic drain, so the label and the behaviour
/// cannot drift apart. Only the per-recording manual Retry ignores it.
const int walMaxAutoRetries = 3;

/// Refused recordings one automatic drain may re-send. A day-long server bug can refuse
/// thousands; their daily recovery then spreads over later drains instead of firing every
/// single-file upload back to back (400s engage neither the 429 limiter nor the 5xx pause).
const int walMaxRefusalRetriesPerDrain = 25;

/// Record waits in a row that carry the server's longest hint before the phone slows its re-posts
/// of one recording, and how long it then waits between them. The server repeats a compared answer
/// for six hours and never hints more than 30 minutes, so without this the same file is posted
/// again every half hour for good.
const int walRecordWaitLongAfterAnswers = 3;
const int walRecordWaitLongSeconds = 6 * 60 * 60;

/// A recording young enough to still attach to a live conversation (matches
/// the backend's fresh-lane cutoff, `SYNC_FRESH_MAX_AGE_SECONDS`).
const int liveCaptureMaxAgeSeconds = 6 * 60 * 60;

/// Build/patch rollback for clock-priority scheduling; never changes stored time.
const walClockPriorityOff = bool.fromEnvironment('OMI_WAL_CLOCK_PRIORITY_OFF');

/// Restores legacy display totals without changing recording custody.
const catchUpStaleHandleOff = bool.fromEnvironment('OMI_CATCH_UP_STALE_HANDLE_OFF');

/// Roll back indefinite clock-refusal probes to the ordinary seven-day policy.
const invalidCaptureTimeRecoveryOff = bool.fromEnvironment('OMI_INVALID_CAPTURE_TIME_RECOVERY_OFF');
