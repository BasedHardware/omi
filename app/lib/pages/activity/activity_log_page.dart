// The Activity log, under Settings: what Omi changed on its own (Dream's passes, batched, with
// Review and Undo) and a quiet history of processing. It never pulls the user back to Home.

import 'dart:async';

import 'package:flutter/material.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/http/api/conversations.dart' show ReprocessResult;
import 'package:omi/backend/http/api/review.dart' as review_api;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/pages/activity/change_batches.dart';
import 'package:omi/pages/activity/needs_attention_section.dart';
import 'package:omi/pages/activity/on_this_phone_section.dart';
import 'package:omi/pages/activity/past_processing_section.dart';
import 'package:omi/pages/conversations/recording_blocks.dart' show retryableFailureIds;
import 'package:omi/pages/conversations/widgets/capture_continuity_dogfood_banner.dart';
import 'package:omi/pages/held_audio/processing_backlog_view.dart';
import 'package:omi/pages/on_device/on_device_queue_banner.dart';
import 'package:omi/pages/review/recent_changes_page.dart';
import 'package:omi/pages/review/review_page.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/episode_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/local_day_rollover.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

/// Opens the Activity log from [source] (settings, home_toast, day_page) and records it.
Future<void> openActivityLog(BuildContext context, {required String source}) {
  PlatformManager.instance.analytics.activityLogOpened(source: source);
  return routeToPage(context, const ActivityLogPage());
}

/// Settings › Activity log: what Omi changed on its own, and the history of recordings it worked on.
///
/// Changes Omi made lists Dream's passes, one row per batch ("Tidied up 24 people") with Review
/// and Undo. Processing history lists the work that did not finish (with Try Again where trying
/// again can help), capture problems, recordings kept only on this phone, and older work still
/// processing, as quiet rows: nothing here is an alarm, and Home carries the problems the user can
/// fix. The server stops listing failures older than 7 days, so the page does not filter by age.
class ActivityLogPage extends StatefulWidget {
  const ActivityLogPage({
    super.key,
    this.loadChanges,
    this.setUndone,
    this.probeDreamReport,
    this.pendingWork,
    this.captureWedgeMonitor,
    this.reprocessConversation,
  });

  final ReviewChangesLoader? loadChanges;
  final ReviewChangeToggler? setUndone;
  final Future<bool> Function()? probeDreamReport;

  /// Injectable for tests; defaults to [PendingWorkStore.instance].
  final PendingWorkStore? pendingWork;
  final Future<ReprocessResult> Function(String id)? reprocessConversation;

  /// Injectable for tests and visual audits; defaults to [CaptureWedgeMonitor.instance].
  final CaptureWedgeMonitor? captureWedgeMonitor;

  @override
  State<ActivityLogPage> createState() => _ActivityLogPageState();
}

class _ActivityLogPageState extends State<ActivityLogPage> with WidgetsBindingObserver {
  /// Batches shown before All changes.
  static const _batchesShown = 3;

  late final PendingWorkStore _pendingWork = widget.pendingWork ?? PendingWorkStore.instance;
  late final CaptureWedgeMonitor _captureMonitor = widget.captureWedgeMonitor ?? CaptureWedgeMonitor.instance;

  List<ReviewChange> _changes = const [];

  /// Where an incomplete read of the changes stopped (a page failed, or the page cap was reached):
  /// the newest change it did not get is at or before this.
  DateTime? _changesStoppedAt;

  /// Pages of 30 read per visit: the recent-changes window rarely holds more, and a large Dream
  /// pass must be loaded whole before one Undo can revert it.
  static const _changePages = 10;

  /// Every page of the recent changes, newest first, up to [_changePages].
  Future<({ApiResult<ReviewChangesPage> first, List<ReviewChange> all, bool complete})> _loadChanges() async {
    final load = widget.loadChanges ?? review_api.getReviewChanges;
    final first = await load();
    if (first is! ApiSuccess<ReviewChangesPage>) return (first: first, all: const <ReviewChange>[], complete: false);
    final all = [...first.data.changes];
    var cursor = first.data.nextCursor;
    for (var page = 1; cursor != null && page < _changePages; page++) {
      final next = await load(cursor: cursor);
      if (next is! ApiSuccess<ReviewChangesPage>) return (first: first, all: all, complete: false);
      all.addAll(next.data.changes);
      cursor = next.data.nextCursor;
    }
    return (first: first, all: all, complete: cursor == null);
  }

  bool _loading = true;
  bool _changesFailed = false;
  final Set<String> _busyBatches = {};

  void _onAttentionChanged() {
    if (mounted) setState(() {});
  }

  /// Today's processing rows move into history at local midnight while the page stays open.
  LocalDayRollover? _dayRollover;

  void _scheduleDayRollover() {
    _dayRollover?.cancel();
    _dayRollover = LocalDayRollover(() {
      if (mounted) setState(() {});
    });
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _captureMonitor.addListener(_onAttentionChanged);
    _pendingWork.addListener(_onAttentionChanged);
    _scheduleDayRollover();
    _refresh();
    // Refresh after the first frame so provider updates can notify listeners.
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) unawaited(_refreshPhoneAudio());
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      _scheduleDayRollover();
      _refresh();
      unawaited(context.read<LocalRecordingsProvider?>()?.refreshExportAvailability());
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _captureMonitor.removeListener(_onAttentionChanged);
    _pendingWork.removeListener(_onAttentionChanged);
    _dayRollover?.cancel();
    super.dispose();
  }

  /// Only the newest refresh may land.
  int _generation = 0;

  Future<void> _refresh() async {
    final generation = ++_generation;
    setState(() => _changesFailed = false);
    final results = await Future.wait<Object>([
      _loadChanges(),
      _pendingWork.refresh().then((_) => true),
    ]);
    if (!mounted || generation != _generation) return;
    // The section is on screen now: its items stop counting as unseen here and on the Mac.
    unawaited(_pendingWork.markSeen());
    final read = results[0] as ({ApiResult<ReviewChangesPage> first, List<ReviewChange> all, bool complete});
    final changes = read.first;
    setState(() {
      _loading = false;
      switch (changes) {
        case ApiSuccess():
          _changes = read.all;
          _changesStoppedAt = read.complete || read.all.isEmpty ? null : read.all.last.createdAt;
        // Review changes answer 404 for accounts outside the Review cohort: absent, not failed.
        case ApiFailure(:final problem) when problem.kind == ApiProblemKind.notFound:
          _changes = const [];
        case ApiFailure():
          _changesFailed = true;
      }
    });
  }

  Future<void> _refreshManually() async {
    final conversations = context.read<ConversationProvider?>();
    await Future.wait<void>([
      _refresh(),
      if (conversations != null) conversations.forceRefreshConversations(reconcileHeldRecordings: true),
      _refreshPhoneAudio(),
    ]);
  }

  Future<void> _refreshPhoneAudio() async {
    final recordings = context.read<LocalRecordingsProvider?>();
    if (recordings == null) return;
    await recordings.refresh();
    if (mounted) await recordings.refreshExportAvailability();
  }

  /// Recent Changes can Undo or Redo in place and returns nothing: reload on return so the rows here
  /// match what it changed.
  Future<void> _openRecentChanges() async {
    await routeToPage(context, const RecentChangesPage());
    if (mounted) await _refresh();
  }

  /// Undoes every change in [batch] still in effect, one request each (there is no bulk endpoint).
  Future<void> _undo(ChangeBatch batch) async {
    if (_busyBatches.contains(batch.key)) return;
    final l10n = context.l10n;
    final targets = batch.active;
    setState(() => _busyBatches.add(batch.key));
    var failures = 0;
    final toggle = widget.setUndone ?? review_api.setReviewChangeUndone;
    for (final change in targets) {
      final result = await toggle(change.changeId, undone: true);
      if (!mounted) return;
      if (result case ApiSuccess(:final data)) {
        setState(() => _changes = [for (final c in _changes) c.changeId == data.changeId ? data : c]);
      } else {
        failures++;
      }
    }
    setState(() => _busyBatches.remove(batch.key));
    if (failures > 0) {
      OmiFeedback.error(
        context,
        targets.length == 1 ? l10n.reviewChangeFailed : l10n.reviewChangesUndoPartial(failures, targets.length),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final provider = context.watch<ConversationProvider?>();
    // V3 Home can receive a terminal result in either the v3 or legacy projection.
    final v3 = context.select<ConversationsV3Provider?, bool>((p) => p?.v3 ?? false);
    final search = provider?.searchedConversations ?? const <ServerConversation>[];
    final failures = failedActivityConversations(
      pending: _pendingWork.pendingForActivity,
      conversations: [
        ...search,
        ...?provider?.processingConversations,
        ...?provider?.conversations,
      ],
      episodes: context.watch<EpisodeProvider?>()?.homeEpisodes ?? const [],
      attentionIds: _pendingWork.attentionConversationIds,
      includeFailures: _pendingWork.homeProcessingToday || v3,
    );
    // Seen once a frame has drawn their rows, not under the loading spinner.
    if (failures.isNotEmpty && !_loading) {
      final ids = [for (final c in failures) c.id];
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && (ModalRoute.of(context)?.isCurrent ?? true)) _pendingWork.markFailedConversationsSeen(ids);
      });
    }
    final sync = context.watch<SyncProvider?>();
    final failedRecordings =
        sync == null ? const <String>[] : retryableFailureIds(sync.derivedWals, SharedPreferencesUtil().uid);
    if (!_loading && _pendingWork.hasUnseenFailedRecording(failedRecordings)) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted && (ModalRoute.of(context)?.isCurrent ?? true)) {
          _pendingWork.markFailedRecordingsSeen(failedRecordings);
        }
      });
    }
    final processingCandidates = <ServerConversation>[
      ...search.where((conversation) => conversation.isAdmittedForTranscription),
      ...?provider?.processingConversations,
      ...?provider?.conversations,
    ];
    final processing = pastProcessingConversations(
      pending: _pendingWork.homeProcessingToday ? _pendingWork.pendingForActivity : const [],
      episodes:
          _pendingWork.homeProcessingToday ? context.watch<EpisodeProvider?>()?.homeEpisodes ?? const [] : const [],
      conversations: _pendingWork.homeProcessingToday
          ? processingCandidates
          : processingCandidates.where((conversation) => conversation.isAdmittedForTranscription),
      attentionIds: _pendingWork.attentionConversationIds,
    );
    final hasWaitingRecordings = context.select<UsageProvider?, bool>(ProcessingBacklogChoiceCard.hasContent);
    final hasHistory = hasWaitingRecordings ||
        processing.isNotEmpty ||
        NeedsAttentionSection.hasContent(_pendingWork, sync, _captureMonitor, failures) ||
        OnThisPhoneSection.hasContent(context.watch<LocalRecordingsProvider?>());
    final batches = batchChanges(_changes, partialFrom: _changesStoppedAt);

    final Widget body;
    if (_loading) {
      body = const OmiLoadingState();
    } else {
      // The capture rows are on screen in this build: mark them seen after the frame, through the
      // episodes this build included only.
      final builtThrough = <DateTime>[
        if (_captureMonitor.storageAtRisk != null) _captureMonitor.storageAtRisk!.engagedAt,
        if (_captureMonitor.uploadStall != null) _captureMonitor.uploadStall!.since,
        if (_captureMonitor.acuteEpisode != null) _captureMonitor.acuteEpisode!.declaredAt,
      ].fold<DateTime?>(null, (a, b) => a == null || b.isAfter(a) ? b : a);
      if (builtThrough != null) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted) _captureMonitor.markCaptureAttentionSeen(through: builtThrough);
        });
      }
      body = RefreshIndicator(
        onRefresh: _refreshManually,
        color: OmiColors.onAccent,
        backgroundColor: OmiColors.accent,
        child: ListView(
          // A short page must still overscroll, or pull-to-refresh never arms on Android.
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.xxl),
          children: [
            if (_changesFailed)
              Padding(
                padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
                child: OmiPartialNotice(message: l.activityLoadFailed, onRetry: _refreshManually),
              ),
            if (batches.isNotEmpty) ...[
              _SectionHeader(label: l.activityLogChangesTitle),
              _Group(
                key: const Key('activity_log_changes'),
                children: [
                  for (final batch in batches.take(_batchesShown))
                    _BatchRow(
                      key: ValueKey('activity_log_batch_${batch.key}'),
                      batch: batch,
                      busy: _busyBatches.contains(batch.key),
                      onReview: _openRecentChanges,
                      onUndo: () => _undo(batch),
                    ),
                  _AllChangesRow(onTap: _openRecentChanges),
                ],
              ),
            ],
            _SectionHeader(label: l.activityLogHistoryTitle),
            if (!hasHistory)
              Padding(
                key: const Key('activity_log_history_empty'),
                padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs, vertical: OmiSpacing.xs),
                child: Text(l.activityLogHistoryEmpty, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary)),
              ),
            NeedsAttentionSection(
              store: _pendingWork,
              captureMonitor: _captureMonitor,
              failedConversations: failures,
              reprocess: widget.reprocessConversation,
            ),
            if (hasWaitingRecordings) const ProcessingBacklogChoiceCard(),
            const OnThisPhoneSection(),
            PastProcessingSection(conversations: processing),
            const SizedBox(height: OmiSpacing.md),
            Center(child: DreamReportLink(probe: widget.probeDreamReport)),
          ],
        ),
      );
    }
    return Scaffold(
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l.activityLogTitle)),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          const CaptureContinuityDogfoodBanner(),
          const OnDeviceQueueBanner(),
          Expanded(child: body),
        ],
      ),
    );
  }
}

class _SectionHeader extends StatelessWidget {
  const _SectionHeader({required this.label});

  final String label;

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.fromLTRB(OmiSpacing.xxs, OmiSpacing.md, OmiSpacing.xxs, OmiSpacing.xs),
      child: Semantics(
        header: true,
        child: Text(
          label.toUpperCase(),
          style: OmiType.footnote
              .copyWith(fontWeight: FontWeight.w600, color: OmiColors.textSecondary, letterSpacing: 0.4),
        ),
      ),
    );
  }
}

class _Group extends StatelessWidget {
  const _Group({super.key, required this.children});

  final List<Widget> children;

  @override
  Widget build(BuildContext context) {
    return Material(
      color: OmiColors.surface1,
      borderRadius: OmiRadius.xlAll,
      clipBehavior: Clip.antiAlias,
      child: Column(
        children: [
          for (var i = 0; i < children.length; i++) ...[
            if (i > 0) Divider(height: 1, thickness: 1, indent: OmiSpacing.md, color: OmiColors.surface2),
            children[i],
          ],
        ],
      ),
    );
  }
}

/// One of Dream's passes: what it did, when, and Review (every change, in place) and Undo.
class _BatchRow extends StatelessWidget {
  const _BatchRow({
    super.key,
    required this.batch,
    required this.busy,
    required this.onReview,
    required this.onUndo,
  });

  final ChangeBatch batch;
  final bool busy;
  final VoidCallback onReview;
  final VoidCallback onUndo;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final latest = batch.latest;
    final reason = batch.changes.length == 1 ? latest.reason?.trim() : null;
    final undone = batch.allUndone;
    final preview = changePreview(latest);
    // With a preview the change itself leads ("Fraxel → Fraxtal") and its kind moves to the second
    // line; without one the row reads as before.
    final subtitle = [
      if (preview != null) batch.title(l10n),
      OmiDateFormat.of(context).timestamp(latest.createdAt.toLocal()),
      if (undone) l10n.reviewChangeUndone,
      if (!undone && reason != null && reason.isNotEmpty) reason,
    ].join(' · ');
    final titleStyle = OmiType.body.copyWith(
      fontWeight: FontWeight.w600,
      color: undone ? OmiColors.textSecondary : null,
    );
    // The first line (the change itself, or what the pass did) spans the row; when and why sit
    // beneath it beside Review and Undo, so a preview is never squeezed by the buttons.
    return InkWell(
      onTap: onReview,
      child: Padding(
        padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, 12, OmiSpacing.xs, 8),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Padding(
              padding: const EdgeInsetsDirectional.only(end: OmiSpacing.sm),
              child: preview != null
                  ? _ChangePreviewLine(
                      key: ValueKey('activity_log_preview_${batch.key}'),
                      before: preview.before,
                      after: preview.after,
                      more: batch.changes.length - 1,
                      style: titleStyle,
                    )
                  : Text(
                      batch.title(l10n),
                      style: titleStyle,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                    ),
            ),
            Row(
              children: [
                Expanded(
                  child: Text(
                    subtitle,
                    style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                    maxLines: 2,
                    overflow: TextOverflow.ellipsis,
                  ),
                ),
                OmiButton.tertiary(
                  key: ValueKey('activity_log_review_${batch.key}'),
                  label: l10n.reviewAction,
                  size: OmiButtonSize.compact,
                  onPressed: onReview,
                ),
                if (!undone && !batch.partial)
                  OmiButton.tertiary(
                    key: ValueKey('activity_log_undo_${batch.key}'),
                    label: l10n.undo,
                    size: OmiButtonSize.compact,
                    isLoading: busy,
                    onPressed: busy ? null : onUndo,
                  ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}

/// One change on one line: the old text struck through and dimmed, an arrow, the new text, and
/// "+N more" when the row holds a batch. The values give way to the count, never the reverse.
class _ChangePreviewLine extends StatelessWidget {
  const _ChangePreviewLine({
    super.key,
    required this.before,
    required this.after,
    required this.more,
    required this.style,
  });

  final String? before;

  /// Empty means removed; null means the server did not say.
  final String? after;
  final int more;
  final TextStyle style;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final before = this.before;
    final after = this.after;
    final hasAfter = after != null && after.isNotEmpty;
    final secondary = style.copyWith(color: OmiColors.textSecondary, fontWeight: FontWeight.w400);
    final removed = before != null && after != null && after.isEmpty;
    // The old and new text share the line and each gives way on its own, so a long old value never
    // hides the new one.
    return Semantics(
      label: [
        if (before != null) before,
        if (hasAfter) '${l10n.reviewChangeAfter} $after',
        if (removed) l10n.reviewChangeRemoved,
        if (more > 0) l10n.activityLogMoreChanges(more),
      ].join(', '),
      excludeSemantics: true,
      // An undone change is already dimmed by [style]'s colour; no layer per row.
      child: Row(
        children: [
          if (before != null)
            Flexible(
              // The new text gets the larger share of a line both overflow.
              flex: 2,
              child: Text(
                before,
                key: const Key('activity_log_preview_before'),
                style: secondary.copyWith(
                    decoration: TextDecoration.lineThrough, decorationColor: OmiColors.textSecondary),
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            ),
          if (before != null && (hasAfter || removed))
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs),
              child: Text(removed ? '·' : '→', style: secondary),
            ),
          if (hasAfter)
            Flexible(
              flex: 3,
              child: Text(
                after,
                key: const Key('activity_log_preview_after'),
                style: style,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
              ),
            )
          else if (removed)
            Flexible(
              child: Text(l10n.reviewChangeRemoved, style: secondary, maxLines: 1, overflow: TextOverflow.ellipsis),
            ),
          if (more > 0) ...[
            const SizedBox(width: OmiSpacing.xs),
            Text(l10n.activityLogMoreChanges(more), style: secondary, maxLines: 1),
          ],
        ],
      ),
    );
  }
}

class _AllChangesRow extends StatelessWidget {
  const _AllChangesRow({required this.onTap});

  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    return InkWell(
      key: const Key('activity_log_all_changes'),
      onTap: onTap,
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Padding(
          padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, 12, 12, 12),
          child: Row(
            children: [
              Expanded(child: Text(context.l10n.activityLogAllChanges, style: OmiType.body)),
              Icon(Icons.chevron_right, color: OmiColors.textTertiary),
            ],
          ),
        ),
      ),
    );
  }
}
