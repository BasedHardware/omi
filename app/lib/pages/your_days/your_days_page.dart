// Your days, opened from Home's calendar: a week of day cards and a month heat map whose day or
// range selection opens recaps, chat scoped to those dates, or the conversations list.

import 'dart:async';
import 'dart:math' as math;

import 'package:flutter/cupertino.dart';
import 'package:flutter/gestures.dart';
import 'package:flutter/material.dart';

import 'package:clock/clock.dart';

import 'package:omi/backend/http/api/messages.dart' show ChatPageContext;
import 'package:omi/backend/http/api/users.dart' show DailySummarySettings, getDailySummarySettings;
import 'package:omi/backend/http/api_result.dart';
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

/// How the last read of a run of days went.
class _ReadState {
  const _ReadState({this.loading = false, this.ok = true, this.partial = false});

  final bool loading;

  /// The last read finished with every call answered.
  final bool ok;

  /// The last read came back cut short: counts or recaps may be missing.
  final bool partial;
}

class _YourDaysPageState extends State<YourDaysPage> {
  late final YourDaysSource _source = widget.source ?? YourDaysSource.forSignedInUser();
  late YourDaysView _view = widget.initialView;
  StreamSubscription<String>? _deletions;
  bool _started = false;

  /// Each run of days read at most once a visit unless pulled to refresh: going back to a week
  /// already seen draws what was read, at once.
  final Map<DayRange, _ReadState> _reads = {};
  final Map<DayRange, Future<void>> _inFlight = {};

  // Week
  DateTime? _weekStart;
  final Set<String> _writing = {};
  DailySummarySettings? _recapSettings;

  // Month
  late DateTime _month = DateTime(clock.now().year, clock.now().month);
  DayRange? _selection;

  DateTime get _today => dayOnly(clock.now());

  DayRange _weekOf(DateTime start) => DayRange(start, DateTime(start.year, start.month, start.day + 6));
  DayRange _monthOf(DateTime month) => DayRange(month, DateTime(month.year, month.month + 1, 0));

  @override
  void initState() {
    super.initState();
    _deletions = recapDeletions.listen((id) {
      _source.forget(id);
      if (mounted) setState(() {});
    });
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    if (_started) return;
    _started = true;
    // The week start is known before the first frame, so a cached week draws on it.
    _weekStart = weekStartOf(_today, MaterialLocalizations.of(context).firstDayOfWeekIndex);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted) return;
      _trackOpened();
      unawaited(_loadRecapSettings());
      unawaited(_openView());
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

  /// The view's current range first, then the one before it (recent weeks before older ones).
  Future<void> _openView() async {
    if (_view == YourDaysView.week) {
      final start = _weekStart;
      if (start == null) return;
      await _ensure(_weekOf(start));
      if (mounted) _prefetch(_weekOf(DateTime(start.year, start.month, start.day - 7)));
    } else {
      final month = _month;
      await _ensure(_monthOf(month));
      if (mounted) _prefetch(_monthOf(DateTime(month.year, month.month - 1)));
    }
  }

  /// Reads [range] unless this visit already read it whole (or is reading it). A range whose last
  /// read failed, such as a prefetch while offline, is read again when it is shown.
  Future<void> _ensure(DayRange range) {
    final running = _inFlight[range];
    if (running != null) return running;
    if (_reads[range]?.ok == true) return Future.value();
    return _read(range);
  }

  /// A range next to the visible one, in the direction the reader is going: read after the visible
  /// days' calls, and only if it holds a day that has started.
  void _prefetch(DayRange range) {
    if (range.start.isAfter(_today) || _reads.containsKey(range) || _inFlight.containsKey(range)) return;
    unawaited(_read(range, prefetch: true));
  }

  /// [fresh]: a pull to refresh, which reads the recaps again instead of reusing the pages read and
  /// lists every recap-less day again.
  Future<void> _read(DayRange range, {bool fresh = false, bool prefetch = false}) {
    final previous = _reads[range];
    setState(
        () => _reads[range] = _ReadState(loading: true, ok: previous?.ok ?? true, partial: previous?.partial ?? false));
    late final Future<void> read;
    read = () async {
      final result = await _source.refresh(range, today: _today, fresh: fresh, prefetch: prefetch);
      if (!mounted) return;
      final current = _inFlight[range];
      final recovered = current == null && _reads[range]?.ok == false && result.ok;
      if (!identical(current, read) && !recovered) return;
      setState(() => _reads[range] = _ReadState(ok: result.ok, partial: result.partial));
    }();
    _inFlight[range] = read;
    return read.whenComplete(() {
      if (identical(_inFlight[range], read)) _inFlight.remove(range);
    });
  }

  Future<void> _refresh(DayRange range) {
    // A pull to refresh waits for its own fresh read, not one already running.
    return _read(range, fresh: true);
  }

  void _setView(YourDaysView view) {
    if (view == _view) return;
    OmiHaptics.selection();
    setState(() => _view = view);
    _trackOpened();
    unawaited(_openView());
  }

  void _shiftWeek(int weeks) {
    final start = _weekStart;
    if (start == null) return;
    final next = DateTime(start.year, start.month, start.day + 7 * weeks);
    if (next.isAfter(_today)) return;
    OmiHaptics.selection();
    setState(() => _weekStart = next);
    unawaited(() async {
      await _ensure(_weekOf(next));
      if (mounted) _prefetch(_weekOf(DateTime(next.year, next.month, next.day + 7 * weeks.sign)));
    }());
  }

  void _shiftMonth(int months) {
    final next = DateTime(_month.year, _month.month + months);
    if (next.isAfter(_today)) return;
    OmiHaptics.selection();
    setState(() {
      _month = next;
      _selection = null;
    });
    unawaited(() async {
      await _ensure(_monthOf(next));
      if (mounted) _prefetch(_monthOf(DateTime(next.year, next.month + months.sign)));
    }());
  }

  Future<void> _openRecap(RecapPreview recap) async {
    PlatformManager.instance.analytics.yourDaysDayCardTapped(hasRecap: true);
    await routeToPage(context, DailySummaryDetailPage(summaryId: recap.id, summary: _source.recapFor(recap.date)));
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
        setState(() => _source.remember(data));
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

  /// Chat scoped to [range]. A run of days opens with a request already typed, ready to send or
  /// edit: "Summarize this week" from the week, "Summarize these days" from a selection.
  Future<void> _ask(DayRange range, {String source = 'ask', bool week = false}) async {
    PlatformManager.instance.analytics.yourDaysRangeAction(action: source, days: range.days);
    final label = OmiDateFormat.of(context).dayRange(range.start, range.end);
    final draft = week
        ? context.l10n.yourDaysAskWeekDraft
        : range.isSingleDay
            ? null
            : context.l10n.yourDaysAskDaysDraft;
    await _openChat(dayRangeChatContext(range, title: label), draft);
  }

  Future<void> _seeConversations(DayRange range) async {
    PlatformManager.instance.analytics.yourDaysRangeAction(action: 'conversations', days: range.days);
    if (range.isSingleDay) {
      await routeToPage(context, DayConversationsPage(date: range.start));
      return;
    }
    final show = widget.onShowRange;
    omiPop(context);
    show?.call(range.start, range.end);
  }

  @override
  Widget build(BuildContext context) {
    final l10n = context.l10n;
    return Scaffold(
      backgroundColor: OmiColors.surface0,
      appBar: OmiPageBar(leading: const OmiBackButton(), title: Text(l10n.yourDaysTitle)),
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

  /// The range's label between the arrows. A small spinner beside it says a read is refreshing
  /// what is already drawn; the space is kept so the label never moves.
  Widget _stepper({
    required String label,
    required String previousLabel,
    required String nextLabel,
    required VoidCallback onPrevious,
    required VoidCallback? onNext,
    required Key nextKey,
    required bool refreshing,
  }) {
    const slot = SizedBox.square(dimension: 16);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.xs, vertical: OmiSpacing.xs),
      child: Row(
        children: [
          OmiIconButton(icon: const Icon(Icons.chevron_left_rounded), label: previousLabel, onPressed: onPrevious),
          Expanded(
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                slot,
                const SizedBox(width: OmiSpacing.xs),
                Flexible(
                  child: Text(
                    label,
                    textAlign: TextAlign.center,
                    style: OmiType.body.copyWith(fontWeight: FontWeight.w600),
                  ),
                ),
                const SizedBox(width: OmiSpacing.xs),
                SizedBox.square(
                  dimension: 16,
                  child: refreshing
                      ? const OmiSpinner(key: Key('your_days_refreshing'), size: OmiSpinnerSize.small)
                      : null,
                ),
              ],
            ),
          ),
          OmiIconButton(
              key: nextKey, icon: const Icon(Icons.chevron_right_rounded), label: nextLabel, onPressed: onNext),
        ],
      ),
    );
  }

  /// The visible range's days, cross-fading when the range changes, and a horizontal swipe that
  /// steps to the previous range (swipe right) or the next one (swipe left), as the arrows do.
  Widget _swipeable({required Key key, required Widget child, required VoidCallback onPrevious, VoidCallback? onNext}) {
    return _HorizontalSwipe(
      onPrevious: onPrevious,
      onNext: onNext,
      child: AnimatedSwitcher(
        duration: OmiMotion.of(context).standard,
        child: KeyedSubtree(key: key, child: child),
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
    final range = _weekOf(start);
    final end = range.end;
    final isCurrentWeek = !end.isBefore(_today);
    final held = _source.snapshot(range, today: _today);
    final read = _reads[range];
    final loading = read == null || read.loading;
    final days = weekDays(weekStart: start, today: _today, counts: held.counts, recaps: held.recaps);
    final Widget list;
    if (!held.hasData && loading) {
      list = const OmiLoadingState();
    } else if (!held.hasData && read?.ok == false) {
      list = OmiErrorState(message: l10n.yourDaysLoadFailed, onRetry: () => _refresh(range));
    } else {
      final failed = read?.ok == false;
      final partial = !failed && read?.partial == true;
      list = RefreshIndicator(
        onRefresh: () => _refresh(range),
        color: OmiColors.onAccent,
        backgroundColor: OmiColors.accent,
        child: ListView(
          physics: const PullToRefreshOnlyWhenFitsPhysics(),
          padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
          children: [
            if (!loading && (failed || partial))
              Padding(
                padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
                child: OmiPartialNotice(
                  key: const Key('your_days_week_partial'),
                  message: failed ? l10n.yourDaysLoadFailed : l10n.yourDaysCountsPartial,
                  onRetry: () => _refresh(range),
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
          refreshing: loading && held.hasData,
        ),
        Expanded(
          child: _swipeable(
            key: ValueKey('your_days_week_${recapDateKey(start)}'),
            onPrevious: () => _shiftWeek(-1),
            onNext: isCurrentWeek ? null : () => _shiftWeek(1),
            child: list,
          ),
        ),
        SafeArea(
          top: false,
          minimum: const EdgeInsets.fromLTRB(OmiSpacing.md, OmiSpacing.xs, OmiSpacing.md, OmiSpacing.md),
          child: OmiButton.secondary(
            key: const Key('your_days_ask_week'),
            label: l10n.yourDaysAskAboutWeek,
            icon: Icons.chat_bubble_outline_rounded,
            pill: true,
            expand: true,
            onPressed: () => _ask(DayRange(start, end.isAfter(_today) ? _today : end), source: 'ask_week', week: true),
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
    final range = _monthOf(_month);
    final held = _source.snapshot(range, today: _today);
    final read = _reads[range];
    final loading = read == null || read.loading;
    final failed = read?.ok == false;
    final Widget grid;
    if (!held.hasData && loading) {
      grid = const Padding(padding: EdgeInsets.all(OmiSpacing.xl), child: Center(child: OmiSpinner()));
    } else if (!held.hasData && failed) {
      grid = OmiErrorState(message: l10n.yourDaysLoadFailed, onRetry: () => _refresh(range));
    } else {
      grid = Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          if (!loading && (failed || read.partial))
            Padding(
              padding: const EdgeInsets.only(bottom: OmiSpacing.xs),
              child: OmiPartialNotice(
                key: const Key('your_days_month_partial'),
                message: failed ? l10n.yourDaysLoadFailed : l10n.yourDaysCountsPartial,
                onRetry: () => _refresh(range),
              ),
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
                            count: held.counts[day] ?? 0,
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
          refreshing: loading && held.hasData,
        ),
        Expanded(
          child: _swipeable(
            key: ValueKey('your_days_month_${recapDateKey(_month)}'),
            onPrevious: () => _shiftMonth(-1),
            onNext: isCurrentMonth ? null : () => _shiftMonth(1),
            child: RefreshIndicator(
              onRefresh: () => _refresh(range),
              color: OmiColors.onAccent,
              backgroundColor: OmiColors.accent,
              child: SingleChildScrollView(
                physics: const PullToRefreshOnlyWhenFitsPhysics(),
                padding: const EdgeInsets.fromLTRB(OmiSpacing.md, 0, OmiSpacing.md, OmiSpacing.md),
                child: OmiReadableWidth(maxWidth: OmiReadableWidth.control, child: grid),
              ),
            ),
          ),
        ),
        if (selection != null)
          _RangePanel(
            key: const Key('your_days_range_panel'),
            range: selection,
            conversations: [
              for (final entry in held.counts.entries)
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

/// Scrolls like the platform when the content is taller than the view. When it fits, the only
/// movement is pulling down to refresh: no scrolling up and no bounce at the bottom.
class PullToRefreshOnlyWhenFitsPhysics extends AlwaysScrollableScrollPhysics {
  const PullToRefreshOnlyWhenFitsPhysics({super.parent});

  @override
  PullToRefreshOnlyWhenFitsPhysics applyTo(ScrollPhysics? ancestor) =>
      PullToRefreshOnlyWhenFitsPhysics(parent: buildParent(ancestor));

  static bool _fits(ScrollMetrics position) => position.maxScrollExtent <= position.minScrollExtent;

  @override
  double applyBoundaryConditions(ScrollMetrics position, double value) {
    if (_fits(position) && value > position.minScrollExtent) {
      // Back to the top at most; nothing past it.
      return value - math.max(position.minScrollExtent, position.pixels);
    }
    return super.applyBoundaryConditions(position, value);
  }

  @override
  Simulation? createBallisticSimulation(ScrollMetrics position, double velocity) {
    if (_fits(position) && position.pixels >= position.minScrollExtent && velocity >= 0) return null;
    return super.createBallisticSimulation(position, velocity);
  }
}

/// A horizontal swipe over the days: right goes back a week or month, left goes forward. Touches
/// that start at either screen edge are left to the system back swipe.
class _HorizontalSwipe extends StatelessWidget {
  const _HorizontalSwipe({required this.child, required this.onPrevious, this.onNext});

  final Widget child;
  final VoidCallback onPrevious;
  final VoidCallback? onNext;

  static const double _edge = 40;
  static const double _minVelocity = 300;

  @override
  Widget build(BuildContext context) {
    final width = MediaQuery.sizeOf(context).width;
    return RawGestureDetector(
      behavior: HitTestBehavior.translucent,
      gestures: {
        _AwayFromEdgesDragRecognizer: GestureRecognizerFactoryWithHandlers<_AwayFromEdgesDragRecognizer>(
          () => _AwayFromEdgesDragRecognizer(edge: _edge, width: width),
          (recognizer) {
            recognizer
              ..width = width
              ..onEnd = (details) {
                final velocity = details.primaryVelocity ?? 0;
                if (velocity > _minVelocity) {
                  onPrevious();
                } else if (velocity < -_minVelocity) {
                  onNext?.call();
                }
              };
          },
        ),
      },
      child: child,
    );
  }
}

class _AwayFromEdgesDragRecognizer extends HorizontalDragGestureRecognizer {
  _AwayFromEdgesDragRecognizer({required this.edge, required this.width});

  final double edge;
  double width;

  @override
  bool isPointerAllowed(PointerEvent event) {
    // [width] is the pane's, so measure from the pane's own edge.
    final x = event.localPosition.dx;
    if (x < edge || x > width - edge) return false;
    return super.isPointerAllowed(event);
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
  final ValueChanged<RecapPreview> onOpenRecap;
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
      final stats = l10n.conversationCount(recap.conversations);
      body = _texts(
        recap.headline.isEmpty ? dates.dayHeader(day.day) : recap.headline,
        recap.topic.isEmpty ? stats : '${recap.topic} · $stats',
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
