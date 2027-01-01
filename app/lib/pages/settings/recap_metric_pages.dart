// One page per daily recap stat. Each lists exactly what the recap's number counts, over the
// recap's own window, so a tile on the recap always matches the page it opens.
import 'dart:async';

import 'package:flutter/material.dart';

import 'package:omi/backend/http/api/conversations.dart' as conversations_api;
import 'package:omi/backend/http/api/memories.dart' show getMemoriesResult;
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';

typedef RecapMemoriesFetcher = Future<List<Memory>?> Function(DateTime start, DateTime end);

/// Memories created inside the window, from the newest few hundred.
Future<List<Memory>?> fetchRecapMemories(DateTime start, DateTime end) async {
  final found = <Memory>[];
  String? cursor;
  for (var page = 0; page < 3; page++) {
    final result = await getMemoriesResult(limit: 100, cursor: cursor);
    if (result.failureReason != null) return page == 0 ? null : found;
    found.addAll(result.memories.where((m) => !m.createdAt.isBefore(start) && m.createdAt.isBefore(end)));
    cursor = result.nextCursor;
    if (cursor == null || result.memories.isEmpty) break;
  }
  found.sort((a, b) => a.createdAt.compareTo(b.createdAt));
  return found;
}

Future<void> _openConversation(BuildContext context, String? id) async {
  if (id == null || id.isEmpty) return;
  final conversation = await conversations_api.getConversationById(id, userInitiated: true);
  if (!context.mounted) return;
  if (conversation == null) {
    OmiFeedback.error(context, context.l10n.couldNotLoadPage);
    return;
  }
  routeToPage(context, ConversationDetailPage(conversation: conversation));
}

class _RecapPage extends StatelessWidget {
  final String title;
  final DailySummary summary;
  final List<Widget> children;

  const _RecapPage({required this.title, required this.summary, required this.children});

  @override
  Widget build(BuildContext context) {
    final start = summary.windowStart;
    final end = summary.windowEnd;
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: OmiPageBar(
        backgroundColor: OmiColors.surface0,
        elevation: 0,
        leading: Center(child: OmiBackButton.circled(fillColor: OmiColors.surface3)),
        centerTitle: false,
        titleSpacing: 0,
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(title, style: OmiType.headline),
            Text(
              start != null && end != null ? OmiDateFormat.of(context).windowRange(start, end) : summary.formattedDate,
              style: OmiType.footnote.copyWith(color: OmiColors.textTertiary),
            ),
          ],
        ),
      ),
      body: ListView(
        padding: EdgeInsets.fromLTRB(
            OmiSpacing.lg, OmiSpacing.xs, OmiSpacing.lg, MediaQuery.paddingOf(context).bottom + OmiSpacing.xl),
        children: children,
      ),
    );
  }
}

class _Total extends StatelessWidget {
  final String value;
  final String note;

  const _Total(this.value, this.note);

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: const EdgeInsets.only(bottom: OmiSpacing.md),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(value, style: OmiType.largeTitle),
          const SizedBox(height: OmiSpacing.xxs),
          Text(note, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
        ],
      ),
    );
  }
}

class _Card extends StatelessWidget {
  final List<Widget> rows;

  const _Card(this.rows);

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      clipBehavior: Clip.antiAlias,
      child: Column(
        children: [
          for (var i = 0; i < rows.length; i++)
            DecoratedBox(
              decoration: BoxDecoration(
                border: i == rows.length - 1 ? null : Border(bottom: BorderSide(color: OmiColors.border, width: 0.5)),
              ),
              child: rows[i],
            ),
        ],
      ),
    );
  }
}

class _Row extends StatelessWidget {
  final Widget? leading;
  final String title;
  final String? subtitle;
  final Widget? trailing;
  final Widget? below;
  final VoidCallback? onTap;
  final TextStyle? titleStyle;

  const _Row({
    super.key,
    required this.title,
    this.leading,
    this.subtitle,
    this.trailing,
    this.below,
    this.onTap,
    this.titleStyle,
  });

  @override
  Widget build(BuildContext context) {
    return InkWell(
      onTap: onTap,
      child: Container(
        constraints: const BoxConstraints(minHeight: kOmiMinTapTarget),
        padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md, vertical: 12),
        child: Row(
          children: [
            if (leading != null) ...[leading!, const SizedBox(width: 12)],
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(title,
                      maxLines: 2,
                      overflow: TextOverflow.ellipsis,
                      style: titleStyle ?? OmiType.subhead.copyWith(color: OmiColors.textPrimary)),
                  if (subtitle != null && subtitle!.isNotEmpty) ...[
                    const SizedBox(height: 2),
                    Text(subtitle!, style: OmiType.footnote.copyWith(color: OmiColors.textTertiary)),
                  ],
                  if (below != null) ...[const SizedBox(height: 6), below!],
                ],
              ),
            ),
            if (trailing != null) ...[const SizedBox(width: 12), trailing!],
            if (onTap != null) ...[
              const SizedBox(width: OmiSpacing.xxs),
              Icon(Icons.chevron_right, color: OmiColors.textTertiary, size: 18),
            ],
          ],
        ),
      ),
    );
  }
}

Widget _emojiBox(String emoji) => Container(
      width: 30,
      height: 30,
      alignment: Alignment.center,
      decoration: BoxDecoration(color: OmiColors.surface2, borderRadius: OmiRadius.smAll),
      child: Text(emoji.isEmpty ? '💬' : emoji, style: OmiType.subhead),
    );

Widget _empty(String message) => Padding(
      padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xl),
      child: Center(child: Text(message, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary))),
    );

/// The conversations the recap summarized, in the order they happened.
class RecapConversationsPage extends StatelessWidget {
  final DailySummary summary;

  const RecapConversationsPage({super.key, required this.summary});

  @override
  Widget build(BuildContext context) {
    final dates = OmiDateFormat.of(context);
    final l10n = context.l10n;
    return _RecapPage(
      title: l10n.conversations,
      summary: summary,
      children: [
        _Card([
          for (final ref in summary.conversationRefs)
            _Row(
              key: ValueKey('recap_conversation_${ref.id}'),
              leading: _emojiBox(ref.emoji),
              title: ref.title.isEmpty ? l10n.untitledConversation : ref.title,
              subtitle: [
                if (ref.startedAt != null) dates.timestamp(ref.startedAt!),
                if (ref.durationSeconds > 0) OmiDuration.compact(ref.durationSeconds, l10n),
              ].join(' · '),
              onTap: () => _openConversation(context, ref.id),
            ),
        ]),
      ],
    );
  }
}

/// How long each summarized conversation recorded, longest first.
class RecapRecordedPage extends StatelessWidget {
  final DailySummary summary;

  const RecapRecordedPage({super.key, required this.summary});

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    // omi-perf-allow: sort-in-build -- one recap's list, bounded by the producer's prompt budget
    final refs = [...summary.conversationRefs]..sort((a, b) => b.durationSeconds.compareTo(a.durationSeconds));
    final longest = refs.isEmpty ? 1 : refs.first.durationSeconds.clamp(1, 1 << 31);
    return _RecapPage(
      title: l10n.recapRecordedTitle,
      summary: summary,
      children: [
        _Total(summary.stats.formattedDuration, l10n.recapRecordedExplainer),
        if (refs.isNotEmpty)
          _Card([
            for (final ref in refs)
              _Row(
                key: ValueKey('recap_recorded_${ref.id}'),
                title: ref.title.isEmpty ? l10n.untitledConversation : ref.title,
                trailing: SizedBox(
                  width: 52,
                  child: Text(OmiDuration.compact(ref.durationSeconds, l10n),
                      textAlign: TextAlign.right, style: OmiType.footnote.copyWith(color: OmiColors.textSecondary)),
                ),
                below: ClipRRect(
                  borderRadius: OmiRadius.smAll,
                  child: LinearProgressIndicator(
                    value: ref.durationSeconds / longest,
                    minHeight: 6,
                    backgroundColor: OmiColors.surface2,
                    color: OmiColors.textPrimary,
                  ),
                ),
                onTap: () => _openConversation(context, ref.id),
              ),
          ]),
      ],
    );
  }
}

/// Tasks created during the recap window, the same list the recap counts.
class RecapTasksPage extends StatelessWidget {
  final DailySummary summary;

  const RecapTasksPage({super.key, required this.summary});

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final titles = {for (final ref in summary.conversationRefs) ref.id: ref.title};
    // omi-perf-allow: sort-in-build -- one recap's list, bounded by the producer's prompt budget
    final items = [...summary.actionItems]..sort((a, b) => (a.completed ? 1 : 0).compareTo(b.completed ? 1 : 0));
    return _RecapPage(
      title: l10n.tasks,
      summary: summary,
      children: [
        if (items.isEmpty) _empty(l10n.recapNoTasks),
        if (items.isNotEmpty)
          _Card([
            for (final item in items)
              _Row(
                leading: Icon(
                  item.completed ? Icons.check_circle : Icons.radio_button_unchecked,
                  color: item.completed ? OmiColors.success : OmiColors.textTertiary,
                  size: 20,
                ),
                title: item.description,
                titleStyle: item.completed
                    ? OmiType.subhead.copyWith(color: OmiColors.textTertiary, decoration: TextDecoration.lineThrough)
                    : null,
                subtitle: titles[item.sourceConversationId],
                onTap: item.sourceConversationId == null
                    ? null
                    : () => _openConversation(context, item.sourceConversationId),
              ),
          ]),
      ],
    );
  }
}

/// Memories Omi created during the recap window.
class RecapMemoriesPage extends StatefulWidget {
  final DailySummary summary;
  final RecapMemoriesFetcher fetch;

  const RecapMemoriesPage({super.key, required this.summary, this.fetch = fetchRecapMemories});

  @override
  State<RecapMemoriesPage> createState() => _RecapMemoriesPageState();
}

class _RecapMemoriesPageState extends State<RecapMemoriesPage> {
  List<Memory>? _memories;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    unawaited(_load());
  }

  (DateTime, DateTime)? get _window {
    final s = widget.summary;
    if (s.hasWindow) return (s.windowStart!, s.windowEnd!);
    final day = DateTime.tryParse(s.date);
    if (day == null) return null;
    return (day, DateTime(day.year, day.month, day.day + 1));
  }

  Future<void> _load() async {
    final window = _window;
    final memories = window == null ? const <Memory>[] : await widget.fetch(window.$1, window.$2);
    if (!mounted) return;
    setState(() {
      _memories = memories;
      _failed = memories == null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final titles = {for (final ref in widget.summary.conversationRefs) ref.id: ref.title};
    final memories = _memories;
    return _RecapPage(
      title: l10n.memories,
      summary: widget.summary,
      children: [
        if (_failed)
          OmiErrorState(message: l10n.somethingWentWrong, onRetry: _load)
        else if (memories == null)
          const Padding(padding: EdgeInsets.all(OmiSpacing.xl), child: Center(child: OmiSpinner()))
        else if (memories.isEmpty)
          _empty(l10n.recapNoMemories)
        else
          _Card([
            for (final memory in memories)
              _Row(
                key: ValueKey('recap_memory_${memory.id}'),
                title: memory.content,
                subtitle: titles[memory.conversationId],
                onTap: memory.conversationId == null ? null : () => _openConversation(context, memory.conversationId),
              ),
          ]),
      ],
    );
  }
}

/// Mac screen time over the window, by clock hour.
class RecapScreenTimePage extends StatelessWidget {
  final DailySummary summary;

  const RecapScreenTimePage({super.key, required this.summary});

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final hours = summary.stats.watchingByHour;
    return _RecapPage(
      title: l10n.recapScreenTimeTitle,
      summary: summary,
      children: [
        _Total(summary.stats.formattedWatchingDuration ?? '0m', l10n.recapScreenTimeExplainer),
        if (hours.length > 1) _HourBars(hours),
      ],
    );
  }
}

class _HourBars extends StatelessWidget {
  final List<HourMinutes> hours;

  const _HourBars(this.hours);

  @override
  Widget build(BuildContext context) {
    final dates = OmiDateFormat.of(context);
    final ticks = [0, hours.length ~/ 2, hours.length - 1];
    return Container(
      key: const ValueKey('recap_screen_hours'),
      padding: const EdgeInsets.fromLTRB(12, 12, 12, 10),
      decoration: BoxDecoration(color: OmiColors.surface1, borderRadius: OmiRadius.lgAll),
      child: Column(
        children: [
          SizedBox(
            height: 90,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.end,
              children: [
                for (final h in hours)
                  Expanded(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 1),
                      child: FractionallySizedBox(
                        heightFactor: (h.minutes / 60).clamp(0.04, 1.0),
                        child: DecoratedBox(
                          decoration: BoxDecoration(
                            color: h.minutes > 0 ? OmiColors.textPrimary : OmiColors.surface3,
                            borderRadius: const BorderRadius.vertical(top: Radius.circular(2)),
                          ),
                        ),
                      ),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: 6),
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              for (final i in ticks)
                Text(dates.time(hours[i].hour), style: OmiType.caption.copyWith(color: OmiColors.textTertiary)),
            ],
          ),
        ],
      ),
    );
  }
}
