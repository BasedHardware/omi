import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/settings/daily_summary_detail_page.dart';
import 'package:omi/pages/settings/recap_metric_pages.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/real_fonts.dart';
import '../helpers/sfpro_font_fixtures.dart';

/// Renders the daily recap and each stat page on an iPhone-sized screen with real fonts and
/// asserts they lay out without overflow. With `--dart-define=RECAP_RENDER_OUTPUT=<dir>` it also
/// writes the PNGs used as PR evidence. Synthetic data only.
const _output = String.fromEnvironment('RECAP_RENDER_OUTPUT');

Future<void> _fonts() async {
  await loadFonts();
  for (final family in [
    '.SF Pro Text',
    '.SF Pro Display',
    'CupertinoSystemText',
    'CupertinoSystemDisplay',
    'FlutterTest',
    'Roboto'
  ]) {
    final loader = FontLoader(family);
    for (final font in ['REGULAR', 'MEDIUM', 'BOLD']) {
      loader.addFont(sfProFont('SFPRODISPLAY$font.OTF'));
    }
    await loader.load();
  }
}

DailySummary _summary() {
  final start = DateTime(2026, 12, 2, 22, 2);
  final end = DateTime(2026, 12, 3, 22, 3);
  RecapConversationRef ref(String id, String title, String emoji, DateTime at, int minutes) =>
      RecapConversationRef(id: id, title: title, emoji: emoji, startedAt: at, durationSeconds: minutes * 60);
  return DailySummary(
    id: 'recap-2026-12-03',
    date: '2026-12-03',
    createdAt: end,
    headline: 'Bench day and the recap fix',
    dayEmoji: '🧭',
    overview: 'Morning on the CV1 bench, afternoon on recap timing. Two decisions, three open tasks.',
    stats: DayStats(
      totalConversations: 276,
      totalDurationMinutes: 62,
      actionItemsCount: 3,
      memoriesCreated: 4,
      watchingMinutes: 547,
      watchingByHour: [
        for (var i = 0; i < 25; i++)
          HourMinutes(
              hour: DateTime(2026, 12, 2, 22 + i),
              minutes: const [
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                0,
                12,
                48,
                57,
                55,
                30,
                50,
                58,
                52,
                40,
                22,
                0,
                35,
                44,
                18,
                0,
                0
              ][i]),
      ],
    ),
    actionItems: [
      ActionItemSummary(description: 'Send bench results to firmware', sourceConversationId: 'c2'),
      ActionItemSummary(description: 'Book flight back', sourceConversationId: 'c4'),
      ActionItemSummary(description: 'Reply to shipping vendor', sourceConversationId: 'c5', completed: true),
    ],
    windowStart: start,
    windowEnd: end,
    conversationRefs: [
      ref('c1', 'Late call with the factory', '🌙', DateTime(2026, 12, 2, 23, 20), 6),
      ref('c2', 'CV1 ring drain bench', '🔧', DateTime(2026, 12, 3, 9, 14), 18),
      ref('c3', 'Recap timing with the team', '🧭', DateTime(2026, 12, 3, 11, 40), 14),
      ref('c4', 'Coffee chat about travel', '☕', DateTime(2026, 12, 3, 13, 5), 9),
      ref('c5', 'Shipping update call', '📦', DateTime(2026, 12, 3, 15, 30), 7),
      ref('c6', 'Evening walk notes', '🚶', DateTime(2026, 12, 3, 19, 10), 8),
    ],
    locations: const [],
  );
}

Memory _memory(String id, String content, String conversationId, DateTime at) => Memory(
      id: id,
      uid: 'u',
      content: content,
      category: MemoryCategory.values.first,
      createdAt: at,
      updatedAt: at,
      conversationId: conversationId,
      visibility: MemoryVisibility.values.first,
    );

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    Env.init(HomeFixtureEnv());
    await _fonts();
  });
  final boundary = GlobalKey();

  Future<void> shoot(WidgetTester tester, Widget home, String name) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final theme = buildOmiTheme(brightness: Brightness.dark);
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: MaterialApp(
        debugShowCheckedModeBanner: false,
        theme: theme.copyWith(
          appBarTheme: theme.appBarTheme.copyWith(
            titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
          ),
        ),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: home,
      ),
    ));
    for (var i = 0; i < 4; i++) {
      await tester.pump(const Duration(milliseconds: 300));
    }
    expect(tester.takeException(), isNull, reason: '$name rendered with an exception');
    if (_output.isNotEmpty) {
      await tester.runAsync(() async {
        final render = boundary.currentContext!.findRenderObject()! as RenderRepaintBoundary;
        final image = await render.toImage(pixelRatio: 3);
        final bytes = await image.toByteData(format: ui.ImageByteFormat.png);
        await Directory(_output).create(recursive: true);
        await File('$_output/$name.png').writeAsBytes(bytes!.buffer.asUint8List());
      });
    }
    debugDefaultTargetPlatformOverride = null;
  }

  testWidgets('recap', (tester) async {
    final summary = _summary();
    await shoot(tester, DailySummaryDetailPage(loadChanges: _noDreamChanges, summaryId: summary.id, summary: summary),
        '001-mobile-ios-recap-window-tiles');
  });

  testWidgets('conversations', (tester) async {
    await shoot(tester, RecapConversationsPage(summary: _summary()), '002-mobile-ios-recap-conversations');
  });

  testWidgets('recorded', (tester) async {
    await shoot(tester, RecapRecordedPage(summary: _summary()), '003-mobile-ios-recap-recorded');
  });

  testWidgets('tasks', (tester) async {
    await shoot(tester, RecapTasksPage(summary: _summary()), '004-mobile-ios-recap-tasks');
  });

  testWidgets('memories', (tester) async {
    final at = DateTime(2026, 12, 3, 12);
    final page = RecapMemoriesPage(
      summary: _summary(),
      fetch: (start, end) async => [
        _memory('m1', 'Prefers bench results before 10am New York time', 'c3', at),
        _memory('m2', 'Flying back to Ho Chi Minh City next week', 'c4', at),
        _memory('m3', 'CV1 3.0.25 is the bench firmware', 'c2', at),
        _memory('m4', 'Likes an evening walk after work', 'c6', at),
      ],
    );
    await shoot(tester, page, '005-mobile-ios-recap-memories');
  });

  testWidgets('screen time', (tester) async {
    await shoot(tester, RecapScreenTimePage(summary: _summary()), '006-mobile-ios-recap-screen-time');
  });
}

/// Dream changed nothing that day (the Day page's Dream note stays hidden).
Future<ApiResult<ReviewChangesPage>> _noDreamChanges({String? cursor}) async =>
    const ApiSuccess(ReviewChangesPage(changes: []));
