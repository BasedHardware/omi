import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:font_awesome_flutter/font_awesome_flutter.dart';
import 'package:provider/provider.dart';

import 'package:omi/pages/conversations/wal_server_delete_copy.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/conversations/local_storage_page.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart'
    show AutoUploadOffLine, walAttentionLabel, walWaitingLabel;
import 'package:omi/pages/conversations/private_cloud_sync_page.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/widgets/synced_history_footer.dart';
import 'package:omi/providers/synced_history_pager.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings.dart';
import 'package:omi/pages/conversations/widgets/device_download_meter.dart';
import 'package:omi/pages/conversations/widgets/device_storage_card.dart';
import 'package:omi/pages/conversations/widgets/offline_sync_storage_sheet.dart';
import 'package:omi/pages/conversations/widgets/storage_clear_flow.dart';
import 'package:omi/pages/conversations/widgets/sync_details_sheet.dart';
import 'package:omi/pages/conversations/widgets/sync_step_bar.dart';
import 'package:omi/pages/on_device/on_device_queue_banner.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/user_provider.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/services/wals/device_capture_clock.dart' show deviceCaptureFutureToleranceSeconds;
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/logger.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';
import 'package:omi/utils/sync_confirmation.dart';
import 'synced_conversations_page.dart';
import 'wal_item_detail/wal_item_detail_page.dart';
import 'widgets/too_old_recording_help.dart';
import 'package:omi/pages/conversations/widgets/status_action_pill.dart';
import 'package:omi/pages/conversations/wal_delete_confirmation.dart';

class AutoSyncPage extends StatefulWidget {
  const AutoSyncPage({super.key});

  /// Test-only: how many times the recordings list was flattened into day rows.
  @visibleForTesting
  static int dayFlattenings = 0;

  @override
  State<AutoSyncPage> createState() => _AutoSyncPageState();
}

class _AutoSyncPageState extends State<AutoSyncPage> {
  // Two tabs: what still has to sync (including recordings that need the
  // user), and what already has. Landing on To sync shows the small actionable
  // set; the list below is sliver-lazy, so Synced is safe with thousands.
  WalDisplayFilter _filter = WalDisplayFilter.pending;

  final SyncRunTracker _runTracker = SyncRunTracker();

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) async {
      final syncProvider = context.read<SyncProvider>();
      final deviceProvider = context.read<DeviceProvider>();
      // Discover offline recordings straight from the device so they list here
      // even when auto-sync is off (device discovery otherwise only runs as the
      // first step of a full sync). Falls back to the cached list on failure.
      // Run BLE reads sequentially — this and the storage-usage read below both
      // hit the same device and would otherwise contend on the GATT link.
      await syncProvider.discoverDeviceWals(firmwareVersion: deviceProvider.currentFirmwareVersion);
      await deviceProvider.refreshRingStorageStatus();
      await RecordingTransferCoordinator.instance.wake(WakeTrigger.foregrounded);
    });
    _held.addListener(_heldChanged);
    // Parks load off the frame and change without a WAL revision; rows and card read them again.
    SyncUploadGate.instance.parkRevision.addListener(_heldChanged);
  }

  // Held recordings: confirmed on this phone, read only, before the page says so.
  final _held = HeldOnPhone();
  final _pending = PendingRecordingBlocks();
  final _synced = RecordingBlocksMemo();
  void _heldChanged() {
    if (mounted) setState(() {});
  }

  @override
  void dispose() {
    SyncUploadGate.instance.parkRevision.removeListener(_heldChanged);
    _held.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Consumer<SyncProvider>(
      builder: (context, syncProvider, _) {
        // Only what this page shows: a battery or connection tick on the device rebuilds nothing.
        final (ringFirmware, ringStatus) = context.select((DeviceProvider d) {
          final ring = WalSyncs.isRingBufferFirmware(d.currentFirmwareVersion);
          return (ring, ring ? d.ringStatus : null);
        });
        context.select((UserProvider u) => u.privateCloudSyncEnabled);
        final userProvider = context.read<UserProvider>();
        _held.watch(syncProvider.derivedWals);
        final syncState = syncProvider.syncState;
        final history = syncProvider.syncedHistory;
        // An account whose recordings are all older history has no warm row.
        final hasAnyRecording = syncProvider.allWals.isNotEmpty || history?.hasRows == true;
        _pending.update(syncProvider.derivedWals, () => syncProvider.displaySortedWals, SharedPreferencesUtil().uid);
        final blocks = hasAnyRecording && _filter == WalDisplayFilter.synced
            // Older history lives in wal_index.sqlite; loaded pages join the list in place.
            ? _synced.of(history?.merge(syncProvider.walsForDisplayFilter(WalDisplayFilter.synced), walDisplaySynced) ??
                syncProvider.walsForDisplayFilter(WalDisplayFilter.synced))
            : _pending.rows;

        return Scaffold(
          // One name for the device-storage sync screen everywhere: "Offline Sync", as Settings calls it.
          // No app bar actions: "How syncing works" lives in Sync details, Manage Storage in the Storage group.
          appBar: AppBar(
            leading: const OmiBackButton(),
            title: Text(context.l10n.offlineSync),
          ),
          body: CustomScrollView(
            slivers: [
              SliverPadding(
                padding: const EdgeInsets.symmetric(horizontal: 20),
                sliver: SliverList(
                  delegate: SliverChildListDelegate.fixed([
                    const SizedBox(height: 8),
                    _buildOverallStatusCard(syncProvider, syncState, ringFirmware: ringFirmware),
                    AutoUploadOffLine(
                        // A parked file never goes, so it never promises "Sync sends these recordings".
                        wals: syncProvider.derivedWals.pendingWork.where((w) => !_uploadParked(w)),
                        off: autoUploadOffShown(syncing: syncProvider.syncState.isSyncing)),
                    PhoneRecordings(syncProvider),
                    const OnDeviceChargerWaitLine(),
                    if (syncState.hasError) ...[const SizedBox(height: 16), _buildErrorCard(syncState, syncProvider)],
                    if (ringFirmware && ringStatus != null) ...[
                      const SizedBox(height: 16),
                      DeviceStorageCard(status: ringStatus),
                    ],
                    const SizedBox(height: 32),
                    _buildStorageSettings(userProvider, syncProvider),
                    if (hasAnyRecording) ...[
                      const SizedBox(height: 32),
                      _buildFilterChips(
                          walSeconds(syncProvider.derivedWals.pendingWork.where((w) => !walIsConversationCopy(w)))),
                      const SizedBox(height: 4),
                    ],
                  ]),
                ),
              ),
              if (hasAnyRecording)
                ChangeNotifierProvider<HeldOnPhone>.value(
                    value: _held, child: _buildWalListSliver(syncProvider, blocks)),
              if (hasAnyRecording && _filter == WalDisplayFilter.synced && history?.hasMore == true)
                SyncedHistoryFooterSliver(pager: history!),
              const SliverToBoxAdapter(child: SizedBox(height: 48)),
            ],
          ),
        );
      },
    );
  }

  // ─────────────────────────────────────────
  // Overall status card
  // ─────────────────────────────────────────

  /// Every amount on this card is audio length. File, upload-part and server-job
  /// counts used to leak through ("Processing 0/5914"); they are in Sync details now.
  Widget _buildOverallStatusCard(SyncProvider p, SyncState s, {required bool ringFirmware}) {
    final l = context.l10n;
    String dur(int seconds) => OmiDuration.compact(seconds, l);
    final step = _runTracker.update(s, p.allWals, pendingWork: p.derivedWals.pendingWork);
    final uploaded = p.derivedWals.pendingWork.where((w) => w.status == WalStatus.uploaded).length;
    final amounts = SyncPipelineAmounts.fromPending(p.derivedWals.pendingWork);
    // Every upload is held for the monthly allowance: it waits, nothing is transcribing.
    final heldOnly = amounts.onlyAllowanceHeldUploads;
    final waitingWals = p.derivedWals.pendingWork
        .where(
          (w) =>
              w.syncDisplayState == WalSyncDisplayState.waiting || w.syncDisplayState == WalSyncDisplayState.retrying,
        )
        .toList();
    // Backup copies of conversations the server already has are not ready to sync and never headline
    // the card (ruling David 2026-12-14); only the sync details support export counts them.
    // A file the gate parked for good never uploads by itself: it is not ready, the card offers it no
    // Sync or Retry (its row still opens the local copy), and it never holds back Sync for the others.
    final (:parked, :parkedCount, :otherAttention, :resolved) = _parksOf(p);
    final readyWals = waitingWals.where((w) => !walIsConversationCopy(w) && !parked.contains(w)).toList();
    final pipeline = p.pipelineStatus(online: context.read<ConnectivityProvider?>()?.isConnected ?? true);

    final isActive = s.isSyncing || s.isFetchingConversations;
    // An edge throttle clears by itself and needs nothing from the user, so it is not shown (David, 11-02).
    final paused = p.isRateLimited && p.rateLimitReason != RateLimitReason.edgeThrottle;
    final ringDownloading = ringFirmware && p.isRingDownloading;
    final unlistedRingSeconds =
        !ringFirmware || readyWals.any((wal) => wal.storage == WalStorage.sdcard && wal.fileNum == -1)
            ? 0
            : p.readyRingSeconds;
    final bool showSpinner = ringDownloading || ((isActive || (uploaded > 0 && !heldOnly)) && !paused);

    String title;
    String? subtitle;
    Color titleColor = OmiColors.textPrimary;
    Widget? action;
    String? actionLabel;
    Widget pill(String label, Color color, VoidCallback onTap) {
      actionLabel = label;
      return statusActionPill(label, color, onTap);
    }

    SyncStep? barStep;
    double? barFraction;

    Future<void> startSync() async {
      if (await confirmSyncForCustomStt(context) && context.mounted) p.syncWalsAfterConfirmation();
    }

    // Audio held for the monthly allowance is waiting, never counted as transcribing.
    final heldTitle = amounts.allowanceHeldSeconds > 0
        ? '${l.heldAudioWaitingStatus} · ${dur(amounts.allowanceHeldSeconds)}'
        : l.heldAudioWaitingStatus;

    if (isActive && step != null && step.step != SyncStep.transcribe) {
      final run = _runTracker.runSeconds ?? 0;
      title = run > 0 ? l.syncCardSyncingAmount(dur(run)) : l.syncCardSyncingTitle;
      barStep = step.barStep;
      final known = step.totalSeconds > 0;
      if (step.step == SyncStep.download) {
        subtitle = known ? l.syncStepDownloadingAmount(dur(step.doneSeconds), dur(step.totalSeconds)) : null;
        // The device reports a byte fraction before any audio is countable.
        barFraction = s.progress > 0 ? s.progress : null;
      } else if (s.phase == SyncPhase.waitingForInternet) {
        title = l.syncCardWaitingInternet;
        barFraction = known ? step.fraction : 0;
      } else {
        subtitle = known ? l.syncStepUploadingAmount(dur(step.doneSeconds), dur(step.totalSeconds)) : null;
        barFraction = known && step.doneSeconds > 0 ? step.fraction : null;
      }
      // Live-capture uploads run before the device drain: the bar stays on the device step, unfilled.
      if (barStep != step.step) barFraction = 0;
      action = pill(l.cancel, OmiColors.danger, () => _confirmCancel(context, p));
    } else if (ringDownloading && (paused || !isActive || s.phase == SyncPhase.idle)) {
      title = l.syncCardDownloadingTitle;
      barStep = SyncStep.download;
      action = pill(l.cancel, OmiColors.danger, () => _confirmCancel(context, p));
    } else if (paused) {
      // A pause, not a fault: primary text, which also reads at 4.5:1 on a light card.
      title = syncCooldownTitle(p.rateLimitReason, l);
      subtitle = syncCooldownHint(p.rateLimitReason, l, pending: p.derivedWals.pendingWork);
    } else if (isActive && step == null) {
      title = l.syncCardSyncingTitle;
      action = pill(l.cancel, OmiColors.danger, () => _confirmCancel(context, p));
    } else if (isActive || (uploaded > 0 && !heldOnly)) {
      // Uploads finished; the server is turning them into conversations.
      if (heldOnly) {
        title = heldTitle;
        subtitle = l.heldAudioKeptNotice;
      } else {
        final job = p.offlineServerProcessingSeconds;
        title = amounts.transcribingSeconds > 0
            ? '${l.syncDetailsTranscribing} · ${dur(amounts.transcribingSeconds)}'
            : l.syncCardProcessing;
        subtitle = l.syncProcessingBackgroundHint;
        barStep = SyncStep.transcribe;
        barFraction = job.tracked && job.doneSeconds > 0 ? job.doneSeconds / job.totalSeconds : null;
      }
      if (isActive) action = pill(l.cancel, OmiColors.danger, () => _confirmCancel(context, p));
    } else if (otherAttention > 0) {
      title = '${l.activityNeedsAttention} · ${l.captureRecordingsCount(otherAttention + parkedCount)}';
      // A deliberate retry re-arms spent budgets and retained request refusals.
      // Missing files, parked files and permanent audio/lookback verdicts stay excluded.
      if (resolved && p.retryableAttentionWals.any((w) => !parked.contains(w))) {
        action = KeyedSubtree(
          key: const Key('offline_sync_card_retry_attention'),
          child: pill(l.retry, OmiColors.accent, () async {
            if (await confirmSyncForCustomStt(context) && context.mounted) p.retryNeedsAttentionWals();
          }),
        );
      }
    } else if (readyWals.isNotEmpty && pipeline.state == AudioPipelineState.notUploading) {
      // A server or account error, named as one; Sync stays available for a deliberate retry.
      title = l.uploadsNotGoingThrough;
      subtitle = l.uploadsSafeOnPhone(pipeline.phoneRecordings);
      if (resolved) action = pill(l.sync, OmiColors.accent, startSync);
    } else if (readyWals.isNotEmpty || unlistedRingSeconds > 0) {
      final seconds = walSeconds(readyWals) + unlistedRingSeconds;
      title = seconds > 0
          ? l.syncCardReadyAmount(dur(seconds))
          : l.syncCardReadyCount(groupRecordingBlocks(readyWals).length);
      // Recordings kept for the owner are not in the ready amount; name them once, apart.
      final heldSeconds = _held.unresolved ? null : _held.availableSeconds;
      if (heldSeconds != null) subtitle = heldOnPhoneTitle(heldSeconds, l);
      // Until this account's parks are read, no file is offered as something Sync can send.
      if (resolved) action = pill(l.sync, OmiColors.accent, startSync);
    } else if (parkedCount > 0) {
      // Nothing else can go: the parked recordings are counted, with no action.
      title = '${l.activityNeedsAttention} · ${l.captureRecordingsCount(parkedCount)}';
    } else if (heldOnly) {
      // Only after every action the user can take: held audio needs nothing from them here.
      title = heldTitle;
      subtitle = l.heldAudioKeptNotice;
    } else if (p.derivedWals.stalledUploadsAt().isNotEmpty) {
      title = l.deviceUploadsWaitingOnServer;
      titleColor = OmiColors.active == OmiPalette.light ? OmiColors.textPrimary : OmiColors.textSecondary;
      // The card's permanent Sync details link below opens the same sheet.
    } else {
      // Backup copies of saved conversations alone are internal custody, not user work, so they
      // never hold back the synced claim (ruling David 2026-12-14). They stay on disk and upload.
      title = idleSyncTitle(p, l, held: _held);
      titleColor = OmiColors.active == OmiPalette.light ? OmiColors.textPrimary : OmiColors.textSecondary;
    }
    // Independent of the branch above: a sync that created conversations can
    // still leave jobs processing or a recording that needs the user.
    final created = p.syncCompleted ? p.syncedConversationsPointers.length : 0;

    final titleStyle = TextStyle(color: titleColor, fontSize: 16, fontWeight: FontWeight.w600, height: 1.25);
    return Container(
      padding: const EdgeInsets.fromLTRB(16, 15, 16, 4),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(16)),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        mainAxisSize: MainAxisSize.min,
        children: [
          LayoutBuilder(
            builder: (context, constraints) {
              final spinner = showSpinner && barStep == null;
              final titleWidth = constraints.maxWidth - (spinner ? 32 : 0) - 10;
              final stacked =
                  actionLabel != null && !_fitsBesideAction(context, title, titleStyle, actionLabel!, titleWidth);
              return Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Row(
                    crossAxisAlignment: CrossAxisAlignment.center,
                    children: [
                      // The step bar is the indicator when it shows; the spinner covers the steps without one.
                      if (spinner && !stacked) ...[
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
                              Text(
                                subtitle,
                                style:
                                    TextStyle(color: OmiColors.textTertiary, fontSize: 13, fontWeight: FontWeight.w400),
                              ),
                            ],
                          ],
                        ),
                      ),
                      if (action != null && !stacked) ...[const SizedBox(width: 10), action],
                    ],
                  ),
                  if (action != null && stacked) ...[
                    const SizedBox(height: OmiSpacing.xs),
                    Row(
                      children: [
                        if (spinner) ...[
                          const OmiSpinner(size: OmiSpinnerSize.small),
                          const SizedBox(width: 12),
                        ],
                        Flexible(child: action),
                      ],
                    ),
                  ],
                ],
              );
            },
          ),
          if (barStep != null) ...[
            const SizedBox(height: 14),
            SyncStepBar(step: barStep, fraction: barFraction),
          ],
          const SizedBox(height: 6),
          if (created > 0) ...[
            Divider(height: 1, color: OmiColors.border),
            _cardLink(l.nConversationsCreated(created), () => routeToPage(context, const SyncedConversationsPage())),
          ],
          Divider(height: 1, color: OmiColors.border),
          _cardLink(
            l.syncDetailsTitle,
            () => showSyncDetailsSheet(context, pending: _pending, onHowSyncingWorks: () => _showInfoSheet(context)),
          ),
        ],
      ),
    );
  }

  /// Whether [title] keeps its words whole next to the action. Otherwise the action goes under it,
  /// as it always does at the accessibility text sizes.
  bool _fitsBesideAction(BuildContext context, String title, TextStyle titleStyle, String actionLabel, double width) {
    final textScaler = MediaQuery.textScalerOf(context);
    if (textScaler.scale(1) > 1.6) return false;
    final painter = TextPainter(
      text: TextSpan(
        text: title,
        style: DefaultTextStyle.of(context)
            .style
            .merge(titleStyle)
            .copyWith(fontWeight: MediaQuery.boldTextOf(context) ? FontWeight.bold : null),
      ),
      textDirection: Directionality.of(context),
      textScaler: textScaler,
    )..layout();
    final longestWord = painter.minIntrinsicWidth;
    painter.dispose();
    return longestWord + statusActionPillWidth(context, actionLabel) <= width;
  }

  Widget _cardLink(String label, VoidCallback onTap) {
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 12),
        child: Row(
          children: [
            Expanded(child: Text(label, style: TextStyle(color: OmiColors.textSecondary, fontSize: 14))),
            FaIcon(FontAwesomeIcons.chevronRight, color: OmiColors.textTertiary, size: 12),
          ],
        ),
      ),
    );
  }

  // ─────────────────────────────────────────
  //  Error card
  // ─────────────────────────────────────────

  Widget _buildErrorCard(SyncState syncState, SyncProvider syncProvider) {
    // A failure on a file the gate parked for good: no "tap Retry", and Retry only for other work.
    final failed = syncState.failedWal;
    final parkedFailure = failed != null && _uploadParked(failed);
    final unknown = failed != null && failed.status == WalStatus.miss && !SyncUploadGate.instance.parksResolved;
    final canRetry = !unknown &&
        (!parkedFailure ||
            syncProvider.retryableAttentionWals.any((w) => !_uploadParked(w)) ||
            syncProvider.derivedWals.syncing.any((w) => !_uploadParked(w)));
    return Container(
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: OmiColors.danger.withValues(alpha: 0.08),
        borderRadius: BorderRadius.circular(20),
        border: Border.all(color: OmiColors.danger.withValues(alpha: 0.2)),
      ),
      child: Row(
        children: [
          FaIcon(FontAwesomeIcons.circleExclamation, color: OmiColors.danger, size: 16),
          const SizedBox(width: 12),
          Expanded(
            child: Text(
              parkedFailure
                  ? context.l10n.syncDetailsCouldNotUpload
                  : SyncProvider.isPendingUploadError(syncState.errorMessage)
                      ? context.l10n.syncStatusFailed
                      : syncState.errorMessage ?? context.l10n.syncFailed,
              style: TextStyle(color: OmiColors.danger, fontSize: 13),
            ),
          ),
          if (canRetry) const SizedBox(width: 8),
          if (canRetry)
            GestureDetector(
              onTap: () => syncProvider.retrySync(),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
                decoration: BoxDecoration(
                  color: OmiColors.danger.withValues(alpha: 0.15),
                  borderRadius: BorderRadius.circular(100),
                ),
                child: Text(
                  context.l10n.retry,
                  style: TextStyle(color: OmiColors.danger, fontSize: 13, fontWeight: FontWeight.w500),
                ),
              ),
            ),
        ],
      ),
    );
  }

  // ─────────────────────────────────────────
  // Storage settings
  // ─────────────────────────────────────────

  Widget _buildStorageSettings(UserProvider userProvider, SyncProvider syncProvider) {
    final isCloudOn = userProvider.privateCloudSyncEnabled;
    final autoRemoveOn = SharedPreferencesUtil().autoRemoveSyncedCopies;
    final autoRemoveDays = SharedPreferencesUtil().autoRemoveSyncedCopiesDays;
    final recentPolicy = SharedPreferencesUtil().localAudioRetention == SharedPreferencesUtil.localAudioRecent;

    // One group for every storage choice. Auto-remove used to be its own
    // "Local Copies" section, and Manage Storage hid behind an app bar menu
    // that only appeared when something could be cleared.
    return OmiSettingsGroup(
      header: context.l10n.storageSection,
      children: [
        OmiSettingsRow(
          leading: const FaIcon(FontAwesomeIcons.mobile),
          title: context.l10n.storeAudioOnPhone,
          value: keepAudioOnPhoneValue(context.l10n),
          onTap: () => routeToPage(context, const LocalStoragePage()).then((_) => setState(() {})),
        ),
        OmiSettingsRow(
          leading: const FaIcon(FontAwesomeIcons.cloud),
          title: context.l10n.storeAudioOnCloud,
          value: isCloudOn ? context.l10n.on : context.l10n.off,
          onTap: () => routeToPage(context, const PrivateCloudSyncPage()),
        ),
        // The 7-day policy replaces Auto-Remove; upgraded installs keep their legacy toggle.
        if (!recentPolicy)
          OmiSettingsRow.toggle(
            leading: const Icon(Icons.auto_delete),
            title: context.l10n.autoRemoveSyncedCopiesTitle,
            subtitle: context.l10n.autoRemoveSyncedCopiesDays(autoRemoveDays),
            value: autoRemoveOn,
            onChanged: (value) async {
              SharedPreferencesUtil().autoRemoveSyncedCopies = value;
              if (value) {
                // Apply immediately: expired copies should not wait for the
                // next sync pass or app restart.
                await context.read<SyncProvider>().applySyncedCopyRetention();
              }
              if (context.mounted) setState(() {});
            },
          ),
        if (syncProvider.storageAmounts.allCount > 0)
          OmiSettingsRow(
            leading: const FaIcon(FontAwesomeIcons.trashCan),
            title: context.l10n.manageStorage,
            onTap: () => _showManageStorageSheet(context, syncProvider),
          ),
      ],
    );
  }

  // ─────────────────────────────────────────
  // Filter chips + WAL list
  // ─────────────────────────────────────────

  Widget _buildFilterChips(int toSyncSeconds) {
    Widget chip(WalDisplayFilter f, String label) {
      final selected = _filter == f;
      return Expanded(
        child: Semantics(
            button: true,
            selected: selected,
            child: GestureDetector(
              behavior: HitTestBehavior.opaque,
              onTap: () => setState(() => _filter = f),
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
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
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

    final pendingLabel = toSyncSeconds > 0
        ? '${context.l10n.pending} · ${OmiDuration.compact(toSyncSeconds, context.l10n)}'
        : context.l10n.pending;
    return Container(
      padding: const EdgeInsets.all(3),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(10)),
      child: Row(
        children: [
          chip(WalDisplayFilter.pending, pendingLabel),
          chip(WalDisplayFilter.synced, context.l10n.synced),
        ],
      ),
    );
  }

  /// Sliver-based list, one card per day under a day label. SliverList.builder
  /// mounts only the rows near the viewport, so a filter with thousands of
  /// items never instantiates thousands of Dismissibles in one frame.
  ///
  /// The card look is drawn per row: a day's first row gets rounded top
  /// corners, its last rounded bottom corners, with dividers between.
  Widget _buildWalListSliver(SyncProvider syncProvider, List<RecordingBlock> blocks) {
    if (blocks.isEmpty) {
      final emptyMsg =
          _filter == WalDisplayFilter.synced ? context.l10n.noSyncedRecordingsYet : context.l10n.noPendingRecordings;
      return SliverPadding(
        padding: const EdgeInsets.fromLTRB(20, 12, 20, 0),
        sliver: SliverToBoxAdapter(
          child: Container(
            padding: const EdgeInsets.all(32),
            decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: BorderRadius.circular(20)),
            child: Center(
              child: Text(emptyMsg, style: TextStyle(color: OmiColors.textTertiary, fontSize: 14)),
            ),
          ),
        ),
      );
    }

    final items = _dayItems(blocks);
    return SliverPadding(
      padding: const EdgeInsets.symmetric(horizontal: 20),
      sliver: SliverList.builder(
        itemCount: items.length,
        itemBuilder: (context, i) => switch (items[i]) {
          _DayLabel(:final day) => Padding(
              padding: const EdgeInsets.fromLTRB(4, 20, 4, 8),
              child: Text(
                // Formatted here, so only the headers in view pay for it.
                day == null ? context.l10n.onTheWayNoDate : OmiDateFormat.of(context).dayHeader(day),
                style: OmiType.footnote.copyWith(color: OmiColors.textTertiary, fontWeight: FontWeight.w600),
              ),
            ),
          _DayRow(:final block, :final start, :final isFirst, :final isLast) =>
            _buildBlockListItem(syncProvider, block, start, isFirst: isFirst, isLast: isLast),
        },
      ),
    );
  }

  List<RecordingBlock>? _dayItemsBlocks;
  DateTime? _dayItemsToday;
  int? _nextPlausibilityBoundarySec;
  int? _prevPlausibilityBoundarySec;
  List<_DayItem> _dayItemsCache = const [];

  /// Flattens newest-first recordings into day labels and rows. Sync progress
  /// rebuilds this page many times a second; the memoized blocks list keeps its
  /// identity while its recordings are unchanged, so the rows are reused until
  /// the list or the calendar day changes, or the clock crosses any recording's
  /// future-plausibility threshold in either direction.
  List<_DayItem> _dayItems(List<RecordingBlock> blocks) {
    final now = clock.now();
    final today = DateTime(now.year, now.month, now.day);
    final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
    final nextBoundary = _nextPlausibilityBoundarySec;
    final prevBoundary = _prevPlausibilityBoundarySec;
    if (identical(blocks, _dayItemsBlocks) &&
        today == _dayItemsToday &&
        (nextBoundary == null || nowSeconds < nextBoundary) &&
        (prevBoundary == null || nowSeconds >= prevBoundary)) {
      return _dayItemsCache;
    }
    AutoSyncPage.dayFlattenings++;
    _dayItemsBlocks = blocks;
    _dayItemsToday = today;
    _nextPlausibilityBoundarySec = null;
    _prevPlausibilityBoundarySec = null;
    final days = <DateTime?, List<(RecordingBlock, DateTime?)>>{};
    for (final block in blocks) {
      final start = recordingDisplayDate(block.startSeconds, nowSeconds: nowSeconds);
      final datedAt = block.startSeconds - deviceCaptureFutureToleranceSeconds;
      if (start == null && block.startSeconds > nowSeconds) {
        // Undated only because the phone clock has not caught up: it gets a day once now passes this.
        final next = _nextPlausibilityBoundarySec;
        if (next == null || datedAt < next) _nextPlausibilityBoundarySec = datedAt;
      } else if (start != null) {
        // If a backward same-day clock correction moves now below datedAt, this row becomes undated.
        final prev = _prevPlausibilityBoundarySec;
        if (prev == null || datedAt > prev) _prevPlausibilityBoundarySec = datedAt;
      }
      final day = start == null ? null : DateTime(start.year, start.month, start.day);
      days.putIfAbsent(day, () => []).add((block, start));
    }
    // Untrusted clocks sit together, after the recordings with known dates.
    final undated = days.remove(null);
    if (undated != null) days[null] = undated;
    final items = <_DayItem>[];
    for (final MapEntry(key: day, value: rows) in days.entries) {
      items.add(_DayLabel(day));
      for (var i = 0; i < rows.length; i++) {
        final (block, start) = rows[i];
        items.add(_DayRow(block, start, isFirst: i == 0, isLast: i == rows.length - 1));
      }
    }
    return _dayItemsCache = items;
  }

  /// Both single-file and grouped recording rows support swipe-to-delete; a grouped row opens
  /// its files on tap, so a continuous recording no longer reads as a column of 75 s and 3 min rows.
  Widget _buildBlockListItem(
    SyncProvider syncProvider,
    RecordingBlock block,
    DateTime? start, {
    required bool isFirst,
    required bool isLast,
  }) {
    final wal = block.wals.first;
    return Container(
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: BorderRadius.vertical(
          top: isFirst ? const Radius.circular(20) : Radius.zero,
          bottom: isLast ? const Radius.circular(20) : Radius.zero,
        ),
      ),
      clipBehavior: Clip.antiAlias,
      child: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          Dismissible(
            // Storage suffix because `wal.id` (device_timerStart) is shared by the
            // SD-card and on-phone copies of one recording. Not the row index: rows
            // shift after a dismiss, and a reused key asserts.
            key: ValueKey('${wal.id}#${wal.storage.name}'),
            direction: block.wals.any((w) => w.syncDisplayState == WalSyncDisplayState.syncing)
                ? DismissDirection.none
                : DismissDirection.endToStart,
            confirmDismiss: (direction) async {
              final copy =
                  walDeleteConfirmation(context.l10n, block.wals, notUploadedMessage: context.l10n.thisCannotBeUndone);
              final confirmed = await showOmiConfirm(
                context,
                title: copy.title,
                message: copy.message,
                confirmLabel: context.l10n.delete,
                destructive: true,
              );
              if (!confirmed || !mounted) return false;
              return _deleteWalsVerified(syncProvider, List<Wal>.of(block.wals));
            },
            background: Container(
              alignment: Alignment.centerRight,
              padding: const EdgeInsets.only(right: 20.0),
              color: OmiColors.danger,
              child: const Icon(Icons.delete, color: Colors.white),
            ),
            onDismissed: (direction) {},
            child: block.wals.length > 1 ? _blockRow(block, start) : _walRow(wal, start, showDay: false),
          ),
          if (!isLast) _rowDivider,
        ],
      ),
    );
  }

  Widget _blockRow(RecordingBlock block, DateTime? start) {
    final state = block.state;
    final (color, label) = _rowLabel(block.representative, block: block.wals);
    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () => _showBlockFiles(block, start),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _recordingTitle(start, block.seconds, showDay: false),
                      style: _rowTitleStyle(synced: state == WalSyncDisplayState.synced),
                    ),
                    const SizedBox(height: 3),
                    // Wraps in full: at the largest text size two lines cut off "Uploads waiting on the server".
                    Text(label, style: _rowSubtitleStyle(color)),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              if (state != WalSyncDisplayState.outsideRecoveryWindow) _blockTrailing(block, state),
            ]),
            if (state == WalSyncDisplayState.outsideRecoveryWindow) ...[
              const SizedBox(height: 8),
              TooOldRecordingHelp(
                onDownload: () => _shareRecording(context.read<SyncProvider>(), block.wals),
                onDelete: () => _confirmDeleteWals(block.wals),
              ),
            ],
          ],
        ),
      ),
    );
  }

  /// The row's one action, for the whole recording: Try again re-sends the files that can still
  /// go, Delete removes a recording nothing can move forward. Mixed or healthy blocks open.
  Widget _blockTrailing(RecordingBlock block, WalSyncDisplayState state) {
    if (state == WalSyncDisplayState.syncing) return const OmiSpinner(size: OmiSpinnerSize.small);
    if (block.wals.any(walRetryCanHelpOrRetrying)) {
      return OmiButton.secondary(
        label: context.l10n.tryAgain,
        size: OmiButtonSize.compact,
        onPressed: () async {
          final sync = context.read<SyncProvider>();
          for (final wal in block.wals.where(walRetryCanHelpOrRetrying)) {
            await sync.syncWal(wal);
          }
        },
      );
    }
    if (block.wals.every((w) => _isUnsyncableState(w))) {
      return OmiButton.destructive(
        label: context.l10n.delete,
        size: OmiButtonSize.compact,
        onPressed: () => _confirmDeleteWals(block.wals),
      );
    }
    return FaIcon(FontAwesomeIcons.chevronRight, color: OmiColors.textTertiary, size: 12);
  }

  // One title, subtitle and divider for file rows and recording rows, so the two never drift.
  static Widget get _rowDivider => Divider(height: 1, color: OmiColors.surface2, indent: 16, endIndent: 16);

  static TextStyle _rowTitleStyle({required bool synced}) => TextStyle(
        color: synced ? OmiColors.textTertiary : OmiColors.textPrimary,
        fontSize: 15,
        fontWeight: FontWeight.w500,
      );

  static TextStyle _rowSubtitleStyle(Color color) => TextStyle(color: color, fontSize: 12, fontWeight: FontWeight.w400);

  /// The list sits under day labels, so its rows drop the day; the files sheet keeps it.
  String _recordingTitle(DateTime? date, int? seconds, {required bool showDay}) {
    final dates = OmiDateFormat.of(context);
    return [
      if (date != null) ...[
        if (showDay) dates.dayHeader(date),
        dates.time(date),
      ] else if (showDay || seconds == null)
        context.l10n.onTheWayNoDate,
      if (seconds != null) OmiDuration.compact(seconds, context.l10n),
    ].join(' · ');
  }

  /// The files behind one recording, each with its own row, detail page and actions.
  void _showBlockFiles(RecordingBlock block, DateTime? start) {
    final ids = block.wals.map((w) => '${w.id}#${w.storage.name}').toSet();
    final sync = context.read<SyncProvider>();
    final nowSeconds = clock.now().millisecondsSinceEpoch ~/ 1000;
    showOmiSheet<void>(
      context: context,
      title: _recordingTitle(start, block.seconds, showDay: true),
      // The page's provider, not a lookup from the sheet's own route.
      builder: (sheetContext) => ListenableBuilder(
        listenable: Listenable.merge([sync, _held]),
        builder: (_, __) {
          final wals = sync.displaySortedWals.where((w) => ids.contains('${w.id}#${w.storage.name}')).toList();
          // Older history rows are not in the provider's list: keep the block's own while still loaded.
          final history = sync.syncedHistory;
          if (history != null) wals.addAll(block.wals.where(history.holds));
          if (wals.isEmpty) return const SizedBox.shrink();
          // Audio still on the device has nothing on the phone to share yet.
          final onPhone = wals.where((w) => w.storage != WalStorage.sdcard && sync.canPlayOrShareWal(w)).toList();
          return ConstrainedBox(
            constraints: BoxConstraints(maxHeight: MediaQuery.of(sheetContext).size.height * 0.7),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (onPhone.isNotEmpty)
                  OmiSettingsRow(
                    leading: const Icon(Icons.ios_share_rounded),
                    title: context.l10n.shareRecording,
                    showChevron: false,
                    onTap: () => _shareRecording(sync, onPhone),
                  ),
                Flexible(
                  child: ListView.separated(
                    shrinkWrap: true,
                    itemCount: wals.length,
                    separatorBuilder: (_, __) => _rowDivider,
                    itemBuilder: (_, i) => _walRow(
                      wals[i],
                      recordingDisplayDate(wals[i].timerStart, nowSeconds: nowSeconds),
                      showDay: true,
                    ),
                  ),
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  /// The whole recording as one audio file, instead of one share per short file.
  Future<void> _shareRecording(SyncProvider sync, List<Wal> wals) async {
    try {
      await sync.shareRecordingAsWav(wals);
    } catch (e) {
      Logger.error('Offline Sync: failed to share recording audio: $e');
      if (mounted) OmiFeedback.error(context, context.l10n.audioPlaybackFailed);
    }
  }

  /// Bar fraction for the recording that is actually leaving the device.
  /// Phone-local "Waiting to sync" rows stay null so they do not grow a bar.
  /// Percent and speed are not returned here; those stay on the status card.
  double? _rowDownloadFraction(Wal wal) {
    final sync = context.read<SyncProvider>();
    if (!sync.syncState.isSyncing || sync.syncState.phase != SyncPhase.downloadingFromDevice) return null;
    final onDevice = wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage;
    if (!onDevice || wal.status != WalStatus.miss) return null;
    if (wal.deviceDownloadFraction != null) return wal.deviceDownloadFraction;
    if (wal.isSyncing) return sync.syncState.progress;
    if (wal.syncDisplayState != WalSyncDisplayState.waiting) return null;
    final peers = sync.allWals.where(
      (w) => (w.storage == WalStorage.sdcard || w.storage == WalStorage.flashPage) && w.status == WalStatus.miss,
    );
    if (peers.length == 1 && peers.first.id == wal.id) return sync.syncState.progress;
    return null;
  }

  Widget _walRow(Wal wal, DateTime? start, {required bool showDay}) {
    final state = wal.syncDisplayState;
    final (color, label) = _rowLabel(wal);
    final isSynced = state == WalSyncDisplayState.synced;

    return GestureDetector(
      behavior: HitTestBehavior.opaque,
      onTap: () {
        final syncProvider = context.read<SyncProvider>();
        if (syncProvider.isSyncing && wal.storage == WalStorage.sdcard) {
          OmiFeedback.info(context, context.l10n.syncInProgress);
          return;
        }
        routeToPage(context, WalItemDetailPage(wal: wal));
      },
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      _recordingTitle(start, wal.seconds > 0 ? wal.seconds : null, showDay: showDay),
                      style: _rowTitleStyle(synced: isSynced),
                    ),
                    const SizedBox(height: 3),
                    // Wraps in full: at the largest text size two lines cut off "Uploads waiting on the server".
                    Text(label, style: _rowSubtitleStyle(color)),
                    if (_rowDownloadFraction(wal) != null) ...[
                      const SizedBox(height: 8),
                      DeviceDownloadMeter(
                        fraction: _rowDownloadFraction(wal)!,
                        showReadout: false,
                        barHeight: 4,
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(width: 10),
              if (state != WalSyncDisplayState.outsideRecoveryWindow) _rowTrailing(wal, state),
            ]),
            if (state == WalSyncDisplayState.outsideRecoveryWindow) ...[
              const SizedBox(height: 8),
              TooOldRecordingHelp(
                onDownload: () => _shareRecording(context.read<SyncProvider>(), [wal]),
                onDelete: () => _confirmDeleteWal(wal),
              ),
            ],
          ],
        ),
      ),
    );
  }

  (Color, String) _rowLabel(Wal wal, {List<Wal>? block}) {
    // Kept for the owner's own upload: no automatic retry runs, so it never reads as retrying.
    final held = heldRowLabel(block ?? [wal], _held, context.l10n);
    if (held != null) {
      if (held.label != null) return (OmiColors.textTertiary, held.label!);
      block = held.automatic;
      wal = RecordingBlock(block).representative;
    }
    // The server kept these files on the phone and the gate never sends them again: no wait or
    // retry label. A mixed recording keeps the label of the files that can still go.
    final parked = (block ?? [wal]).where(_uploadParked).toList();
    if (parked.isNotEmpty) {
      if (parked.length == (block ?? [wal]).length) {
        final l = context.l10n;
        final onPhone = parked.every((w) => w.storage == WalStorage.disk);
        return (
          OmiColors.textSecondary,
          onPhone ? '${l.syncDetailsCouldNotUpload} · ${l.phoneOnlySheetTitle}' : l.syncDetailsCouldNotUpload
        );
      }
      block = (block ?? [wal]).where((w) => !_uploadParked(w)).toList();
      wal = RecordingBlock(block).representative;
    }
    // Listed as synced, but the server produced no conversation from it.
    if (wal.serverHeld) return (OmiColors.textTertiary, context.l10n.transcriptionUnavailable);
    // Held for the monthly allowance, as the server last said: it waits in any month.
    if (wal.status == WalStatus.uploaded && wal.allowanceHeldByServer) {
      return (OmiColors.textSecondary, context.l10n.heldAudioWaitingStatus);
    }
    if (wal.status == WalStatus.uploaded && !wal.countsAsPendingWork()) {
      final label = walsAwaitServerConfirmation(block ?? [wal])
          ? context.l10n.deviceUploadsWaitingOnServer
          : context.l10n.syncDetailsTranscribing;
      return (OmiColors.textSecondary, label);
    }
    if ((block ?? [wal]).every((w) => w.processing.isPhonePending)) {
      return (OmiColors.textTertiary, context.l10n.storageOnThisPhone);
    }
    final state = wal.syncDisplayState;
    var (color, _, label) = _rowVisual(state, rejectionReason: wal.uploadRejectionReason);
    final off = autoUploadOffShown(syncing: context.read<SyncProvider>().syncState.isSyncing);
    if (state == WalSyncDisplayState.waiting) {
      label = walWaitingLabel(block ?? [wal], context.l10n, off);
    } else if (state == WalSyncDisplayState.retrying && off != null && (block ?? [wal]).any(walWaitsForManualSync)) {
      // No retry starts by itself while automatic upload is off.
      (color, label) = (OmiColors.textTertiary, context.l10n.syncStatusAutoUploadOff);
    }
    // On-device WALs surface their transfer state instead of "Waiting to sync".
    final onDevice = wal.storage == WalStorage.sdcard || wal.storage == WalStorage.flashPage;
    if (state == WalSyncDisplayState.waiting && onDevice) {
      final phase = context.read<SyncProvider>().syncState.phase;
      label = phase == SyncPhase.downloadingFromDevice
          ? context.l10n.syncStatusDownloadingFromDevice
          : context.l10n.syncStatusOnDevice;
    }
    return (color, label);
  }

  Widget _rowTrailing(Wal wal, WalSyncDisplayState state) {
    if (state == WalSyncDisplayState.syncing) {
      // A row leaving the device draws its download meter; no spinner beside it.
      return _rowDownloadFraction(wal) != null ? const SizedBox.shrink() : const OmiSpinner(size: OmiSpinnerSize.small);
    }
    if (walRetryCanHelpOrRetrying(wal)) {
      return OmiButton.secondary(
        label: context.l10n.tryAgain,
        size: OmiButtonSize.compact,
        onPressed: () => context.read<SyncProvider>().syncWal(wal),
      );
    }
    // Nothing can move these forward, so the only honest action is removal.
    // Swipe-to-delete already works, but it is invisible: without a labelled
    // control the needs-attention banner reads as permanent chores.
    if (_isUnsyncableState(wal)) {
      return OmiButton.destructive(
        label: context.l10n.delete,
        size: OmiButtonSize.compact,
        onPressed: () => _confirmDeleteWal(wal),
      );
    }
    return FaIcon(FontAwesomeIcons.chevronRight, color: OmiColors.textTertiary, size: 12);
  }

  /// A member a deliberate Retry may still move: a retryable state (spent
  /// budget or a request refusal a server-side fix can unblock) that is not
  /// the deterministic too-large refusal — the same bytes are the same size —
  /// and not a local-only recording.
  static bool walRetryCanHelpOrRetrying(Wal wal) =>
      !wal.onDeviceOnly &&
      wal.uploadRejectionReason != WalUploadRejection.tooLarge &&
      (isRetryableSyncState(wal.syncDisplayState) || wal.syncDisplayState == WalSyncDisplayState.retrying) &&
      (wal.status != WalStatus.miss || SyncUploadGate.instance.isFileParkedLoaded(wal.filePath) == false);

  /// A typed 409 kept this file on the phone and the upload gate never sends it again, so no
  /// Retry can move it. Reads the gate's loaded parks, no disk; unknown until they are loaded.
  static bool _uploadParked(Wal wal) =>
      wal.status == WalStatus.miss && SyncUploadGate.instance.isFileParkedLoaded(wal.filePath) == true;

  // Parked files and the counts derived from them, kept until the rows, the parks or the account change.
  Object? _parksKey;
  ({Set<Wal> parked, int parkedCount, int otherAttention, bool resolved}) _parks =
      (parked: const {}, parkedCount: 0, otherAttention: 0, resolved: false);

  ({Set<Wal> parked, int parkedCount, int otherAttention, bool resolved}) _parksOf(SyncProvider p) {
    final gate = SyncUploadGate.instance;
    final views = p.derivedWals;
    final key = (views, views.recordingRevision, gate.parkRevision.value, SharedPreferencesUtil().uid, _pending.rows);
    if (key == _parksKey) return _parks;
    final resolved = gate.parksResolved;
    final parked = resolved ? _pending.rows.expand((r) => r.wals).where(_uploadParked).toSet() : const <Wal>{};
    // As its row: a recording counts as parked once every file in it is parked.
    final parkedCount = parked.isEmpty ? 0 : _pending.rows.where((r) => r.wals.every(parked.contains)).length;
    final otherAttention = parked.isEmpty
        ? _pending.attentionCount
        : groupRecordingBlocks(views.attention.where((w) => !parked.contains(w)).toList()).length;
    _parksKey = resolved ? key : null;
    return _parks = (parked: parked, parkedCount: parkedCount, otherAttention: otherAttention, resolved: resolved);
  }

  /// Confirmed audio/window verdicts no upload can resolve, plus the
  /// deterministic too-large refusal. Spent budgets and other request
  /// refusals deliberately remain outside this set: they keep Retry.
  static bool _isUnsyncableState(Wal wal) {
    final state = wal.syncDisplayState;
    return state == WalSyncDisplayState.corrupted ||
        state == WalSyncDisplayState.outsideRecoveryWindow ||
        state == WalSyncDisplayState.unsupportedAudio ||
        (state == WalSyncDisplayState.uploadRejected);
  }

  Future<void> _confirmDeleteWals(List<Wal> wals) async {
    final syncProvider = context.read<SyncProvider>();
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.deleteRecording,
      message: context.l10n.thisCannotBeUndone,
      confirmLabel: context.l10n.delete,
      destructive: true,
    );
    if (!confirmed || !mounted) return;
    await _deleteWalsVerified(syncProvider, wals);
  }

  Future<void> _confirmDeleteWal(Wal wal) => _confirmDeleteWals([wal]);

  Future<bool> _deleteWalsVerified(SyncProvider provider, List<Wal> wals) async {
    final firmware = context.read<DeviceProvider>().currentFirmwareVersion;
    var failed = false;
    final l10n = context.l10n;
    for (final wal in wals) {
      try {
        final serverCancel = await provider.deleteWal(wal);
        if (mounted) showWalServerDeleteNotice(context, serverCancel, l10n);
      } catch (e) {
        failed = true;
        Logger.debug('Offline Sync delete failed: $e');
      }
    }
    // A device-backed file must stay absent from a fresh listing too.
    if (wals.any((w) => w.storage != WalStorage.disk && w.storage != WalStorage.mem)) {
      await provider.discoverDeviceWals(firmwareVersion: firmware);
    }
    final remaining = wals.any((item) => provider.allWals.any((w) => w.id == item.id && w.storage == item.storage));
    if ((failed || remaining) && mounted) OmiFeedback.error(context, context.l10n.failedToDeleteSomeItems);
    return !failed && !remaining;
  }

  /// Row subtitle (color, icon, label). Colors stay restrained: neutral for
  /// active, waiting and auto-retry (the audio is safe), red for failed or
  /// corrupted.
  (Color, FaIconData, String) _rowVisual(WalSyncDisplayState state, {String? rejectionReason}) {
    switch (state) {
      case WalSyncDisplayState.synced:
        return (OmiColors.textTertiary, FontAwesomeIcons.cloudArrowUp, context.l10n.statusProcessed);
      case WalSyncDisplayState.syncing:
        return (OmiColors.textSecondary, FontAwesomeIcons.arrowsRotate, context.l10n.syncStatusBackingUp);
      case WalSyncDisplayState.uploaded:
        return (OmiColors.textSecondary, FontAwesomeIcons.cloud, context.l10n.syncDetailsTranscribing);
      case WalSyncDisplayState.waiting:
        return (OmiColors.textTertiary, FontAwesomeIcons.cloudArrowUp, context.l10n.syncStatusWaiting);
      case WalSyncDisplayState.retrying:
        return (OmiColors.textSecondary, FontAwesomeIcons.arrowsRotate, context.l10n.syncStatusRetrying);
      case WalSyncDisplayState.failed:
        return (OmiColors.danger, FontAwesomeIcons.circleExclamation, context.l10n.syncStatusFailed);
      case WalSyncDisplayState.corrupted:
        return (OmiColors.danger, FontAwesomeIcons.triangleExclamation, context.l10n.syncStatusFileUnavailable);
      case WalSyncDisplayState.outsideRecoveryWindow:
        return (OmiColors.danger, FontAwesomeIcons.clockRotateLeft, context.l10n.syncStatusTooOld);
      case WalSyncDisplayState.unsupportedAudio:
        return (OmiColors.danger, FontAwesomeIcons.fileCircleExclamation, context.l10n.syncStatusUnsupportedAudio);
      case WalSyncDisplayState.uploadRejected:
        // Which refusal it was, in On the Way's words.
        return (
          OmiColors.danger,
          FontAwesomeIcons.circleExclamation,
          walAttentionLabel(state, context.l10n, rejectionReason: rejectionReason)
        );
    }
  }

  // ─────────────────────────────────────────
  // Info bottom sheet
  // ─────────────────────────────────────────

  void _showInfoSheet(BuildContext context) {
    final l = context.l10n;
    showOmiSheet<void>(
      context: context,
      title: l.howSyncingWorks,
      padding: const EdgeInsets.fromLTRB(OmiSpacing.xl, OmiSpacing.xxs, OmiSpacing.xl, OmiSpacing.xl),
      builder: (context) {
        return SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(l.syncFlowIntro, style: TextStyle(color: OmiColors.textSecondary, fontSize: 14, height: 1.45)),
              const SizedBox(height: 22),
              _syncFlowStep(1, l.syncStepUpload, l.syncStepUploadDesc),
              const SizedBox(height: 16),
              _syncFlowStep(2, l.syncStepProcess, l.syncStepProcessDesc),
              const SizedBox(height: 16),
              _syncFlowStep(3, l.syncStepBackedUp, l.syncStepBackedUpDesc),
              const SizedBox(height: 22),
              Text(l.syncFailureFootnote, style: TextStyle(color: OmiColors.textTertiary, fontSize: 13, height: 1.45)),
            ],
          ),
        );
      },
    );
  }

  Widget _syncFlowStep(int n, String title, String desc) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        SizedBox(
          width: 22,
          child: Text(
            '$n.',
            style: OmiType.subhead.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w600),
          ),
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style: TextStyle(color: OmiColors.textPrimary, fontSize: 15, fontWeight: FontWeight.w500),
              ),
              const SizedBox(height: 3),
              Text(desc, style: TextStyle(color: OmiColors.textSecondary, fontSize: 13, height: 1.45)),
            ],
          ),
        ),
      ],
    );
  }

  // ─────────────────────────────────────────
  // Manage storage
  // ─────────────────────────────────────────

  void _showManageStorageSheet(BuildContext context, SyncProvider provider) {
    final amounts = provider.storageAmounts;
    // Read before the sheet's async callbacks run, so no handler reaches
    // through a BuildContext across an await.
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
        // The storage card renders the ring status read when the page opened;
        // re-read it after every clear (including a partial one).
        afterClear: deviceProvider.refreshRingStorageStatus,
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
        footer: SharedPreferencesUtil().localAudioRetention == SharedPreferencesUtil.localAudioRecent
            ? null
            : _AutoRemoveRow(
                initialValue: SharedPreferencesUtil().autoRemoveSyncedCopies,
                onChanged: (value) async {
                  SharedPreferencesUtil().autoRemoveSyncedCopies = value;
                  if (value) {
                    // Apply immediately: expired copies should not wait for the next
                    // sync pass or app restart.
                    await provider.applySyncedCopyRetention();
                  }
                  if (mounted) setState(() {});
                },
              ),
      ),
    );
  }

  // ─────────────────────────────────────────
  // Helpers
  // ─────────────────────────────────────────

  void _confirmCancel(BuildContext context, SyncProvider syncProvider) async {
    final confirmed = await showOmiConfirm(
      context,
      title: context.l10n.cancelSyncQuestion,
      message: context.l10n.filesDownloadedUploadedNextTime,
      confirmLabel: context.l10n.cancelSync,
      cancelLabel: context.l10n.keepSyncing,
      destructive: true,
    );
    if (confirmed) {
      syncProvider.cancelSync();
    }
  }
}

/// The auto-remove preference, surfaced beside the clear actions it governs so
/// the two ways of reclaiming synced-copy space read as one set. Persists
/// through [SharedPreferencesUtil.autoRemoveSyncedCopies]; both this sheet and
/// the Offline Sync settings page write the same key, and each rereads it on
/// build so neither can drift from the stored value. The row holds the tapped
/// value itself: the sheet around it is stateless and does not rebuild when
/// only the switch flips, so without local state the knob would snap back
/// while the stored preference had already changed.
class _AutoRemoveRow extends StatefulWidget {
  final bool initialValue;
  final ValueChanged<bool> onChanged;

  const _AutoRemoveRow({required this.initialValue, required this.onChanged});

  @override
  State<_AutoRemoveRow> createState() => _AutoRemoveRowState();
}

class _AutoRemoveRowState extends State<_AutoRemoveRow> {
  late bool _value = widget.initialValue;

  @override
  Widget build(BuildContext context) {
    final days = SharedPreferencesUtil().autoRemoveSyncedCopiesDays;
    // Drawn inside the uploaded-audio group, which owns the background.
    return OmiSettingsRow.toggle(
      leading: const Icon(Icons.auto_delete_outlined),
      title: context.l10n.autoRemoveSyncedCopiesTitle,
      subtitle: context.l10n.autoRemoveSyncedCopiesDays(days),
      value: _value,
      onChanged: (value) {
        setState(() => _value = value);
        widget.onChanged(value);
      },
    );
  }
}

sealed class _DayItem {}

class _DayLabel extends _DayItem {
  _DayLabel(this.day);

  /// Null for recordings whose clock can't name a day.
  final DateTime? day;
}

class _DayRow extends _DayItem {
  _DayRow(this.block, this.start, {required this.isFirst, required this.isLast});
  final RecordingBlock block;
  final DateTime? start;
  final bool isFirst;
  final bool isLast;
}
