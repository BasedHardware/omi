// What the Sync page says about custody, read from the state machine (SCA-9544). Display only.
// [CustodySource] is the Stage 2 custody owner's part of SyncProvider. Until SyncProvider implements
// it, each recording's custody is projected from its legacy fields.
import 'package:flutter/widgets.dart';

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart' show RingStatus;
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/raw_audio_export.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart' show RateLimitReason;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

abstract interface class CustodySource {
  CustodyRow? custodyStateOf(String walId);
  Future<void> retryRecording(String walId);
  List<Wal> get lostRecordings;
}

CustodyRow custodyOf(SyncProvider sync, Wal wal) {
  final Object source = sync;
  // A device row and its phone copy share an id, so audio still on the Omi keeps its own reading.
  final owned = source is CustodySource && !walIsOnDevice(wal) ? source.custodyStateOf(wal.id) : null;
  return owned ?? custodyFromLegacy(wal.toJson());
}

/// [custodyOf], with the account-wide server pause as the reason a queued recording waits.
CustodyRow shownCustodyOf(SyncProvider sync, Wal wal) {
  final row = custodyOf(sync, wal);
  if (row.state != CustodyState.queued || walIsOnDevice(wal) || wal.isSyncing) return row;
  if (!sync.isRateLimited || sync.rateLimitReason != RateLimitReason.backendBusy) return row;
  final until = sync.rateLimitedUntil;
  return CustodyRow(CustodyState.waitingServer,
      reason: CustodyReason.serverUnavailable,
      nextAttemptAt: until == null ? null : until.millisecondsSinceEpoch ~/ 1000);
}

/// Whether the custody owner keeps [wal] on this phone; a legacy row says so itself.
bool keptByOwner(SyncProvider sync, Wal wal) {
  final Object source = sync;
  return source is CustodySource &&
      !walIsOnDevice(wal) &&
      source.custodyStateOf(wal.id)?.state == CustodyState.phoneOnly;
}

/// False when [wal] is plainly queued, without the cost of [custodyOf]: a visible row can hold
/// thousands of files and is rebuilt on every progress tick.
bool mayHaveProblem(SyncProvider sync, Wal wal) {
  final Object source = sync;
  return source is CustodySource ||
      wal.status != WalStatus.miss ||
      wal.recordWaitCopy ||
      (sync.isRateLimited && sync.rateLimitReason == RateLimitReason.backendBusy);
}

/// Whether Retry does something for [wal]. The legacy sync ignores a refused recording, whose daily
/// retry runs by itself; the custody owner decides for itself.
bool canRetryRecording(SyncProvider sync, Wal wal) {
  if (wal.isSyncing || wal.onDeviceOnly) return false;
  final Object source = sync;
  final state = custodyOf(sync, wal).state;
  final waits = state == CustodyState.waitingServer || state == CustodyState.needsUser;
  if (source is CustodySource) return waits || _spentOrRetrying(wal);
  return wal.status != WalStatus.uploadRejected &&
      wal.status != WalStatus.uploaded &&
      wal.status != WalStatus.synced &&
      (waits || _spentOrRetrying(wal));
}

bool _spentOrRetrying(Wal wal) =>
    isRetryableSyncState(wal.syncDisplayState) || wal.syncDisplayState == WalSyncDisplayState.retrying;

Future<void> retryRecording(SyncProvider sync, Wal wal) {
  final Object source = sync;
  return source is CustodySource && !walIsOnDevice(wal) ? source.retryRecording(wal.id) : sync.syncWal(wal);
}

/// Shares the original files, and says so when they are not on this phone.
Future<void> exportRawWithFeedback(BuildContext context, List<Wal> wals) async {
  var exported = false;
  try {
    exported = await exportRawAudio(wals);
  } catch (e) {
    Logger.error('Raw audio export failed: ${e.runtimeType}');
  }
  if (!exported && context.mounted) OmiFeedback.error(context, context.l10n.exportRawFileFailed);
}

/// The sentence for [reason], or null when the recording's ordinary status already says it.
String? custodyReasonText(CustodyReason? reason, AppLocalizations l) => switch (reason) {
      CustodyReason.recordCaptureConflict => l.syncReasonConflict,
      CustodyReason.recordCapturePending => l.syncReasonPending,
      CustodyReason.byokConflict => l.syncReasonOwnKey,
      CustodyReason.contentInProgress => l.syncReasonInProgress,
      CustodyReason.serverUnavailable => l.syncReasonServerBusy,
      CustodyReason.serverRefused => l.syncRejectionServer,
      CustodyReason.unknownAnswer => l.syncReasonUnknown,
      CustodyReason.tooLarge => l.syncReasonTooLarge,
      CustodyReason.undecodable => l.syncReasonUndecodable,
      CustodyReason.signedOut => l.syncReasonSignedOut,
      CustodyReason.privacyBlocked => l.syncReasonPrivacy,
      CustodyReason.ringOverwrite => l.syncLostOverwritten,
      CustodyReason.diskFull => l.syncLostPhoneFull,
      CustodyReason.fileMissing => l.syncLostFileMissing,
      _ => null,
    };

/// A waiting, blocked or lost recording in words: its status, why, and when it is tried again.
({String status, String detail})? custodyProblem(CustodyRow row, AppLocalizations l, {required int nowSeconds}) {
  final status = switch (row.state) {
    // The server did not take the recording, so it is not checking it.
    CustodyState.waitingServer
        when row.reason == CustodyReason.serverUnavailable || row.reason == CustodyReason.serverRefused =>
      l.syncStatusWaiting,
    CustodyState.waitingServer => l.syncOmiIsChecking,
    CustodyState.needsUser => l.syncNeedsYourAttention,
    CustodyState.lost => l.syncLostTitle,
    _ => null,
  };
  final reason = custodyReasonText(row.reason, l);
  if (status == null || reason == null) return null;
  final wait = (row.nextAttemptAt ?? 0) - nowSeconds;
  final next = row.state == CustodyState.waitingServer && wait > 0;
  return (
    status: status,
    detail: next ? '$reason · ${l.syncNextTryIn(OmiDuration.compact(wait, l))}' : reason,
  );
}

/// How much audio is where. Names follow the custody owner's `AudioBacklog`, which replaces this
/// arithmetic once SyncProvider serves it.
class SyncCustodyViewModel {
  SyncCustodyViewModel._();

  /// Unread bytes a connected Omi always shows: the last moments, still being proven live.
  static const ringLiveTailBytes = 1 << 20;

  bool isLoading = false;

  /// The Omi's share has no fresh reading, or its storage holds audio no reading explains.
  bool pendantUnknown = false;
  int? pendantUsedBytes;
  int deviceSeconds = 0;
  int phoneSeconds = 0;
  int checkingSeconds = 0;
  int phoneOnlySeconds = 0;
  int allowanceHeldSeconds = 0;
  bool hasAllowanceHeld = false;
  int needsUserCount = 0;
  int lostCount = 0;
  Set<CustodyReason> lostReasons = const {};
  bool _hasQueued = false, _hasChecking = false, _hasOther = false;

  /// Audio the server or phone still has to settle, in any line, even of unknown length.
  bool get hasQueued => _hasQueued || deviceSeconds > 0;
  bool get hasChecking => _hasChecking;

  /// What is known to be still to upload. [headlineSeconds] is the whole answer.
  int get knownSeconds => deviceSeconds + phoneSeconds;
  int? headlineSeconds() => isLoading || pendantUnknown ? null : knownSeconds;

  bool get isSynced =>
      headlineSeconds() == 0 &&
      (pendantUsedBytes ?? 0) == 0 &&
      !_hasQueued &&
      !_hasChecking &&
      !_hasOther &&
      needsUserCount == 0 &&
      lostCount == 0;
}

/// Keeps the per-recording sums until a recording changes, so progress ticks cost nothing.
class SyncCustodyTotals {
  Object? _key;
  final _view = SyncCustodyViewModel._();
  int _deviceRows = 0;
  bool _ringRow = false;

  /// [ring]: the account's Omi keeps a ring this page can read.
  SyncCustodyViewModel update(SyncProvider sync,
      {required bool listed, required bool ring, required RingStatus? ringStatus}) {
    final views = sync.derivedWals;
    final Object source = sync;
    final key = (
      views,
      views.recordingRevision,
      views.sortRevision,
      views.heldRevision,
      views.pendingNonConversationSeconds,
      views.attention,
      views.refused,
    );
    // The owner can move a recording without touching its legacy row.
    if (key != _key || source is CustodySource) _sum(sync);
    _key = key;

    final backlog = ring ? sync.freshRingBacklog : null;
    final readable = ring && sync.readyRingSeconds > 0;
    final used = ring ? ringStatus?.usedBytes : null;
    return _view
      ..isLoading = !listed && sync.allWals.isEmpty
      // The ring's own row repeats the reading; never count both.
      ..deviceSeconds = _deviceRows + (ring && !_ringRow ? sync.readyRingSeconds : 0)
      ..pendantUsedBytes = used
      ..pendantUnknown = ring &&
          !sync.isRingDownloading &&
          !readable &&
          (backlog == null || (used ?? 0) > SyncCustodyViewModel.ringLiveTailBytes);
  }

  void _sum(SyncProvider sync) {
    var phone = 0, checking = 0, phoneOnly = 0;
    var allowanceHeld = 0;
    var queued = false, hasChecking = false, hasOther = false, hasAllowanceHeld = false;
    _deviceRows = 0;
    _ringRow = false;
    final needsUser = <Wal>[];
    final lost = <CustodyReason>{};
    var lostCount = 0;
    final onPhone = {
      for (final w in sync.allWals)
        if (!walIsOnDevice(w) && (w.status == WalStatus.uploaded || w.status == WalStatus.synced)) w.id,
    };
    for (final w in sync.displaySortedWals) {
      if (w.status == WalStatus.synced || w.serverHeld || w.playbackCopy) continue;
      // Lagging bookkeeping of audio the phone already has.
      if (walIsOnDevice(w) && onPhone.contains(w.id)) continue;
      final seconds = w.seconds > 0 ? w.seconds : 0;
      final row = custodyOf(sync, w);
      // A spent retry budget needs a deliberate Retry, whatever the audio's custody.
      if (walRetryCanHelp(w) && !walIsConversationCopy(w) && row.state != CustodyState.needsUser) needsUser.add(w);
      switch (row.state) {
        case CustodyState.queued || CustodyState.sending:
          // Copies of conversations Omi already has are internal custody (ruling David 2026-12-14).
          if (walIsConversationCopy(w)) break;
          queued = true;
          if (walIsOnDevice(w)) {
            _deviceRows += seconds;
            _ringRow = _ringRow || (w.storage == WalStorage.sdcard && w.fileNum == -1);
          } else {
            phone += seconds;
          }
        // Audio held for the monthly allowance has its own line.
        case CustodyState.waitingServer when row.reason == CustodyReason.allowanceHeld:
          hasOther = hasAllowanceHeld = true;
          allowanceHeld += seconds;
        case CustodyState.serverProcessing || CustodyState.waitingServer:
          hasChecking = true;
          checking += seconds;
        case CustodyState.needsUser:
          needsUser.add(w);
        case CustodyState.phoneOnly:
          if (walIsConversationCopy(w) && !w.recordWaitCopy) break;
          hasOther = true;
          // Held recordings are named only once their files are confirmed on this phone (HeldOnPhone).
          if (!w.holdForUser) phoneOnly += seconds;
        case CustodyState.lost:
          lostCount++;
          lost.add(row.reason ?? CustodyReason.fileMissing);
        case CustodyState.capturing ||
              CustodyState.settledUnproved ||
              CustodyState.serverConfirmed ||
              CustodyState.reclaimed:
          break;
      }
    }
    final Object source = sync;
    if (source is CustodySource) {
      final listed = {for (final w in sync.allWals) w.id};
      for (final w in source.lostRecordings) {
        if (listed.contains(w.id)) continue;
        lostCount++;
        lost.add(source.custodyStateOf(w.id)?.reason ?? CustodyReason.fileMissing);
      }
    }
    _view
      ..phoneSeconds = phone
      ..checkingSeconds = checking
      ..phoneOnlySeconds = phoneOnly
      ..allowanceHeldSeconds = allowanceHeld
      ..hasAllowanceHeld = hasAllowanceHeld
      ..needsUserCount = needsUser.isEmpty ? 0 : groupRecordingBlocks(needsUser).length
      ..lostCount = lostCount
      ..lostReasons = lost
      .._hasQueued = queued
      .._hasChecking = hasChecking
      .._hasOther = hasOther;
  }
}
