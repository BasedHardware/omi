import 'package:flutter/material.dart';

import 'package:clock/clock.dart';
import 'package:flutter/semantics.dart' show CustomSemanticsAction;

import 'package:provider/provider.dart';

import 'package:omi/pages/held_audio/allowance_block_observation.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/pages/chat/widgets/content_blocks/conversation_link_blocks.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/widgets/live_capture_card.dart';
import 'package:omi/pages/home/widgets/capture_stall_row.dart' show captureStallMinutes;
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_stall_detector.dart' show CaptureStallKind;
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/providers/transcription_pending_conversations.dart';
import 'package:omi/widgets/freemium_switch_dialog.dart';

/// Work that could not finish, at the top of Activity: conversations the server gave up summarizing
/// (with Try Again) and recordings that could not be processed (opening Offline Sync, which owns
/// their retry). Home never shows these; the bell's warning dot points here.
///
/// Capture problems live here too, read from the capture wedge monitor: a pendant that stopped
/// sending audio (Home has no banner, so the bell's dot points here), a full phone disk pausing
/// recordings, an upload stalled long enough to need attention, and a sync pipeline silent for a
/// full day (the watchdog's stall, the one the local notification also speaks for, #15501). The
/// storage, upload and sync-stall rows open Offline Sync, which owns storage management and retry;
/// the link row reconnects in place.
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
  static int _failingRecordings(SyncProvider? sync) =>
      sync == null || !sync.uploadsFailing ? 0 : sync.pipelineStatus(online: true).phoneRecordings;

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
      (usage) => failedConversations.any((c) => _offersHeldRecordingUpgrade(c, usage, clock.now())),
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
        final failingRecordings = NeedsAttentionSection._failingRecordings(sync);
        final syncSilence = monitor.syncSilence;
        // Set only in the `live` variant of capture-stall-nudge-v1: the flag's
        // one declaration, for Home, this row and the bell.
        final captureStall = monitor.captureStall;
        final acute = monitor.acuteEpisode;
        final ingressFailure = acute?.trigger == CaptureWedgeMonitor.triggerIngressRecoveryFailed;
        // "Still recording on your Omi" only where the pendant is off the link and keeps audio on
        // the device. A pendant that is connected but silent may be discarding live frames, and an
        // exhausted ingress recovery proves ingress, not durability (INV-CAP-1): no claim for either.
        final retentionPlausible =
            acute != null && !ingressFailure && acute.trigger != CaptureWedgeMonitor.triggerConnectedNoBytes;
        final retryable = store.attention.where((i) => i.canRetry);
        final largeText = MediaQuery.textScalerOf(context).scale(1) >= 1.6;
        final header = Semantics(
          header: true,
          child: Text(
            l.activityNeedsAttention.toUpperCase(),
            // The same header as Activity's day groups: the row icons carry the warning.
            style: OmiType.footnote
                .copyWith(fontWeight: FontWeight.w600, color: OmiColors.textSecondary, letterSpacing: 0.4),
          ),
        );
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
            Padding(
              padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.md, 0, OmiSpacing.xxs),
              child: largeText
                  // At the accessibility text sizes Retry all moves under the header, as the rows'
                  // Try Again does, so the header keeps whole words.
                  ? Column(
                      crossAxisAlignment: CrossAxisAlignment.start, children: [header, if (retryAll != null) retryAll])
                  : Row(children: [Expanded(child: header), if (retryAll != null) retryAll]),
            ),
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
                    _AttentionRow(
                      key: const Key('activity_attention_recordings'),
                      title: l.syncCardNeedsAttention(recordings),
                      subtitle: l.syncDetailsTitle,
                      busy: false,
                      onRetry: null,
                      onTap: () => openOfflineSyncDetails(context, sync!),
                    ),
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
                      title: storage.reason == 'disk_space_unknown'
                          ? l.activityAttentionStorageUnknownTitle
                          : l.capturePhoneStorageFull,
                      subtitle: l.activityAttentionStorageSubtitle,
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
                              l.activityAttentionUploadRecordings(upload!.pendingCount),
                              // The kept-audio length, compact: "5 recordings waiting · 47m".
                              if (upload.pendingSeconds > 0) OmiDuration.compact(upload.pendingSeconds, l),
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
                  if (captureStall != null) ...[
                    if (store.attention.isNotEmpty ||
                        recordings > 0 ||
                        acute != null ||
                        storage != null ||
                        upload != null ||
                        syncSilence != null ||
                        failingRecordings > 0)
                      Divider(height: 1, thickness: 1, indent: 64, color: OmiColors.surface2),
                    // Six hours with no forward progress, the condition the Home
                    // row speaks for, with the same one action.
                    if (captureStall.kind == CaptureStallKind.device)
                      _CaptureAttentionRow(
                        key: const ValueKey('activity_attention_capture_stall'),
                        icon: Icons.memory,
                        title: l.captureStallDeviceTitle,
                        subtitle: l.captureStallDeviceMessage(captureStallMinutes(captureStall)),
                        actionLabel: l.captureStallRetry,
                        onTap: () => monitor.retryCaptureStall(),
                      )
                    else
                      _CaptureAttentionRow(
                        key: const ValueKey('activity_attention_capture_stall'),
                        icon: Icons.cloud_upload_outlined,
                        title: l.captureStallPhoneTitle,
                        subtitle: l.captureStallPhoneMessage(captureStallMinutes(captureStall)),
                        onTap: sync == null ? null : () => openOfflineSyncDetails(context, sync, phoneLocal: true),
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

bool _offersHeldRecordingUpgrade(ServerConversation conversation, UsageProvider? usage, DateTime now) {
  return usage?.hasAllowanceLeft != true &&
      heldRecordingUpgradeLimitMinutes(conversation, usage) != null &&
      !heldFreeProcessingStarted(conversation.startedAt ?? conversation.createdAt, now);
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
      final retry = widget.reprocess ?? reProcessConversationServer;
      final result = await retry(widget.conversation.id);
      if (!mounted) return;
      switch (result) {
        case ReprocessSuccess(:final conversation):
          context.read<ConversationProvider?>()?.applyConversationReprocessResult(conversation);
        // Not an error: the row shows the server's waiting state, or the not-transcribed status.
        case ReprocessTranscriptionPending(conversation: final waiting?):
          context.read<ConversationProvider?>()?.applyConversationReprocessResult(waiting);
        case ReprocessTranscriptionPending():
          TranscriptionPendingConversations.mark(widget.conversation.id);
        default:
          OmiFeedback.error(context, context.l10n.somethingWentWrong);
      }
    } catch (_) {
      if (mounted) OmiFeedback.error(context, context.l10n.somethingWentWrong);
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
    final pending = TranscriptionPendingConversations.contains(c.id);
    final usage = held ? context.watch<UsageProvider?>() : null;
    // SCA-6157 C: this month's minutes can process this conversation now.
    // Contract v5: once its capture month has closed it processes free, so nothing is offered.
    final now = clock.now();
    final freeStarted = held && heldFreeProcessingStarted(at, now);
    final canProcess = held && !freeStarted && (usage?.hasAllowanceLeft ?? false);
    final canUpgrade = _offersHeldRecordingUpgrade(c, usage, now);
    final title = c.structured.title.trim();
    final hasTitle = !c.isLocked && title.isNotEmpty && !TranscriptionPendingConversations.replacesTitle(c);
    final status = switch ((held, admitted, pending)) {
      (true, _, _) => heldRecordingStatus(l, dates.localeName, at, now),
      (_, true, _) => l.homeStepTranscribing,
      (_, _, true) => l.summaryTranscriptionPendingTitle,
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
    final stacked = action != null && MediaQuery.textScalerOf(context).scale(1) >= 1.6;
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
                  waiting ? Icons.hourglass_empty : Icons.warning_amber_rounded,
                  size: 18,
                  color: waiting ? OmiColors.textSecondary : OmiColors.warning,
                ),
              ),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title, style: OmiType.body, maxLines: 2, overflow: TextOverflow.ellipsis),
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
/// a neutral badge whose amber glyph names the problem (a link, a disk, an upload), the title says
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
        child: Row(
          children: [
            Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.mdAll),
              alignment: Alignment.center,
              child: ExcludeSemantics(child: Icon(icon, size: 18, color: OmiColors.warning)),
            ),
            const SizedBox(width: 14),
            Expanded(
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
            if (onTap != null && actionLabel != null)
              OmiButton.tertiary(label: actionLabel!, onPressed: onTap, size: OmiButtonSize.compact)
            else if (onTap != null)
              Icon(Icons.chevron_right, color: OmiColors.textTertiary),
          ],
        ),
      ),
    );
  }
}
