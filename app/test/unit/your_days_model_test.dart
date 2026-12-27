import 'dart:async';
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';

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
  Future<void> overlappingCounts({required bool refreshOk}) async {
    final day = DateTime(2026, 12, 4);
    final range = DayRange.single(day);
    final started = Completer<void>();
    final release = Completer<void>();
    final store = MemoryYourDaysCacheStore();
    final source = YourDaysSource(
      store: store,
      loadRecaps: ({int limit = 30, int offset = 0}) async => (items: <DailySummary>[], ok: true),
      loadConversations: (start, end) async {
        if (!started.isCompleted) {
          started.complete();
          await release.future;
          return (items: <ServerConversation>[], ok: true, truncated: false);
        }
        return (items: [_c('new', day)], ok: refreshOk, truncated: false);
      },
    );
    final first = source.refresh(range, today: day);
    await started.future;
    await source.refresh(range, today: day, fresh: true);
    release.complete();
    await first;
    expect(source.snapshot(range, today: day).counts[day], refreshOk ? 1 : 0);
    expect(YourDaysSource(store: store).snapshot(range, today: day).counts[day], refreshOk ? 1 : 0);
  }

  test('a slow first count cannot undo a newer pull to refresh', () => overlappingCounts(refreshOk: true));
  test('a slow first count survives a failed pull to refresh', () => overlappingCounts(refreshOk: false));

  for (final replacing in [false, true]) {
    test('an older recap page cannot undo a ${replacing ? "rewrite" : "new recap"}', () async {
      final day = DateTime(2026, 12, 3);
      final written = _recap('2026-12-03');
      final started = Completer<void>();
      final release = Completer<void>();
      final source = YourDaysSource(loadRecaps: ({int limit = 30, int offset = 0}) async {
        if (!started.isCompleted) {
          started.complete();
          await release.future;
          return (items: [if (replacing) _recap(written.date)], ok: true);
        }
        return (items: <DailySummary>[], ok: true);
      });
      final pending = source.recapsFrom(day, fresh: true);
      await started.future;
      source.remember(written);
      release.complete();
      await pending;
      expect(source.recapFor(written.date), same(written));
      expect(source.snapshot(DayRange.single(day), today: day).recaps[written.date]?.id, written.id);

      // A new read still sees a subsequent removal on another device.
      await source.recapsFrom(day, fresh: true);
      expect(source.recapFor(written.date), isNull);
      expect(source.snapshot(DayRange.single(day), today: day).recaps, isEmpty);
    });
  }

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
      recaps: {'2026-11-30': RecapPreview.of(_recap('2026-11-30'))},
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

  group('counts', () {
    // Friday, Dec 4 2026; the week is Sunday Nov 29 – Saturday Dec 5.
    final now = DateTime(2026, 12, 4, 15);
    final week = DayRange(DateTime(2026, 11, 29), DateTime(2026, 12, 5));
    final conversations = [
      for (var i = 0; i < 3; i++) _c('t$i', DateTime(2026, 12, 4, 9 + i)),
      for (var i = 0; i < 4; i++) _c('m$i', DateTime(2026, 11, 30, 9 + i)),
      _c('gone', DateTime(2026, 11, 30, 20), discarded: true),
    ];

    ({
      YourDaysSource source,
      List<(DateTime, DateTime)> lists,
      List<int> offsets,
    }) build({YourDaysCacheStore? store, List<DailySummary>? recaps, bool listsOk = true}) {
      final lists = <(DateTime, DateTime)>[];
      final offsets = <int>[];
      // Recaps for every finished day of the week except Monday Nov 30.
      final all = recaps ??
          [
            for (final d in [3, 2, 1]) _recap(recapDateKey(DateTime(2026, 12, d))),
            _recap('2026-11-29'),
          ];
      final source = YourDaysSource(
        store: store,
        loadRecaps: ({int limit = 30, int offset = 0}) async {
          offsets.add(offset);
          return (items: all.skip(offset).take(limit).toList(), ok: true);
        },
        loadConversations: (start, end) async {
          lists.add((start, end));
          if (!listsOk) return (items: <ServerConversation>[], ok: false, truncated: false);
          return (
            items: [
              for (final c in conversations)
                if (!c.startedAt!.isBefore(start) && !c.startedAt!.isAfter(end)) c,
            ],
            ok: true,
            truncated: false,
          );
        },
      );
      return (source: source, lists: lists, offsets: offsets);
    }

    test('finished days count from their recaps; only today and recap-less days are listed, a day each', () async {
      await withClock(Clock.fixed(now), () async {
        final t = build();
        final read = await t.source.refresh(week);
        expect(read.ok, isTrue);
        expect(read.partial, isFalse);
        expect(t.lists.map((l) => l.$1), [DateTime(2026, 12, 4), DateTime(2026, 11, 30)],
            reason: 'today first, then the one finished day without a recap');
        for (final (start, end) in t.lists) {
          expect(end.difference(start), lessThan(const Duration(days: 1)), reason: 'never more than a day');
        }
        final held = t.source.snapshot(week);
        expect(held.counts[DateTime(2026, 12, 4)], 3);
        expect(held.counts[DateTime(2026, 11, 30)], 4, reason: 'the discarded one does not count');
        expect(held.counts[DateTime(2026, 12, 2)], 2, reason: "the recap's count");
        expect(held.counts.containsKey(DateTime(2026, 12, 5)), isFalse, reason: 'no future days');
      });
    });

    test('a failed recap read lists today only, never every day of the range', () async {
      await withClock(Clock.fixed(now), () async {
        final lists = <DateTime>[];
        final source = YourDaysSource(
          loadRecaps: ({int limit = 30, int offset = 0}) async => (items: <DailySummary>[], ok: false),
          loadConversations: (start, end) async {
            lists.add(start);
            return (items: <ServerConversation>[], ok: true, truncated: false);
          },
        );
        final read = await source.refresh(DayRange(DateTime(2026, 12, 1), DateTime(2026, 12, 31)));
        expect(read.ok, isFalse);
        expect(lists, [DateTime(2026, 12, 4)]);
      });
    });

    test('a second visit draws the cached days at once, then lists only today again', () async {
      await withClock(Clock.fixed(now), () async {
        final store = MemoryYourDaysCacheStore();
        await build(store: store).source.refresh(week);

        final cached = jsonDecode(store.value!) as Map<String, dynamic>;
        expect(cached.keys, unorderedEquals(['v', 'recaps', 'counts']));
        expect((cached['recaps'] as Map).values.first,
            isA<Map>().having((m) => m.keys, 'keys', isNot(contains('overview'))),
            reason: 'recap previews only, never the body');

        final again = build(store: store);
        final held = again.source.snapshot(week);
        expect(held.hasData, isTrue, reason: 'before any read');
        expect(held.recaps['2026-12-03']?.headline, 'Invented headline 2026-12-03');
        expect(held.counts[DateTime(2026, 11, 30)], 4);
        expect(again.source.recapFor('2026-12-03'), isNull, reason: 'the recap page fetches the body by id');

        await withClock(Clock.fixed(DateTime(2026, 12, 4, 16)), () => again.source.refresh(week));
        expect(again.lists.map((l) => l.$1), [DateTime(2026, 12, 4)],
            reason: 'Monday was counted after it ended; only today is listed again');
      });
    });

    test('a day read after it ended is not listed again unless pulled to refresh', () async {
      await withClock(Clock.fixed(now), () async {
        final t = build();
        await t.source.refresh(week);
        t.lists.clear();
        await t.source.refresh(week);
        expect(t.lists.map((l) => l.$1), [DateTime(2026, 12, 4)], reason: 'Monday is settled; today is not');
        t.lists.clear();
        await t.source.refresh(week, fresh: true);
        expect(t.lists.map((l) => l.$1), [DateTime(2026, 12, 4), DateTime(2026, 11, 30)]);
      });
    });

    test('a recap deleted elsewhere leaves the cache on the next read from the newest page', () async {
      await withClock(Clock.fixed(now), () async {
        final store = MemoryYourDaysCacheStore();
        await build(store: store).source.refresh(week);
        final without = build(store: store, recaps: [
          _recap('2026-12-03'),
          _recap('2026-12-01'),
          _recap('2026-11-29'),
        ]);
        expect(without.source.snapshot(week).recaps.containsKey('2026-12-02'), isTrue, reason: 'cached');
        await without.source.refresh(week);
        expect(without.source.snapshot(week).recaps.containsKey('2026-12-02'), isFalse);
        expect(without.lists.map((l) => l.$1), contains(DateTime(2026, 12, 2)),
            reason: 'a day that lost its recap is counted by listing it');
      });
    });

    test('a failed list keeps the last count', () async {
      await withClock(Clock.fixed(now), () async {
        final store = MemoryYourDaysCacheStore();
        await build(store: store).source.refresh(week);
        final failing = build(store: store, listsOk: false);
        final read = await failing.source.refresh(week, fresh: true);
        expect(read.ok, isFalse);
        expect(failing.source.snapshot(week).counts[DateTime(2026, 12, 4)], 3);
      });
    });

    test('the cache keeps a bounded number of days', () async {
      final today = DateTime(2026, 12, 4);
      await withClock(Clock.fixed(today), () async {
        final store = MemoryYourDaysCacheStore();
        final all = [for (var i = 1; i <= 300; i++) _recap(recapDateKey(DateTime(2026, 12, 4 - i)))];
        final source = YourDaysSource(
          store: store,
          loadRecaps: ({int limit = 30, int offset = 0}) async =>
              (items: all.skip(offset).take(limit).toList(), ok: true),
          loadConversations: (start, end) async => (items: <ServerConversation>[], ok: true, truncated: false),
        );
        await source.refresh(DayRange(DateTime(2026, 2, 1), today));
        final cached = jsonDecode(store.value!) as Map<String, dynamic>;
        expect((cached['recaps'] as Map).length, YourDaysSource.cachedDays);
        expect((cached['recaps'] as Map).keys, contains('2026-12-03'), reason: 'the newest days stay');
      });
    });

    test('visible days list before prefetched ones', () async {
      await withClock(Clock.fixed(now), () async {
        final started = <DateTime>[];
        final gates = <DateTime, Completer<void>>{};
        final source = YourDaysSource(
          concurrentLists: 1,
          loadRecaps: ({int limit = 30, int offset = 0}) async => (items: <DailySummary>[], ok: true),
          loadConversations: (start, end) async {
            started.add(start);
            await (gates[start] = Completer<void>()).future;
            return (items: <ServerConversation>[], ok: true, truncated: false);
          },
        );
        final older = DayRange(DateTime(2026, 11, 22), DateTime(2026, 11, 23));
        unawaited(source.refresh(older, prefetch: true));
        await pumpEventQueue();
        unawaited(source.refresh(DayRange.single(DateTime(2026, 12, 4))));
        await pumpEventQueue();
        gates[started.last]!.complete();
        await pumpEventQueue();
        expect(started[1], DateTime(2026, 12, 4), reason: 'today jumps the queue of prefetched days');
        for (final g in gates.values) {
          if (!g.isCompleted) g.complete();
        }
        while (started.length < 3) {
          await pumpEventQueue();
          for (final g in gates.values) {
            if (!g.isCompleted) g.complete();
          }
        }
        await pumpEventQueue();
        for (final g in gates.values) {
          if (!g.isCompleted) g.complete();
        }
      });
    });
  });
}
