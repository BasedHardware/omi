// Your days (the calendar on Home): the pure parts, so weeks, heat levels, selections and the chat
// scope are tested without widgets.

import 'package:omi/backend/http/api/messages.dart' show ChatPageContext;
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';

DateTime dayOnly(DateTime value) => DateTime(value.year, value.month, value.day);

/// `YYYY-MM-DD`, the key recaps carry in [DailySummary.date].
String recapDateKey(DateTime day) => '${day.year.toString().padLeft(4, '0')}-'
    '${day.month.toString().padLeft(2, '0')}-${day.day.toString().padLeft(2, '0')}';

/// The first day of the week holding [day]. [firstDayOfWeekIndex] is
/// `MaterialLocalizations.firstDayOfWeekIndex`: 0 is Sunday, 1 Monday.
DateTime weekStartOf(DateTime day, int firstDayOfWeekIndex) {
  final d = dayOnly(day);
  // DateTime.weekday: Monday 1 … Sunday 7; as an index from Sunday: 0 … 6.
  final fromSunday = d.weekday % 7;
  final back = (fromSunday - firstDayOfWeekIndex) % 7;
  return DateTime(d.year, d.month, d.day - back);
}

/// The local day a conversation belongs to: the day it started.
DateTime conversationDay(ServerConversation c) => dayOnly((c.startedAt ?? c.createdAt).toLocal());

/// Conversations per local day. Deleted and discarded conversations do not count.
Map<DateTime, int> conversationCountsByDay(Iterable<ServerConversation> conversations) {
  final counts = <DateTime, int>{};
  for (final c in conversations) {
    if (c.deleted || c.discarded) continue;
    final day = conversationDay(c);
    counts[day] = (counts[day] ?? 0) + 1;
  }
  return counts;
}

/// How busy a day was, 0 (nothing) to 3 (busy), for the month's heat map.
int heatLevel(int conversations) => switch (conversations) {
      <= 0 => 0,
      <= 2 => 1,
      <= 5 => 2,
      _ => 3,
    };

/// A run of whole local days, both ends included.
class DayRange {
  DayRange(DateTime a, DateTime b)
      : start = dayOnly(a.isBefore(b) ? a : b),
        end = dayOnly(a.isBefore(b) ? b : a);

  DayRange.single(DateTime day) : this(day, day);

  final DateTime start;
  final DateTime end;

  bool get isSingleDay => start == end;

  /// Days in the range, counted on the calendar (a daylight-saving day is still one day).
  int get days =>
      DateTime.utc(end.year, end.month, end.day).difference(DateTime.utc(start.year, start.month, start.day)).inDays +
      1;

  bool contains(DateTime day) {
    final d = dayOnly(day);
    return !d.isBefore(start) && !d.isAfter(end);
  }

  /// The first instant after the range: midnight starting the day after [end].
  DateTime get endExclusive => DateTime(end.year, end.month, end.day + 1);

  /// The last instant of the range, for APIs that take an inclusive end.
  DateTime get endInclusive => endExclusive.subtract(const Duration(microseconds: 1));

  @override
  bool operator ==(Object other) => other is DayRange && other.start == start && other.end == end;

  @override
  int get hashCode => Object.hash(start, end);
}

/// The month grid's selection after a tap on [day]: one day, then a second day makes the range
/// (in either order), and a tap after a range starts over. Tapping the only selected day clears it.
DayRange? nextSelection(DayRange? current, DateTime day) {
  final tapped = dayOnly(day);
  if (current == null || !current.isSingleDay) return DayRange.single(tapped);
  if (current.start == tapped) return null;
  return DayRange(current.start, tapped);
}

/// An ISO-8601 local time with its UTC offset ("2026-11-20T00:00:00-08:00"), the form the chat
/// scope requires.
String isoWithOffset(DateTime local) {
  String two(int n) => n.toString().padLeft(2, '0');
  final offset = local.timeZoneOffset;
  final sign = offset.isNegative ? '-' : '+';
  final minutes = offset.inMinutes.abs();
  return '${local.year.toString().padLeft(4, '0')}-${two(local.month)}-${two(local.day)}'
      'T${two(local.hour)}:${two(local.minute)}:${two(local.second)}'
      '$sign${two(minutes ~/ 60)}:${two(minutes % 60)}';
}

/// The chat scope for a run of days: a recap-typed page context whose dates bound every retrieval
/// tool (backend `apply_chat_scope_dates`). The request already carries the device time zone.
ChatPageContext dayRangeChatContext(DayRange range, {required String title}) => ChatPageContext(
      type: 'recap',
      title: title,
      startDate: isoWithOffset(range.start),
      endDate: isoWithOffset(DateTime(range.end.year, range.end.month, range.end.day, 23, 59, 59)),
    );

/// One day in the week view, newest first.
class YourDay {
  const YourDay({required this.day, required this.conversations, this.recap});

  final DateTime day;
  final int conversations;
  final DailySummary? recap;
}

/// The week's days from [weekStart], newest first, leaving out days after [today].
List<YourDay> weekDays({
  required DateTime weekStart,
  required DateTime today,
  required Map<DateTime, int> counts,
  required Map<String, DailySummary> recaps,
}) {
  final last = dayOnly(today);
  return [
    for (var i = 6; i >= 0; i--)
      if (!DateTime(weekStart.year, weekStart.month, weekStart.day + i).isAfter(last))
        () {
          final day = DateTime(weekStart.year, weekStart.month, weekStart.day + i);
          return YourDay(day: day, conversations: counts[day] ?? 0, recap: recaps[recapDateKey(day)]);
        }(),
  ];
}
