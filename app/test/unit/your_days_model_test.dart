import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/pages/your_days/your_days_model.dart';
import 'package:omi/pages/your_days/your_days_source.dart';

ServerConversation _c(String id, DateTime startedAt, {bool discarded = false}) => ServerConversation(
      id: id,
      createdAt: startedAt,
      startedAt: startedAt,
      structured: Structured('Synthetic $id', ''),
      discarded: discarded,
    );

DailySummary _recap(String date) => DailySummary(
      id: 'r-$date',
      date: date,
      createdAt: DateTime(2026, 12, 1),
      headline: 'Invented headline $date',
      overview: '',
      stats: DayStats(totalConversations: 2),
    );

void main() {
  group('weekStartOf', () {
    test('Sunday-first and Monday-first weeks', () {
      final friday = DateTime(2026, 12, 4, 15, 30);
      expect(weekStartOf(friday, 0), DateTime(2026, 11, 29));
      expect(weekStartOf(friday, 1), DateTime(2026, 11, 30));
      expect(weekStartOf(DateTime(2026, 11, 29), 0), DateTime(2026, 11, 29), reason: 'a Sunday starts its own week');
      expect(weekStartOf(DateTime(2026, 11, 29), 1), DateTime(2026, 11, 23), reason: 'Sunday ends a Monday week');
      expect(weekStartOf(DateTime(2026, 12, 5), 6), DateTime(2026, 12, 5), reason: 'a Saturday-first locale');
    });
  });

  test('heat levels: none, light, medium, busy', () {
    expect([0, 1, 2, 3, 5, 6, 40].map(heatLevel), [0, 1, 1, 2, 2, 3, 3]);
  });

  test('counts conversations per local start day, leaving out discarded ones', () {
    final counts = conversationCountsByDay([
      _c('a', DateTime(2026, 12, 3, 9)),
      _c('b', DateTime(2026, 12, 3, 23, 59)),
      _c('c', DateTime(2026, 12, 4, 0, 1)),
      _c('d', DateTime(2026, 12, 4, 10), discarded: true),
    ]);
    expect(counts, {DateTime(2026, 12, 3): 2, DateTime(2026, 12, 4): 1});
  });

  group('month selection', () {
    final d20 = DateTime(2026, 11, 20);
    final d22 = DateTime(2026, 11, 22);
    test('one day, then a second day makes the range in either order', () {
      final one = nextSelection(null, d22);
      expect(one, DayRange.single(d22));
      final range = nextSelection(one, d20)!;
      expect(range.start, d20);
      expect(range.end, d22);
      expect(range.days, 3);
      expect(range.contains(DateTime(2026, 11, 21, 18)), isTrue);
      expect(range.contains(DateTime(2026, 11, 23)), isFalse);
    });

    test('a tap after a range starts over; tapping the only selected day clears it', () {
      expect(nextSelection(DayRange(d20, d22), d20), DayRange.single(d20));
      expect(nextSelection(DayRange.single(d20), d20), isNull);
    });

    test('days count calendar days across a daylight-saving change', () {
      expect(DayRange(DateTime(2026, 3, 7), DateTime(2026, 3, 9)).days, 3);
      expect(DayRange(DateTime(2026, 10, 31), DateTime(2026, 11, 2)).days, 3);
    });
  });

  test('the chat scope carries offset-aware local bounds for the whole range', () {
    final scope = dayRangeChatContext(DayRange(DateTime(2026, 11, 20), DateTime(2026, 11, 22)), title: 'Nov 20 – 22');
    expect(scope.type, 'recap');
    expect(scope.title, 'Nov 20 – 22');
    final offset = RegExp(r'[+-]\d\d:\d\d$');
    expect(scope.startDate, startsWith('2026-11-20T00:00:00'));
    expect(scope.startDate, matches(offset));
    expect(scope.endDate, startsWith('2026-11-22T23:59:59'));
    expect(scope.endDate, matches(offset));
    expect(DateTime.parse(scope.startDate!).isAtSameMomentAs(DateTime(2026, 11, 20)), isTrue);
    expect(scope.toJson().keys, containsAll(['type', 'title', 'start_date', 'end_date']));
  });

  test('the week lists days newest first, never past today, with counts and recaps', () {
    final days = weekDays(
      weekStart: DateTime(2026, 11, 29),
      today: DateTime(2026, 12, 2, 14),
      counts: {DateTime(2026, 12, 1): 5, DateTime(2026, 11, 30): 2},
      recaps: {'2026-11-30': _recap('2026-11-30')},
    );
    expect(days.map((d) => d.day.day), [2, 1, 30, 29]);
    expect(days[1].conversations, 5);
    expect(days[1].recap, isNull);
    expect(days[2].recap?.headline, 'Invented headline 2026-11-30');
    expect(days[3].conversations, 0);
  });

  test('two recap reads at once walk the pages in turn and skip none', () async {
    // 90 days of recaps, newest first, 30 per page.
    final all = [for (var i = 0; i < 90; i++) _recap(recapDateKey(DateTime(2026, 12, 4 - i)))];
    final offsets = <int>[];
    final source = YourDaysSource(loadRecaps: ({int limit = 30, int offset = 0}) async {
      offsets.add(offset);
      await Future<void>.delayed(Duration.zero);
      return (items: all.skip(offset).take(limit).toList(), ok: true);
    });
    final today = DateTime(2026, 12, 4);
    final results = await Future.wait([
      source.recapsFrom(DateTime(2026, 10, 20), today: today),
      source.recapsFrom(DateTime(2026, 9, 10), today: today),
    ]);
    expect(offsets, [0, 30, 60], reason: 'each page once, in order');
    expect(results.last.byDate.length, 90);
    expect(results.last.complete, isTrue);
  });

  test('a fresh read reads the recaps again, so a recap written since shows', () async {
    var all = [for (var i = 0; i < 10; i++) _recap(recapDateKey(DateTime(2026, 12, 4 - i)))];
    final source = YourDaysSource(
        loadRecaps: ({int limit = 30, int offset = 0}) async =>
            (items: all.skip(offset).take(limit).toList(), ok: true));
    final today = DateTime(2026, 12, 4);
    final first = await source.recapsFrom(DateTime(2026, 11, 29), today: today);
    expect(first.byDate['2026-12-04']?.headline, 'Invented headline 2026-12-04');

    final rewritten = DailySummary(
      id: 'r-2026-12-04',
      date: '2026-12-04',
      createdAt: DateTime(2026, 12, 4, 22),
      headline: 'Rewritten headline',
      overview: '',
      stats: DayStats(totalConversations: 3),
    );
    all = [rewritten, ...all.skip(1)];
    final again = await source.recapsFrom(DateTime(2026, 11, 29), today: today);
    expect(again.byDate['2026-12-04']?.headline, 'Invented headline 2026-12-04',
        reason: 'a plain read reuses the pages');
    final fresh = await source.recapsFrom(DateTime(2026, 11, 29), today: today, fresh: true);
    expect(fresh.byDate['2026-12-04']?.headline, 'Rewritten headline');
    expect(fresh.complete, isTrue);
  });
}
