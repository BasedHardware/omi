// Owns the manual cloud handoff of never-transcribed on-device recordings: the user browses,
// searches and picks recordings one by one. Nothing is preselected, and each send confirms its
// exact duration before the ledger's single-use review commits exactly the picked rows.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:intl/intl.dart';

import 'package:omi/pages/conversations/recording_blocks.dart';
import 'package:omi/pages/conversations/recording_display_date.dart';
import 'package:omi/pages/conversations/wal_item_detail/wal_item_detail_page.dart';
import 'package:omi/providers/sync_provider.dart';
import 'package:omi/services/wals.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

/// Sends exactly [wals] (making up [recordings] recordings) for cloud transcription once the user
/// confirms their total duration. Returns whether the ledger committed the handoff.
Future<bool> sendPhoneRecordingsToCloud(BuildContext context, SyncProvider sync, List<Wal> wals,
    {required int recordings}) async {
  final l = context.l10n;
  final review = sync.reviewPhoneRecordings(wals);
  if (review == null) {
    OmiFeedback.error(context, l.syncPhoneReviewFailed);
    return false;
  }
  final send = await showOmiConfirm(
    context,
    title: l.phoneRecordingsSendTitle(recordings),
    message: l.syncPhoneReviewBody(OmiDuration.long(review.seconds, l)),
    confirmLabel: l.syncSendToCloud,
    cancelLabel: l.syncKeepOnPhone,
  );
  if (!send || !context.mounted) return false;
  final queued = await sync.confirmPhoneRecordings(review);
  if (!queued && context.mounted) OmiFeedback.error(context, l.syncPhoneReviewFailed);
  return queued;
}

/// On-device recordings never transcribed, which the user may send to the cloud one recording at a
/// time. Nothing is selected for them: a backlog of hours must never go out on one tap.
class PhoneRecordingsPicker extends StatefulWidget {
  const PhoneRecordingsPicker({super.key, required this.sync});

  final SyncProvider sync;

  @override
  State<PhoneRecordingsPicker> createState() => _PhoneRecordingsPickerState();
}

class _PhoneRecordingsPickerState extends State<PhoneRecordingsPicker> {
  final _selected = Set<Wal>.identity();
  final _searchText = <(Wal, int), String>{};
  int? _blocksKey;
  List<RecordingBlock> _blocks = const [];
  String _query = '';
  bool _sending = false;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _searchText.clear();
  }

  // Every way a user might name the day or time: "Today", "Tuesday", "Dec 10", "December 10", "3:45".
  String _searchTextOf(RecordingBlock block, OmiDateFormat dates) => _searchText[(block.oldest, block.seconds)] ??= () {
        final start = recordingDisplayDate(block.startSeconds);
        if (start == null) return context.l10n.onTheWayNoDate.toLowerCase();
        final locale = dates.localeName;
        return [
          dates.dayHeader(start),
          dates.date(start),
          DateFormat.MMMMd(locale).format(start),
          DateFormat.EEEE(locale).format(start),
          dates.timeRange(start, start.add(Duration(seconds: block.seconds))),
          DateFormat.jm(locale).format(start),
          DateFormat.Hm(locale).format(start),
        ].join(' ').replaceAll(RegExp('[  ]'), ' ').toLowerCase();
      }();

  @override
  Widget build(BuildContext context) => ListenableBuilder(listenable: widget.sync, builder: (context, _) => _page());

  Widget _page() {
    final l = context.l10n;
    final dates = OmiDateFormat.of(context);
    final candidates = widget.sync.phoneReviewCandidates;
    final eligible = Set<Wal>.identity()..addAll(candidates);
    _selected.retainWhere(eligible.contains);
    final blocks = _blocksOf(candidates);
    final tokens = _query.toLowerCase().split(RegExp(r'\s+')).where((t) => t.isNotEmpty).toList();
    final days = <String, List<RecordingBlock>>{};
    for (final block in blocks) {
      if (!tokens.every(_searchTextOf(block, dates).contains)) continue;
      final start = recordingDisplayDate(block.startSeconds);
      days.putIfAbsent(start == null ? l.onTheWayNoDate : dates.dayHeader(start), () => []).add(block);
    }
    final picked = blocks.where((b) => b.wals.every(_selected.contains)).toList();
    final pickedSeconds = picked.fold<int>(0, (sum, b) => sum + b.seconds);
    final groups = days.entries.toList();
    return Scaffold(
      appBar: OmiPageBar(isStep: true, leading: const OmiBackButton(), title: Text(l.phoneRecordingsPickerTitle)),
      backgroundColor: OmiColors.surface0,
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.sm),
            child: Text(l.phoneRecordingsPickerHint, style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
          ),
          Padding(
            padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md),
            child: OmiSearchField(
              key: const Key('phone_recordings_search'),
              placeholder: l.phoneRecordingsSearch,
              onChanged: (value) => setState(() => _query = value),
            ),
          ),
          Expanded(
            child: groups.isEmpty
                ? OmiEmptyState(icon: Icons.search_off, title: l.noResultsFound)
                : ListView.separated(
                    padding: const EdgeInsets.all(OmiSpacing.md),
                    itemCount: groups.length,
                    separatorBuilder: (_, __) => const SizedBox(height: OmiSpacing.md),
                    itemBuilder: (_, i) => OmiSettingsGroup(
                      header: groups[i].key,
                      children: [for (final block in groups[i].value) _row(block, dates)],
                    ),
                  ),
          ),
        ],
      ),
      bottomNavigationBar: SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.sm, OmiSpacing.md, OmiSpacing.md),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              if (picked.isNotEmpty) ...[
                Text(l.phoneRecordingsSelected(picked.length),
                    style: OmiType.subhead.copyWith(color: OmiColors.textSecondary)),
                const SizedBox(height: OmiSpacing.xs),
              ],
              OmiButton(
                key: const Key('phone_recordings_send'),
                label: picked.isEmpty
                    ? l.syncSendToCloud
                    : l.phoneRecordingsSendDuration(OmiDuration.compact(pickedSeconds, l)),
                expand: true,
                // Synchronous: the button must not spin behind the confirm dialog.
                onPressed: picked.isEmpty || _sending ? null : () => unawaited(_send(picked)),
              ),
            ],
          ),
        ),
      ),
    );
  }

  // Ordering and grouping run only when the eligible rows or their spans change, not on every rebuild.
  List<RecordingBlock> _blocksOf(List<Wal> candidates) {
    final key = Object.hashAll([for (final w in candidates) (w, w.timerStart, w.seconds)]);
    if (key == _blocksKey) return _blocks;
    _blocksKey = key;
    // omi-perf-allow: sort-in-build -- memoized above; runs only when the eligible rows change
    final newestFirst = [...candidates]..sort((a, b) => b.timerStart.compareTo(a.timerStart));
    return _blocks = groupRecordingBlocks(newestFirst);
  }

  Widget _row(RecordingBlock block, OmiDateFormat dates) {
    final l = context.l10n;
    final on = block.wals.every(_selected.contains);
    final start = recordingDisplayDate(block.startSeconds);
    final fromOmi = block.wals.any((w) => w.processing == WalProcessing.phoneDrain);
    return Semantics(
      checked: on,
      child: OmiSettingsRow(
        key: ValueKey('phone_recording_${block.oldest.id}'),
        leading: Icon(on ? Icons.check_circle : Icons.circle_outlined,
            color: on ? OmiColors.textPrimary : OmiColors.textTertiary),
        title: start == null ? l.onTheWayNoDate : dates.timeRange(start, start.add(Duration(seconds: block.seconds))),
        subtitle: [
          OmiDuration.compact(block.seconds, l),
          fromOmi ? l.phoneRecordingFromOmi : l.storageOnThisPhone,
        ].join(' · '),
        trailing: OmiIconButton(
          icon: const Icon(Icons.play_circle_outline),
          label: l.recordingDetails,
          onPressed: () => _inspect(block, dates),
        ),
        onTap: () => setState(() => on ? _selected.removeAll(block.wals) : _selected.addAll(block.wals)),
      ),
    );
  }

  /// One file opens its own page to listen first; a longer recording lists its files.
  void _inspect(RecordingBlock block, OmiDateFormat dates) {
    if (block.wals.length == 1) {
      routeToPage(context, WalItemDetailPage(wal: block.wals.single));
      return;
    }
    final l = context.l10n;
    showOmiSheet<void>(
      context: context,
      title: l.recordingDetails,
      builder: (sheetContext) => ConstrainedBox(
        constraints: BoxConstraints(maxHeight: MediaQuery.of(sheetContext).size.height * 0.7),
        child: SingleChildScrollView(
          child: OmiSettingsGroup(children: [
            for (final w in block.wals.reversed)
              OmiSettingsRow(
                title: switch (recordingDisplayDate(w.timerStart)) {
                  final start? => dates.time(start),
                  null => l.onTheWayNoDate,
                },
                value: OmiDuration.compact(w.seconds, l),
                onTap: () {
                  Navigator.of(sheetContext).pop();
                  routeToPage(context, WalItemDetailPage(wal: w));
                },
              ),
          ]),
        ),
      ),
    );
  }

  Future<void> _send(List<RecordingBlock> picked) async {
    FocusScope.of(context).unfocus();
    _sending = true;
    final wals = [for (final b in picked) ...b.wals];
    final sent = await sendPhoneRecordingsToCloud(context, widget.sync, wals, recordings: picked.length);
    if (!mounted) return;
    setState(() {
      _sending = false;
      if (sent) _selected.removeAll(wals);
    });
  }
}
