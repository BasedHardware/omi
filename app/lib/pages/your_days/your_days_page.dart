// Your days, opened from Home's calendar: a week of day cards and a month heat map whose day or
// range selection opens recaps, chat scoped to those dates, or the conversations list.

import 'dart:async';

import 'package:flutter/cupertino.dart';
import 'package:flutter/material.dart';

import 'package:clock/clock.dart';

import 'package:omi/backend/http/api/messages.dart' show ChatPageContext;
import 'package:omi/backend/http/api/users.dart' show DailySummarySettings, getDailySummarySettings;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/conversations/day_conversations_page.dart';
import 'package:omi/pages/conversations/widgets/day_summary_link.dart' show daySummaryFailureMessage;
import 'package:omi/pages/settings/daily_summary_detail_page.dart';
import 'package:omi/pages/your_days/your_days_model.dart';
import 'package:omi/pages/your_days/your_days_source.dart';
import 'package:omi/services/recap_events.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/l10n_extensions.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

enum YourDaysView { week, month }

typedef YourDaysChatOpener = Future<void> Function(BuildContext context, ChatPageContext scope, String? draft);

/// Your days, from Home's calendar button: the week as one card per day (its recap, or a way to
/// write one) and the month as a heat map of how busy each day was. A day or a run of days in the
/// month can be summarized, asked about, or listed as conversations.
class YourDaysPage extends StatefulWidget {
  const YourDaysPage({
    super.key,
    this.source,
    this.initialView = YourDaysView.week,
    this.loadRecapSettings,
    this.openChat,
    this.onShowRange,
  });

  /// Injectable for tests; defaults to the app's endpoints.
  final YourDaysSource? source;
  final YourDaysView initialView;
  final Future<DailySummarySettings?> Function()? loadRecapSettings;

  /// Opens chat scoped to a run of days; defaults to the chat sheet.
  final YourDaysChatOpener? openChat;

  /// Filters Home's list to a run of days (Home owns the list). The page closes first.
  final void Function(DateTime start, DateTime end)? onShowRange;

  @override
  State<YourDaysPage> createState() => _YourDaysPageState();
}

class _YourDaysPageState extends State<YourDaysPage> {
  late final YourDaysSource _source = widget.source ?? YourDaysSource();
  late YourDaysView _view = widget.initialView;
  StreamSubscription<String>? _deletions;

  // Week
  DateTime? _weekStart;
  Map<DateTime, int> _weekCounts = const {};
  Map<String, DailySummary> _recaps = const {};
  bool _weekLoading = true;
  bool _weekFailed = false;

  /// One of the week's two reads failed, or a read came back cut short: the cards may be missing
  /// conversations or recaps, and the page says so instead of presenting them as the whole week.
  bool _weekReadFailed = false;
  bool _weekTruncated = false;
  int _weekGeneration = 0;
  final Set<String> _writing = {};
  DailySummarySettings? _recapSettings;

  // Month
  late DateTime _month = DateTime(clock.now().year, clock.now().month);
  Map<DateTime, int> _monthCounts = const {};
  bool _monthLoading = true;
  bool _monthFailed = false;
  bool _monthTruncated = false;
  bool _monthLoaded = false;
  int _monthGeneration = 0;
  DayRange? _selection;

  DateTime get _today => dayOnly(clock.now());

  @override
  void initState() {
    super.initState();
    _deletions = recapDeletions.listen((id) {
      _source.forget(id);
      if (mounted) setState(() => _recaps = Map.of(_recaps)..removeWhere((_, r) => r.id == id));
    });
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _weekStart = weekStartOf(_today, MaterialLocalizations.of(context).firstDayOfWeekIndex);
      _trackOpened();
      unawaited(_loadWeek());
      if (_view == YourDaysView.month) unawaited(_loadMonth());
      unawaited(_loadRecapSettings());
    });
  }

  @override
  void dispose() {
    _deletions?.cancel();
    super.dispose();
  }

  void _trackOpened() => PlatformManager.instance.analytics.yourDaysOpened(view: _view.name);

  /// Only the "recap tonight" hint depends on it; a failed read (null) leaves the hint out.
  Future<void> _loadRecapSettings() async {
    final settings = await (widget.loadRecapSettings ?? getDailySummarySettings)();
    if (mounted) setState(() => _recapSettings = settings);
  }

  /// [fresh]: a pull to refresh, which reads the recaps again instead of reusing the pages read.
  Future<void> _loadWeek({bool fresh = false}) async {
    final start = _weekStart;
    if (start == null) return;
    final generation = ++_weekGeneration;
    setState(() {
      _weekLoading = true;
      _weekFailed = false;
    });
    final range = DayRange(start, DateTime(start.year, start.month, start.day + 6));
    final results =
        await Future.wait<Object>([_source.countsIn(range), _source.recapsFrom(start, today: _today, fresh: fresh)]);
    if (!mounted || generation != _weekGeneration) return;
    final counts = results[0] as ({Map<DateTime, int> counts, bool ok, bool truncated});
    final recaps = results[1] as ({Map<String, DailySummary> byDate, bool ok, bool complete});
    setState(() {
      _weekLoading = false;
      _weekFailed = !counts.ok && !recaps.ok;
      _weekReadFailed = !counts.ok || !recaps.ok;
      _weekTruncated = counts.truncated || !recaps.complete;
      // A failed read keeps the last good answer rather than showing empty days.
      if (counts.ok) _weekCounts = counts.counts;
      if (recaps.ok) _recaps = recaps.byDate;
    });
  }

  Future<void> _loadMonth() async {
    final month = _month;
    final generation = ++_monthGeneration;
    setState(() {
      _monthLoading = true;
      _monthFailed = false;
    });
    final range = DayRange(month, DateTime(month.year, month.month + 1, 0));
    final result = await _source.countsIn(range);
    if (!mounted || generation != _monthGeneration) return;
    setState(() {
      _monthLoading = false;
      _monthLoaded = true;
      _monthFailed = !result.ok;
      _monthTruncated = result.truncated;
      _monthCounts = result.counts;
    });
  }

  void _setView(YourDaysView view) {
    if (view == _view) return;
    OmiHaptics.selection();
    setState(() => _view = view);
    _trackOpened();
    if (view == YourDaysView.month && !_monthLoaded) unawaited(_loadMonth());
  }

  void _shiftWeek(int weeks) {
    final start = _weekStart;
    if (start == null) return;
    OmiHaptics.selection();
    setState(() => _weekStart = DateTime(start.year, start.month, start.day + 7 * weeks));
    unawaited(_loadWeek());
  }

  void _shiftMonth(int months) {
    OmiHaptics.selection();
    setState(() {
      _month = DateTime(_month.year, _month.month + months);
      _selection = null;
      _monthCounts = const {};
    });
    unawaited(_loadMonth());
  }

  Future<void> _openRecap(DailySummary recap) async {
    PlatformManager.instance.analytics.yourDaysDayCardTapped(hasRecap: true);
    await routeToPage(context, DailySummaryDetailPage(summaryId: recap.id, summary: recap));
  }

  Future<void> _openDayConversations(DateTime day) async {
    PlatformManager.instance.analytics.yourDaysDayCardTapped(hasRecap: false);
    await routeToPage(context, DayConversationsPage(date: day));
  }

  Future<void> _writeRecap(DateTime day) async {
    final key = recapDateKey(day);
    if (_writing.contains(key)) return;
    OmiHaptics.selection();
    setState(() => _writing.add(key));
    final result = await _source.writeRecap(key);
    if (!mounted) return;
    setState(() => _writing.remove(key));
    switch (result) {
      case ApiSuccess(:final data):
        PlatformManager.instance.analytics.recapWrittenOnDemand(outcome: 'written');
        _source.remember(data);
        setState(() => _recaps = {..._recaps, data.date: data});
      case ApiFailure(:final problem):
        PlatformManager.instance.analytics.recapWrittenOnDemand(outcome: 'failed');
        OmiFeedback.error(context, daySummaryFailureMessage(context, problem));
    }
  }

  void _select(DateTime day) {
    OmiHaptics.selection();
    final next = nextSelection(_selection, day);
    setState(() => _selection = next);
    if (next != null) PlatformManager.instance.analytics.yourDaysRangeSelected(days: next.days);
  }

  Future<void> _openChat(ChatPageContext scope, String? draft) async {
    final open = widget.openChat;
    if (open != null) return open(context, scope, draft);
    await openChatSheet(context, ChatPage(initialChatContext: scope, initialDraft: draft));
  }

  Future<void> _summarize(DayRange range) async {
    PlatformManager.instance.analytics.yourDaysRangeAction(action: 'summarize', days: range.days);
    final label = OmiDateFormat.of(context).dayRange(range.start, range.end);
    await _openChat(dayRangeChatContext(range, title: label), context.l10n.yourDaysSummarizePrompt(label));
  }

  Future<void> _ask(DayRange range, {String source = 'ask'}) async {
    PlatformManager.instance.analytics.yourDaysRangeAction(action: source, days: range.days);
    final label = OmiDateFormat.of(context).dayRange(range.start, range.end);
    await _openChat(dayRangeChatContext(range, title: label), null);
  }

  Future<void> _seeConversations(DayRange range) async {
    PlatformManager.instance.analytics.yourDaysRangeAction(action: 'conversations', days: range.days);
    if (range.isSingleDay) {
      await routeToPage(context, DayConversationsPage(date: range.start));
      return;
    }
    final show = widget.onShowRange;
    Navigator.of(context).pop();
    show?.call(range.start, range.end);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: AppBar(leading: const OmiBackButton(), title: Text(l10n.yourDaysTitle)),
      body: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Padding(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, 0),
            child: CupertinoSlidingSegmentedControl<YourDaysView>(
              key: const Key('your_days_tabs'),
              groupValue: _view,
              backgroundColor: OmiColors.surface1,
              thumbColor: OmiColors.surface3,
              onValueChanged: (view) {
                if (view != null) _setView(view);
              },
              children: {
                YourDaysView.week: _segment(l10n.week),
                YourDaysView.month: _segment(l10n.usageMonth),
              },
            ),
          ),
          Expanded(child: _view == YourDaysView.week ? _buildWeek(context) : _buildMonth(context)),
        ],
      ),
    );
  }

  Widget _segment(String label) => Padding(
        padding: const EdgeInsets.symmetric(vertical: OmiSpacing.xs),
        child: Text(label, style: OmiType.subhead.copyWith(fontWeight: FontWeight.w600)),
      );

  Widget _stepper({
    required String label,
    required String previousLabel,
    required String nextLabel,
    required VoidCallback onPrevious,
    required VoidCallback? onNext,
    required Key nextKey,
  }) {
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs, vertical: OmiSpacing.xs),
      child: Row(
        children: [
          OmiIconButton(icon: const Icon(Icons.chevron_left_rounded), label: previousLabel, onPressed: onPrevious),
          Expanded(
            child: Text(
              label,
              textAlign: TextAlign.center,
              style: OmiType.body.copyWith(fontWeight: FontWeight.w600),
            ),
          ),
          OmiIconButton(
              key: nextKey, icon: const Icon(Icons.chevron_right_rounded), label: nextLabel, onPressed: onNext),
        ],
      ),
    );
  }

  // ---------------------------------------------------------------------------------------------
  // Week

  Widget _buildWeek(BuildContext context) {
    final l10n = context.l10n;
    final start = _weekStart;
    if (start == null) return const SizedBox.shrink();
    final dates = OmiDateFormat.of(context);
    final end = DateTime(start.year, start.month, start.day + 6);
    final isCurrentWeek = !end.isBefore(_today);
    final days = weekDays(weekStart: start, today: _today, counts: _weekCounts, recaps: _recaps);
    final Widget list;
    if (_weekLoading && _weekCounts.isEmpty && _recaps.isEmpty) {
      list = const OmiLoadingState();
    } else if (_weekFailed) {
      list = OmiErrorState(message: l10n.yourDaysLoadFailed, onRetry: _loadWeek);
    } else {
      list = RefreshIndicator(
        onRefresh: () => _loadWeek(fresh: true),
        color: OmiColors.onAccent,
        backgroundColor: OmiColors.accent,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
          children: [
            if (_weekReadFailed || _weekTruncated)
              Padding(
                padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
                child: OmiPartialNotice(
                  key: const Key('your_days_week_partial'),
                  message: _weekReadFailed ? l10n.yourDaysLoadFailed : l10n.yourDaysCountsPartial,
                  onRetry: _loadWeek,
                ),
              ),
            for (final day in days)
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: _DayCard(
                  key: ValueKey('your_days_day_${recapDateKey(day.day)}'),
                  day: day,
                  isToday: day.day == _today,
                  writing: _writing.contains(recapDateKey(day.day)),
                  recapHour: _recapSettings?.enabled == true ? _recapSettings!.hour : null,
                  onOpenRecap: _openRecap,
                  onOpenConversations: _openDayConversations,
                  onWriteRecap: _writeRecap,
                ),
              ),
          ],
        ),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepper(
          label: dates.dayRange(start, end),
          previousLabel: l10n.yourDaysPreviousWeek,
          nextLabel: l10n.yourDaysNextWeek,
          onPrevious: () => _shiftWeek(-1),
          onNext: isCurrentWeek ? null : () => _shiftWeek(1),
          nextKey: const Key('your_days_next_week'),
        ),
        Expanded(child: list),
        SafeArea(
          top: false,
          minimum: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.md),
          child: OmiButton.secondary(
            key: const Key('your_days_ask_week'),
            label: l10n.yourDaysAskAboutWeek,
            icon: Icons.chat_bubble_outline_rounded,
            pill: true,
            expand: true,
            onPressed: () => _ask(DayRange(start, end.isAfter(_today) ? _today : end), source: 'ask_week'),
          ),
        ),
      ],
    );
  }

  // ---------------------------------------------------------------------------------------------
  // Month

  Widget _buildMonth(BuildContext context) {
    final l10n = context.l10n;
    final dates = OmiDateFormat.of(context);
    final now = clock.now();
    final isCurrentMonth = _month.year == now.year && _month.month == now.month;
    final firstDay = MaterialLocalizations.of(context).firstDayOfWeekIndex;
    final narrow = dates.narrowWeekdays;
    final weekdays = [for (var i = 0; i < 7; i++) narrow[(firstDay + i) % 7]];
    final leading = (_month.weekday % 7 - firstDay) % 7;
    final daysInMonth = DateTime(_month.year, _month.month + 1, 0).day;
    final cellCount = ((leading + daysInMonth + 6) ~/ 7) * 7;
    final selection = _selection;
    final Widget grid;
    if (_monthLoading && !_monthLoaded) {
      grid = const Padding(padding: EdgeInsets.all(OmiSpacing.xl), child: Center(child: OmiSpinner()));
    } else if (_monthFailed) {
      grid = OmiErrorState(message: l10n.yourDaysLoadFailed, onRetry: _loadMonth);
    } else {
      grid = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (_monthTruncated)
            Padding(
              padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
              child: OmiPartialNotice(message: l10n.yourDaysCountsPartial, onRetry: _loadMonth),
            ),
          ExcludeSemantics(
            child: Row(
              children: [
                for (final w in weekdays)
                  Expanded(
                    child: Text(
                      w,
                      textAlign: TextAlign.center,
                      style: OmiType.footnote.copyWith(fontWeight: FontWeight.w600, color: OmiColors.textTertiary),
                    ),
                  ),
              ],
            ),
          ),
          const SizedBox(height: OmiSpacing.xs),
          for (var row = 0; row < cellCount ~/ 7; row++)
            Padding(
              padding: const EdgeInsets.only(bottom: 6),
              child: Row(
                children: [
                  for (var col = 0; col < 7; col++)
                    Expanded(
                      child: Padding(
                        padding: const EdgeInsets.symmetric(horizontal: 3),
                        child: () {
                          final dayNumber = row * 7 + col - leading + 1;
                          if (dayNumber < 1 || dayNumber > daysInMonth) return const SizedBox(height: 44);
                          final day = DateTime(_month.year, _month.month, dayNumber);
                          return _HeatCell(
                            key: ValueKey('your_days_cell_${recapDateKey(day)}'),
                            day: day,
                            count: _monthCounts[day] ?? 0,
                            future: day.isAfter(_today),
                            selected: selection?.contains(day) ?? false,
                            onTap: () => _select(day),
                          );
                        }(),
                      ),
                    ),
                ],
              ),
            ),
          const SizedBox(height: OmiSpacing.xxs),
          const _HeatLegend(),
        ],
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        _stepper(
          label: dates.monthYear(_month),
          previousLabel: l10n.yourDaysPreviousMonth,
          nextLabel: l10n.yourDaysNextMonth,
          onPrevious: () => _shiftMonth(-1),
          onNext: isCurrentMonth ? null : () => _shiftMonth(1),
          nextKey: const Key('your_days_next_month'),
        ),
        Expanded(
          child: SingleChildScrollView(
            padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
            child: grid,
          ),
        ),
        if (selection != null)
          _RangePanel(
            key: const Key('your_days_range_panel'),
            range: selection,
            conversations: [
              for (final entry in _monthCounts.entries)
                if (selection.contains(entry.key)) entry.value,
            ].fold(0, (a, b) => a + b),
            onSummarize: () => _summarize(selection),
            onAsk: () => _ask(selection),
            onSeeConversations: () => _seeConversations(selection),
          ),
      ],
    );
  }
}

/// One day of the week: its recap, today so far, a day still owed a recap (Write Recap), a recap
/// being written, or a day with nothing recorded.
class _DayCard extends StatelessWidget {
  const _DayCard({
    super.key,
    required this.day,
    required this.isToday,
    required this.writing,
    required this.recapHour,
    required this.onOpenRecap,
    required this.onOpenConversations,
    required this.onWriteRecap,
  });

  final YourDay day;
  final bool isToday;
  final bool writing;
  final int? recapHour;
  final ValueChanged<DailySummary> onOpenRecap;
  final ValueChanged<DateTime> onOpenConversations;
  final ValueChanged<DateTime> onWriteRecap;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final dates = OmiDateFormat.of(context);
    final recap = day.recap;
    final empty = recap == null && day.conversations == 0 && !writing;
    final dateColumn = SizedBox(
      width: 44,
      child: Column(
        children: [
          Text(
            dates.weekdayShort(day.day).toUpperCase(),
            style: OmiType.caption.copyWith(fontWeight: FontWeight.w600, color: OmiColors.textSecondary),
          ),
          Text(
            '${day.day.day}',
            style: OmiType.title3.copyWith(
              fontWeight: FontWeight.w700,
              color: empty ? OmiColors.textTertiary : OmiColors.textPrimary,
            ),
          ),
        ],
      ),
    );
    Widget? trailing;
    VoidCallback? onTap;
    final Widget body;
    if (writing) {
      body = Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          FractionallySizedBox(widthFactor: 0.7, child: _placeholderBar(12, OmiColors.surface3)),
          const SizedBox(height: OmiSpacing.xs),
          FractionallySizedBox(widthFactor: 0.45, child: _placeholderBar(10, OmiColors.surface2)),
        ],
      );
      trailing = Text(l10n.yourDaysWriting, style: OmiType.caption.copyWith(color: OmiColors.textSecondary));
    } else if (recap != null) {
      final stats = l10n.conversationCount(recap.stats.totalConversations);
      final firstLine = recap.highlights.isNotEmpty ? recap.highlights.first.topic.trim() : '';
      body = _texts(
        recap.headline.trim().isEmpty ? dates.dayHeader(day.day) : recap.headline.trim(),
        firstLine.isEmpty ? stats : '$firstLine · $stats',
      );
      onTap = () => onOpenRecap(recap);
    } else if (isToday) {
      final count = l10n.conversationCount(day.conversations);
      final hour = recapHour;
      body = _texts(
        l10n.yourDaysTodaySoFar,
        hour == null
            ? count
            : '$count · ${l10n.yourDaysRecapTonight(dates.time(DateTime(day.day.year, day.day.month, day.day.day, hour)))}',
      );
      if (day.conversations > 0) onTap = () => onOpenConversations(day.day);
    } else if (day.conversations > 0) {
      body = _texts(l10n.conversationCount(day.conversations), l10n.yourDaysNoRecapYet);
      onTap = () => onOpenConversations(day.day);
      trailing = OmiButton(
        key: ValueKey('your_days_write_${recapDateKey(day.day)}'),
        label: l10n.yourDaysWriteRecap,
        variant: OmiButtonVariant.secondary,
        size: OmiButtonSize.compact,
        pill: true,
        onPressed: () => onWriteRecap(day.day),
      );
    } else {
      body = Text(l10n.yourDaysNothingRecorded, style: OmiType.subhead.copyWith(color: OmiColors.textTertiary));
    }
    final content = Padding(
      padding: const EdgeInsets.all(14),
      child: Row(
        children: [
          dateColumn,
          const SizedBox(width: OmiSpacing.sm),
          Expanded(child: body),
          if (trailing != null) ...[const SizedBox(width: OmiSpacing.sm), trailing],
        ],
      ),
    );
    if (empty) {
      return DecoratedBox(
        decoration: BoxDecoration(
          borderRadius: OmiRadius.lgAll,
          border: Border.all(color: OmiColors.border),
        ),
        child: content,
      );
    }
    return Material(
      color: OmiColors.surface1,
      borderRadius: OmiRadius.lgAll,
      clipBehavior: Clip.antiAlias,
      child: InkWell(onTap: onTap, child: content),
    );
  }

  static Widget _texts(String title, String subtitle) => Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(title,
              style: OmiType.body.copyWith(fontWeight: FontWeight.w600), maxLines: 2, overflow: TextOverflow.ellipsis),
          const SizedBox(height: 3),
          Text(
            subtitle,
            style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
          ),
        ],
      );

  static Widget _placeholderBar(double height, Color color) => Container(
        height: height,
        decoration: BoxDecoration(color: color, borderRadius: BorderRadius.circular(height / 2)),
      );
}

/// The heat map's fill for a busy-ness level: the neutral accent at rising strength, so it reads in
/// both themes without a decorative colour (INV-UI-1).
Color heatColor(int level) => switch (level) {
      0 => OmiColors.surface1,
      1 => OmiColors.accent.withValues(alpha: 0.22),
      2 => OmiColors.accent.withValues(alpha: 0.4),
      _ => OmiColors.accent.withValues(alpha: 0.64),
    };

class _HeatCell extends StatelessWidget {
  const _HeatCell({
    super.key,
    required this.day,
    required this.count,
    required this.future,
    required this.selected,
    required this.onTap,
  });

  final DateTime day;
  final int count;
  final bool future;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final level = future ? 0 : heatLevel(count);
    final dates = OmiDateFormat.of(context);
    return Semantics(
      button: !future,
      selected: selected,
      label: '${dates.date(day)}, ${context.l10n.conversationCount(count)}',
      excludeSemantics: true,
      // The selection ring sits in front of the fill and the ink, so nothing paints over it.
      child: DecoratedBox(
        position: DecorationPosition.foreground,
        decoration: ShapeDecoration(
          shape: RoundedRectangleBorder(
            borderRadius: OmiRadius.mdAll,
            side: selected ? BorderSide(color: OmiColors.textPrimary, width: 2) : BorderSide.none,
          ),
        ),
        child: Material(
          color: future ? Colors.transparent : heatColor(level),
          shape: const RoundedRectangleBorder(borderRadius: OmiRadius.mdAll),
          clipBehavior: Clip.antiAlias,
          child: InkWell(
            onTap: future ? null : onTap,
            child: SizedBox(
              height: 44,
              child: Center(
                child: Text(
                  '${day.day}',
                  style: OmiType.subhead.copyWith(
                    fontWeight: FontWeight.w600,
                    color: future
                        ? OmiColors.textTertiary
                        : level == 3
                            ? OmiColors.onAccent
                            : OmiColors.textPrimary,
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}

/// The legend's 12 pt swatches: the heat cells' corner, scaled down.
const _swatchRadius = BorderRadius.all(Radius.circular(OmiRadius.md / 4));

class _HeatLegend extends StatelessWidget {
  const _HeatLegend();

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final style = OmiType.caption.copyWith(color: OmiColors.textTertiary);
    return ExcludeSemantics(
      child: Row(
        mainAxisAlignment: MainAxisAlignment.end,
        children: [
          Text(l10n.yourDaysLight, style: style),
          for (var level = 0; level <= 3; level++)
            Container(
              margin: const EdgeInsets.only(left: 6),
              width: 12,
              height: 12,
              decoration: BoxDecoration(color: heatColor(level), borderRadius: _swatchRadius),
            ),
          const SizedBox(width: 6),
          Text(l10n.yourDaysBusy, style: style),
        ],
      ),
    );
  }
}

/// The month's selection: which days, how many conversations, and what to do with them.
class _RangePanel extends StatelessWidget {
  const _RangePanel({
    super.key,
    required this.range,
    required this.conversations,
    required this.onSummarize,
    required this.onAsk,
    required this.onSeeConversations,
  });

  final DayRange range;
  final int conversations;
  final VoidCallback onSummarize;
  final VoidCallback onAsk;
  final VoidCallback onSeeConversations;

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    final dates = OmiDateFormat.of(context);
    return DecoratedBox(
      decoration: BoxDecoration(
        color: OmiColors.surface1,
        borderRadius: const BorderRadius.vertical(top: Radius.circular(OmiRadius.xl)),
      ),
      child: SafeArea(
        top: false,
        minimum: const EdgeInsets.fromLTRB(OmiSpacing.md, 18, OmiSpacing.md, OmiSpacing.md),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Wrap(
              alignment: WrapAlignment.spaceBetween,
              crossAxisAlignment: WrapCrossAlignment.end,
              spacing: OmiSpacing.sm,
              children: [
                Text(dates.dayRange(range.start, range.end),
                    style: OmiType.headline.copyWith(fontWeight: FontWeight.w700)),
                Text(
                  '${l10n.yourDaysDayCount(range.days)} · ${l10n.conversationCount(conversations)}',
                  style: OmiType.footnote.copyWith(color: OmiColors.textSecondary),
                ),
              ],
            ),
            const SizedBox(height: 14),
            OmiButton(
              key: const Key('your_days_summarize'),
              label: l10n.yourDaysSummarize,
              pill: true,
              expand: true,
              onPressed: onSummarize,
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: OmiButton.secondary(
                    key: const Key('your_days_ask'),
                    label: l10n.yourDaysAsk,
                    pill: true,
                    expand: true,
                    maxLines: 2,
                    onPressed: onAsk,
                  ),
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: OmiButton.secondary(
                    key: const Key('your_days_see_conversations'),
                    label: l10n.yourDaysSeeConversations,
                    pill: true,
                    expand: true,
                    maxLines: 2,
                    onPressed: onSeeConversations,
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
