// The Summary tab's one waiting surface and the header's title while a summary is written: streamed,
// on a server without the stream, and for an opened v3 conversation.
// `--dart-define=OMI_RENDER_OUTPUT=<dir>` writes the frames.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/widgets.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_header.dart';
import 'package:omi/pages/conversation_detail/widgets/live_summary_section.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/services/experiments/summary_generation_gate.dart';
import 'package:omi/ui/ui.dart';

import '../helpers/render_shells.dart';
import '../helpers/summary_fixtures.dart';

const _markdown = '## Overview\n\nThe team cut Q4 to two launches. New capture ships first.\n\n'
    '## Key decisions\n\n- Desktop parity moves to Q1\n- Pricing stays the same';

ServerConversation _yeah({String title = '', String overview = ''}) => summaryConversation(
    title: title, overview: overview, segments: [summarySegment('Yeah. If we ship capture first.')]);

ServerConversation _writing({String title = '', bool titleLocked = false, String tile = 'writing'}) =>
    ServerConversation.fromJson({
      'id': 'v3',
      'created_at': DateTime(2026, 11, 26, 20).toUtc().toIso8601String(),
      'started_at': DateTime(2026, 11, 26, 20).toUtc().toIso8601String(),
      'finished_at': DateTime(2026, 11, 26, 20, 9).toUtc().toIso8601String(),
      'source': 'omi',
      'status': tile == 'done' ? 'completed' : 'processing',
      'structured': {'title': title, 'overview': '', 'emoji': '🗓️'},
      'transcript_segments': [
        {'id': 's1', 'text': 'Yeah. Stored words.', 'start': 0.0, 'end': 4.0, 'is_user': true},
      ],
      'kind': 'conversation',
      'tile_state': tile,
      'title_locked': titleLocked,
      'v3_recording_ids': ['r1'],
    });

ConversationDetailProvider _provider(ServerConversation conversation,
    {ConversationReprocessStreamCall? stream, ConversationReprocessCall? blocking}) {
  final provider = ConversationDetailProvider(
    reprocess:
        blocking ?? (id, {appId, requireSpeakerReceipt = false, forceOmi = false}) async => const ReprocessFailed(),
    reprocessStream: stream,
    fetchConversation: (_) async => conversation,
  )
    ..selectedDate = conversationLocalDayKey(conversation.startedAt!)
    ..titleController = TextEditingController(text: conversation.structured.title)
    ..titleFocusNode = FocusNode()
    ..setCachedConversation(conversation)
    ..followServerTitle(conversation);
  addTearDown(provider.dispose);
  return provider;
}

const _frame = ValueKey('frame');

Future<void> _pump(WidgetTester tester, ConversationDetailProvider detail, Widget sliver,
    {bool reduceMotion = false, Brightness brightness = Brightness.dark, bool ended = false}) async {
  tester.view.physicalSize = const Size(393 * 3, 700 * 3);
  tester.view.devicePixelRatio = 3;
  addTearDown(tester.view.reset);
  final palette = OmiColors.active;
  OmiColors.active = OmiColors.forBrightness(brightness);
  addTearDown(() => OmiColors.active = palette);
  final accounts = ConversationsV3Provider(
    uid: () => 'owner-1',
    cached: 'owner-1:1',
    fetchLive: () async => const ApiSuccess(ConversationsLiveRead(v3: true)),
  );
  addTearDown(accounts.dispose);
  final folders = FolderProvider(foldersFetcher: () async => []);
  addTearDown(folders.dispose);
  await tester.pumpWidget(RepaintBoundary(
    key: _frame,
    child: MultiProvider(
      providers: [
        ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
        ChangeNotifierProvider<ConversationsV3Provider>.value(value: accounts),
        ChangeNotifierProvider<FolderProvider>.value(value: folders),
      ],
      child: MaterialApp(
        theme: buildOmiTheme(brightness: brightness),
        debugShowCheckedModeBanner: false,
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        home: Builder(
          builder: (context) => MediaQuery(
            data: MediaQuery.of(context).copyWith(disableAnimations: reduceMotion),
            child: Scaffold(
              backgroundColor: OmiColors.surface0,
              body: Column(children: [
                const SizedBox(height: 60),
                ConversationDetailHeader(onOpenRecordings: (_) {}, ended: ended),
                Expanded(
                  child: CustomScrollView(slivers: [
                    SliverPadding(padding: const EdgeInsets.symmetric(horizontal: OmiSpacing.md), sliver: sliver),
                  ]),
                ),
              ]),
            ),
          ),
        ),
      ),
    ),
  ));
  await tester.pump();
}

const _generating = Key('conversation_title_generating');
const _atRest = Key('conversation_title_at_rest');
const _safe = Key('summary_safe_to_leave');

String _title(WidgetTester tester) => tester.widget<Text>(find.byKey(_atRest)).data!;

/// Lets a stage, title or text change finish its cross-fade, and streamed text its 100 ms.
Future<void> _settle(WidgetTester tester) async {
  await tester.pump(const Duration(milliseconds: 120));
  await tester.pump(const Duration(milliseconds: 300));
  await tester.pump(const Duration(milliseconds: 300));
}

void main() {
  setUpAll(loadFonts);
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'owner-1'});
    await SharedPreferencesUtil.init();
    SummaryGenerationV2Gate.debugOverride = true;
  });
  tearDown(() => SummaryGenerationV2Gate.debugOverride = null);

  for (final (name, stored) in [('no stored title', ''), ('the transcript\'s first words stored as title', 'Yeah.')]) {
    testWidgets('Generate streams stage, title and text, with $name', (tester) async {
      final answer = Completer<ReprocessResult?>();
      late void Function(SummaryStreamEvent) emit;
      final detail = _provider(_yeah(title: stored), stream: (id, {appId, forceOmi = false, required onEvent}) {
        emit = onEvent;
        return answer.future;
      });
      await _pump(tester, detail, const GetAppsWidgets());
      final running = detail.reprocessConversation(forceOmi: true);
      await _settle(tester);
      expect(find.byKey(const Key('summary_generating_state')), findsOneWidget);
      expect(find.text('Reading transcript…'), findsOneWidget);
      expect(find.text('Omi'), findsOneWidget);
      expect(find.byKey(const Key('live_summary_skeleton')), findsOneWidget);
      expect(find.byKey(const Key('summary_stage_rail')), findsNothing);
      expect(find.byKey(_safe), findsNothing, reason: 'nothing promises a manual request survives leaving');
      expect(find.byKey(_generating), findsOneWidget);
      expect(find.byKey(_atRest), findsNothing, reason: '"Yeah." is not a title');
      if (stored.isEmpty) await captureRenderFrame(tester, 'a1-generate-waiting-dark', boundaryKey: _frame);

      emit(const SummaryStage('writing'));
      emit(const SummaryTitle('Q4 Product Roadmap'));
      await _settle(tester);
      expect(find.text('Writing summary…'), findsOneWidget);
      expect(find.byKey(_generating), findsNothing);
      expect(_title(tester), 'Q4 Product Roadmap');

      emit(const SummarySection(_markdown));
      await _settle(tester);
      expect(find.textContaining('Desktop parity', findRichText: true), findsOneWidget);
      expect(find.byKey(const Key('live_summary_skeleton')), findsNothing);
      expect(find.byKey(const Key('live_summary_tail')), findsOneWidget);
      if (stored.isEmpty) await captureRenderFrame(tester, 'a2-generate-streaming-dark', boundaryKey: _frame);

      emit(const SummaryStage('finalizing'));
      await _settle(tester);
      expect(find.text('Finishing up…'), findsOneWidget);

      answer.complete(ReprocessSuccess(_yeah(title: 'Q4 Product Roadmap', overview: 'Two launches.')));
      expect(await running, isTrue);
      await _settle(tester);
      expect(find.byKey(const Key('summary_generating_state')), findsNothing);
      expect(find.textContaining('Two launches', findRichText: true), findsOneWidget);
      expect(_title(tester), 'Q4 Product Roadmap');
      expect(detail.titleController!.text, 'Q4 Product Roadmap');
    });
  }

  testWidgets('a title of its own stays, and editing always shows the field', (tester) async {
    final never = Completer<ReprocessResult?>();
    late void Function(SummaryStreamEvent) emit;
    Future<ReprocessResult?> stream(String id,
        {String? appId, bool forceOmi = false, required void Function(SummaryStreamEvent) onEvent}) {
      emit = onEvent;
      return never.future;
    }

    final named = _provider(_yeah(title: 'My name for it'), stream: stream);
    await _pump(tester, named, const GetAppsWidgets());
    unawaited(named.reprocessConversation());
    await _settle(tester);
    emit(const SummaryTitle('Another name'));
    await _settle(tester);
    expect(_title(tester), 'My name for it');

    final unnamed = _provider(_yeah(), stream: stream);
    await _pump(tester, unnamed, const GetAppsWidgets());
    unawaited(unnamed.reprocessConversation());
    await _settle(tester);
    expect(find.byKey(_generating), findsOneWidget);
    await tester.tap(find.byType(ConversationTitleField));
    await _settle(tester);
    expect(unnamed.titleFocusNode!.hasFocus, isTrue);
    expect(find.byKey(_generating), findsNothing);
  });

  testWidgets('a server without the stream shows the stage rail and finishes with the blocking request',
      (tester) async {
    final answer = Completer<ReprocessResult>();
    var blocking = 0;
    final detail = _provider(
      _yeah(),
      stream: (id, {appId, forceOmi = false, required onEvent}) async => null,
      blocking: (id, {appId, requireSpeakerReceipt = false, forceOmi = false}) {
        blocking++;
        return answer.future;
      },
    );
    await _pump(tester, detail, const GetAppsWidgets());
    final running = detail.reprocessConversation(forceOmi: true);
    await _settle(tester);
    expect(blocking, 1);
    expect(detail.reprocessUsesFallback, isTrue);
    expect(find.byKey(const Key('summary_stage_rail')), findsOneWidget);
    expect(find.text('Transcript ready'), findsOneWidget);
    expect(find.text('Summarizing with Omi…'), findsOneWidget);
    expect(find.text('Title & action items'), findsOneWidget);
    expect(find.byKey(const Key('live_summary_writing')), findsNothing);
    expect(find.byKey(_safe), findsNothing);
    await captureRenderFrame(tester, 'b1-fallback-rail-dark', boundaryKey: _frame);

    answer.complete(ReprocessSuccess(_yeah(title: 'Roadmap', overview: 'Two launches.')));
    expect(await running, isTrue);
    await _settle(tester);
    expect(find.byKey(const Key('summary_stage_rail')), findsNothing);
    expect(detail.reprocessUsesFallback, isFalse);
    expect(_title(tester), 'Roadmap');
  });

  group('an opened v3 conversation', () {
    Widget section(ConversationDetailProvider detail, Stream<SummaryStreamEvent> events) =>
        Consumer<ConversationDetailProvider>(
          builder: (context, provider, _) => LiveSummarySection(
            conversation: provider.conversation,
            stream: (_) => events,
            refresh: () async => false,
            onActiveChanged: (_) {},
            onTitle: detail.reportLiveSummaryTitle,
          ),
        );

    for (final brightness in Brightness.values) {
      testWidgets('uses the same surface, the early title and the safe-to-leave note (${brightness.name})',
          (tester) async {
        final events = StreamController<SummaryStreamEvent>();
        final detail = _provider(_writing());
        await _pump(tester, detail, section(detail, events.stream), brightness: brightness);
        await _settle(tester);
        expect(find.byKey(const Key('live_summary_writing')), findsOneWidget);
        expect(find.byKey(const Key('live_summary_skeleton')), findsOneWidget);
        expect(find.byKey(_safe), findsOneWidget);
        expect(find.byKey(_generating), findsOneWidget);
        await captureRenderFrame(tester, 'c1-opened-waiting-${brightness.name}', boundaryKey: _frame);

        events.add(const SummaryTitle('Q4 Product Roadmap'));
        events.add(const SummarySection('## Overview\n\nThe team cut Q4 to two launches.'));
        await _settle(tester);
        expect(_title(tester), 'Q4 Product Roadmap');
        expect(find.textContaining('two launches', findRichText: true), findsOneWidget);
        expect(find.byKey(_safe), findsOneWidget);
        await captureRenderFrame(tester, 'c2-opened-streaming-${brightness.name}', boundaryKey: _frame);

        // The stream is over but the follow-up read failed: the name stays, nothing keeps moving.
        events.add(SummaryDone(Structured('Q4 Product Roadmap', 'Two launches.'), null));
        await _settle(tester);
        expect(detail.liveSummarySettled, isTrue);
        expect(find.byKey(const Key('live_summary_writing')), findsNothing);
        expect(_title(tester), 'Q4 Product Roadmap');
        unawaited(events.close());
      });
    }

    testWidgets('a failure stops the title placeholder', (tester) async {
      final events = StreamController<SummaryStreamEvent>();
      final detail = _provider(_writing());
      await _pump(tester, detail, section(detail, events.stream));
      expect(find.byKey(_generating), findsOneWidget);
      events.add(const SummaryFailed('server'));
      await _settle(tester);
      expect(find.byKey(const Key('live_summary_failed')), findsOneWidget);
      expect(find.byKey(_generating), findsNothing);
      unawaited(events.close());
    });

    testWidgets('a locked title is never replaced', (tester) async {
      final events = StreamController<SummaryStreamEvent>();
      final detail = _provider(_writing(title: 'Yeah.', titleLocked: true));
      await _pump(tester, detail, section(detail, events.stream));
      events.add(const SummaryTitle('Another name'));
      await _settle(tester);
      expect(_title(tester), 'Yeah.');
      unawaited(events.close());
    });
  });

  testWidgets('Reduce Motion holds everything still', (tester) async {
    final detail = _provider(_yeah(),
        stream: (id, {appId, forceOmi = false, required onEvent}) => Completer<ReprocessResult?>().future);
    await _pump(tester, detail, const GetAppsWidgets(), reduceMotion: true);
    unawaited(detail.reprocessConversation());
    await _settle(tester);
    expect(find.byKey(_generating), findsOneWidget);
    expect(find.byType(ShaderMask), findsNothing);
    expect(tester.binding.transientCallbackCount, 0);
  });
}
