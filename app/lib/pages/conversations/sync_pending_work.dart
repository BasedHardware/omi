import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/auto_sync_page.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/pages/conversations/sync_page.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart' show RateLimitReason;
import 'package:omi/services/wals/sync_upload_gate.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// Pending audio at or above this reads as "catching up" on Home instead of a
/// count of conversations: a long backlog is normal after a day off the phone,
/// and an hour figure on Home reads as a problem.
const int largeSyncBacklogSeconds = 30 * 60;

/// The short reason a refused recording shows, shared by On the Way rows and
/// the Offline Sync pages. A server refusal names which refusal it was; a
/// refusal with no stored token (records refused before the token existed)
/// still reads as refused by the server rather than a bare "Failed".
String walAttentionLabel(WalSyncDisplayState state, AppLocalizations l, {String? rejectionReason}) => switch (state) {
      WalSyncDisplayState.corrupted => l.syncStatusFileUnavailable,
      WalSyncDisplayState.outsideRecoveryWindow => l.syncStatusTooOld,
      WalSyncDisplayState.unsupportedAudio => l.syncStatusUnsupportedAudio,
      WalSyncDisplayState.uploadRejected => switch (rejectionReason) {
          WalUploadRejection.invalidCaptureTime => l.syncRejectionInvalidDate,
          WalUploadRejection.tooLarge => l.syncRejectionTooLarge,
          _ => l.syncRejectionServer,
        },
      _ => l.syncStatusFailed,
    };

/// The status of a recording no upload is running for. "Waiting to sync" promises the app sends it
/// by itself; with automatic upload [off], a recording on the phone waits for the user's Sync.
String walWaitingLabel(Iterable<Wal> wals, AppLocalizations l, AutoUploadOff? off) {
  if (wals.isNotEmpty && wals.every(parkedOnPhone)) return l.syncCardPausedOnPhone;
  return off != null && wals.any(walWaitsForManualSync) ? l.syncStatusAutoUploadOff : l.syncStatusWaiting;
}

bool parkedOnPhone(Wal wal) =>
    wal.storage == WalStorage.disk &&
    wal.status == WalStatus.miss &&
    SyncUploadGate.instance.isParkedFile(wal.filePath);

bool canCheckPark(Wal wal) =>
    parkedOnPhone(wal) &&
    (wal.recordingSessionId?.trim().isNotEmpty ?? false) &&
    SyncUploadGate.instance.mayRecheckFile(wal.filePath);

bool canRetryDailyUpload(Wal wal) =>
    walWaitsForManualSync(wal) &&
    !SharedPreferencesUtil().useCustomStt &&
    !wal.holdForUser &&
    !wal.onDeviceOnly &&
    SyncUploadGate.instance.canRetry503(wal.filePath);

/// Why automatic upload is off and what sends the recordings, in one line.
String autoUploadOffLine(AutoUploadOff off, AppLocalizations l) => switch (off) {
      AutoUploadOff.customStt => l.autoUploadOffCustomStt,
      AutoUploadOff.autoSyncOff => l.autoUploadOffAutoSync,
    };

/// That line under the Offline Sync card, only while a recording on the phone waits for a manual
/// Sync. [off] is `autoUploadOffShown`: the line names the Sync action, so it goes while one runs.
class AutoUploadOffLine extends StatelessWidget {
  const AutoUploadOffLine({super.key, required this.wals, required this.off});

  final Iterable<Wal> wals;
  final AutoUploadOff? off;

  @override
  Widget build(BuildContext context) {
    final off = this.off;
    if (off == null || !wals.any(walWaitsForManualSync)) return const SizedBox.shrink();
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.sm, OmiSpacing.xxs, 0),
      child: Text(
        autoUploadOffLine(off, context.l10n),
        key: const Key('offline_sync_auto_upload_off'),
        style: OmiType.subhead.copyWith(color: OmiColors.textSecondary),
      ),
    );
  }
}

/// Recordings still on their way to becoming conversations, as Home's pending
/// row and the On the Way page read them from [SyncProvider].
///
/// Terminal recordings (retries exhausted, refused by the server) belong to the
/// Offline Sync page and never hold the row up on their own. Local-only
/// recordings (`onDeviceOnly`, on-device STT) never join a cloud drain, so they
/// would hold a row that can never clear.
abstract final class SyncPendingWork {
  /// Allocation-free on purpose: every SyncProvider notify rebuilds the row.
  static bool hasUploadedJobs(SyncProvider p) => p.derivedWals.pendingWork.any((w) => w.status == WalStatus.uploaded);

  static bool hasServerJobs(SyncProvider p) => hasUploadedJobs(p) || p.syncState.isProcessing;

  static bool shouldShow(SyncProvider p) => hasServerJobs(p) || p.derivedWals.pendingWork.isNotEmpty;

  /// Ids of device recordings whose phone copy already moved on: lagging
  /// bookkeeping, not audio still on the device.
  static Set<String> hiddenDeviceTwinIds(List<Wal> wals) => wals
      .where((w) => !walIsOnDevice(w) && (w.status == WalStatus.uploaded || w.status == WalStatus.synced))
      .map((w) => w.id)
      .toSet();

  /// Recordings uploaded and being transcribed on the server.
  static List<Wal> uploaded(SyncProvider p) =>
      p.derivedWals.pendingWork.where((w) => w.status == WalStatus.uploaded).toList(growable: false);

  /// Recordings still on the device or the phone, waiting for or in a sync.
  static List<Wal> syncing(SyncProvider p) =>
      p.derivedWals.pendingWork.where((w) => w.status == WalStatus.miss).toList(growable: false);

  /// The rows [syncing] lists, from any ordering of the inventory: the device
  /// card reads the unsorted index and must show exactly what On the Way shows.
  static List<Wal> syncingOf(List<Wal> wals) => pendingSyncRows(wals);

  static bool needsAttention(WalSyncDisplayState s) => isAttentionSyncState(s);

  /// Recordings the server refused or that ran out of retries; the Offline Sync page owns them.
  static List<Wal> attention(SyncProvider p) => p.attentionWals;

  static bool isLargeBacklog(SyncProvider p) => p.derivedWals.pendingSeconds >= largeSyncBacklogSeconds;

  /// Where the pending work is right now, in one short line.
  static String stageLabel(SyncProvider p, AppLocalizations l) => stageLabelFor(
        p.syncState,
        l,
        rateLimited: p.isRateLimited,
        rateLimitReason: p.isRateLimited ? p.rateLimitReason : null,
        serverJobs: hasServerJobs(p),
      );

  /// [stageLabel] from its inputs, for a caller that already holds a memoized
  /// inventory snapshot and must not rescan the WAL list on every notify.
  static String stageLabelFor(
    SyncState s,
    AppLocalizations l, {
    required bool rateLimited,
    required RateLimitReason? rateLimitReason,
    required bool serverJobs,
  }) {
    final active = s.isSyncing && !s.isFetchingConversations;
    // Device downloads run through an upload cooldown (pulling audio uses no upload quota), so a
    // download in progress is reported as itself, not as the cooldown.
    if (active && s.phase == SyncPhase.downloadingFromDevice) return l.syncCardDownloadingTitle;
    // An edge throttle clears by itself and needs nothing from the user, so it is not named (David, 11-02).
    if (rateLimited && rateLimitReason != RateLimitReason.edgeThrottle) return syncCooldownTitle(rateLimitReason, l);
    if (active) {
      switch (s.phase) {
        case SyncPhase.downloadingFromDevice:
          return l.syncCardDownloadingTitle;
        case SyncPhase.waitingForInternet:
          return l.syncCardWaitingInternet;
        case SyncPhase.uploadingToCloud:
          return l.syncCardUploadingTitle;
        case SyncPhase.idle:
        case SyncPhase.processingOnServer:
          break;
      }
    }
    if (serverJobs) return l.transcribing;
    return l.syncStatusWaiting;
  }
}

/// Both device entry points use the current link's storage check.
Future<void> openDeviceOfflineSync(
  BuildContext context,
  DeviceProvider device, {
  bool? multiFileSync,
}) async {
  while (true) {
    if (!context.mounted) return;
    if (!OmiPanes.isVisible(context)) return;
    if (device.connectedDevice == null) {
      OmiFeedback.info(context, context.l10n.connectDeviceForOfflineSync);
      return;
    }
    final l = context.l10n;
    switch (device.offlineStorageCapability) {
      case OfflineStorageCapability.supported:
        final multi = multiFileSync ?? device.supportsMultiFileSync;
        routeToPage(context, multi ? const AutoSyncPage() : const SyncPage());
        return;
      case OfflineStorageCapability.unsupported:
        await showOmiAlert(context, title: l.v2Undetected, message: l.v2UndetectedMessage);
        return;
      case OfflineStorageCapability.unverified:
        final retry =
            await showOmiConfirm(context, title: l.activityAttentionStorageUnknownTitle, confirmLabel: l.retry);
        if (!retry || !context.mounted) return;
        await device.refreshOfflineStorageCapability();
    }
  }
}

/// Opens Offline Sync from Pending or Activity.
///
/// [phoneLocal] bypasses that gate for the Activity page's capture rows: a
/// phone-local problem (full phone disk, stalled phone upload) must reach the
/// page even when unrelated device recordings wait on a disconnected wearable.
/// The page still renders device rows read-only without the wearable, which is
/// exactly what a phone problem needs.
void openOfflineSyncDetails(BuildContext context, SyncProvider p, {bool? multiFileSync, bool phoneLocal = false}) {
  final hidden = SyncPendingWork.hiddenDeviceTwinIds(p.allWals);
  final hasDeviceWork = p.allWals.any((w) => w.status == WalStatus.miss && walIsOnDevice(w) && !hidden.contains(w.id));
  final multi = multiFileSync ?? SharedPreferencesUtil().deviceSupportsMultiFileSync;
  if (!phoneLocal && hasDeviceWork) {
    unawaited(openDeviceOfflineSync(context, context.read<DeviceProvider>(), multiFileSync: multi));
    return;
  }
  routeToPage(context, multi ? const AutoSyncPage() : const SyncPage());
}
