import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import 'package:clock/clock.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:omi/utils/audio_player_utils.dart' show RecordingShareSelection;
import 'package:omi/utils/l10n_extensions.dart';
import 'package:provider/provider.dart';

import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/offline_recordings.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/pages/on_device/on_device_queue_banner.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart'
    show AutoUploadOffLine, canCheckPark, canRetryDailyUpload, parkedOnPhone, walAttentionLabel, walWaitingLabel;
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/pages/conversations/widgets/synced_history_footer.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/device_capture_clock.dart';
import 'package:omi/services/wals/wal_derived_views.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'widgets/sync_error_card.dart';
import 'widgets/offline_sync_storage_sheet.dart';
import 'local_storage_page.dart';
import 'private_cloud_sync_page.dart';
import 'synced_conversations_page.dart';
import 'wal_item_detail/wal_item_detail_page.dart';
import 'widgets/too_old_recording_help.dart';
import 'package:omi/pages/conversations/widgets/status_action_pill.dart';
import 'package:omi/pages/conversations/wal_delete_confirmation.dart';
import 'package:omi/pages/conversations/wal_server_delete_copy.dart';
import 'package:omi/pages/conversations/widgets/storage_clear_flow.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';

Widget _buildFaIcon(FaIconData icon, {double size = 18, Color? color}) {
  color ??= OmiColors.textTertiary;
  return Padding(
    padding: const EdgeInsets.only(left: 2, top: 1),
    child: FaIcon(icon, size: size, color: color),
  );
}

/// Keep failure feedback inside the open sheet. A page SnackBar is covered by the modal.
class _ShareRecordingRow extends StatefulWidget {
  const _ShareRecordingRow({required this.canShare, required this.onShare});

  final bool Function() canShare;
  final Future<void> Function() onShare;

  @override
  State<_ShareRecordingRow> createState() => _ShareRecordingRowState();
}

class _ShareRecordingRowState extends State<_ShareRecordingRow> {
  bool _sharing = false;
  bool _failed = false;

  Future<void> _share() async {
    if (_sharing) return;
    if (!widget.canShare()) {
      setState(() => _failed = true);
      return;
    }
    setState(() {
      _sharing = true;
      _failed = false;
    });
    var failed = false;
    try {
      await widget.onShare();
    } catch (e) {
      Logger.error('Sync: failed to share recording audio: ${e.runtimeType}');
      failed = true;
    }
    if (!mounted) return;
    setState(() {
      _sharing = false;
      _failed = failed;
    });
  }

  @override
  Widget build(BuildContext context) => Semantics(
        liveRegion: _failed,
        child: OmiSettingsRow(
          leading: _sharing ? const OmiSpinner(size: OmiSpinnerSize.small) : const Icon(Icons.ios_share_rounded),
          title: context.l10n.shareRecording,
          subtitle: _failed ? context.l10n.wrappedFailedToShare : null,
          showChevron: false,
          onTap: _sharing ? null : _share,
        ),
      );
}

class WalListItem extends StatelessWidget {
  final Wal wal;
  final DateTime? recordingStart;
  final bool showNoDate;
  final int? fileOffset;

  final OfflineRecording? recording;
  const WalListItem(
      {super.key,
      required this.wal,
      required this.recordingStart,
      this.showNoDate = true,
      this.recording,
      this.fileOffset});

  List<Wal> get _members => recording?.members ?? [wal];

  Future<void> _confirmDelete(BuildContext context, SyncProvider sync) async {
    final l = context.l10n;
    final members = _members;
    final feedback = Scaffold.maybeOf(context)?.context ?? context;
    final firmware = walIsOnDevice(wal) ? context.read<DeviceProvider?>()?.currentFirmwareVersion : null;
    final copy = walDeleteConfirmation(l, members, notUploadedMessage: l.thisCannotBeUndone);
    final selection = members.map(RecordingDeleteTarget.new).toList();
    final confirmed = await showOmiConfirm(
      context,
      title: copy.title,
      message: members.length == 1 ? copy.message : '${l.syncDeleteWholeRecording(members.length)}\n\n${copy.message}',
      confirmLabel: l.delete,
      destructive: true,
    );
    if (!confirmed || !context.mounted) return;
    final result = await sync.deleteRecordingFiles(selection, firmwareVersion: firmware);
    if (!feedback.mounted) return;
    for (final answer in result.answers) {
      showWalServerDeleteNotice(feedback, answer, l);
    }
    if (!result.complete) OmiFeedback.error(feedback, l.failedToDeleteSomeItems);
  }

  void _open(BuildContext context, SyncProvider sync, String title) {
    final members = _members;
    if (members.length == 1) {
      routeToPage(context, WalItemDetailPage(wal: wal));
      return;
    }
    final start = members.last.timerStart;
    final selected = members.reversed.toList(growable: false);
    final selection = RecordingShareSelection(selected);
    final ids = members.map((w) => w.id).toSet();
    final held = context.read<HeldOnPhone?>();
    showOmiSheet<void>(
      context: context,
      title: title,
      builder: (sheetContext) => MultiProvider(
        providers: [
          ChangeNotifierProvider<SyncProvider>.value(value: sync),
          if (held != null) ChangeNotifierProvider<HeldOnPhone>.value(value: held),
        ],
        child: Selector<SyncProvider, (List<Wal>, int)>(
          selector: (_, provider) => (provider.allWals, provider.allWals.length),
          shouldRebuild: (previous, next) => previous != next,
          builder: (_, __, ___) {
            List<Wal> currentMembers() {
              final live = Set<Wal>.identity()..addAll(sync.derivedWals.rowsForIds(ids));
              // Older history rows are not in the provider's views: keep them while their page is loaded.
              final history = sync.syncedHistory;
              return selected.where((w) => live.contains(w) || history?.holds(w) == true).toList();
            }

            bool canShareAll(List<Wal> rows) =>
                selection.isCurrent &&
                rows.length == selected.length &&
                rows.every((w) => w.storage != WalStorage.sdcard && sync.canPlayOrShareWal(w));

            final current = currentMembers();
            if (current.isEmpty) return const SizedBox.shrink();
            return ConstrainedBox(
              constraints: BoxConstraints(maxHeight: MediaQuery.sizeOf(sheetContext).height * 0.7),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (canShareAll(current))
                    _ShareRecordingRow(
                      // Rows can change in place while the sheet is open.
                      canShare: () => canShareAll(currentMembers()),
                      onShare: () => sync.shareRecordingAsWav(selected, requireAllParts: true),
                    ),
                  Flexible(
                    child: ListView.builder(
                      itemCount: current.length,
                      itemBuilder: (_, i) => WalListItem(
                        key: ObjectKey(current[i]),
                        wal: current[i],
                        fileOffset: current[i].timerStart - start,
                        recordingStart: recordingDisplayDate(current[i].timerStart),
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        ),
      ),
    );
  }

  double _calcProgress(Wal wal) {
    if (!wal.isSyncing || wal.syncStartedAt == null) return 0.0;
    if (wal.storageTotalBytes <= 0) return 0.0;
    return (wal.storageOffset / wal.storageTotalBytes).clamp(0.0, 1.0);
  }

  String? _sourceLabel(BuildContext context) {
    if (wal.storage == WalStorage.sdcard) return context.l10n.sdCard;
    if (wal.originalStorage == WalStorage.sdcard) return context.l10n.fromSd;
    if (wal.storage == WalStorage.flashPage || wal.originalStorage == WalStorage.flashPage) {
      return context.l10n.limitless;
    }
    return null;
  }

  (Color, String) _rowStatus(BuildContext context, bool hasError, AutoUploadOff? uploadOff) {
    final l = context.l10n;
    var wal = this.wal;
    // Kept for the owner's own upload: no automatic retry runs, so it never reads as retrying.
    final held = heldRowLabel(_members, context.watch<HeldOnPhone?>(), l, failed: hasError);
    if (held != null) {
      if (held.label != null) return (OmiColors.textTertiary, held.label!);
      wal = held.automatic.first;
    }
    // Listed as synced, but the server produced no conversation from it.
    if (wal.serverHeld) return (OmiColors.textTertiary, l.transcriptionUnavailable);
    // Held for the monthly allowance, as the server last said: it waits in any month.
    if (wal.status == WalStatus.uploaded && wal.allowanceHeldByServer) {
      return (OmiColors.textSecondary, l.heldAudioWaitingStatus);
    }
    if (wal.status == WalStatus.uploaded && !wal.countsAsPendingWork()) {
      return (
        OmiColors.textSecondary,
        walsAwaitServerConfirmation(_members) ? l.deviceUploadsWaitingOnServer : l.syncSectionUploaded
      );
    }
    if (wal.processing.isPhonePending) return (OmiColors.textTertiary, l.storageOnThisPhone);
    final state = wal.syncDisplayState;
    if (state == WalSyncDisplayState.syncing) {
      return (OmiColors.textSecondary, l.syncStatusBackingUp);
    }
    // A stored refusal token outranks the generic failed-sync banner: the row
    // says which refusal it was even when this WAL is the last failed sync.
    if (hasError && state != WalSyncDisplayState.uploadRejected) return (OmiColors.danger, l.failedStatus);
    switch (state) {
      case WalSyncDisplayState.synced:
        return (OmiColors.textTertiary, l.statusProcessed);
      case WalSyncDisplayState.uploaded:
        return (OmiColors.textSecondary, l.syncSectionUploaded);
      case WalSyncDisplayState.retrying:
        if (_members.every(parkedOnPhone)) return (OmiColors.textTertiary, l.syncCardPausedOnPhone);
        // No retry starts by itself while automatic upload is off.
        if (uploadOff != null && walWaitsForManualSync(wal)) return (OmiColors.textTertiary, l.syncStatusAutoUploadOff);
        return (OmiColors.textSecondary, l.syncStatusRetrying);
      case WalSyncDisplayState.failed:
        return (OmiColors.danger, l.syncStatusFailed);
      case WalSyncDisplayState.corrupted:
        return (OmiColors.danger, l.syncStatusFileUnavailable);
      case WalSyncDisplayState.outsideRecoveryWindow:
        return (OmiColors.danger, l.syncStatusTooOld);
      case WalSyncDisplayState.unsupportedAudio:
        return (OmiColors.danger, l.syncStatusUnsupportedAudio);
      case WalSyncDisplayState.uploadRejected:
        // Which refusal it was, in On the Way's words.
        return (OmiColors.textTertiary, walAttentionLabel(state, l, rejectionReason: wal.uploadRejectionReason));
      case WalSyncDisplayState.waiting:
        // A backup copy of a saved conversation is kept on the phone; it is not waiting its turn.
        if (walIsConversationCopy(wal)) return (OmiColors.textTertiary, l.storageOnThisPhone);
        // Nothing moves audio off the device by itself either: it says where it is, as the
        // multi-file page does.
        if (uploadOff != null && walIsOnDevice(wal)) return (OmiColors.textTertiary, l.syncStatusOnDevice);
        return (OmiColors.textTertiary, walWaitingLabel(_members, l, uploadOff));
      case WalSyncDisplayState.syncing:
        return (OmiColors.textTertiary, l.syncStatusWaiting);
    }
  }

  Widget _trailing(BuildContext context, SyncProvider syncProvider, bool hasError, {required bool showBar}) {
    final state = wal.syncDisplayState;
    if (state == WalSyncDisplayState.syncing) {
      // The row's progress bar is the indicator when it shows; a spinner beside it repeats it.
      return showBar ? const SizedBox.shrink() : const OmiSpinner(size: OmiSpinnerSize.small);
    }
    // Refusals recover through the daily policy, including stale error banners.
    // An explicit removal remains available in the full inventory.
    final uploadRefusal = state == WalSyncDisplayState.uploadRejected;
    if (!wal.onDeviceOnly &&
        !uploadRefusal &&
        (_members.any(canRetryDailyUpload) ||
            (!parkedOnPhone(wal) && (hasError || walRetryCanHelp(wal) || state == WalSyncDisplayState.retrying)))) {
      return OmiButton.secondary(
        label: context.l10n.tryAgain,
        size: OmiButtonSize.compact,
        onPressed: () => _members.length == 1 ? syncProvider.syncWal(wal) : syncProvider.retryRecordingFiles(_members),
      );
    }
    // No upload can resolve these, so offer removal rather than a chevron that
    // leads to a detail page with nothing actionable on it. A refusal is not
    // offered here: the swipe still removes it, after confirmation.
    if (state == WalSyncDisplayState.corrupted ||
        state == WalSyncDisplayState.outsideRecoveryWindow ||
        state == WalSyncDisplayState.unsupportedAudio) {
      return OmiButton.destructive(
        label: context.l10n.delete,
        size: OmiButtonSize.compact,
        onPressed: () => _confirmDelete(context, syncProvider),
      );
    }
    return FaIcon(FontAwesomeIcons.chevronRight, color: OmiColors.textTertiary, size: 12);
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<SyncProvider>(
      builder: (context, syncProvider, child) {
        final failed = syncProvider.failedWal;
        final hasError = failed != null && _members.any((w) => w.id == failed.id && w.storage == failed.storage);
        final displayState = wal.syncDisplayState;
        final (statusColor, statusLabel) =
            _rowStatus(context, hasError, autoUploadOffShown(syncing: syncProvider.syncState.isSyncing));
        final start = recordingStart;
        final time = start == null ? null : OmiDateFormat.of(context).time(start);
        final duration = OmiDuration.compact(recording?.seconds ?? wal.seconds, context.l10n);
        final source = _sourceLabel(context);
        final title = [
          if (fileOffset != null)
            OmiDuration.offset(fileOffset!)
          else if (time != null)
            time
          else if (showNoDate)
            context.l10n.onTheWayNoDate,
          duration,
          if (source != null) source,
        ].join(' · ');
        final showBar = _members.length == 1 &&
            displayState == WalSyncDisplayState.syncing &&
            wal.status != WalStatus.synced &&
            wal.syncStartedAt != null &&
            wal.storage != WalStorage.flashPage;

        return Container(
          clipBehavior: Clip.antiAlias,
          decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
          child: Dismissible(
            key: _members.length == 1 ? Key(wal.id) : ValueKey('${wal.id}#${wal.storage.name}'),
            direction: wal.isSyncing ? DismissDirection.none : DismissDirection.endToStart,
            confirmDismiss: (_) async {
              await _confirmDelete(context, syncProvider);
              // Provider refresh removes only files actually deleted. A partial
              // failure must never dismiss the remaining files optimistically.
              return false;
            },
            background: Container(
              alignment: Alignment.centerRight,
              padding: const EdgeInsets.only(right: 20.0),
              color: OmiColors.danger,
              child: const Icon(Icons.delete, color: Colors.white),
            ),
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => _open(context, syncProvider, title),
              child: Padding(
                padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                title,
                                style:
                                    TextStyle(color: OmiColors.textPrimary, fontSize: 15, fontWeight: FontWeight.w500),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                              ),
                              const SizedBox(height: 3),
                              // Wraps in full: at the largest text size two lines cut off the status.
                              Text(statusLabel, style: TextStyle(color: statusColor, fontSize: 12)),
                            ],
                          ),
                        ),
                        const SizedBox(width: 10),
                        if (displayState != WalSyncDisplayState.outsideRecoveryWindow)
                          _trailing(context, syncProvider, hasError, showBar: showBar),
                      ],
                    ),
                    if (displayState == WalSyncDisplayState.outsideRecoveryWindow) ...[
                      const SizedBox(height: 8),
                      TooOldRecordingHelp(
                          onDownload: () async {
                            try {
                              await syncProvider.shareRecordingAsWav(_members);
                            } catch (e) {
                              Logger.error('Sync: failed to share too-old recording audio: $e');
                              if (context.mounted) OmiFeedback.error(context, context.l10n.audioPlaybackFailed);
                            }
                          },
                          onDelete: () => _confirmDelete(context, syncProvider)),
                    ],
                    if (showBar) ...[
                      const SizedBox(height: 12),
                      Row(
                        children: [
                          Expanded(
                            child: ClipRRect(
                              borderRadius: BorderRadius.circular(2),
                              child: LinearProgressIndicator(
                                value: _calcProgress(wal),
                                backgroundColor: OmiColors.border,
                                color: OmiColors.accent,
                                minHeight: 3,
                              ),
                            ),
                          ),
                          if (wal.syncSpeedKBps != null && wal.syncSpeedKBps! > 0) ...[
                            const SizedBox(width: 12),
                            Text(
                              '${wal.syncSpeedKBps!.toStringAsFixed(1)} KB/s',
                              style: TextStyle(color: OmiColors.textTertiary, fontSize: 11),
                            ),
                          ],
                        ],
                      ),
                      if (wal.syncEtaSeconds != null && wal.syncEtaSeconds! > 0) ...[
                        const SizedBox(height: 4),
                        Text(
                          context.l10n.etaLabel(OmiDuration.compact(wal.syncEtaSeconds!, context.l10n)),
                          style: TextStyle(color: OmiColors.textTertiary, fontSize: 11),
                        ),
                      ],
                    ],
                  ],
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}

enum _UploadedHeading { uploaded, waiting, held }

class SyncPage extends StatefulWidget {
  const SyncPage({super.key});

  @override
  State<SyncPage> createState() => _SyncPageState();
}

// Hidden chips count recording boundaries without building member lists or sections.
// Keep the same stream key, clock and gap rules as groupOfflineRecordings.
class _RecordingTab {
  final cache = OfflineRecordingCache();
  List<Wal>? _source;
  int count = 0;
  int phoneCount = 0;

  void update(List<Wal> source, int now, {required bool visible, bool pending = false}) {
    if (visible) {
      cache.update(source, nowSeconds: now);
      count = pending ? cache.pendingCount : cache.rows.length;
      phoneCount = cache.section(RecordingSection.phone).length;
    } else if (!identical(_source, source)) {
      count = phoneCount = 0;
      final last = <Object, int>{};
      for (final w in source) {
        if (pending && walIsConversationCopy(w)) continue;
        final start = w.timerStart;
        if (deviceCaptureTimePlausible(start, now)) {
          final key = walRecordingKey(w);
          final newer = last[key];
          last[key] = start;
          if (newer != null &&
              newer >= start &&
              newer - start - (w.seconds > 0 ? w.seconds : 0) <= recordingBlockGapSeconds) {
            continue;
          }
        }
        count++;
        if (pending && !walIsOnDevice(w) && w.status != WalStatus.uploaded) phoneCount++;
      }
    }
    _source = source;
  }
}

class _SyncPageState extends State<SyncPage> {
  final SyncRunTracker _runTracker = SyncRunTracker();
  PendingAudio? _audio;
  Object? _stepKey;
  SyncStepProgress? _step;
  final _pending = _RecordingTab();
  // Recomputed only when the uploaded rows or the stalled snapshot change, not on progress.
  final _uploadedHeading = StalledSnapshotMemo<_UploadedHeading, List<OfflineRecording>>((stalled, list) {
    // Held for the monthly allowance reads "Waiting to process" on its row, ahead of any other label.
    if (list.every(offlineRecordingAllowanceHeld)) return _UploadedHeading.held;
    final allWaiting = stalled.isNotEmpty &&
        list.every((row) => !offlineRecordingAllowanceHeld(row) && offlineRecordingAwaitsServer(row));
    return allWaiting ? _UploadedHeading.waiting : _UploadedHeading.uploaded;
  });
  final _synced = _RecordingTab();
  final _failed = _RecordingTab();
  // Held recordings: confirmed on this phone, read only, before the page says so.
  final _held = HeldOnPhone();
  void _heldChanged() {
    if (mounted) setState(() {});
  }

  @override
  void initState() {
    super.initState();
    _held.addListener(_heldChanged);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      context.read<SyncProvider>().refreshWals();
    });
  }

  @override
  void dispose() {
    _held.dispose();
    super.dispose();
  }

  Widget _buildSettingsItem({required FaIconData icon, required String title, String? status, VoidCallback? onTap}) {
    if (MediaQuery.textScalerOf(context).scale(1) >= 1.6) {
      return OmiSettingsRow(
        leading: FaIcon(icon, color: OmiColors.textTertiary, size: 18),
        title: title,
        value: status,
        onTap: onTap,
      );
    }
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
        child: Row(
          children: [
            FaIcon(icon, color: OmiColors.textTertiary, size: 18),
            const SizedBox(width: 14),
            Expanded(
              child: Text(
                title,
                style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, fontWeight: FontWeight.w400),
              ),
            ),
            if (status != null) Text(status, style: TextStyle(color: OmiColors.textTertiary, fontSize: 14)),
            const SizedBox(width: 10),
            FaIcon(FontAwesomeIcons.chevronRight, color: OmiColors.textTertiary, size: 12),
          ],
        ),
      ),
    );
  }

  Widget _buildConversationsCreatedCard(SyncProvider syncProvider) {
    if (!syncProvider.syncCompleted || syncProvider.syncedConversationsPointers.isEmpty) {
      return const SizedBox.shrink();
    }

    return Padding(
      padding: const EdgeInsets.only(bottom: 16),
      child: Container(
        decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(20)),
        child: GestureDetector(
          onTap: () => routeToPage(context, const SyncedConversationsPage()),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
            child: Row(
              children: [
                SizedBox(
                    width: 24, height: 24, child: _buildFaIcon(FontAwesomeIcons.circleCheck, color: OmiColors.success)),
                const SizedBox(width: 16),
                Expanded(
                  child: Text(
                    context.l10n.conversationsCreated(syncProvider.syncedConversationsPointers.length),
                    style: TextStyle(color: OmiColors.textPrimary, fontSize: 16, fontWeight: FontWeight.w500),
                  ),
                ),
                Icon(Icons.chevron_right, color: OmiColors.border, size: 20),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildSettingsCard() {
    return Container(
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(20)),
      child: Column(
        children: [
          Builder(
            builder: (context) {
              return _buildSettingsItem(
                icon: FontAwesomeIcons.mobile,
                title: context.l10n.storeAudioOnPhone,
                status: keepAudioOnPhoneValue(context.l10n),
                onTap: () {
                  routeToPage(context, const LocalStoragePage()).then((_) => setState(() {}));
                },
              );
            },
          ),
          Divider(height: 1, color: OmiColors.border, indent: 52),
          Builder(
            builder: (context) {
              return _buildSettingsItem(
                icon: FontAwesomeIcons.cloud,
                title: context.l10n.storeAudioOnCloud,
                status: cloudStorageStatus(context),
                onTap: () {
                  routeToPage(context, const PrivateCloudSyncPage());
                },
              );
            },
          ),
        ],
      ),
    );
  }

  void _showCancelSyncDialog(BuildContext context, SyncProvider provider) async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.cancelSync,
      message: context.l10n.cancelSyncMessage,
      confirmLabel: context.l10n.cancelSync,
      destructive: true,
    );
    if (confirmed && context.mounted) {
      provider.cancelSync();
      OmiFeedback.info(context, context.l10n.syncCancelled);
    }
  }

  void _showManageStorageSheet(BuildContext context, SyncProvider provider) {
    final amounts = provider.storageAmounts;
    final deviceProvider = context.read<DeviceProvider>();
    Future<void> clear(BuildContext sheetContext, StorageClearScope scope) async {
      // The flow confirms, then reports its own verified result.
      Navigator.of(sheetContext).pop(); // omi-ux-allow: pop-before-await -- closes the chooser
      await runStorageClear(
        context: context,
        provider: provider,
        scope: scope,
        amounts: amounts,
        firmwareVersion: deviceProvider.currentFirmwareVersion,
      );
    }

    showOfflineSyncStorageSheet(
      context: context,
      builder: (sheetContext) => OfflineSyncStorageSheet(
        amounts: amounts,
        onFreeUpSpace: () => clear(sheetContext, StorageClearScope.uploaded),
        onDeletePendingOnPhone: () => clear(sheetContext, StorageClearScope.notUploadedPhone),
        onDeletePendingOnOmi: () => clear(sheetContext, StorageClearScope.notUploadedOmi),
        onDeleteSavedBackups: () => clear(sheetContext, StorageClearScope.savedBackups),
        onDeleteAll: () => clear(sheetContext, StorageClearScope.all),
      ),
    );
  }

  void _handleSyncWals(BuildContext context, SyncProvider syncProvider) async {
    // Custom STT users: offline files are transcribed on Omi and count toward
    // the limit. Confirm before proceeding.
    if (!await confirmSyncForCustomStt(context)) return;
    if (!context.mounted) return;

    final sdCardWals = syncProvider.missingWals.where((wal) => wal.storage == WalStorage.sdcard).toList();

    if (sdCardWals.isNotEmpty) {
      _showSdCardWarningDialog(context, syncProvider, sdCardWals.length);
    } else {
      syncProvider.syncWalsAfterConfirmation();
    }
  }

  String _formatErrorMessage(BuildContext context, String errorMessage) {
    if (SyncProvider.isPendingUploadError(errorMessage)) {
      return context.l10n.syncStatusFailed;
    }
    if (errorMessage.startsWith('Exception: ')) {
      errorMessage = errorMessage.substring('Exception: '.length);
    }

    final lowerMessage = errorMessage.toLowerCase();
    if (lowerMessage.contains('timeout') || lowerMessage.contains('did not respond')) {
      return context.l10n.deviceNotResponding;
    }
    return errorMessage;
  }

  void _showSdCardWarningDialog(BuildContext context, SyncProvider syncProvider, int sdCardCount) async {
    final process = await showOmiConfirm(
      context,
      title: context.l10n.sdCardProcessing,
      message: context.l10n.sdCardProcessingMessage(sdCardCount),
      confirmLabel: context.l10n.process,
    );
    if (process) syncProvider.syncWalsAfterConfirmation();
  }

  Widget _buildProcessCard(SyncProvider syncProvider) {
    final l = context.l10n;
    final s = syncProvider.syncState;

    if (syncProvider.syncError != null && syncProvider.failedWal == null) {
      return _buildSyncErrorCard(syncProvider);
    }

    final isActive = syncProvider.isSyncing;
    final views = syncProvider.derivedWals;
    final pending = views.pendingMembers;
    if (!identical(_audio?.source, pending) || _audio?.hasParked == true) {
      _audio = PendingAudio(pending, parked: parkedOnPhone);
    }
    final audio = _audio!;
    // Upload completion depends on rows that have left pending, not byte progress.
    final key = (
      pending,
      views.recordingRevision,
      s.status,
      s.phase,
      s.phase == SyncPhase.downloadingFromDevice ? s.progress : null
    );
    if (_stepKey != key) {
      _step = _runTracker.update(s, syncProvider.allWals, pendingWork: pending);
      _stepKey = key;
    }
    final step = _step;
    String dur(int seconds) => OmiDuration.compact(seconds, l);
    // An edge throttle clears by itself and needs nothing from the user, so it is not shown (David, 11-02).
    final paused = syncProvider.isRateLimited && syncProvider.rateLimitReason != RateLimitReason.edgeThrottle;

    String title;
    String? subtitle;
    Color titleColor = OmiColors.textPrimary;
    String? actionLabel;
    Widget? action;
    Widget pill(String label, Color color, VoidCallback onTap) {
      actionLabel = label;
      return statusActionPill(label, color, onTap);
    }

    final pipeline =
        syncProvider.pipelineStatus(online: context.read<ConnectivityProvider?>()?.isConnected ?? true, rows: pending);

    final serverWait = uploadsWaitingOnServer &&
        audio.hasWaiting &&
        (!paused || syncProvider.rateLimitReason == RateLimitReason.backendBusy) &&
        (!isActive || s.phase == SyncPhase.uploadingToCloud);
    // Every upload is held for the monthly allowance: it waits, nothing is transcribing.
    final heldOnly = audio.hasUploads && !audio.hasTranscribing;
    final showSpinner = (isActive || (audio.hasUploads && !heldOnly)) && !paused && !serverWait;
    if (serverWait) {
      title = l.deviceUploadsWaitingOnServer;
      subtitle = syncCooldownHint(RateLimitReason.backendBusy, l, pending: pending);
      if (isActive) {
        action = pill(l.cancel, OmiColors.danger, () => _showCancelSyncDialog(context, syncProvider));
      } else if (!paused) {
        action = pill(l.sync, OmiColors.accent, () => _handleSyncWals(context, syncProvider));
      }
    } else if (isActive) {
      final speed = syncProvider.syncSpeedKBps;
      final speedStr = (speed != null && speed > 0) ? '${speed.toStringAsFixed(1)} KB/s' : null;
      switch (s.phase) {
        case SyncPhase.downloadingFromDevice:
          title = l.syncCardDownloadingTitle;
          subtitle = _progressLine(step, speedStr);
          action = pill(l.cancel, OmiColors.danger, () => _showCancelSyncDialog(context, syncProvider));
          break;
        case SyncPhase.uploadingToCloud:
          title = l.syncCardUploadingTitle;
          subtitle = _progressLine(step, null);
          action = pill(l.cancel, OmiColors.danger, () => _showCancelSyncDialog(context, syncProvider));
          break;
        case SyncPhase.processingOnServer:
          title = l.syncCardProcessing;
          subtitle = l.syncProcessingBackgroundHint;
          break;
        case SyncPhase.waitingForInternet:
          title = l.syncCardWaitingInternet;
          break;
        case SyncPhase.idle:
          title = l.syncCardUploadingTitle;
          subtitle = _progressLine(step, speedStr);
          if (syncProvider.isSdCardSyncing) {
            action = pill(l.cancel, OmiColors.danger, () => _showCancelSyncDialog(context, syncProvider));
          }
          break;
      }
    } else if (paused) {
      // A pause, not a fault: primary text, which also reads at 4.5:1 on a light card.
      title = syncCooldownTitle(syncProvider.rateLimitReason, l);
      subtitle = syncCooldownHint(syncProvider.rateLimitReason, l, pending: pending);
      if (syncProvider.rateLimitReason == RateLimitReason.planRefused &&
          canUpgradePlan(context.read<UsageProvider?>())) {
        action = pill(l.upgrade, OmiColors.accent, () => openHeldAudioPlans(context));
      }
    } else if (audio.hasUploads && !heldOnly) {
      // Audio length, never server jobs: "Processing 0/5914" was one job per 75 s file.
      // Audio held for the monthly allowance is waiting, never counted as transcribing.
      title = audio.transcribingSeconds > 0
          ? '${l.syncSectionUploaded} · ${dur(audio.transcribingSeconds)}'
          : l.syncCardProcessing;
      subtitle = l.syncProcessingBackgroundHint;
    } else if (syncProvider.needsAttentionWalsCount > 0) {
      // Failed lists every grouped attention recording, so it is the one count (Pending lists them too).
      title = '${l.activityNeedsAttention} · ${l.captureRecordingsCount(_failed.count)}';
    } else if (audio.hasWaiting && pipeline.state == AudioPipelineState.notUploading) {
      // A server or account error, named as one; Sync stays available for a deliberate retry.
      title = l.uploadsNotGoingThrough;
      subtitle = l.uploadsSafeOnPhone(_pending.phoneCount);
      action = pill(l.sync, OmiColors.accent, () => _handleSyncWals(context, syncProvider));
    } else if (audio.hasWaiting || (audio.hasParked && pending.any(canCheckPark))) {
      final seconds = audio.waitingSeconds;
      title = !audio.hasWaiting
          ? l.syncCardPausedOnPhone
          : seconds > 0
              ? l.syncCardReadyAmount(dur(seconds))
              : l.syncCardReadyCount(audio.waitingRecordings(nowSeconds: clock.now().millisecondsSinceEpoch ~/ 1000));
      // Recordings kept for the owner are not in the ready amount; name them once, apart.
      final heldSeconds = _held.unresolved ? null : _held.availableSeconds;
      if (heldSeconds != null) subtitle = heldOnPhoneTitle(heldSeconds, l);
      action = pill(l.sync, OmiColors.accent, () {
        if (context.read<ConnectivityProvider>().isConnected) {
          _handleSyncWals(context, syncProvider);
        } else {
          OmiFeedback.error(context, l.internetRequired);
        }
      });
    } else if (audio.hasParked) {
      title = l.syncCardPausedOnPhone;
    } else if (heldOnly) {
      // Only after every action the user can take: held audio needs nothing from them here.
      title = audio.allowanceHeldSeconds > 0
          ? '${l.heldAudioWaitingStatus} · ${dur(audio.allowanceHeldSeconds)}'
          : l.heldAudioWaitingStatus;
      subtitle = l.heldAudioKeptNotice;
    } else if (syncProvider.derivedWals.stalledUploadsAt().isNotEmpty) {
      title = l.deviceUploadsWaitingOnServer;
      titleColor = OmiColors.isLight ? OmiColors.textPrimary : OmiColors.textSecondary;
    } else {
      title = idleSyncTitle(syncProvider, l, held: _held);
      titleColor = OmiColors.isLight ? OmiColors.textPrimary : OmiColors.textSecondary;
    }

    final titleStyle = TextStyle(color: titleColor, fontSize: 15, fontWeight: FontWeight.w500, height: 1.25);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 15),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
      child: LayoutBuilder(
        builder: (context, constraints) {
          final titleWidth = constraints.maxWidth - (showSpinner ? 32 : 0) - 10;
          final stacked =
              actionLabel != null && !titleFitsBesideAction(context, title, titleStyle, actionLabel!, titleWidth);
          final row = Row(
            children: [
              if (showSpinner) ...[
                const OmiSpinner(size: OmiSpinnerSize.small),
                const SizedBox(width: 12),
              ],
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(title, style: titleStyle),
                    if (subtitle != null) ...[
                      const SizedBox(height: 3),
                      Text(subtitle, style: TextStyle(color: OmiColors.textTertiary, fontSize: 13)),
                    ],
                  ],
                ),
              ),
              if (action != null && !stacked) ...[const SizedBox(width: 10), action],
            ],
          );
          if (action == null || !stacked) return row;
          return Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [row, const SizedBox(height: OmiSpacing.xs), action],
          );
        },
      ),
    );
  }

  /// Audio moved so far in this step, plus [speedStr] while the device drains.
  String? _progressLine(SyncStepProgress? step, String? speedStr) {
    final l = context.l10n;
    String dur(int seconds) => OmiDuration.compact(seconds, l);
    String? amount;
    if (step != null && step.totalSeconds > 0) {
      amount = step.step == SyncStep.download
          ? l.syncStepDownloadingAmount(dur(step.doneSeconds), dur(step.totalSeconds))
          : l.syncStepUploadingAmount(dur(step.doneSeconds), dur(step.totalSeconds));
    }
    final parts = [if (amount != null) amount, if (speedStr != null) speedStr];
    return parts.isEmpty ? null : parts.join(' \u00b7 ');
  }

  Widget _buildSyncErrorCard(SyncProvider syncProvider) {
    final invalid = syncProvider.syncError == SyncProvider.invalidSyncFileCode;
    return SyncErrorCard(
      message: invalid ? context.l10n.syncInvalidFile : _formatErrorMessage(context, syncProvider.syncError!),
      onRetry: invalid ? null : () => syncProvider.retrySync(),
    );
  }

  Widget _buildStatusChips(SyncProvider syncProvider) {
    // Counts include history not loaded yet (wal_index.sqlite), in the list's own units.
    final history = syncProvider.syncedHistory;
    final now = clock.now().millisecondsSinceEpoch ~/ 1000;
    final unloadedSynced = history?.unloadedSyncedGroups(nowSeconds: now) ?? 0;
    final unloadedFailed = history?.unloadedFailedGroups(nowSeconds: now) ?? 0;
    Widget chip(WalStatusFilter filter, String label, int count) {
      final selected = syncProvider.statusFilter == filter;
      return Expanded(
        child: Semantics(
            button: true,
            selected: selected,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => syncProvider.setStatusFilter(filter),
              child: Container(
                constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
                margin: const EdgeInsets.symmetric(horizontal: 2),
                padding: const EdgeInsets.symmetric(vertical: 8),
                alignment: Alignment.center,
                decoration: BoxDecoration(
                  color: selected ? OmiColors.textPrimary.withValues(alpha: 0.08) : Colors.transparent,
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Text(
                  count > 0 ? '$label  $count' : label,
                  style: TextStyle(
                    color: selected ? OmiColors.textPrimary : OmiColors.textTertiary,
                    fontSize: 13,
                    fontWeight: selected ? FontWeight.w500 : FontWeight.w400,
                  ),
                ),
              ),
            )),
      );
    }

    return Container(
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(10)),
      child: Row(
        children: [
          chip(WalStatusFilter.pending, context.l10n.pending, _pending.count),
          chip(WalStatusFilter.synced, context.l10n.synced, _synced.count + unloadedSynced),
          chip(WalStatusFilter.corrupted, context.l10n.failedStatus, _failed.count + unloadedFailed),
        ],
      ),
    );
  }

  Widget _buildEmptyFilterState(BuildContext context, WalStatusFilter filter) {
    final isPending = filter == WalStatusFilter.pending;
    final isCorrupted = filter == WalStatusFilter.corrupted;
    final needsAttention = isPending && context.read<SyncProvider>().needsAttentionWalsCount > 0;
    return OmiEmptyState(
      glyph: FaIcon(
        (isPending && !needsAttention) || isCorrupted ? FontAwesomeIcons.circleCheck : FontAwesomeIcons.clockRotateLeft,
      ),
      title: isPending
          ? context.l10n.noPendingRecordings
          : isCorrupted
              ? context.l10n.noFailedRecordings
              : context.l10n.noProcessedRecordings,
      message: isPending && !needsAttention ? context.l10n.allCaughtUp : null,
    );
  }

  Widget _buildPendingList() {
    final l = context.l10n;
    final slivers = <Widget>[];
    for (final section in RecordingSection.values) {
      // Backup copies of saved conversations are internal custody, not pending user work
      // (ruling David 2026-12-14). They stay on disk and still upload; Sync details exports them.
      if (section == RecordingSection.backups) continue;
      final rows = _pending.cache.section(section);
      if (rows.isEmpty) continue;
      final label = switch (section) {
        RecordingSection.phone => l.storageOnThisPhone,
        RecordingSection.device => l.syncStatusOnDevice,
        // Agrees with its rows: all waiting on the server, all held for the allowance, or uploaded.
        RecordingSection.processing => switch (_uploadedHeading.of(context.read<SyncProvider>().derivedWals, rows)) {
            _UploadedHeading.waiting => l.deviceUploadsWaitingOnServer,
            _UploadedHeading.held => l.heldAudioWaitingStatus,
            _UploadedHeading.uploaded => l.syncSectionUploaded,
          },
        RecordingSection.backups => l.syncDetailsBeingChecked,
      };
      slivers.add(SliverToBoxAdapter(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(20, 12, 20, 8),
          child: Semantics(
              header: true,
              child: Text('$label · ${rows.length}', style: OmiType.subhead.copyWith(color: OmiColors.textSecondary))),
        ),
      ));
      slivers.add(OptimizedWalsListWidget.recordings(key: ValueKey(section), rows: rows));
    }
    return SliverMainAxisGroup(slivers: slivers);
  }

  Widget _buildEmptyState(BuildContext context) {
    return OmiEmptyState(
      glyph: const FaIcon(FontAwesomeIcons.microphone),
      title: context.l10n.noRecordings,
      message: context.l10n.audioFromOmiWillAppearHere,
    );
  }

  @override
  Widget build(BuildContext context) {
    // Sync result persists until the next sync starts.
    return Consumer<SyncProvider>(
      builder: (context, syncProvider, child) {
        final views = syncProvider.derivedWals;
        _held.watch(views);
        final now = clock.now().millisecondsSinceEpoch ~/ 1000;
        _pending.update(views.legacyPending, now,
            visible: syncProvider.statusFilter == WalStatusFilter.pending, pending: true);
        // Older history lives in wal_index.sqlite; loaded pages join the lists in place.
        final history = syncProvider.syncedHistory;
        _synced.update(history?.merge(views.synced, walListedSynced) ?? views.synced, now,
            visible: syncProvider.statusFilter == WalStatusFilter.synced);
        // Exhausted uploads stay stored as missing; Failed reads the same attention view as the heading.
        // Cold rows are terminal, so their attention states are exactly walListedFailed.
        _failed.update(history?.merge(views.attention, walListedFailed) ?? views.attention, now,
            visible: syncProvider.statusFilter == WalStatusFilter.corrupted);
        return Scaffold(
          appBar: OmiPageBar(
            leading: const OmiBackButton(),
            title: Text(context.l10n.offlineSync),
            actions: [
              OmiIconButton(
                icon: const FaIcon(FontAwesomeIcons.ellipsisVertical, size: 18),
                label: context.l10n.manageStorage,
                onPressed: () {
                  HapticFeedback.mediumImpact();
                  _showManageStorageSheet(context, syncProvider);
                },
              ),
              const SizedBox(width: OmiSpacing.xxs),
            ],
          ),
          body: CustomScrollView(
            slivers: [
              // Settings + Process card + status chips
              SliverToBoxAdapter(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 20),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const SizedBox(height: 16),
                      _buildProcessCard(syncProvider),
                      AutoUploadOffLine(
                          wals: views.pendingMembers,
                          off: autoUploadOffShown(syncing: syncProvider.syncState.isSyncing)),
                      PhoneRecordings(syncProvider),
                      const OnDeviceChargerWaitLine(),
                      const SizedBox(height: 16),
                      _buildConversationsCreatedCard(syncProvider),
                      _buildSettingsCard(),
                      const SizedBox(height: 16),
                      _buildStatusChips(syncProvider),
                      const SizedBox(height: 16),
                    ],
                  ),
                ),
              ),
              // Recordings list
              if (syncProvider.allWals.isEmpty && history?.hasRows != true)
                SliverToBoxAdapter(
                    child: syncProvider.isLoadingWals ? const OmiLoadingState() : _buildEmptyState(context))
              else
                ChangeNotifierProvider<HeldOnPhone>.value(
                    value: _held, child: _recordingList(syncProvider.statusFilter)),
              if (syncProvider.statusFilter != WalStatusFilter.pending && history?.hasMore == true)
                SyncedHistoryFooterSliver(pager: history!),
              SliverToBoxAdapter(child: SizedBox(height: OmiPanes.scrollEnd(context, 100))),
            ],
          ),
        );
      },
    );
  }

  Widget _recordingList(WalStatusFilter filter) {
    final rows = switch (filter) {
      WalStatusFilter.pending => _pending.cache.rows,
      WalStatusFilter.synced => _synced.cache.rows,
      WalStatusFilter.corrupted => _failed.cache.rows,
    };
    final empty = filter == WalStatusFilter.pending
        ? _pending.count == 0
        : rows.isEmpty && context.read<SyncProvider>().syncedHistory?.hasMore != true;
    if (empty) return SliverToBoxAdapter(child: _buildEmptyFilterState(context, filter));
    return filter == WalStatusFilter.pending ? _buildPendingList() : OptimizedWalsListWidget.recordings(rows: rows);
  }
}

/// Date headers and rows are materialized only for visible sections, once
/// per recording snapshot. The standalone constructor accepts unsorted files.
class OptimizedWalsListWidget extends StatefulWidget {
  final List<Wal>? wals;
  final List<OfflineRecording>? rows;
  const OptimizedWalsListWidget({super.key, required List<Wal> this.wals}) : rows = null;
  const OptimizedWalsListWidget.recordings({super.key, required List<OfflineRecording> this.rows}) : wals = null;

  @override
  State<OptimizedWalsListWidget> createState() => _OptimizedWalsListWidgetState();
}

class _OptimizedWalsListWidgetState extends State<OptimizedWalsListWidget> {
  List<({DateTime? date, OfflineRecording? row})>? _cache;
  int _length = -1;

  @override
  void didUpdateWidget(OptimizedWalsListWidget oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!identical(widget.rows, oldWidget.rows) || !identical(widget.wals, oldWidget.wals)) _cache = null;
  }

  List<({DateTime? date, OfflineRecording? row})> _flatten() {
    final length = widget.rows?.length ?? widget.wals!.length;
    if (_cache != null && _length == length) return _cache!;
    _length = length;
    final now = clock.now().millisecondsSinceEpoch ~/ 1000;
    final rows = widget.rows ??
        groupOfflineRecordings(List.of(widget.wals!)..sort((a, b) => b.timerStart.compareTo(a.timerStart)),
            nowSeconds: now);
    final days = <DateTime?, List<({DateTime? date, OfflineRecording? row})>>{};
    for (final row in rows) {
      final start = recordingDisplayDate(row.startSeconds, nowSeconds: now);
      final day = start == null ? null : DateTime(start.year, start.month, start.day);
      (days[day] ??= []).add((date: start, row: row));
    }
    final undated = days.remove(null);
    if (undated != null) days[null] = undated;
    return _cache = [
      for (final entry in days.entries) ...[(date: entry.key, row: null), ...entry.value],
    ];
  }

  @override
  Widget build(BuildContext context) {
    final items = _flatten();
    return SliverList.builder(
      itemCount: items.length,
      itemBuilder: (context, index) {
        final (:date, :row) = items[index];
        if (row == null) {
          return Padding(
            padding: EdgeInsets.fromLTRB(20, index == 0 ? 0 : 24, 20, 8),
            child: Text(
              date == null ? context.l10n.onTheWayNoDate : OmiDateFormat.of(context).dayHeader(date),
              style: TextStyle(color: OmiColors.textTertiary, fontSize: 13, fontWeight: FontWeight.w500),
            ),
          );
        }
        return Padding(
          key: ObjectKey(row.first),
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 6),
          child: WalListItem(wal: row.first, recording: row, recordingStart: date, showNoDate: false),
        );
      },
    );
  }
}
