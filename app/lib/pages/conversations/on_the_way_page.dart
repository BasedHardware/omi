import 'dart:math' as math;

import 'package:flutter/material.dart';

import 'package:clock/clock.dart';

import 'package:provider/provider.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/sync_state.dart';
import 'package:omi/pages/held_audio/held_audio_cards.dart';
import 'package:omi/pages/held_audio/held_audio_views.dart';
import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/pages/conversations/widgets/phone_recordings.dart';
import 'package:omi/pages/conversations/sync_cooldown_copy.dart';
import 'package:omi/pages/conversations/sync_pending_work.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/services/wals/sync_rate_limiter.dart';
import 'package:omi/services/wals/wal.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/sync/audio_pipeline_status.dart';
import 'package:omi/utils/sync/auto_upload_gate.dart';
import 'package:omi/utils/sync/offline_sync_amounts.dart';

/// Recordings on their way to becoming conversations, opened from the device's Catching up
/// tile. A line on how it gets there, then one row per local day with that day's totals and a
/// quiet status. Unconfirmed uploads have a separate details action.
class OnTheWayPage extends StatefulWidget {
  const OnTheWayPage({super.key, this.syncProvider, this.multiFileSync, this.clock, this.pendingWork});

  /// Injectable for tests and the visual audit; defaults to the app provider.
  final SyncProvider? syncProvider;

  /// Injectable Sync Details routing for tests and the visual audit.
  final bool? multiFileSync;

  /// Injectable "now" for tests and the visual audit: which day is Today.
  final DateTime Function()? clock;

  /// Server work the device's Catching up tile also stands for. Injectable for tests; defaults to
  /// [PendingWorkStore.instance].
  final PendingWorkStore? pendingWork;

  @override
  State<OnTheWayPage> createState() => _OnTheWayPageState();
}

/// Listens to server work and reads the inventory.
mixin _PendingWorkListener<T extends StatefulWidget> on State<T> {
  PendingWorkStore get store;

  @override
  void initState() {
    super.initState();
    store.addListener(_onPendingWork);
  }

  @override
  void dispose() {
    store.removeListener(_onPendingWork);
    super.dispose();
  }

  void _onPendingWork() {
    if (mounted) setState(() {});
  }

  OmiDateFormat dateFormat(BuildContext context, DateTime Function()? clock) => OmiDateFormat(
        locale: Localizations.localeOf(context),
        use24HourFormat: MediaQuery.maybeAlwaysUse24HourFormatOf(context) ?? false,
        l10n: context.l10n,
        clock: clock,
      );
}

class _OnTheWayPageState extends State<OnTheWayPage> with _PendingWorkListener {
  @override
  late final PendingWorkStore store = widget.pendingWork ?? PendingWorkStore.instance;

  @override
  Widget build(BuildContext context) {
    final l = context.l10n;
    final online = context.select<ConnectivityProvider?, bool>((c) => c?.isConnected ?? true);
    return Consumer<SyncProvider>(
      builder: (context, sync, child) {
        final p = widget.syncProvider ?? sync;
        final processing = context.watch<ConversationProvider?>()?.processingConversations ?? const [];
        final now = widget.clock?.call() ?? clock.now();
        final nowSeconds = now.millisecondsSinceEpoch ~/ 1000;
        final uploadOff = autoUploadOffShown(syncing: p.syncState.isSyncing);
        final work = _PendingWork.collect(p, processing, store.pending, l,
            nowSeconds: nowSeconds,
            uploadOff: uploadOff,
            heldStatus: (capturedAt) => heldRecordingStatus(l, capturedAt, now));
        final stalled = p.derivedWals.stalledUploadsAt(nowSeconds: nowSeconds);
        // Recordings that failed or were refused recover without the user; they are not rows
        // here, but they keep the page from claiming everything is synced.
        final quiet = p.needsAttentionWalsCount > 0 || p.terminallyFailedWalsCount > 0;
        final refusals = p.refusalSummary;
        final pipeline = p.pipelineStatus(online: online, nowSeconds: nowSeconds);
        final cloudHeldDescribed = context.select<UsageProvider?, bool>((u) => u?.cloudHeldAudio != null);
        // Held audio is not pending work (a kept recording waits for the phone, cloud-held audio may
        // have no recording here), but its cards must show even when nothing else is on its way.
        // Backup copies of saved conversations are not on their way (ruling David 2026-12-14).
        final phonePending = p.hasPhoneOnlyPending || p.derivedWals.hasPhoneKeptWaiting;
        // A server pause is not an upload: Offline Sync's cooldown title. It is a fact about the
        // cloud queue, not a promise, so phone-only recordings never hide it.
        final pausedTitle = online &&
                pipeline.state == AudioPipelineState.uploading &&
                p.isRateLimited &&
                p.rateLimitReason != RateLimitReason.edgeThrottle
            ? syncCooldownTitle(p.rateLimitReason, l)
            : null;

        final Widget body;
        if (work.isEmpty && !quiet && stalled.isEmpty && !cloudHeldDescribed && !phonePending) {
          body = OmiEmptyState(icon: Icons.check_circle_outline, title: l.allRecordingsSynced);
        } else {
          final dates = dateFormat(context, widget.clock);
          final days = _groupByDay(work.dated.where((i) => !i.isServer).toList());
          final serverDays = _groupByDay(work.dated.where((i) => i.isServer).toList());
          final statuses = _dayStatuses(days, work.undated.where((i) => !i.isServer).toList(), l);
          body = ListView(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.xxl),
            children: [
              // A general promise to upload would also read as applying to phone-only recordings.
              if (pipeline.transferring ||
                  pausedTitle != null ||
                  (!phonePending && (uploadOff == null || !work.waitsForManualSync)))
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs),
                  child: Text(
                    pipeline.transferring
                        ? l.onTheWayMovingFromOmi
                        : pausedTitle ?? (online ? l.onTheWayUploadsByItself : l.onTheWayUploadsWhenOnline),
                    style: OmiType.subhead.copyWith(
                      color: pausedTitle != null &&
                              !pipeline.transferring &&
                              Theme.of(context).brightness == Brightness.light
                          ? OmiColors.textTertiary
                          : OmiColors.textSecondary,
                    ),
                  ),
                ),
              PhoneRecordings(p),
              if (work.status != null) ...[
                const SizedBox(height: OmiSpacing.xs),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xxs),
                  child: Text(work.status!.label, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                ),
              ],
              const SizedBox(height: OmiSpacing.lg),
              // Only something the user can actually fix earns a line, and only one.
              if (refusals.userActionCanHelp && refusals.count > 0) ...[
                OmiSettingsGroup(children: [
                  OmiSettingsRow(
                    key: const Key('on_the_way_user_action'),
                    title: l.syncCardNeedsAttention(refusals.count),
                    onTap: () => openOfflineSyncDetails(context, p, multiFileSync: widget.multiFileSync),
                  ),
                ]),
                const SizedBox(height: OmiSpacing.lg),
              ],
              // A server or account error is named as one; the audio waits safely on the phone.
              if (pipeline.state == AudioPipelineState.notUploading) ...[
                OmiSettingsGroup(children: [
                  OmiSettingsRow(
                    key: const Key('on_the_way_not_uploading'),
                    title: l.uploadsNotGoingThrough,
                    subtitle: l.uploadsSafeOnPhone(pipeline.phoneRecordings),
                    onTap: () => openOfflineSyncDetails(context, p, multiFileSync: widget.multiFileSync),
                  ),
                ]),
                const SizedBox(height: OmiSpacing.lg),
              ],
              // Audio kept on this phone, and audio waiting in the cloud: where it is and what the
              // reader can do (SCA-6157 C).
              const HeldAudioSection(padding: EdgeInsets.only(bottom: OmiSpacing.lg)),
              // A server that does not describe its held audio yet: the uploads still say what
              // happens to them, with the way out.
              if (work.allowanceHeldUntil > nowSeconds && !cloudHeldDescribed) ...[
                OmiSettingsGroup(children: [
                  OmiSettingsRow(
                    key: const Key('on_the_way_allowance_held'),
                    title: l.heldAudioWaitingTitle,
                    subtitle: l.heldAudioKeptNotice,
                    onTap: () => openHeldAudioPlans(context),
                  ),
                ]),
                const SizedBox(height: OmiSpacing.lg),
              ],
              if (days.isNotEmpty || work.undatedRecordings.isNotEmpty)
                OmiSettingsGroup(
                  key: const Key('on_the_way_days'),
                  children: [
                    for (final day in days)
                      _DayRow(
                        key: Key('on_the_way_day_${_dayKey(day.day)}'),
                        title: dates.dayHeader(day.day),
                        subtitle: _totals(day.items, l),
                        status: statuses[day.day] ?? '',
                      ),
                    if (work.undatedRecordings.isNotEmpty)
                      _DayRow(
                        key: const Key('on_the_way_day_undated'),
                        title: l.onTheWayNoDate,
                        subtitle: _totals(work.undatedRecordings, l),
                        status: statuses[null] ?? '',
                      ),
                  ],
                ),
              if (stalled.isNotEmpty) ...[
                const SizedBox(height: OmiSpacing.lg),
                OmiSettingsGroup(
                  children: [
                    OmiSettingsRow(
                      key: const Key('on_the_way_stalled_details'),
                      title: l.deviceUploadsWaitingOnServer,
                      subtitle: l.deviceUploadsWaitingOnServerSubtitle,
                      onTap: () => openOfflineSyncDetails(context, p, multiFileSync: widget.multiFileSync),
                    ),
                  ],
                ),
              ],
              if (serverDays.isNotEmpty || work.serverUndated.isNotEmpty) ...[
                const SizedBox(height: OmiSpacing.lg),
                OmiSettingsGroup(
                  key: const Key('on_the_way_server_work'),
                  header: l.onTheWayServerWork,
                  children: [
                    for (final day in serverDays)
                      _DayRow(
                        key: Key('on_the_way_server_day_${_dayKey(day.day)}'),
                        title: dates.dayHeader(day.day),
                        subtitle: _totals(day.items, l),
                        status: _dayStatuses([day], const [], l)[day.day] ?? '',
                      ),
                    if (work.serverUndated.isNotEmpty)
                      _DayRow(
                          title: l.onTheWayNoDate,
                          subtitle: _totals(work.serverUndated, l),
                          status: _dayStatuses(const [], work.serverUndated, l)[null] ?? ''),
                  ],
                ),
              ],
              // It says failed recordings keep retrying in the background: not while automatic upload is off.
              if (uploadOff == null && !phonePending)
                Padding(
                  padding: const EdgeInsetsDirectional.fromSTEB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, 0),
                  child: Text(
                    l.onTheWayFootnote,
                    key: const Key('on_the_way_footnote'),
                    style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
                  ),
                ),
            ],
          );
        }
        return Scaffold(
          appBar: AppBar(leading: const OmiBackButton(), title: Text(l.onTheWayTitle)),
          body: body,
        );
      },
    );
  }

  /// Uploads go oldest first (live capture aside), so the oldest day still waiting is Next and
  /// the rest are Queued; a day moving now is Uploading, and a day whose audio has all landed is
  /// awaiting the server. Attention and server-reported stages retain their actual labels.
  /// Keyed by local midnight; null is the undated row.
  static Map<DateTime?, String> _dayStatuses(List<_Day> days, List<_PendingItem> undated, AppLocalizations l) {
    final statuses = <DateTime?, String>{};
    final waiting = <DateTime?>[];
    void classify(DateTime? day, List<_PendingItem> items) {
      if (items.any((i) => i.needsAttention)) {
        statuses[day] = items.firstWhere((i) => i.needsAttention).label;
      } else if (items.any((i) => i.moving)) {
        statuses[day] = l.onTheWayDayUploading;
      } else if (items.any((i) => i.waitsForManualSync)) {
        // Not Next or Queued: no upload drain takes these.
        statuses[day] = l.syncStatusAutoUploadOff;
      } else if (items.any((i) => i.step == 1)) {
        waiting.add(day);
      } else {
        statuses[day] = items.reduce((a, b) => a.step < b.step ? a : b).label;
      }
    }

    // Oldest first: the order the upload drain takes them.
    for (final day in days.reversed) {
      classify(day.day, day.items);
    }
    final undatedRecordings = undated.where((i) => i.isRecording).toList();
    if (undatedRecordings.isNotEmpty) classify(null, undatedRecordings);
    for (var i = 0; i < waiting.length; i++) {
      statuses[waiting[i]] = i == 0 ? l.onTheWayDayNext : l.onTheWayDayQueued;
    }
    return statuses;
  }
}

/// What On the Way lists, split by whether a trustworthy day exists.
class _PendingWork {
  _PendingWork(this.dated, this.undated);

  /// The latest hold timestamp reported by the upload receipts, or 0 when none is held.
  int get allowanceHeldUntil =>
      [...dated, ...undated].fold(0, (latest, item) => math.max(latest, item.allowanceHeldUntil));

  /// Builds the rows from the inventory, processing conversations and server work. The page
  /// lists only work still moving: a failed or refused recording recovers without the user and is
  /// not a row.
  factory _PendingWork.collect(
      SyncProvider p, List<ServerConversation> processing, List<PendingWorkItem> serverWork, AppLocalizations l,
      {required int nowSeconds,
      required AutoUploadOff? uploadOff,
      required String Function(DateTime capturedAt) heldStatus}) {
    final processingIds = {for (final c in processing) c.id};
    final walRows = p.derivedWals.pendingWorkAt(nowSeconds: nowSeconds);
    // Stalled uploads are listed under Needs attention; their still-processing server
    // conversation must not be listed again as server work.
    final walConversationIds = {
      for (final w in [...walRows, ...p.derivedWals.stalledUploadsAt(nowSeconds: nowSeconds)])
        if (w.conversationId != null) w.conversationId
    };
    final dated = <_PendingItem>[];
    final undated = <_PendingItem>[];
    void addRecord(_PendingItem item) => (item.start == null ? undated : dated).add(item);
    for (final c in processing) {
      if (!walConversationIds.contains(c.id)) addRecord(_PendingItem.processing(c, l, nowSeconds));
    }
    // WAL amounts use the same inventory as the sheet and card. Server work
    // has its own section and never changes these local totals.
    final inFlight = walRows;
    // The lists partition by WAL status, so a fragment never repeats across them; a phone copy
    // and its wearable source can share an id, and dropping one would hide the state the block
    // must show.
    final pending = [...inFlight]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
    for (final block in groupRecordingBlocks(pending, joinDeviceCopies: true)) {
      final start = recordingDisplayDate(block.startSeconds, nowSeconds: nowSeconds);
      if (start == null) logImplausibleRecordingStart('on_the_way', block.representative.id, block.startSeconds);
      final _PendingItem item;
      if (block.state == WalSyncDisplayState.uploadRejected || SyncPendingWork.needsAttention(block.state)) {
        item = _PendingItem.block(
          block,
          start: start,
          label: walAttentionLabel(block.state, l, rejectionReason: block.representative.uploadRejectionReason),
          step: 0,
        );
      } else if (block.wals.every((w) => w.status == WalStatus.uploaded)) {
        // Parked behind the monthly allowance: it waits for minutes, it is not "Transcribing".
        final heldUntil = block.wals.fold(0, (latest, w) => math.max(latest, w.allowanceHeldUntil));
        final heldStart = recordingDisplayDate(block.representative.timerStart, nowSeconds: nowSeconds);
        item = heldUntil > nowSeconds
            ? _PendingItem.block(block,
                start: start,
                label: heldStart == null ? l.heldAudioWaitingStatus : heldStatus(heldStart),
                step: 2,
                allowanceHeldUntil: heldUntil)
            : _PendingItem.block(block,
                start: start,
                // A hold that has ended is processing (contract §5), not yet transcribing.
                label: heldUntil > 0 ? l.cloudHeldAudioProcessing : l.syncDetailsTranscribing,
                step: 2);
      } else if (block.state != WalSyncDisplayState.syncing && block.wals.every(walIsConversationCopy)) {
        // Backup copies of a conversation the server already has are not on their way to anything
        // (ruling David 2026-12-14): only Sync details' support export counts them. They still upload.
        continue;
      } else {
        item = _PendingItem.block(block,
            start: start,
            label: _syncingLabel(block, l, uploadOff),
            step: 1,
            waitsForManualSync: uploadOff != null && block.wals.any(walWaitsForManualSync));
      }
      addRecord(item);
    }

    // Server work the phone did not start (another device, or a relaunch mid-job) is what the
    // device's tile stands for when nothing local is pending: list it by the same rule, so the
    // page never opens on "all synced". A conversation already listed as processing is not
    // repeated, and a sync job the phone is itself running is covered by its recordings.
    final phoneSyncing = inFlight.isNotEmpty || SyncPendingWork.hasServerJobs(p);
    for (final work in serverWork) {
      if (work.conversationIds.any(processingIds.contains)) continue;
      if (work.kind == 'sync_job' && phoneSyncing) continue;
      addRecord(_PendingItem.server(work, l, nowSeconds));
    }
    // A sync can be mid-run with no recording listed yet (WAL-less processing): not "all synced".
    if ([...dated, ...undated].every((i) => i.needsAttention) && SyncPendingWork.hasServerJobs(p)) {
      final phase = p.syncState.phase;
      final transferring = p.syncState.isSyncing &&
          !p.syncState.isFetchingConversations &&
          (phase == SyncPhase.downloadingFromDevice ||
              phase == SyncPhase.waitingForInternet ||
              phase == SyncPhase.uploadingToCloud);
      undated.add(_PendingItem.status(label: SyncPendingWork.stageLabel(p, l), step: transferring ? 1 : 2));
    }
    return _PendingWork(dated, undated);
  }

  final List<_PendingItem> dated;
  final List<_PendingItem> undated;

  /// Recordings with audio behind them that have no trustworthy day.
  List<_PendingItem> get undatedRecordings => undated.where((i) => i.isRecording && !i.isServer).toList();
  List<_PendingItem> get serverUndated => undated.where((i) => i.isRecording && i.isServer).toList();

  /// The stage line shown when a sync runs with no recording listed yet.
  _PendingItem? get status => undated.where((i) => !i.isRecording).firstOrNull;

  bool get isEmpty => dated.isEmpty && undated.isEmpty;

  /// A recording on the phone waits for a manual Sync because automatic upload is off.
  bool get waitsForManualSync => [...dated, ...undated].any((i) => i.waitsForManualSync);

  static String _syncingLabel(RecordingBlock block, AppLocalizations l, AutoUploadOff? uploadOff) {
    final onDevice = walIsOnDevice(block.representative);
    final moving = block.state == WalSyncDisplayState.syncing;
    if (onDevice) return moving ? l.syncCardDownloadingTitle : l.syncStatusOnDevice;
    return moving ? l.syncCardUploadingTitle : walWaitingLabel(block.wals, l, uploadOff);
  }
}

class _PendingItem {
  /// A conversation already on the server, writing itself now.
  _PendingItem.processing(ServerConversation conversation, AppLocalizations l, int nowSeconds)
      : start = recordingDisplayDate((conversation.startedAt ?? conversation.createdAt).millisecondsSinceEpoch ~/ 1000,
            nowSeconds: nowSeconds),
        seconds = conversation.getDurationInSeconds(),
        label = l.processing,
        step = 3,
        moving = false,
        isRecording = true,
        recordingCount = 1,
        isServer = true,
        waitsForManualSync = false,
        allowanceHeldUntil = 0;

  _PendingItem.block(RecordingBlock block,
      {required this.start,
      required this.label,
      required this.step,
      this.allowanceHeldUntil = 0,
      this.waitsForManualSync = false})
      : seconds = block.seconds,
        moving = block.state == WalSyncDisplayState.syncing,
        isRecording = true,
        recordingCount = 1,
        isServer = false;

  /// A stage with no recording to name yet: only the label shows.
  const _PendingItem.status({required this.label, required this.step})
      : start = null,
        seconds = 0,
        moving = false,
        isRecording = false,
        recordingCount = 0,
        isServer = false,
        waitsForManualSync = false,
        allowanceHeldUntil = 0;

  /// Server-reported work's start, or null when missing or implausible.
  static DateTime? _serverStart(PendingWorkItem work, int nowSeconds) {
    final startedAt = work.startedAt;
    if (startedAt == null) return null;
    final seconds = startedAt.millisecondsSinceEpoch ~/ 1000;
    final start = recordingDisplayDate(seconds, nowSeconds: nowSeconds);
    if (start == null) logImplausibleRecordingStart('on_the_way', work.id, seconds);
    return start;
  }

  _PendingItem.server(PendingWorkItem work, AppLocalizations l, int nowSeconds)
      : start = _serverStart(work, nowSeconds),
        seconds = work.durationSeconds ?? 0,
        label = work.state == 'transcribing' ? l.transcribing : l.processing,
        step = work.state == 'summarizing' ? 3 : 2,
        moving = false,
        isRecording = true,
        recordingCount = work.recordingCount,
        isServer = true,
        waitsForManualSync = false,
        allowanceHeldUntil = 0;

  final DateTime? start;
  final int seconds;
  final String label;

  /// Audio moving between device, phone and server right now.
  final bool moving;

  /// False only for a bare stage line with no recording behind it.
  final bool isRecording;
  final int recordingCount;
  final bool isServer;

  /// On the phone with automatic upload off: only the user's Sync sends it.
  final bool waitsForManualSync;

  /// 1: still syncing, 2: transcribing, 3: writing the conversation, 0: failed or refused.
  final int step;

  /// Unix seconds when an uploaded recording parked behind the monthly allowance processes at the
  /// latest; 0 when not held.
  final int allowanceHeldUntil;

  bool get needsAttention => step == 0;
}

/// One local day of recordings, newest first.
class _Day {
  _Day(this.day, this.items);

  /// Local midnight.
  final DateTime day;
  final List<_PendingItem> items;
}

/// Groups dated items by the local day they started on, newest day and newest row first. A
/// recording that runs past midnight stays on the day it started.
List<_Day> _groupByDay(List<_PendingItem> items) {
  final byDay = <DateTime, List<_PendingItem>>{};
  for (final item in [...items.where((i) => i.start != null)]..sort((a, b) => b.start!.compareTo(a.start!))) {
    final s = item.start!;
    byDay.putIfAbsent(DateTime(s.year, s.month, s.day), () => []).add(item);
  }
  return [for (final e in byDay.entries) _Day(e.key, e.value)];
}

String _dayKey(DateTime day) =>
    '${day.year}-${day.month.toString().padLeft(2, '0')}-${day.day.toString().padLeft(2, '0')}';

/// "9 recordings · 1h 12m"; just the count when no length is known yet (server work).
String _totals(List<_PendingItem> items, AppLocalizations l) {
  final seconds = items.fold(0, (s, i) => s + i.seconds);
  final count = l.onTheWayRecordingCount(items.fold(0, (count, item) => count + item.recordingCount));
  return seconds > 0 ? '$count · ${OmiDuration.compact(seconds, l)}' : count;
}

/// One day: its name, its totals underneath, and a quiet status. Sized like a settings row; at
/// large text the status moves under the totals so neither the day nor the status is cut.
class _DayRow extends StatelessWidget {
  const _DayRow({super.key, required this.title, required this.subtitle, required this.status});

  final String title;
  final String subtitle;
  final String status;

  @override
  Widget build(BuildContext context) {
    final stacked = MediaQuery.textScalerOf(context).scale(1) > 1.5;
    final statusText =
        Text(status, textAlign: TextAlign.end, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary));
    final texts = Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(title, style: OmiType.body),
        const SizedBox(height: 2),
        Text(subtitle, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
        if (stacked) ...[const SizedBox(height: 2), statusText],
      ],
    );
    return MergeSemantics(
      child: ConstrainedBox(
        constraints: const BoxConstraints(minHeight: 48),
        child: Padding(
          padding: const EdgeInsets.all(OmiSpacing.md),
          child: stacked
              ? Align(alignment: AlignmentDirectional.centerStart, child: texts)
              : LayoutBuilder(
                  builder: (context, constraints) => Row(children: [
                        Expanded(child: texts),
                        const SizedBox(width: OmiSpacing.xs),
                        ConstrainedBox(
                            constraints: BoxConstraints(maxWidth: constraints.maxWidth * 0.6), child: statusText),
                      ])),
        ),
      ),
    );
  }
}
