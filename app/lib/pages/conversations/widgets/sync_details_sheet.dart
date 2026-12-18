import 'dart:async';

import 'package:flutter/material.dart';
import 'package:provider/provider.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/services/wals/wal_syncs.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/audio/wav_bytes.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// Opens [SyncDetailsSheet]. [onHowSyncingWorks] opens the explainer that used
/// to sit behind the app bar's info button.
Future<void> showSyncDetailsSheet(BuildContext context, {required VoidCallback onHowSyncingWorks}) {
  final sync = context.read<SyncProvider>();
  final device = context.read<DeviceProvider>();
  return showOmiSheet<void>(
    context: context,
    title: context.l10n.syncDetailsTitle,
    padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xxs, OmiSpacing.xl, OmiSpacing.xl),
    // The page's providers, not a lookup from the sheet's own route.
    builder: (sheetContext) => ListenableBuilder(
      listenable: Listenable.merge([sync, device]),
      builder: (_, __) => SyncDetailsSheet(sync: sync, device: device, onHowSyncingWorks: onHowSyncingWorks),
    ),
  );
}

/// Where unsynced audio is right now. The copy button includes diagnostics
/// for support: transfer speed, file counts, and the firmware version.
class SyncDetailsSheet extends StatefulWidget {
  const SyncDetailsSheet({super.key, required this.sync, required this.device, required this.onHowSyncingWorks});

  final SyncProvider sync;
  final DeviceProvider device;
  final VoidCallback onHowSyncingWorks;

  @override
  State<SyncDetailsSheet> createState() => _SyncDetailsSheetState();
}

class _SyncDetailsSheetState extends State<SyncDetailsSheet> with WidgetsBindingObserver {
  Timer? _freshness;
  // Progress, device updates and the 15 s tick reuse the count while uploads, holds and account are unchanged.
  late final _stalledRecordings = stalledRecordingCount(() => widget.sync.displaySortedWals);

  // The newest-first attention view changes identity when membership or recording boundaries change.
  (List<Wal>, String)? _attentionKey;
  int _attentionCount = 0;

  int _attentionRecordings(List<Wal> attention, String uid) {
    final key = (attention, uid);
    if (_attentionKey == key) return _attentionCount;
    _attentionKey = key;
    final files = attention.where((w) {
      final owner = w.ownerUid;
      if (owner != null && owner != 'legacy' && owner != uid) return false;
      if (w.holdForUser || w.serverHeld || w.allowanceHeldByServer) return false;
      return !w.onDeviceOnly && !w.playbackCopy && !walIsConversationCopy(w);
    }).toList();
    return _attentionCount = files.isEmpty ? 0 : groupRecordingBlocks(files).length;
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _syncFreshness();
  }

  /// The 15 s freshness tick runs only while the app is in front; returning refreshes once.
  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final wasRunning = _freshness != null;
    _syncFreshness();
    if (!wasRunning && _freshness != null && mounted) setState(() {});
  }

  void _syncFreshness() {
    if ((WidgetsBinding.instance.lifecycleState ?? AppLifecycleState.resumed) != AppLifecycleState.resumed) {
      _freshness?.cancel();
      _freshness = null;
      return;
    }
    _freshness ??= Timer.periodic(const Duration(seconds: 15), (_) => setState(() {}));
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _freshness?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final sync = widget.sync;
    final device = widget.device;
    final l = context.l10n;
    final amounts = SyncPipelineAmounts.fromPending(sync.derivedWals.pendingWork);
    // Cloud copies being checked plus phone-only copies linked to a saved conversation.
    final backupSeconds = amounts.checkingSeconds + sync.derivedWals.phoneBackupSeconds;
    final state = sync.syncState;
    final uploadedFiles = uploadsAwaitingResults(sync.uploadedWals);
    final views = sync.derivedWals;
    final uid = SharedPreferencesUtil().uid;
    final stalledCount = _stalledRecordings.of(views, (uid: uid, heldRevision: views.heldRevision));
    final attentionCount = _attentionRecordings(views.attention, uid);
    String dur(int seconds) => OmiDuration.compact(seconds, l);

    final firmware = WalSyncs.resolveDiscoveryFirmware(
      device.currentFirmwareVersion,
      SharedPreferencesUtil().btDevice.firmwareRevision,
    );
    final isRing = WalSyncs.isRingBufferFirmware(firmware);
    final speed = isRing && sync.isRingDownloading
        ? sync.ringDownloadSpeedKBps
        : state.isSyncing && state.phase == SyncPhase.downloadingFromDevice
            ? state.speedKBps
            : null;
    final backlog = isRing
        ? (device.isConnected ? sync.freshRingBacklog : null)
        : (seconds: amounts.onDeviceSeconds, bytes: amounts.onDeviceBytes);
    final String onDevice;
    if (backlog == null) {
      onDevice = l.unknown;
    } else if (backlog.bytes > 0) {
      onDevice = '${dur(backlog.seconds)} · ${WavBytesUtil.formatBytes(backlog.bytes, decimals: 1)}';
    } else {
      onDevice = dur(backlog.seconds);
    }

    // The user's pipeline only: pendant, upload, transcription, plus untranscribed phone-only audio.
    // Backup copies of saved conversations are internal custody (ruling David 2026-12-14): they
    // are never shown as waiting, only exported for support. A server or account error is named
    // as one instead of reading as audio waiting to upload.
    final stalledLine =
        stalledCount > 0 ? (l.deviceUploadsWaitingOnServer, l.captureRecordingsCount(stalledCount)) : null;
    final attentionLine =
        attentionCount > 0 ? (l.activityNeedsAttention, l.captureRecordingsCount(attentionCount)) : null;
    final rightNow = <(String, String)>[
      (l.syncDetailsYourOmi, device.isConnected ? l.connected : l.disconnected),
      (l.storageOnYourOmi, onDevice),
      (
        sync.uploadsFailing && amounts.waitingOnPhoneSeconds > 0
            ? l.syncDetailsCouldNotUpload
            : l.syncDetailsWaitingToUpload,
        dur(amounts.waitingOnPhoneSeconds)
      ),
      // Audio held for the monthly allowance waits; it is named apart, never as transcribing.
      (l.syncDetailsTranscribing, dur(amounts.transcribingSeconds)),
      if (amounts.allowanceHeldCount > 0) (l.heldAudioWaitingStatus, dur(amounts.allowanceHeldSeconds)),
      // Uploads past their confirmation window are out of every amount above; count them apart, as
      // the list's rows do. The file count stays in the support lines below.
      if (stalledLine != null) stalledLine,
      if (attentionLine != null) attentionLine,
      if (sync.hasPhoneOnlyPending)
        (l.syncDetailsOnDeviceOnly, sync.phoneOnlyPendingSeconds > 0 ? dur(sync.phoneOnlyPendingSeconds) : l.unknown),
    ];
    final forSupport = <(String, String)>[
      if (backupSeconds > 0) (l.syncDetailsBeingChecked, dur(backupSeconds)),
      if (speed != null && speed > 0) (l.syncDetailsTransferSpeed, '${speed.toStringAsFixed(speed < 10 ? 1 : 0)} KB/s'),
      // Older history lives in wal_index.sqlite (SCA-6336); it still counts.
      (l.syncDetailsAudioFiles, '${sync.allWals.length + (sync.syncedHistory?.summary?.rows ?? 0)}'),
      if (uploadedFiles > 0) (l.syncDetailsUploadedFilesAwaitingResults, '$uploadedFiles'),
      (l.firmware, device.currentFirmwareVersion),
    ];

    return SingleChildScrollView(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          OmiSettingsGroup(
            header: l.syncDetailsRightNow,
            children: [
              for (final (k, v) in rightNow)
                // Stack recording counts so both the label and the count fit at large text sizes.
                (k, v) == stalledLine || (k, v) == attentionLine
                    ? OmiSettingsRow(title: k, subtitle: v, showChevron: false)
                    : OmiSettingsRow(title: k, value: v, showChevron: false),
            ],
          ),
          const SizedBox(height: OmiSpacing.xl),
          OmiButton(
            label: l.syncDetailsCopy,
            expand: true,
            maxLines: null,
            onPressed: () => OmiClipboard.copy(
              context,
              [...rightNow, ...forSupport].map((e) => '${e.$1}: ${e.$2}').join('\n'),
            ),
          ),
          const SizedBox(height: OmiSpacing.sm),
          OmiButton.secondary(
            label: l.howSyncingWorks,
            expand: true,
            maxLines: null,
            onPressed: widget.onHowSyncingWorks,
          ),
        ],
      ),
    );
  }
}
