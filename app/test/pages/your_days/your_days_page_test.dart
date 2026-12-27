import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';

import 'package:omi/backend/http/api/messages.dart' show ChatPageContext;
import 'package:omi/backend/http/api/users.dart' show DailySummarySettings;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/your_days/your_days_page.dart';
import 'package:omi/pages/your_days/your_days_model.dart';
import 'package:omi/pages/your_days/your_days_source.dart';
import 'package:omi/ui/ui.dart';

// Friday, Dec 4 2026, mid-afternoon. en_US weeks start on Sunday: this week is Nov 29 – Dec 5.
final _now = DateTime(2026, 12, 4, 15);

ServerConversation _c(String id, DateTime at) =>
    ServerConversation(id: id, createdAt: at, startedAt: at, structured: Structured('Invented talk $id', ''));

final _conversations = [
  _c('t1', DateTime(2026, 12, 4, 9)),
  _c('t2', DateTime(2026, 12, 4, 11)),
  _c('r1', DateTime(2026, 12, 3, 10)),
  _c('r2', DateTime(2026, 12, 3, 14)),
  for (var i = 0; i < 5; i++) _c('w$i', DateTime(2026, 12, 1, 9 + i)),
  for (var i = 0; i < 7; i++) _c('n$i', DateTime(2026, 11, 20, 8 + i)),
  _c('n21', DateTime(2026, 11, 21, 12)),
];

DailySummary _recap(String date, String headline) => DailySummary(
      id: 'recap-$date',
      date: date,
      createdAt: DateTime(2026, 12, 3, 22),
      headline: headline,
      overview: 'An invented overview.',
      stats: DayStats(totalConversations: 2),
    );

YourDaysSource _source({RecapWriter? write, List<DateTime>? lists, YourDaysCacheStore? store, Future<void>? gate}) =>
    YourDaysSource(
      store: store,
      loadRecaps: ({int limit = 30, int offset = 0}) async =>
          (items: offset == 0 ? [_recap('2026-12-03', 'Locking the invented roadmap')] : <DailySummary>[], ok: true),
      loadConversations: (start, end) async {
        lists?.add(start);
        if (gate != null) await gate;
        return (
          items: [
            for (final c in _conversations)
              if (!c.startedAt!.isBefore(start) && !c.startedAt!.isAfter(end)) c,
          ],
          ok: true,
          truncated: false,
        );
      },
      writeRecap: write ?? (date) async => const ApiFailure(ApiProblem(ApiProblemKind.server)),
    );

Widget _app(Widget page) => MaterialApp(
      locale: const Locale('en', 'US'),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: page,
    );

void main() {
  testWidgets('the week shows a card per day: recap, today so far, Write Recap, nothing recorded', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final writes = <String>[];
      final written = Completer<ApiResult<DailySummary>>();
      await tester.pumpWidget(_app(YourDaysPage(
        source: _source(write: (date) {
          writes.add(date);
          return written.future;
        }),
        loadRecapSettings: () async => DailySummarySettings(enabled: true, hour: 22),
      )));
      await tester.pumpAndSettle();

      expect(find.text('Your days'), findsOneWidget);
      expect(find.text('Nov 29 – Dec 4'), findsNothing);
      expect(find.text('Nov 29 – Dec 5'), findsOneWidget);
      expect(find.text('Today so far'), findsOneWidget);
      expect(find.textContaining('2 conversations · recap tonight at 10:00'), findsOneWidget);
      expect(find.text('Locking the invented roadmap'), findsOneWidget);
      expect(find.text('Nothing recorded'), findsWidgets);
      expect(find.byKey(const ValueKey('your_days_day_2026-12-05')), findsNothing, reason: 'no future days');

      final write = find.byKey(const ValueKey('your_days_write_2026-12-01'));
      expect(write, findsOneWidget);
      expect(find.text('5 conversations'), findsOneWidget);
      await tester.tap(write);
      await tester.pump();
      expect(writes, ['2026-12-01']);
      expect(find.text('Writing…'), findsOneWidget);

      written.complete(ApiSuccess(_recap('2026-12-01', 'An invented Tuesday')));
      await tester.pumpAndSettle();
      expect(find.text('Writing…'), findsNothing);
      expect(find.text('An invented Tuesday'), findsOneWidget);
      expect(find.byKey(const ValueKey('your_days_write_2026-12-01')), findsNothing);
      expect(find.byKey(const Key('your_days_next_week')), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a failed Write Recap says why and keeps the button', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      await tester.pumpWidget(_app(YourDaysPage(
        source: _source(write: (date) async => const ApiFailure(ApiProblem(ApiProblemKind.server, statusCode: 400))),
        loadRecapSettings: () async => null,
      )));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('your_days_write_2026-12-01')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('your_days_write_2026-12-01')), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a late failure cannot bring back the warning after a successful refresh', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final store = MemoryYourDaysCacheStore();
      await _source(store: store).refresh(DayRange.single(_now));
      final release = Completer<void>();
      var first = true;
      final source = YourDaysSource(
        store: store,
        loadRecaps: ({int limit = 30, int offset = 0}) async => (items: <DailySummary>[], ok: true),
        loadConversations: (start, end) async {
          if (first && start == dayOnly(_now)) {
            first = false;
            await release.future;
            return (items: <ServerConversation>[], ok: false, truncated: false);
          }
          return (items: <ServerConversation>[], ok: true, truncated: false);
        },
      );
      await tester.pumpWidget(_app(YourDaysPage(source: source, loadRecapSettings: () async => null)));
      await tester.pump();
      expect(first, isFalse);
      await tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh();
      release.complete();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('your_days_week_partial')), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a late successful count clears a failed refresh warning and updates the cache', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final store = MemoryYourDaysCacheStore();
      final range = DayRange.single(_now);
      await _source(store: store).refresh(range);
      final release = Completer<void>();
      var first = true;
      final source = YourDaysSource(
        store: store,
        loadRecaps: ({int limit = 30, int offset = 0}) async => (items: <DailySummary>[], ok: true),
        loadConversations: (start, end) async {
          if (start != dayOnly(_now)) return (items: <ServerConversation>[], ok: true, truncated: false);
          if (!first) return (items: <ServerConversation>[], ok: false, truncated: false);
          first = false;
          await release.future;
          return (items: [_c('one', _now)], ok: true, truncated: false);
        },
      );
      await tester.pumpWidget(_app(YourDaysPage(source: source, loadRecapSettings: () async => null)));
      await tester.pump();
      expect(first, isFalse);
      await tester.widget<RefreshIndicator>(find.byType(RefreshIndicator)).onRefresh();
      await tester.pump();
      expect(find.byKey(const Key('your_days_week_partial')), findsOneWidget);
      release.complete();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('your_days_week_partial')), findsNothing);
      expect(find.text('1 conversation'), findsOneWidget);
      expect(YourDaysSource(store: store).snapshot(range).counts[dayOnly(_now)], 1);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a failed conversation read says so and keeps the last good counts', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      var countsOk = true;
      final good = _source();
      final source = YourDaysSource(
        loadRecaps: ({int limit = 30, int offset = 0}) async =>
            (items: offset == 0 ? [_recap('2026-12-03', 'Locking the invented roadmap')] : <DailySummary>[], ok: true),
        loadConversations: (start, end) async {
          if (!countsOk) return (items: <ServerConversation>[], ok: false, truncated: false);
          return (
            items: [
              for (final c in _conversations)
                if (!c.startedAt!.isBefore(start) && !c.startedAt!.isAfter(end)) c,
            ],
            ok: true,
            truncated: false,
          );
        },
        writeRecap: good.writeRecap,
      );
      await tester.pumpWidget(_app(YourDaysPage(source: source, loadRecapSettings: () async => null)));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('your_days_week_partial')), findsNothing);
      expect(find.byKey(const ValueKey('your_days_write_2026-12-01')), findsOneWidget);

      countsOk = false;
      await tester.fling(find.byType(ListView).first, const Offset(0, 400), 1000);
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('your_days_week_partial')), findsOneWidget);
      expect(find.text("Couldn't load your days"), findsOneWidget);
      expect(find.byKey(const ValueKey('your_days_write_2026-12-01')), findsOneWidget,
          reason: 'the day still shows the conversations read before');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('the month is a heat map; two taps select a range with its counts and actions', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final chats = <(ChatPageContext, String?)>[];
      await tester.pumpWidget(_app(YourDaysPage(
        source: _source(),
        initialView: YourDaysView.month,
        loadRecapSettings: () async => null,
        openChat: (context, scope, draft) async => chats.add((scope, draft)),
      )));
      await tester.pumpAndSettle();
      expect(find.text('December 2026'), findsOneWidget);
      expect(find.text('Light'), findsOneWidget);
      expect(find.text('Busy'), findsOneWidget);

      // Back to November, where the busy days are: a swipe right, as the arrow does.
      await tester.fling(find.byKey(const ValueKey('your_days_cell_2026-12-02')), const Offset(300, 0), 1500);
      await tester.pumpAndSettle();
      expect(find.text('November 2026'), findsOneWidget);
      expect(find.byKey(const Key('your_days_range_panel')), findsNothing, reason: 'a swipe is not a tap');

      await tester.tap(find.byKey(const ValueKey('your_days_cell_2026-11-21')));
      await tester.pump();
      expect(find.byKey(const Key('your_days_range_panel')), findsOneWidget);
      expect(find.text('1 day · 1 conversation'), findsOneWidget);

      await tester.tap(find.byKey(const ValueKey('your_days_cell_2026-11-20')));
      await tester.pump();
      expect(find.text('Nov 20 – Nov 21'), findsOneWidget);
      expect(find.text('2 days · 8 conversations'), findsOneWidget);
      // The selected days wear a visible ring; the others do not.
      bool ringed(String date) => tester
          .widgetList<DecoratedBox>(find.descendant(
            of: find.byKey(ValueKey('your_days_cell_$date')),
            matching: find.byType(DecoratedBox),
          ))
          .any((box) => switch (box.decoration) {
                ShapeDecoration(shape: RoundedRectangleBorder(:final side)) =>
                  box.position == DecorationPosition.foreground && side != BorderSide.none,
                _ => false,
              });
      expect(ringed('2026-11-20'), isTrue);
      expect(ringed('2026-11-21'), isTrue);
      expect(ringed('2026-11-22'), isFalse);

      await tester.tap(find.byKey(const Key('your_days_summarize')));
      await tester.pump();
      expect(chats, hasLength(1));
      expect(chats.single.$1.type, 'recap');
      expect(chats.single.$1.startDate, startsWith('2026-11-20T00:00:00'));
      expect(chats.single.$1.endDate, startsWith('2026-11-21T23:59:59'));
      expect(chats.single.$2, contains('Nov 20 – Nov 21'));

      await tester.tap(find.byKey(const Key('your_days_ask')));
      await tester.pump();
      expect(chats.last.$2, 'Summarize these days', reason: 'Ask opens chat scoped to the days, a request typed');
      expect(chats.last.$1.startDate, chats.first.$1.startDate);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('See Conversations on a range closes the page and hands the days to Home', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      (DateTime, DateTime)? shown;
      await tester.pumpWidget(_app(Builder(
        builder: (context) => Scaffold(
          body: Center(
            child: TextButton(
              onPressed: () => Navigator.of(context).push(MaterialPageRoute<void>(
                builder: (_) => YourDaysPage(
                  source: _source(),
                  initialView: YourDaysView.month,
                  loadRecapSettings: () async => null,
                  onShowRange: (start, end) => shown = (start, end),
                ),
              )),
              child: const Text('open'),
            ),
          ),
        ),
      )));
      await tester.tap(find.text('open'));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('your_days_cell_2026-12-01')));
      await tester.tap(find.byKey(const ValueKey('your_days_cell_2026-12-03')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('your_days_see_conversations')));
      await tester.pumpAndSettle();
      expect(find.byType(YourDaysPage), findsNothing);
      expect(shown, (DateTime(2026, 12, 1), DateTime(2026, 12, 3)));
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Ask About This Week opens chat scoped to the week with a request typed', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final chats = <(ChatPageContext, String?)>[];
      await tester.pumpWidget(_app(YourDaysPage(
        source: _source(),
        loadRecapSettings: () async => null,
        openChat: (context, scope, draft) async => chats.add((scope, draft)),
      )));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('your_days_ask_week')));
      await tester.pump();
      expect(chats.single.$2, 'Summarize this week');
      expect(chats.single.$1.startDate, startsWith('2026-11-29T00:00:00'));
      expect(chats.single.$1.endDate, startsWith('2026-12-04T23:59:59'), reason: 'never past today');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a swipe steps weeks like the arrows; a week seen before draws at once, without listing again',
      (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final lists = <DateTime>[];
      await tester.pumpWidget(_app(YourDaysPage(source: _source(lists: lists), loadRecapSettings: () async => null)));
      await tester.pumpAndSettle();
      expect(find.text('Nov 29 – Dec 5'), findsOneWidget);
      expect(lists, contains(DateTime(2026, 11, 28)), reason: 'the week before is read after this one');
      expect(lists.indexOf(DateTime(2026, 12, 4)), lessThan(lists.indexOf(DateTime(2026, 11, 28))),
          reason: 'this week first');

      // Swipe right: back a week.
      await tester.fling(find.byKey(const ValueKey('your_days_day_2026-12-04')), const Offset(300, 0), 1500);
      await tester.pumpAndSettle();
      expect(find.text('Nov 22 – Nov 28'), findsOneWidget);
      expect(find.text('Nothing recorded'), findsWidgets, reason: 'Nov 22–28 is quiet');
      expect(find.textContaining('conversation'), findsNothing);

      // A drag from the screen's edge belongs to the system back swipe, not the week.
      final y = tester.getCenter(find.byKey(const ValueKey('your_days_day_2026-11-28'))).dy;
      await tester.flingFrom(Offset(8, y), const Offset(300, 0), 1500);
      await tester.pumpAndSettle();
      expect(find.text('Nov 22 – Nov 28'), findsOneWidget);

      // Swipe left: forward again, to the week already read.
      lists.clear();
      await tester.fling(find.byKey(const ValueKey('your_days_day_2026-11-28')), const Offset(-300, 0), 1500);
      await tester.pump();
      expect(find.text('Nov 29 – Dec 5'), findsOneWidget);
      expect(find.text('Locking the invented roadmap'), findsOneWidget, reason: 'drawn on the first frame');
      await tester.pumpAndSettle();
      expect(lists, isEmpty, reason: 'read once a visit unless pulled to refresh');

      // Left again does nothing past this week.
      await tester.fling(find.byKey(const ValueKey('your_days_day_2026-12-04')), const Offset(-300, 0), 1500);
      await tester.pumpAndSettle();
      expect(find.text('Nov 29 – Dec 5'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('in the trailing pane a swipe steps weeks across its whole width but for its own edges', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      tester.view.devicePixelRatio = 1;
      tester.view.physicalSize = const Size(890, 626);
      addTearDown(tester.view.reset);
      final panes = OmiPanesController();
      final navigator = GlobalKey<NavigatorState>();
      await tester.pumpWidget(MaterialApp(
        navigatorKey: navigator,
        navigatorObservers: [panes],
        locale: const Locale('en', 'US'),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (_, child) => OmiPanes(controller: panes, child: child!),
        onGenerateRoute: (_) => omiPageRoute<void>(
          builder: (_) => OmiPaneHost(primary: const Scaffold(), companion: (_) => const Scaffold()),
        ),
      ));
      navigator.currentState!.push(omiPageRoute<void>(
        builder: (_) => YourDaysPage(source: _source(), loadRecapSettings: () async => null),
      ));
      await tester.pumpAndSettle();
      expect(tester.getRect(find.byType(YourDaysPage)), const Rect.fromLTRB(445, 0, 890, 626));
      expect(find.text('Nov 29 – Dec 5'), findsOneWidget);

      final y = tester.getCenter(find.byKey(const ValueKey('your_days_day_2026-12-04'))).dy;
      // Right of the pane's middle: past the pane's width when measured from the window.
      await tester.flingFrom(Offset(700, y), const Offset(150, 0), 1500);
      await tester.pumpAndSettle();
      expect(find.text('Nov 22 – Nov 28'), findsOneWidget);
      // The pane's own edge still belongs to the back swipe.
      await tester.flingFrom(Offset(884, y), const Offset(-300, 0), 1500);
      await tester.pumpAndSettle();
      expect(find.text('Nov 22 – Nov 28'), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a later visit draws the cached week at once, quietly refreshing behind it', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final store = MemoryYourDaysCacheStore();
      await _source(store: store).refresh(DayRange(DateTime(2026, 11, 29), DateTime(2026, 12, 5)));

      final release = Completer<void>();
      await tester.pumpWidget(_app(YourDaysPage(
        source: _source(store: store, gate: release.future),
        loadRecapSettings: () async => null,
      )));
      await tester.pump();
      await tester.pump();
      expect(find.byType(OmiLoadingState), findsNothing, reason: 'never a blank list when the cache has the week');
      expect(find.text('Locking the invented roadmap'), findsOneWidget);
      expect(find.byKey(const ValueKey('your_days_write_2026-12-01')), findsOneWidget);
      expect(find.byKey(const Key('your_days_refreshing')), findsOneWidget);

      release.complete();
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('your_days_refreshing')), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('a week that fits does not scroll up or bounce; it only pulls down to refresh', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      tester.view.physicalSize = const Size(1290, 2796);
      tester.view.devicePixelRatio = 3;
      addTearDown(tester.view.reset);
      var recapReads = 0;
      final base = _source();
      final source = YourDaysSource(
        loadRecaps: ({int limit = 30, int offset = 0}) async {
          if (offset == 0) recapReads++;
          return (
            items: offset == 0 ? [_recap('2026-12-03', 'Locking the invented roadmap')] : <DailySummary>[],
            ok: true
          );
        },
        loadConversations: (start, end) async => (items: <ServerConversation>[], ok: true, truncated: false),
        writeRecap: base.writeRecap,
      );
      await tester.pumpWidget(_app(YourDaysPage(source: source, loadRecapSettings: () async => null)));
      await tester.pumpAndSettle();
      final list = find.byType(ListView).first;
      final position =
          tester.state<ScrollableState>(find.descendant(of: list, matching: find.byType(Scrollable))).position;
      expect(position.maxScrollExtent, 0, reason: 'the week fits this screen');

      final gesture = await tester.startGesture(tester.getCenter(list));
      await gesture.moveBy(const Offset(0, -200));
      await tester.pump();
      expect(position.pixels, 0, reason: 'nothing scrolls up');
      await gesture.up();
      await tester.pumpAndSettle();

      final before = recapReads;
      await tester.fling(list, const Offset(0, 400), 1000);
      await tester.pumpAndSettle();
      expect(recapReads, greaterThan(before), reason: 'pulling down still refreshes, reading the recaps again');
      await tester.pumpWidget(const SizedBox());
    });
  });
}
