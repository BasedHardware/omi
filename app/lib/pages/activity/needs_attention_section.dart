import 'package:flutter/material.dart';

import 'package:flutter/semantics.dart' show CustomSemanticsAction;

import 'package:provider/provider.dart';

import 'package:omi/pages/activity/seen_on_screen.dart';
import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/pages/chat/widgets/content_blocks/conversation_link_blocks.dart';
import 'package:omi/pages/conversations/home_rows.dart' show isFailedConversation;
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/widgets/live_capture_card.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// Work that could not finish, in the Activity log's Processing history: conversations the server
/// gave up summarizing (with Try Again) and recordings that could not be processed (opening Offline
/// Sync, which owns their retry). Rows are quiet history, with neutral glyphs and no warning colour.
///
/// Capture problems are listed here too, read from the capture wedge monitor: a pendant that stopped
/// sending audio, a full phone disk pausing recordings (Home's alert card also speaks for it), an
/// upload stalled long enough to need attention, and a sync pipeline silent for a full day (the
/// watchdog's stall, the one the local notification also speaks for, #15501). The storage, upload
/// and sync-stall rows open Offline Sync, which owns storage management and retry; the link row
/// reconnects in place.
class NeedsAttentionSection extends StatefulWidget {
  const NeedsAttentionSection({
    super.key,
    required this.store,
    this.syncProvider,
    this.captureMonitor,
    this.openConversation,
    this.failedConversations = const [],
    this.reprocess,
  });

  final PendingWorkStore store;
  final List<ServerConversation> failedConversations;
  final Future<ReprocessResult> Function(String id)? reprocess;

  /// Injectable for tests; defaults to the app provider when one is in scope.
  final SyncProvider? syncProvider;

  /// Injectable for tests; defaults to [CaptureWedgeMonitor.instance].
  final CaptureWedgeMonitor? captureMonitor;

  /// Injectable for tests; defaults to opening the conversation detail page.
  final Future<void> Function(BuildContext context, String conversationId)? openConversation;

  /// Whether the section draws anything for this state.
  static bool hasContent(PendingWorkStore store, SyncProvider? sync,
          [CaptureWedgeMonitor? monitor, List<ServerConversation> failed = const []]) =>
      failed.isNotEmpty ||
      store.attention.isNotEmpty ||
      _recordingCount(sync) > 0 ||
      _failingRecordings(sync) > 0 ||
      monitor?.hasCaptureAttention == true;

  /// Recordings kept on the phone while uploads fail with a server or account error; 0 otherwise.
  static int _failingRecordings(SyncProvider? sync) => sync == null || !sync.uploadsFailing
      ? 0
      : sync.custodyOwnerEnabled
          ? sync.audioBacklog.phoneCount
          : sync.pipelineStatus(online: true).phoneRecordings;

  static int _recordingCount(SyncProvider? sync) =>
      sync == null ? 0 : groupRecordingBlocks(SyncPendingWork.attention(sync)).length;

  @override
  State<NeedsAttentionSection> createState() => _NeedsAttentionSectionState();
}

class _NeedsAttentionSectionState extends State<NeedsAttentionSection> {
  AllowanceBlockPresentation? _heldAllowancePresentation;

  @override
  Widget build(BuildContext context) {
    final sync = widget.syncProvider ?? context.watch<SyncProvider?>();
    final monitor = widget.captureMonitor ?? CaptureWedgeMonitor.instance;
    final store = widget.store;
    final failedConversations = widget.failedConversations;
    final hasEligibleHeld = context.select<UsageProvider?, bool>(
      (usage) => failedConversations.any((c) => _offersHeldRecordingUpgrade(c, usage)),
    );
    if (hasEligibleHeld) {
      _heldAllowancePresentation ??= AllowanceBlockPresentation();
    } else {
      _heldAllowancePresentation = null;
    }
    return ListenableBuilder(
      listenable: Listenable.merge([store, monitor]),
      builder: (context, _) {
        if (!NeedsAttentionSection.hasContent(store, sync, monitor, failedConversations)) {
          return const SizedBox.shrink();
        }
        final l = context.l10n;
        final dates = OmiDateFormat.of(context);
        final recordings = NeedsAttentionSection._recordingCount(sync);
        final storage = monitor.storageAtRisk;
        final upload = monitor.uploadStall;
        final backlog = upload != null && sync != null && sync.custodyOwnerEnabled ? sync.audioBacklog : null;
        final pending = backlog != null && !backlog.isLoading ? backlog : null;
        final pendingSeconds = pending?.phoneSeconds ?? upload?.pendingSeconds ?? 0;
        final failingRecordings = NeedsAttentionSection._failingRecordings(sync);
        final syncSilence = monitor.syncSilence;
        final acute = monitor.acuteEpisode;
        final ingressFailure = acute?.trigger == CaptureWedgeMonitor.triggerIngressRecoveryFailed;
        // "Still recording on your Omi" only where the pendant is off the link and keeps audio on
        // the device. A pendant that is connected but silent may be discarding live frames, and an
        // exhausted ingress recovery proves ingress, not durability (INV-CAP-1): no claim for either.
        final retentionPlausible =
            acute != null && !ingressFailure && acute.trigger != CaptureWedgeMonitor.triggerConnectedNoBytes;
        final retryable = store.attention.where((i) => i.canRetry);
        final retryAll = retryable.length > 1
            ? OmiButton.tertiary(
                key: const Key('activity_retry_all'),
                label: l.activityRetryAll,
                onPressed: store.retryAll,
              )
            : null;
        return Column(
          key: const Key('activity_needs_attention'),
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            if (retryAll != null) Align(alignment: AlignmentDirectional.centerEnd, child: retryAll),
            Material(
              color: OmiColors.surface1,
              borderRadius: OmiRadius.xlAll,
              clipBehavior: Clip.antiAlias,
              child: Column(
                children: [
                  for (final (index, item) in store.attention.indexed) ...[
                    if (index > 0) Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    _AttentionRow(
                      key: ValueKey('activity_attention_${item.id}'),
                      dismissKey: ValueKey('activity_attention_dismiss_${item.id}'),
                      onDismiss: () => store.dismiss(item),
                      title: item.title ??
                          (item.notesOnly || item.kind == 'conversation_summary_failed'
                              ? l.attentionSummaryFailed
                              : l.activityNeedsAttention),
                      subtitle: [
                        if (item.title != null && (item.notesOnly || item.kind == 'conversation_summary_failed'))
                          l.attentionSummaryFailed,
                        if (store.retryErrors.contains(item.id)) l.somethingWentWrong,
                        if (item.startedAt != null) dates.time(item.startedAt!.toLocal()),
                      ].join(' · '),
                      busy: item.retryState == AttentionRetryState.inProgress,
                      retryLabel: item.notesOnly ? l.attentionRerunNotes : null,
                      onRetry: item.canRetry ? () => store.retry(item) : null,
                      onTap: item.conversationId == null
                          ? null
                          : () => (widget.openConversation ?? _openConversation)(context, item.conversationId!),
                    ),
                  ],
                  for (final (index, conversation) in failedConversations.indexed) ...[
                    if (store.attention.isNotEmpty || index > 0)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    _FailedConversationRow(
                      key: ValueKey('activity_failed_${conversation.id}'),
                      conversation: conversation,
                      reprocess: widget.reprocess,
                      heldPresentation: _heldAllowancePresentation,
                      openConversation: widget.openConversation ?? _openConversation,
                    ),
                  ],
                  if (recordings > 0) ...[
                    if (store.attention.isNotEmpty || failedConversations.isNotEmpty)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    _RecordingsRow(store: store, sync: sync!, recordings: recordings),
                  ],
                  if (acute != null) ...[
                    if (store.attention.isNotEmpty || failedConversations.isNotEmpty || recordings > 0)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    // The acute link episode, the one capture problem with an in-place fix:
                    // tapping reconnects (the same retry as the live page), it never navigates.
                    // An exhausted ingress recovery has no Dart retry and no audio-saved claim
                    // (INV-CAP-1); its row explains instead.
                    _CaptureAttentionRow(
                      key: const Key('activity_attention_capture_link'),
                      icon: Icons.bluetooth_disabled,
                      title: ingressFailure ? l.captureIngressNeedsReconnect : l.captureRecoveryBannerTitle,
                      subtitle: retentionPlausible ? l.activityAttentionLinkStalledSubtitle : '',
                      actionLabel: ingressFailure ? null : l.reconnect,
                      onTap: ingressFailure
                          ? () => LiveCaptureCard.showDetails(context,
                              title: l.captureIngressNeedsReconnect,
                              explanation: l.captureIngressNeedsReconnectExplanation)
                          : () {
                              monitor.onRecoveryActioned(surface: 'activity');
                              monitor.retryVisibleEpisode();
                            },
                    ),
                  ],
                  if (storage != null) ...[
                    if (store.attention.isNotEmpty || failedConversations.isNotEmpty || recordings > 0 || acute != null)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    _CaptureAttentionRow(
                      key: const Key('activity_attention_storage'),
                      icon: Icons.sd_storage_outlined,
                      // blockedCount counts admission attempts, not recordings:
                      // one recording's repeated retries must not read as many
                      // paused recordings, so the row names no count. The title
                      // names the condition the retention risk proved: a failed
                      // free-space probe is not a full disk.
                      title: storage.isEarlyWarning
                          ? l.captureStorageAlmostFull
                          : storage.reason == 'disk_space_unknown'
                              ? l.activityAttentionStorageUnknownTitle
                              : l.capturePhoneStorageFull,
                      subtitle: storage.isEarlyWarning ? l.phoneStorage : l.activityAttentionStorageSubtitle,
                      onTap: sync == null ? null : () => openOfflineSyncDetails(context, sync, phoneLocal: true),
                    ),
                  ],
                  if (upload != null || failingRecordings > 0) ...[
                    if (store.attention.isNotEmpty ||
                        failedConversations.isNotEmpty ||
                        recordings > 0 ||
                        acute != null ||
                        storage != null)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    _CaptureAttentionRow(
                      key: const Key('activity_attention_upload_stalled'),
                      icon: Icons.cloud_upload_outlined,
                      // A server or account error is named as one, before the two-hour stall.
                      title: failingRecordings > 0 ? l.uploadsNotGoingThrough : l.activityAttentionUploadStalledTitle,
                      subtitle: failingRecordings > 0
                          ? l.uploadsSafeOnPhone(failingRecordings)
                          : [
                              l.activityAttentionUploadRecordings(pending?.phoneCount ?? upload!.pendingCount),
                              // The kept-audio length, compact: "5 recordings waiting · 47m".
                              if (pendingSeconds > 0) OmiDuration.compact(pendingSeconds, l),
                            ].join(' · '),
                      onTap: sync == null ? null : () => openOfflineSyncDetails(context, sync, phoneLocal: true),
                    ),
                  ],
                  if (syncSilence != null) ...[
                    if (store.attention.isNotEmpty ||
                        recordings > 0 ||
                        acute != null ||
                        storage != null ||
                        upload != null ||
                        failingRecordings > 0)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    // The watchdog's sustained stall: nothing has flowed for a full day, so the
                    // row points at Offline Sync like its slow-burn neighbors; the local
                    // notification (same condition) reaches the reader who never opens the app.
                    _CaptureAttentionRow(
                      key: const Key('activity_attention_sync_stalled'),
                      icon: Icons.cloud_off_rounded,
                      title: l.activityAttentionSyncStalledTitle,
                      subtitle: l.activityAttentionSyncStalledSubtitle(
                        DateTime.now().difference(syncSilence.since).inHours,
                      ),
                      onTap: sync == null ? null : () => openOfflineSyncDetails(context, sync),
                    ),
                  ],
                ],
              ),
            ),
          ],
        );
      },
    );
  }

  static Future<void> _openConversation(BuildContext context, String conversationId) async {
    await openChatBlockConversation(context, conversationId: conversationId);
  }
}

/// The recordings that need attention, in one row. Failures the signed-in owner can retry count as
/// seen once the row is on screen.
class _RecordingsRow extends StatelessWidget {
  const _RecordingsRow({required this.store, required this.sync, required this.recordings});

  final PendingWorkStore store;
  final SyncProvider sync;
  final int recordings;

  @override
  Widget build(BuildContext context) {
    final row = _AttentionRow(
      key: const Key('activity_attention_recordings'),
      title: context.l10n.syncCardNeedsAttention(recordings),
      subtitle: context.l10n.syncDetailsTitle,
      busy: false,
      onRetry: null,
      onTap: () {
        if (ModalRoute.isCurrentOf(context) == false) return;
        // Read at tap time: the live owner's retryable phone file opens Offline Sync even while an
        // unrelated recording waits on a disconnected wearable. Device-only work keeps the gate.
        openOfflineSyncDetails(context, sync,
            phoneLocal: ownerHasPhoneRetry(sync.derivedWals, store.session?.ownerUid));
      },
    );
    // The cached uid can be written after the session change that reset the store.
    return StreamBuilder<void>(
      stream: SharedPreferencesUtil().accountBtDeviceChanges,
      builder: (context, _) => ValueListenableBuilder<int>(
        valueListenable: store.failedConversationsSeen,
        builder: (context, _, __) {
          final session = store.session;
          final failed = failedRecordings(sync.derivedWals, session?.ownerUid);
          return SeenOnScreen(
            onSeen: store.hasUnseenFailedRecording(failed)
                ? () => store.markFailedRecordingsSeen(failed, session: session)
                : null,
            child: row,
          );
        },
      ),
    );
  }
}

bool _offersHeldRecordingUpgrade(ServerConversation conversation, UsageProvider? usage) {
  return usage?.hasAllowanceLeft != true && heldRecordingUpgradeLimitMinutes(conversation, usage) != null;
}

/// Whether [c] failed in a way Try Again can change: not waiting on the plan's allowance, not
/// already admitted for transcription, and not already sent back for transcription from this phone.
bool canRetryFailedConversation(ServerConversation c) =>
    (isFailedConversation(c) || c.showsSummaryRetry) &&
    !c.isTranscriptionAllowanceHeld &&
    !c.isAdmittedForTranscription &&
    !TranscriptionPendingConversations.shows(c);

/// Try Again for a failed conversation: the existing fenced reprocess endpoint, with its answer
/// applied to Home's list (a finished conversation, or the server's waiting state). Shows the
/// error toast itself when the retry does not take.
Future<void> retryFailedConversation(
  BuildContext context,
  String conversationId, {
  Future<ReprocessResult> Function(String)? reprocess,
}) async {
  try {
    final result = await (reprocess ?? reProcessConversationServer)(conversationId);
    if (!context.mounted) return;
    switch (result) {
      case ReprocessSuccess(:final conversation):
        context.read<ConversationProvider?>()?.applyConversationReprocessResult(conversation);
      // Not an error: the row shows the server's waiting state, or the not-transcribed status.
      case ReprocessTranscriptionPending(conversation: final waiting?):
        context.read<ConversationProvider?>()?.applyConversationReprocessResult(waiting);
      case ReprocessTranscriptionPending():
        TranscriptionPendingConversations.mark(conversationId);
      default:
        OmiFeedback.error(context, context.l10n.somethingWentWrong);
    }
  } catch (_) {
    if (context.mounted) OmiFeedback.error(context, context.l10n.somethingWentWrong);
  }
}

/// These failures are read projections, so retry uses the existing fenced
/// conversation reprocess endpoint. Ledger-backed failures retain keyed retries.
class _FailedConversationRow extends StatefulWidget {
  const _FailedConversationRow({
    super.key,
    required this.conversation,
    required this.openConversation,
    this.reprocess,
    this.heldPresentation,
  });
  final ServerConversation conversation;
  final AllowanceBlockPresentation? heldPresentation;
  final Future<void> Function(BuildContext, String) openConversation;
  final Future<ReprocessResult> Function(String)? reprocess;

  @override
  State<_FailedConversationRow> createState() => _FailedConversationRowState();
}

class _FailedConversationRowState extends State<_FailedConversationRow> {
  bool _busy = false;

  Future<void> _retry() async {
    if (_busy) return;
    setState(() => _busy = true);
    try {
      await retryFailedConversation(context, widget.conversation.id, reprocess: widget.reprocess);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<Map<String, DateTime>>(
      valueListenable: TranscriptionPendingConversations.ids,
      builder: (context, _, __) => _row(context),
    );
  }

  Widget _row(BuildContext context) {
    final c = widget.conversation;
    final at = (c.startedAt ?? c.createdAt).toLocal();
    final dates = OmiDateFormat.of(context);
    final l = context.l10n;
    final held = c.isTranscriptionAllowanceHeld;
    final admitted = c.isAdmittedForTranscription;
    final pending = TranscriptionPendingConversations.shows(c);
    final usage = held ? context.watch<UsageProvider?>() : null;
    // SCA-6157 C: this month's minutes can process this conversation now. A held recording stays
    // waiting until it is processed with minutes or a plan; a new month does not process it.
    final canProcess = held && (usage?.hasAllowanceLeft ?? false);
    final canUpgrade = _offersHeldRecordingUpgrade(c, usage);
    final title = c.structured.title.trim();
    final hasTitle = !c.isLocked && title.isNotEmpty && !TranscriptionPendingConversations.replacesTitle(c);
    final status = switch ((held, admitted, pending)) {
      (true, _, _) => l.heldAudioWaitingStatus,
      (_, true, _) => l.homeStepTranscribing,
      (_, _, true) => TranscriptionPendingConversations.title(l, c),
      _ when c.showsSummaryRetry => l.conversationSummaryFailed,
      _ => l.processingFailed,
    };
    final row = _AttentionRow(
      key: held ? Key('activity_held_${c.id}') : null,
      title: hasTitle
          ? c.structured.title
          : held
              ? l.summaryTranscriptionPendingTitle
              : status,
      subtitle: [
        if (hasTitle || held) status,
        dates.dayHeader(at),
        dates.time(at),
      ].join(' · '),
      busy: _busy,
      waiting: held,
      retryLabel: canProcess
          ? l.processNow
          : canUpgrade
              ? l.upgrade
              : null,
      onRetry: canProcess
          ? () => processHeldAudioWithMinutes(context, conversationId: c.id)
          : canUpgrade
              ? () => FreemiumSwitchHandler.openHeldRecordingUpgrade(context, source: 'held_recording')
              : held || admitted || pending
                  ? null
                  : _retry,
      onTap: () => widget.openConversation(context, c.id),
    );
    if (!canUpgrade || widget.heldPresentation == null) {
      return row;
    }
    return AllowanceBlockObservation(
      subscription: usage?.subscription,
      source: AllowanceBlockShownSource.heldRecording,
      presentation: widget.heldPresentation,
      child: row,
    );
  }
}

class _AttentionRow extends StatelessWidget {
  const _AttentionRow({
    super.key,
    required this.title,
    required this.subtitle,
    required this.busy,
    required this.onRetry,
    required this.onTap,
    this.waiting = false,
    this.retryLabel,
    this.onDismiss,
    this.dismissKey,
  });

  final String title;
  final String subtitle;
  final bool busy;
  final bool waiting;
  final VoidCallback? onRetry;
  final VoidCallback? onTap;
  final String? retryLabel;

  /// Server attention rows only: swipe left (or the VoiceOver action) clears the row for good.
  final VoidCallback? onDismiss;
  final Key? dismissKey;

  @override
  Widget build(BuildContext context) {
    final row = _row(context);
    if (onDismiss == null || busy) return row;
    final label = context.l10n.dismiss;
    return Semantics(
      customSemanticsActions: {CustomSemanticsAction(label: label): onDismiss!},
      child: Dismissible(
        key: dismissKey ?? UniqueKey(),
        direction: DismissDirection.endToStart,
        onDismissed: (_) {
          OmiHaptics.medium();
          onDismiss!();
        },
        background: Container(
          color: OmiColors.surface3,
          padding: const EdgeInsetsDirectional.only(end: 20),
          alignment: AlignmentDirectional.centerEnd,
          child: Row(
            mainAxisAlignment: MainAxisAlignment.end,
            children: [
              Text(label, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
              const SizedBox(width: 10),
              ExcludeSemantics(child: Icon(Icons.close_rounded, color: OmiColors.textPrimary)),
            ],
          ),
        ),
        child: row,
      ),
    );
  }

  Widget _row(BuildContext context) {
    final action = busy || onRetry == null
        ? null
        : OmiButton.secondary(
            label: retryLabel ?? context.l10n.tryAgain,
            onPressed: onRetry,
            size: OmiButtonSize.compact,
          );
    // At the accessibility text sizes a trailing button leaves the title one letter per line: the
    // action moves under the text instead.
    final largeText = MediaQuery.textScalerOf(context).scale(1) >= 1.6;
    final stacked = action != null && largeText;
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsetsDirectional.fromSTEB(14, 14, 10, 14),
        child: Row(
          children: [
            Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.mdAll),
              alignment: Alignment.center,
              child: ExcludeSemantics(
                child: Icon(
                  waiting ? Icons.hourglass_empty : Icons.history_rounded,
                  size: 18,
                  color: OmiColors.textSecondary,
                ),
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    style: OmiType.body,
                    maxLines: largeText ? null : 2,
                    overflow: largeText ? TextOverflow.clip : TextOverflow.ellipsis,
                  ),
                  if (subtitle.isNotEmpty) ...[
                    const SizedBox(height: 3),
                    Text(subtitle, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
                  ],
                  if (stacked) ...[
                    const SizedBox(height: OmiSpacing.xs),
                    action,
                  ],
                ],
              ),
            ),
            if (busy)
              const Padding(
                padding: EdgeInsetsDirectional.only(start: OmiSpacing.xs, end: OmiSpacing.xs),
                child: OmiSpinner(size: OmiSpinnerSize.small),
              )
            else if (action != null && !stacked)
              action
            else if (action == null && onTap != null)
              Icon(Icons.chevron_right, color: OmiColors.textTertiary),
          ],
        ),
      ),
    );
  }
}

/// A capture problem row, drawn like the summary-failure rows above (settings style, no button):
/// a neutral badge whose glyph names the problem (a link, a disk, an upload), the title says
/// what is wrong, and a chevron says the row opens Offline Sync. The one exception is an in-place
/// fix ([actionLabel]): the trailing slot names it in plain text, since a chevron would promise a
/// page that does not open.
class _CaptureAttentionRow extends StatelessWidget {
  const _CaptureAttentionRow({
    super.key,
    required this.icon,
    required this.title,
    required this.subtitle,
    this.actionLabel,
    required this.onTap,
  });

  final IconData icon;
  final String title;
  final String subtitle;

  /// Names an in-place fix ("Reconnect") in the trailing slot instead of a chevron.
  final String? actionLabel;

  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsetsDirectional.fromSTEB(14, 14, 10, 14),
        child: OmiActionRow(
          gap: 0,
          leading: Container(
            width: 36,
            height: 36,
            margin: const EdgeInsetsDirectional.only(end: 14),
            decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.mdAll),
            alignment: Alignment.center,
            child: ExcludeSemantics(child: Icon(icon, size: 18, color: OmiColors.textSecondary)),
          ),
          action: onTap == null
              ? null
              : actionLabel != null
                  ? OmiButton.tertiary(label: actionLabel!, onPressed: onTap, size: OmiButtonSize.compact)
                  : Icon(Icons.chevron_right, color: OmiColors.textTertiary),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: OmiType.body, maxLines: 2, overflow: TextOverflow.ellipsis),
              if (subtitle.isNotEmpty) ...[
                const SizedBox(height: 3),
                Text(subtitle, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
