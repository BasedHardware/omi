import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_activity_strip.dart';
import 'package:omi/pages/conversation_detail/widgets/live_summary_section.dart';
import 'package:omi/pages/conversation_detail/widgets/summary_tab.dart';
import 'package:omi/pages/conversation_detail/widgets/transcript_tab.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;
import '../helpers/reprocess_fakes.dart';

TranscriptSegment _segment(String text) => TranscriptSegment(
      id: 'seg-1',
      text: text,
      speaker: 'SPEAKER_00',
      isUser: false,
      personId: null,
      start: 0,
      end: 1,
      translations: [],
    );

ServerConversation _conversation({
  List<TranscriptSegment> segments = const [],
  ConversationStatus status = ConversationStatus.completed,
  String overview = '',
}) {
  return ServerConversation(
    id: 'detail-status',
    createdAt: DateTime(2026, 10, 3, 10, 47),
    structured: Structured('Choosing a Table', overview, emoji: '🍽️'),
    transcriptSegments: List.of(segments),
    status: status,
  );
}

ConversationDetailProvider _detail(
  ServerConversation conversation, {
  ConversationDetailFetchCall? fetch,
  ConversationReprocessCall? reprocess,
}) {
  return ConversationDetailProvider(fetchConversation: fetch, reprocess: reprocess)
    ..selectedDate = conversationLocalDayKey(conversation.createdAt)
    ..setCachedConversation(conversation)
    ..titleController = TextEditingController(text: conversation.structured.title)
    ..titleFocusNode = FocusNode();
}

Widget _app(ConversationDetailProvider detail, Widget body) {
  return MultiProvider(
    providers: [
      ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
      ChangeNotifierProvider<PeopleProvider>(create: (_) => PeopleProvider()),
    ],
    child: MaterialApp(
      theme: buildOmiTheme(),
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: AppLocalizations.supportedLocales,
      home: Scaffold(body: body),
    ),
  );
}

AppLocalizations _l10n(WidgetTester tester) => AppLocalizations.of(tester.element(find.byType(Scaffold)));

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  group('Transcript tab while its lines are not here yet', () {
    testWidgets('says it is loading, then offers Try Again when the fetch fails, then shows the lines', (tester) async {
      var gate = Completer<ServerConversation?>();
      final detail = _detail(_conversation(), fetch: (_) => gate.future);
      addTearDown(detail.dispose);

      await tester.pumpWidget(_app(detail, const TranscriptWidgets()));
      final l10n = _l10n(tester);

      unawaited(detail.refreshConversation(trackLoad: true));
      await tester.pump();
      expect(find.byKey(const Key('transcript_loading')), findsOneWidget);
      expect(find.text(l10n.loadingTranscript), findsOneWidget);

      gate.complete(null);
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('transcript_loading')), findsNothing);
      expect(find.byKey(const Key('transcript_load_failed')), findsOneWidget);
      expect(find.text(l10n.transcriptLoadFailed), findsOneWidget);

      gate = Completer<ServerConversation?>();
      await tester.tap(find.text(l10n.tryAgain));
      await tester.pump();
      expect(find.byKey(const Key('transcript_loading')), findsOneWidget);

      gate.complete(_conversation(segments: [_segment('Ice? No ice? Yeah.')]));
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('transcript_load_failed')), findsNothing);
      expect(find.byKey(const Key('transcript_loading')), findsNothing);
      expect(find.textContaining('Ice? No ice? Yeah.', findRichText: true), findsWidgets);
    });

    testWidgets('a finished conversation without lines says there is no transcript, not a blank tab', (tester) async {
      final detail = _detail(_conversation());
      addTearDown(detail.dispose);

      await tester.pumpWidget(_app(detail, const TranscriptWidgets()));
      final l10n = _l10n(tester);

      expect(find.byKey(const Key('transcript_empty')), findsOneWidget);
      expect(find.text(l10n.noTranscriptAvailable), findsOneWidget);
    });

    testWidgets('a conversation still processing says so', (tester) async {
      final detail = _detail(_conversation(status: ConversationStatus.processing));
      addTearDown(detail.dispose);

      await tester.pumpWidget(_app(detail, const TranscriptWidgets()));
      expect(find.byKey(const Key('transcript_processing')), findsOneWidget);
      expect(find.text(_l10n(tester).processingConversationProgress), findsOneWidget);
    });

    testWidgets('a conversation the server failed to process offers Try Again, which reprocesses', (tester) async {
      final calls = <String>[];
      final gate = Completer<ServerConversation?>();
      final detail = _detail(
        _conversation(status: ConversationStatus.failed),
        reprocess: conversationReprocess((id, {appId, requireSpeakerReceipt = false, forceOmi = false}) {
          calls.add(id);
          return gate.future;
        }),
      );
      addTearDown(detail.dispose);

      await tester.pumpWidget(_app(detail, const TranscriptWidgets()));
      final l10n = _l10n(tester);
      expect(find.byKey(const Key('transcript_processing_failed')), findsOneWidget);
      expect(find.text(l10n.conversationProcessingFailedMessage), findsOneWidget);

      await tester.tap(find.text(l10n.tryAgain));
      await tester.pump();
      expect(calls, ['detail-status']);
      expect(find.byKey(const Key('transcript_processing')), findsOneWidget);
      gate.complete(null);
      await tester.pump();
    });
  });

  group('Activity strip', () {
    testWidgets('stays hidden while the reader reprocesses: the Summary tab is the one progress surface',
        (tester) async {
      final gate = Completer<ServerConversation?>();
      final detail = _detail(
        _conversation(segments: [_segment('Hi')], overview: 'Old summary'),
        reprocess: conversationReprocess((id, {appId, requireSpeakerReceipt = false, forceOmi = false}) => gate.future),
      );
      addTearDown(detail.dispose);

      await tester.pumpWidget(_app(detail, const ConversationActivityStrip()));
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);

      unawaited(detail.reprocessConversation());
      await tester.pump();
      expect(detail.isReprocessingOpenConversation, isTrue);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      expect(find.text(_l10n(tester).reprocessingConversationProgress), findsNothing);
      expect(find.byType(LinearProgressIndicator), findsNothing);

      gate.complete(_conversation(segments: [_segment('Hi')], overview: 'New summary'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
    });

    testWidgets('X12: v3 names the step and leaves its reads to the page', (tester) async {
      final writing = ServerConversation(
        id: 'detail-status',
        createdAt: DateTime(2026, 11, 19, 10),
        structured: Structured('Choosing a Table', '', emoji: '🍽️'),
        status: ConversationStatus.completed,
        v3: const ConversationV3Fields(kind: 'conversation', tileState: ConversationTileState.writing),
      );
      var fetches = 0;
      final detail = _detail(writing, fetch: (_) async {
        fetches++;
        return writing;
      });
      addTearDown(detail.dispose);
      final v3 = ConversationsV3Provider(
          fetchLive: () async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
          uid: () => 'u1',
          cached: 'u1:1');
      await tester.pumpWidget(ChangeNotifierProvider<ConversationsV3Provider>.value(
        value: v3,
        // The Transcript tab, with no lines and no loader of its own: on Summary the v3 live section
        // stands in for the summary, and the strip steps aside.
        child: _app(
            detail,
            const ConversationActivityStrip(
                pollInterval: Duration(seconds: 1), maxPolls: 2, visibleTab: ConversationTab.transcript)),
      ));
      expect(find.text('Writing summary…'), findsOneWidget);
      expect(find.text(_l10n(tester).processingConversationProgress), findsNothing);
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(seconds: 1));
        await tester.pump();
      }
      expect(fetches, 0, reason: 'LiveConversationRefresher and LiveSummarySection own v3 reads');
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('X12: when the reads run out it says so with Try Again', (tester) async {
      final processing = ServerConversation(
        id: 'detail-status',
        createdAt: DateTime(2026, 11, 19, 10),
        structured: Structured('Choosing a Table', '', emoji: '🍽️'),
        // Lines already shown, so the Transcript tab has no loader of its own and the strip reports.
        transcriptSegments: [_segment('Ice? No ice? Yeah.')],
        status: ConversationStatus.processing,
      );
      var fetches = 0;
      final detail = _detail(processing, fetch: (_) async {
        fetches++;
        return processing;
      });
      addTearDown(detail.dispose);
      await tester.pumpWidget(_app(
          detail,
          const ConversationActivityStrip(
              pollInterval: Duration(seconds: 1), maxPolls: 2, visibleTab: ConversationTab.transcript)));
      final waiting = _l10n(tester).processingConversationProgress;
      expect(find.text(waiting), findsOneWidget);

      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(seconds: 1));
        await tester.pump();
      }
      expect(fetches, 2);
      expect(find.byKey(const Key('conversation_activity_paused')), findsOneWidget, reason: 'no endless bar');
      expect(find.text('Still working on it.'), findsOneWidget);

      await tester.tap(find.text('Try Again'));
      await tester.pump();
      expect(fetches, 3, reason: 'Try Again reads now');
      expect(find.text(waiting), findsOneWidget, reason: 'and polls again');
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('while the server is processing, re-reads the conversation until it is done', (tester) async {
      var fetches = 0;
      final detail = _detail(
        _conversation(segments: [_segment('Hi')], status: ConversationStatus.processing),
        fetch: (_) async {
          fetches++;
          return _conversation(
            segments: [_segment('Done')],
            status: fetches >= 2 ? ConversationStatus.completed : ConversationStatus.processing,
          );
        },
      );
      addTearDown(detail.dispose);

      await tester.pumpWidget(_app(detail,
          const ConversationActivityStrip(pollInterval: Duration(seconds: 1), visibleTab: ConversationTab.transcript)));
      expect(find.text(_l10n(tester).processingConversationProgress), findsOneWidget);

      await tester.pump(const Duration(seconds: 1));
      await tester.pump();
      expect(fetches, 1);
      await tester.pump(const Duration(seconds: 1));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(fetches, 2);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);

      await tester.pump(const Duration(seconds: 3));
      expect(fetches, 2, reason: 'polling stops once the conversation is no longer processing');
    });
  });

  group('One loader while the server processes the conversation', () {
    ServerConversation processing(
            {ConversationTileState? tile, List<TranscriptSegment> segments = const [], String overview = ''}) =>
        ServerConversation(
          id: 'detail-status',
          createdAt: DateTime(2026, 12, 16, 12, 19),
          structured: Structured('', overview, emoji: ''),
          transcriptSegments: List.of(segments),
          status: ConversationStatus.processing,
          v3: tile == null ? null : ConversationV3Fields(kind: 'conversation', tileState: tile),
        );

    // The page's layout: the strip sits above the tab's scroll view.
    Widget page(ConversationDetailProvider detail, {required ConversationTab tab, bool v3 = false}) {
      final body = Column(children: [
        ConversationActivityStrip(pollInterval: const Duration(seconds: 1), maxPolls: 2, visibleTab: tab),
        Expanded(
          child: switch (tab) {
            ConversationTab.summary => const SummaryTab(),
            ConversationTab.transcript => const TranscriptWidgets(),
          },
        ),
      ]);
      final app = _app(detail, body);
      if (!v3) return app;
      return ChangeNotifierProvider<ConversationsV3Provider>.value(
        value: ConversationsV3Provider(
            fetchLive: () async => const ApiFailure(ApiProblem(ApiProblemKind.transport)),
            uid: () => 'u1',
            cached: 'u1:1'),
        child: app,
      );
    }

    void expectOneCentredLoader(String label, {Key key = const Key('summary_processing_state')}) {
      expect(find.byKey(key), findsOneWidget);
      expect(find.byType(OmiLoadingState), findsOneWidget);
      expect(find.text(label), findsOneWidget);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      expect(find.byType(LinearProgressIndicator), findsNothing);
    }

    testWidgets('Summary tab: the centred loader alone says "Processing conversation…"', (tester) async {
      final detail = _detail(processing());
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.summary));
      expectOneCentredLoader(_l10n(tester).processingConversationProgress);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets(
        'Summary tab on v3 (the real SummaryTab): Transcribing… is the centred loader, then the live '
        'section writes the summary, with no strip either time', (tester) async {
      // The summary stream stays open: the server is still writing.
      final writing = StreamController<SummaryStreamEvent>();
      addTearDown(writing.close);
      LiveSummarySection.debugStream = (_) => writing.stream;
      addTearDown(() => LiveSummarySection.debugStream = null);
      final detail = _detail(processing(tile: ConversationTileState.transcribing));
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.summary, v3: true));
      expectOneCentredLoader('Transcribing…');

      detail.setCachedConversation(processing(tile: ConversationTileState.writing));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      // The live section owns the writing step: its pen row and skeleton are the one progress surface.
      expect(find.byKey(const Key('live_summary_writing')), findsOneWidget);
      expect(find.byType(OmiLoadingState), findsNothing);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      expect(find.byType(LinearProgressIndicator), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Transcript tab before any lines: the centred loader alone names the step', (tester) async {
      final detail = _detail(processing(tile: ConversationTileState.transcribing));
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.transcript, v3: true));
      expectOneCentredLoader('Transcribing…', key: const Key('transcript_processing'));
      final loaderTop = tester.getTopLeft(find.byType(OmiLoadingState)).dy;

      detail.setCachedConversation(processing(tile: ConversationTileState.writing));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expectOneCentredLoader('Writing summary…', key: const Key('transcript_processing'));
      expect(tester.getTopLeft(find.byType(OmiLoadingState)).dy, loaderTop, reason: 'the loader does not move');

      detail.setCachedConversation(processing());
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expectOneCentredLoader(_l10n(tester).processingConversationProgress, key: const Key('transcript_processing'));
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Transcript tab with lines while the summary is written: the strip shows the step, no centred loader',
        (tester) async {
      final detail =
          _detail(processing(tile: ConversationTileState.writing, segments: [_segment('Ice? No ice? Yeah.')]));
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.transcript, v3: true));
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('conversation_activity_strip')), findsOneWidget);
      expect(find.byType(LinearProgressIndicator), findsOneWidget);
      expect(find.text('Writing summary…'), findsOneWidget);
      expect(find.byType(OmiLoadingState), findsNothing);
      expect(find.byKey(const Key('transcript_processing')), findsNothing);
      expect(find.textContaining('Ice? No ice? Yeah.', findRichText: true), findsWidgets);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Summary tab: when the reads run out, Still working on it with Try Again still shows', (tester) async {
      var fetches = 0;
      final detail = _detail(processing(), fetch: (_) async {
        fetches++;
        return processing();
      });
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.summary));
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(seconds: 1));
        await tester.pump();
      }
      expect(fetches, 2, reason: 'the hidden strip keeps re-reading');
      expect(find.byKey(const Key('conversation_activity_paused')), findsOneWidget);
      // Nothing spins beside Try Again: the tab's loader slot empties while the reads are paused.
      expect(find.byType(OmiLoadingState), findsNothing);
      expect(find.byKey(const Key('summary_processing_paused'), skipOffstage: false), findsOneWidget);
      expect(find.text('Try Again'), findsOneWidget);

      await tester.tap(find.text('Try Again'));
      await tester.pump();
      expectOneCentredLoader(_l10n(tester).processingConversationProgress);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets(
        'F4: v3 transcribing with an outline already stored: the centred loader alone, then the live '
        'section writes, with no strip either time', (tester) async {
      final writing = StreamController<SummaryStreamEvent>();
      addTearDown(writing.close);
      LiveSummarySection.debugStream = (_) => writing.stream;
      addTearDown(() => LiveSummarySection.debugStream = null);
      final detail = _detail(processing(tile: ConversationTileState.transcribing, overview: 'Booked the venue.'));
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.summary, v3: true));
      await tester.pump(const Duration(milliseconds: 300));
      expectOneCentredLoader('Transcribing…');

      detail.setCachedConversation(processing(tile: ConversationTileState.writing, overview: 'Booked the venue.'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('live_summary_writing')), findsOneWidget);
      expect(find.byType(OmiLoadingState), findsNothing);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      expect(find.byType(LinearProgressIndicator), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets(
        'F5: v3 transcribing whose detail read fails: Try Again replaces the loader, and nothing spins '
        'while reads keep failing and run out', (tester) async {
      var fetches = 0;
      Completer<ServerConversation?>? hold;
      final detail = _detail(processing(tile: ConversationTileState.transcribing), fetch: (_) {
        fetches++;
        return hold?.future ?? Future<ServerConversation?>.value(null);
      });
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.summary, v3: true));
      expectOneCentredLoader('Transcribing…');

      unawaited(detail.refreshConversation(trackLoad: true));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      void expectOnlyTryAgain() {
        expect(find.byKey(const Key('summary_load_failed')), findsOneWidget);
        expect(find.text('Try Again'), findsOneWidget, reason: 'one retry surface');
        expect(find.byType(OmiLoadingState), findsNothing);
        expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
        expect(find.byKey(const Key('conversation_activity_paused')), findsNothing);
        expect(find.byType(LinearProgressIndicator), findsNothing);
      }

      expectOnlyTryAgain();
      for (var i = 0; i < 4; i++) {
        await tester.pump(const Duration(seconds: 1));
        await tester.pump();
      }
      expect(fetches, 3, reason: 'the strip kept re-reading, and every read failed');
      expectOnlyTryAgain();

      hold = Completer<ServerConversation?>();
      await tester.tap(find.text('Try Again'));
      await tester.pump();
      expect(fetches, 4);
      await tester.pump(const Duration(milliseconds: 300));
      // The retry runs: the loader is back, alone, and Try Again is gone.
      void expectRetryLoader() {
        expect(find.byKey(const Key('summary_processing_state'), skipOffstage: false), findsOneWidget);
        expect(find.byType(OmiLoadingState), findsOneWidget);
        expect(find.text('Transcribing…'), findsOneWidget);
        expect(find.byKey(const Key('summary_load_failed')), findsNothing);
        expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
        expect(find.byType(LinearProgressIndicator), findsNothing);
      }

      expectRetryLoader();
      hold.complete(processing(tile: ConversationTileState.transcribing));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('summary_load_failed')), findsNothing);
      expect(find.byKey(const Key('summary_processing_state'), skipOffstage: false), findsOneWidget);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Summary tab before v3: a failed read while processing offers Try Again with nothing spinning',
        (tester) async {
      final detail = _detail(processing(), fetch: (_) async => null);
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.summary));
      expectOneCentredLoader(_l10n(tester).processingConversationProgress);

      unawaited(detail.refreshConversation(trackLoad: true));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('summary_load_failed')), findsOneWidget);
      expect(find.byType(OmiLoadingState), findsNothing);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      expect(find.byType(LinearProgressIndicator), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });

    testWidgets('Transcript tab: a failed read while processing offers Try Again, with no strip beside it',
        (tester) async {
      final detail = _detail(processing(tile: ConversationTileState.transcribing), fetch: (_) async => null);
      addTearDown(detail.dispose);
      await tester.pumpWidget(page(detail, tab: ConversationTab.transcript, v3: true));
      expectOneCentredLoader('Transcribing…', key: const Key('transcript_processing'));

      unawaited(detail.refreshConversation(trackLoad: true));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
      expect(find.byKey(const Key('transcript_load_failed')), findsOneWidget);
      expect(find.byType(OmiLoadingState), findsNothing);
      expect(find.byKey(const Key('conversation_activity_strip')), findsNothing);
      expect(find.byType(LinearProgressIndicator), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  });

  testWidgets('an empty summary under a running reprocess shows progress instead of Generate Summary', (tester) async {
    final gate = Completer<ServerConversation?>();
    final detail = _detail(
      _conversation(segments: [_segment('Hi')]),
      reprocess: conversationReprocess((id, {appId, requireSpeakerReceipt = false, forceOmi = false}) => gate.future),
    );
    addTearDown(detail.dispose);

    await tester.pumpWidget(_app(detail, const CustomScrollView(slivers: [GetAppsWidgets()])));
    final l10n = _l10n(tester);
    expect(find.text(l10n.generateSummary), findsOneWidget);

    unawaited(detail.reprocessConversation());
    await tester.pump();
    expect(find.text(l10n.generateSummary), findsNothing);
    expect(find.byKey(const Key('summary_generating_state')), findsOneWidget);
    expect(find.text(l10n.summarySummarizingWith(l10n.omiAppName)), findsOneWidget);

    gate.complete(null);
    await tester.pump();
  });

  group('Stale reads and other conversations', () {
    testWidgets('a slower, older read never replaces a newer one', (tester) async {
      final reads = <Completer<ServerConversation?>>[];
      final detail = _detail(
        _conversation(status: ConversationStatus.processing),
        fetch: (_) {
          final read = Completer<ServerConversation?>();
          reads.add(read);
          return read.future;
        },
      );
      addTearDown(detail.dispose);

      final older = detail.refreshConversation();
      final newer = detail.refreshConversation();
      reads[1].complete(_conversation(segments: [_segment('Done')], overview: 'Final summary'));
      await newer;
      reads[0].complete(_conversation(status: ConversationStatus.processing));
      await older;

      expect(detail.conversation.status, ConversationStatus.completed);
      expect(detail.conversation.structured.overview, 'Final summary');
    });

    testWidgets("the previous conversation's late failure does not mark this one failed", (tester) async {
      final reads = <String, Completer<ServerConversation?>>{};
      final detail = _detail(
        _conversation(),
        fetch: (id) {
          final read = Completer<ServerConversation?>();
          reads[id] = read;
          return read.future;
        },
      );
      addTearDown(detail.dispose);

      final first = detail.refreshConversation(trackLoad: true);
      final other = ServerConversation(
        id: 'other',
        createdAt: DateTime(2026, 10, 3, 12),
        structured: Structured('Other', ''),
        transcriptSegments: [],
      );
      detail.setCachedConversation(other);
      final second = detail.refreshConversation(trackLoad: true);
      expect(detail.detailLoad, ConversationDetailLoad.loading);

      reads['detail-status']!.complete(null);
      await first;
      expect(
        detail.detailLoad,
        ConversationDetailLoad.loading,
        reason: "the first conversation's failure belongs to the first conversation",
      );

      reads['other']!.complete(other);
      await second;
      expect(detail.detailLoad, ConversationDetailLoad.idle);
    });

    testWidgets('a failed reprocess remembers which conversation failed', (tester) async {
      final gate = Completer<ServerConversation?>();
      final detail = _detail(
        _conversation(segments: [_segment('Hi')]),
        reprocess: conversationReprocess((id, {appId, requireSpeakerReceipt = false, forceOmi = false}) => gate.future),
      );
      addTearDown(detail.dispose);

      final run = detail.reprocessConversation();
      detail.setCachedConversation(
        ServerConversation(
          id: 'opened-later',
          createdAt: DateTime(2026, 10, 3, 12),
          structured: Structured('Other', ''),
          transcriptSegments: [],
        ),
      );
      gate.complete(null);
      await run;

      expect(detail.lastFailedReprocessConversationId, 'detail-status');
      expect(
        detail.lastFailedReprocessConversationId,
        isNot(detail.conversation.id),
        reason: 'the page compares this to the open conversation before offering Try Again',
      );
    });
  });
}
