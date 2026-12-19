import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:clock/clock.dart';
import 'package:nested/nested.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/users.dart' show DailySummarySettings;
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/pending_work.dart';
import 'package:omi/backend/schema/review.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/models/local_recording.dart';
import 'package:omi/pages/activity/activity_log_page.dart';
import 'package:omi/pages/home/widgets/phone_only_alert.dart';
import 'package:omi/pages/settings/daily_summary_detail_page.dart';
import 'package:omi/pages/your_days/your_days_page.dart';
import 'package:omi/pages/your_days/your_days_model.dart';
import 'package:omi/pages/your_days/your_days_source.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/local_recordings_provider.dart';
import 'package:omi/services/pending_work/pending_work_store.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/sfpro_font_fixtures.dart';

/// Renders the Activity redesign on an iPhone-sized screen with the app's fonts: Your days (week
/// and month), the Day page's new sections, Home's phone-only card and its sheet, and the Activity
/// log. Every state must lay out without an exception. With
/// `--dart-define=ACTIVITY_CALENDAR_RENDER_OUTPUT=<dir>` it also writes the PR evidence PNGs.
/// All data is invented.
const _output = String.fromEnvironment('ACTIVITY_CALENDAR_RENDER_OUTPUT');

class _EnvFields implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => null;
  @override
  String? get intercomAppId => null;
  @override
  String? get intercomIOSApiKey => null;
  @override
  String? get intercomAndroidApiKey => null;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

Future<void> _loadFonts() async {
  final manifest = jsonDecode(await rootBundle.loadString('FontManifest.json')) as List;
  for (final family in manifest) {
    final loader = FontLoader(family['family'] as String);
    for (final font in family['fonts'] as List) {
      loader.addFont(rootBundle.load(font['asset'] as String));
    }
    await loader.load();
  }
  for (final family in [
    '.SF UI Text',
    '.SF UI Display',
    '.SF Pro Text',
    '.SF Pro Display',
    'SF Pro Display',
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

ThemeData _theme() {
  final theme = buildOmiTheme(brightness: Brightness.dark);
  return theme.copyWith(
    appBarTheme: theme.appBarTheme.copyWith(
      titleTextStyle: theme.appBarTheme.titleTextStyle?.copyWith(fontFamily: 'SF Pro Display'),
    ),
  );
}

final _now = DateTime(2026, 12, 4, 15);

ServerConversation _c(String id, DateTime at, String title,
        {int minutes = 20, bool failed = false, bool summaryFailed = false}) =>
    ServerConversation(
      id: id,
      createdAt: at,
      startedAt: at,
      finishedAt: at.add(Duration(minutes: minutes)),
      structured: Structured(title, ''),
      status: failed ? ConversationStatus.failed : ConversationStatus.completed,
      summaryRetryable: summaryFailed,
    );

final _conversations = [
  _c('t1', DateTime(2026, 12, 4, 9), 'Morning standup'),
  _c('t2', DateTime(2026, 12, 4, 9, 30), 'Coffee with a friend'),
  _c('t3', DateTime(2026, 12, 4, 11), 'Vendor call'),
  _c('d1', DateTime(2026, 12, 3, 10), 'Pricing check-in', minutes: 23),
  _c('d2', DateTime(2026, 12, 3, 12, 30), 'Lunch with the design team', minutes: 41),
  _c('d3', DateTime(2026, 12, 3, 14, 5), '', failed: true),
  _c('d4', DateTime(2026, 12, 3, 16, 10), 'Q1 roadmap review', minutes: 52),
  _c('w1', DateTime(2026, 12, 2, 8), 'Dentist follow-up'),
  _c('w2', DateTime(2026, 12, 2, 18), 'Running club'),
  for (var i = 0; i < 5; i++) _c('tu$i', DateTime(2026, 12, 1, 9 + i), 'Planning block $i'),
  for (var d = 1; d <= 28; d++)
    for (var i = 0; i < (d * 7) % 9; i++) _c('n$d-$i', DateTime(2026, 11, d, 8 + i), 'November talk $i'),
];

DailySummary _recap(String date, String headline, String highlight, int conversations) => DailySummary(
      id: 'recap-$date',
      date: date,
      createdAt: DateTime(2026, 12, 3, 22),
      headline: headline,
      overview: 'A planning-heavy day. The team chose sync reliability over the redesign and agreed to revisit '
          'pricing in January.',
      dayEmoji: '🗺️',
      stats: DayStats(totalConversations: conversations, totalDurationMinutes: 192, actionItemsCount: 3),
      highlights: [TopicHighlight(topic: highlight, emoji: '✅', summary: highlight)],
      decisionsMade: [DecisionMade(decision: 'The redesign moves to Q2')],
    );

YourDaysSource _source({YourDaysCacheStore? store, Future<void>? gate}) => YourDaysSource(
      store: store,
      loadRecaps: ({int limit = 30, int offset = 0}) async => (
        items: offset == 0
            ? [
                _recap('2026-12-03', 'Locking the Q1 roadmap', 'Picked sync reliability over the redesign', 4),
                _recap('2026-12-02', 'Dentist, then a long run', 'Booked the follow-up for Jan 9', 2),
              ]
            : <DailySummary>[],
        ok: true,
      ),
      loadConversations: (start, end) async {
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
      writeRecap: (date) async => const ApiFailure(ApiProblem(ApiProblemKind.server)),
    );

class _Recordings extends ChangeNotifier implements LocalRecordingsProvider {
  _Recordings(this.recordings);

  @override
  final List<LocalRecording> recordings;

  @override
  bool isPlaying(LocalRecording recording) => false;

  @override
  bool canPlay(LocalRecording recording) => true;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

LocalRecording _rec(String id, DateTime at, int seconds) => LocalRecording(
      fileName: id,
      filePath: '/tmp/$id.bin',
      timerStart: at.millisecondsSinceEpoch ~/ 1000,
      codec: BleAudioCodec.opus,
      frameSize: 160,
      sizeBytes: 4096,
      seconds: seconds,
      state: LocalRecordingState.pending,
    );

void main() {
  final boundary = GlobalKey();

  setUpAll(() async {
    Env.init(_EnvFields());
    await _loadFonts();
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    await SharedPreferencesUtil.init();
  });

  Future<void> pump(WidgetTester tester, Widget home, {List<SingleChildWidget> providers = const []}) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    OmiColors.active = OmiColors.forBrightness(Brightness.dark);
    final app = MaterialApp(
      debugShowCheckedModeBanner: false,
      theme: _theme(),
      locale: const Locale('en', 'US'),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: home,
    );
    await tester.pumpWidget(RepaintBoundary(
      key: boundary,
      child: providers.isEmpty ? app : MultiProvider(providers: providers, child: app),
    ));
    for (var i = 0; i < 6; i++) {
      await tester.pump(const Duration(milliseconds: 150));
    }
  }

  Future<void> shoot(WidgetTester tester, String name) async {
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

  testWidgets('Your days: the week', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      await pump(
        tester,
        YourDaysPage(
          source: _source(),
          loadRecapSettings: () async => DailySummarySettings(enabled: true, hour: 22),
        ),
      );
      expect(find.text('Write Recap'), findsOneWidget);
      await shoot(tester, '001-mobile-ios-your-days-week');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Your days: the month with a range selected', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      await pump(
        tester,
        YourDaysPage(source: _source(), initialView: YourDaysView.month, loadRecapSettings: () async => null),
      );
      await tester.tap(find.byTooltip('Previous month'));
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(milliseconds: 150));
      }
      await tester.tap(find.byKey(const ValueKey('your_days_cell_2026-11-20')));
      await tester.tap(find.byKey(const ValueKey('your_days_cell_2026-11-22')));
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text('Summarize These Days'), findsOneWidget);
      await shoot(tester, '002-mobile-ios-your-days-month-range');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Your days: a later visit draws the cached week while it refreshes', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final store = MemoryYourDaysCacheStore();
      final week = DayRange(DateTime(2026, 11, 29), DateTime(2026, 12, 5));
      await _source(store: store).refresh(week);
      final release = Completer<void>();
      await pump(
        tester,
        YourDaysPage(
          source: _source(store: store, gate: release.future),
          loadRecapSettings: () async => DailySummarySettings(enabled: true, hour: 22),
        ),
      );
      expect(find.byKey(const Key('your_days_refreshing')), findsOneWidget);
      await shoot(tester, '007-mobile-ios-your-days-refreshing');
      release.complete();
      await tester.pump();
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Day page: the recap, then Dream\'s note and the day\'s conversations', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final day = [
        for (final c in _conversations)
          if (c.startedAt!.year == 2026 && c.startedAt!.month == 12 && c.startedAt!.day == 3) c,
      ];
      await pump(
        tester,
        DailySummaryDetailPage(
          summaryId: 'recap-2026-12-03',
          summary: _recap('2026-12-03', 'Locking the Q1 roadmap', 'Picked sync reliability over the redesign', 4),
          dayConversationsFetcher: ({required startDate, required endDate, limit = 50, offset = 0}) async =>
              (items: day, ok: true, truncated: false),
          loadChanges: ({cursor}) async => ApiSuccess(ReviewChangesPage(changes: [
            for (final (i, (before, after))
                in [('Kubernets', 'Kubernetes'), ('Postgress', 'Postgres'), ('Figmma', 'Figma')].indexed)
              ReviewChange(
                changeId: 's$i',
                kind: ReviewChangeKind.rename,
                editKind: 'spelling',
                title: 'Spelling',
                createdAt: DateTime(2026, 12, 4, 7, 40),
                diff: ReviewChangeDiff(before: before, after: after),
              ),
            ReviewChange(
              changeId: 'memory-1',
              kind: ReviewChangeKind.mergeMemories,
              editKind: 'memory',
              title: 'Memory updated',
              reason: 'A newer conversation said otherwise',
              createdAt: DateTime(2026, 12, 3, 22, 15),
              before: 'Runs on Tuesdays',
              after: 'Runs on Tuesdays and Saturdays',
            ),
            for (var i = 0; i < 24; i++)
              ReviewChange(
                changeId: 'p$i',
                kind: ReviewChangeKind.updatePerson,
                editKind: 'dismiss_person',
                title: 'Dismissed a person',
                createdAt: DateTime(2026, 12, 3, 10, 53),
              ),
          ])),
        ),
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: ConversationProvider(isSignedIn: () => false))
        ],
      );
      await tester.pump(const Duration(milliseconds: 900));
      await tester.dragUntilVisible(
        find.byKey(const ValueKey('day_conversations_section')),
        find.byType(CustomScrollView),
        const Offset(0, -300),
      );
      await tester.drag(find.byType(CustomScrollView), const Offset(0, -200));
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.text('Dream tidied up 24 people'), findsOneWidget);
      expect(find.textContaining(RegExp(r'^Recording · 2:05\sPM$')), findsOneWidget);
      await shoot(tester, '003-mobile-ios-day-page-conversations');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Home: the phone-only card and its sheet', (tester) async {
    // A clock after the October backlog cutoff (phoneOnlyAgingBacklogCutoff), where old audio ages into the row.
    final now = DateTime(2027, 1, 8, 15);
    await withClock(Clock.fixed(now), () async {
      final recordings = _Recordings([
        // Past the 60-day limit: listed in the sheet as too old to transcribe, never counted.
        _rec('ancient', DateTime(2026, 11, 1, 8, 5), 1500),
        _rec('old', DateTime(2026, 11, 22, 18, 40), 2280),
        _rec('new', DateTime(2027, 1, 3, 11, 15), 720),
      ]);
      final alert = phoneOnlyAlert(
        recordings: recordings.recordings,
        onDeviceActive: false,
        now: now,
      )!;
      await pump(
        tester,
        Scaffold(
          body: SafeArea(
            child: ListView(children: [
              PhoneOnlyAlertCard(alert: alert),
              PhoneOnlyAlertCard(
                alert: PhoneOnlyAlertState(trigger: PhoneOnlyTrigger.failed, keys: const {
                  'failed:x'
                }, recordings: [
                  _rec('x', DateTime(2027, 1, 6, 9), 300),
                ]),
              ),
              const PhoneOnlyAlertCard(
                alert: PhoneOnlyAlertState(trigger: PhoneOnlyTrigger.storage, keys: {'storage:1'}, recordings: []),
              ),
            ]),
          ),
        ),
        providers: [ChangeNotifierProvider<LocalRecordingsProvider>.value(value: recordings)],
      );
      await shoot(tester, '004-mobile-ios-home-phone-only-cards');

      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      await tester.tap(find.byKey(const ValueKey('phone_only_alert_card')).first);
      for (var i = 0; i < 6; i++) {
        await tester.pump(const Duration(milliseconds: 150));
      }
      expect(find.text('Transcribe Both'), findsOneWidget);
      expect(find.text('Save All'), findsOneWidget);
      expect(find.text('Too old to transcribe'), findsOneWidget);
      await shoot(tester, '005-mobile-ios-phone-only-sheet');
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('Settings › Activity log', (tester) async {
    await withClock(Clock.fixed(_now), () async {
      final store = PendingWorkStore(
        loadPending: () async => const ApiSuccess(
            PendingWorkSnapshot(enabled: true, items: [], attentionUnseenCount: 0, homeProcessingToday: true)),
        loadAttention: () async => const ApiSuccess(AttentionItemsPage.disabled),
      );
      addTearDown(store.dispose);
      final conversations = ConversationProvider(isSignedIn: () => false)
        ..conversations = [
          _c('failed-a', DateTime(2026, 12, 3, 14, 5), '', failed: true),
          // A failed summary left Home (David, 2026-12-06): it is listed here with Try Again.
          _c('summary-a', DateTime(2026, 12, 3, 16, 40), 'Hiring sync', summaryFailed: true),
        ];
      await pump(
        tester,
        ActivityLogPage(
          pendingWork: store,
          probeDreamReport: () async => false,
          loadChanges: ({cursor}) async => ApiSuccess(ReviewChangesPage(changes: [
            for (final (i, (before, after))
                in [('Kubernets', 'Kubernetes'), ('Postgress', 'Postgres'), ('Figmma', 'Figma')].indexed)
              ReviewChange(
                changeId: 's$i',
                kind: ReviewChangeKind.rename,
                editKind: 'spelling',
                title: 'Spelling',
                createdAt: DateTime(2026, 12, 4, 7, 40),
                diff: ReviewChangeDiff(before: before, after: after),
              ),
            ReviewChange(
              changeId: 'memory-1',
              kind: ReviewChangeKind.mergeMemories,
              editKind: 'memory',
              title: 'Memory updated',
              reason: 'A newer conversation said otherwise',
              createdAt: DateTime(2026, 12, 3, 22, 15),
              before: 'Runs on Tuesdays',
              after: 'Runs on Tuesdays and Saturdays',
            ),
            for (var i = 0; i < 24; i++)
              ReviewChange(
                changeId: 'p$i',
                kind: ReviewChangeKind.updatePerson,
                editKind: 'dismiss_person',
                title: 'Dismissed a person',
                createdAt: DateTime(2026, 12, 3, 10, 53),
              ),
            for (var i = 0; i < 3; i++)
              ReviewChange(
                changeId: 'm$i',
                kind: ReviewChangeKind.mergeMemories,
                editKind: 'merge_memories',
                title: 'Merged duplicate memories',
                createdAt: DateTime(2026, 12, 1, 21, 20),
              ),
          ])),
        ),
        providers: [ChangeNotifierProvider<ConversationProvider>.value(value: conversations)],
      );
      expect(find.text('Tidied up 24 people'), findsOneWidget);
      expect(find.text('+2 more'), findsOneWidget);
      expect(find.text('Hiring sync'), findsOneWidget);
      expect(find.textContaining('Summary failed'), findsOneWidget);
      await shoot(tester, '006-mobile-ios-activity-log');
      await tester.pumpWidget(const SizedBox());
    });
  });
}
