// Presents custody reasons and actions on Offline Sync and Recording Details (SCA-9544).
// SyncProvider owns retry decisions. Raw export requires the original files to be present.
import 'package:flutter/widgets.dart';
import 'package:flutter/foundation.dart' show listEquals;

import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/custody_legacy_projection.dart';
import 'package:omi/services/wals/custody_state_machine.dart';
import 'package:omi/services/wals/raw_audio_export.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart' show RateLimitReason;
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

CustodyRow custodyOf(SyncProvider sync, Wal wal) {
  // A device row and its phone copy share an id, so audio still on the Omi keeps its own reading.
  final owned = sync.custodyOwnerEnabled && !walIsOnDevice(wal) ? sync.custodyStateOf(wal.id) : null;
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
  return sync.custodyOwnerEnabled &&
      !walIsOnDevice(wal) &&
      sync.custodyStateOf(wal.id)?.state == CustodyState.phoneOnly;
}

/// False when [wal] is plainly queued, without the cost of [custodyOf]: a visible row can hold
/// thousands of files and is rebuilt on every progress tick.
bool mayHaveProblem(SyncProvider sync, Wal wal) {
  return sync.custodyOwnerEnabled ||
      wal.status != WalStatus.miss ||
      wal.recordWaitCopy ||
      (sync.isRateLimited && sync.rateLimitReason == RateLimitReason.backendBusy);
}

/// Whether Retry does something for [wal]. The legacy sync ignores a refused recording, whose daily
/// retry runs by itself; the custody owner decides for itself.
bool canRetryRecording(SyncProvider sync, Wal wal) {
  if (wal.isSyncing || wal.onDeviceOnly || wal.holdForUser || wal.serverHeld || wal.status == WalStatus.corrupted) {
    return false;
  }
  final state = custodyOf(sync, wal).state;
  final waits = state == CustodyState.waitingServer || state == CustodyState.needsUser;
  if (sync.custodyOwnerEnabled) return waits || _spentOrRetrying(wal);
  return wal.status != WalStatus.uploadRejected &&
      wal.status != WalStatus.uploaded &&
      wal.status != WalStatus.synced &&
      (waits || _spentOrRetrying(wal));
}

bool _spentOrRetrying(Wal wal) =>
    isRetryableSyncState(wal.syncDisplayState) || wal.syncDisplayState == WalSyncDisplayState.retrying;

Future<void> retryRecording(SyncProvider sync, Wal wal) {
  return sync.custodyOwnerEnabled && !walIsOnDevice(wal) ? sync.retryRecording(wal.id) : sync.syncWal(wal);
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

/// Only stat files for visible actions. Recheck at share time in case a file disappeared.
class RawExportAction extends StatefulWidget {
  const RawExportAction({super.key, required this.files, required this.button});
  final List<Wal> files;
  final Widget button;

  @override
  State<RawExportAction> createState() => _RawExportActionState();
}

class _RawExportActionState extends State<RawExportAction> {
  late List<String?> _paths;
  late Future<bool> _available;

  void _check() {
    _paths = [for (final w in widget.files) w.filePath];
    _available = rawAudioAvailable(widget.files);
  }

  @override
  void initState() {
    super.initState();
    _check();
  }

  @override
  void didUpdateWidget(RawExportAction oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!listEquals(_paths, [for (final w in widget.files) w.filePath])) _check();
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<bool>(
        future: _available,
        builder: (_, snapshot) => snapshot.connectionState == ConnectionState.done && snapshot.data == true
            ? widget.button
            : const SizedBox.shrink(),
      );
}
