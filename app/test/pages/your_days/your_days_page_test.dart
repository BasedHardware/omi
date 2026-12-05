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
import 'package:omi/pages/your_days/your_days_source.dart';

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

YourDaysSource _source({RecapWriter? write}) => YourDaysSource(
      loadRecaps: ({int limit = 30, int offset = 0}) async =>
          (items: offset == 0 ? [_recap('2026-12-03', 'Locking the invented roadmap')] : <DailySummary>[], ok: true),
      loadConversations: (start, end) async => (
        items: [
          for (final c in _conversations)
            if (!c.startedAt!.isBefore(start) && !c.startedAt!.isAfter(end)) c,
        ],
        ok: true,
        truncated: false,
      ),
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

      // Back to November, where the busy days are.
      await tester.tap(find.byTooltip('Previous month'));
      await tester.pumpAndSettle();
      expect(find.text('November 2026'), findsOneWidget);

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
      expect(chats.last.$2, isNull, reason: 'Ask opens chat scoped to the days, with nothing typed');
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
}
