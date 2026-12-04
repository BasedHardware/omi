// Reliability experiment `summary_as_written`: while a summary is written over one already stored (a
// rewrite after late speech, or text stored before the row reads done), the conversation page keeps
// the stored summary under the "writing" line instead of the skeleton.
import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3_wire.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/widgets/live_summary_section.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/utils/reliability_experiments.dart';

/// A conversation whose summary is being written. [summary] says whether one is already stored: a
/// section with a body. Without it the row is as the outline leaves it, one line and bare headings.
ServerConversation writing({bool summary = true}) => ServerConversation.fromJson({
      'id': 'c1',
      'created_at': '2026-12-02T18:55:16.758804Z',
      'started_at': '2026-12-02T18:55:16.758804Z',
      'finished_at': '2026-12-02T18:58:13.137815Z',
      'source': 'omi',
      'status': 'processing',
      'kind': 'conversation',
      'tile_state': 'writing',
      'structured': {
        'title': 'Recording test',
        'overview': summary ? '' : 'The outline line.',
        'emoji': '🎙️',
        'sections': [
          {'heading': 'What was said', 'body_markdown': summary ? 'The summary stored before the rewrite.' : ''},
        ],
      },
    });

Widget host(Widget sliver) => MaterialApp(
      localizationsDelegates: AppLocalizations.localizationsDelegates,
      supportedLocales: const [Locale('en')],
      home: Scaffold(body: CustomScrollView(slivers: [sliver])),
    );

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'fixture-user'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });
  tearDown(() => ReliabilityExperiments.overrideForTesting(null));

  LiveSummarySection section(ServerConversation conversation, Stream<SummaryStreamEvent> events,
          {List<bool>? active, Future<bool> Function()? refresh}) =>
      LiveSummarySection(
        conversation: conversation,
        stream: (_) => events,
        refresh: refresh ?? () async => true,
        onActiveChanged: (value) => active?.add(value),
      );

  testWidgets('off: a rewrite shows the skeleton, as released', (tester) async {
    ReliabilityExperiments.overrideForTesting(const {});
    final events = StreamController<SummaryStreamEvent>();
    await tester.pumpWidget(host(section(writing(), events.stream)));
    await tester.pump();
    expect(find.text('Writing your summary…'), findsOneWidget);
    expect(find.byKey(const Key('live_summary_skeleton')), findsOneWidget);
    expect(find.textContaining('stored before the rewrite'), findsNothing);
    await tester.pumpWidget(const SizedBox());
    unawaited(events.close());
  });

  testWidgets('on: the stored summary stays under the pen until the new one streams in', (tester) async {
    ReliabilityExperiments.overrideForTesting({'summary_as_written'});
    final events = StreamController<SummaryStreamEvent>();
    var refreshes = 0;
    final active = <bool>[];
    await tester.pumpWidget(host(section(writing(), events.stream, active: active, refresh: () async {
      refreshes++;
      return true;
    })));
    await tester.pump();
    expect(find.text('Writing your summary…'), findsOneWidget, reason: 'the pen still says it is being written');
    expect(find.byKey(const Key('live_summary_skeleton')), findsNothing);
    expect(find.byKey(const Key('live_summary_kept')), findsOneWidget);
    expect(find.textContaining('stored before the rewrite'), findsOneWidget);

    events.add(const SummarySection('## What was said\n- The new first section'));
    await tester.pump();
    expect(find.byKey(const Key('live_summary_kept')), findsNothing);
    expect(find.textContaining('stored before the rewrite'), findsNothing);
    expect(find.textContaining('The new first section'), findsOneWidget);

    events.add(SummaryDone(Structured('Recording test', 'New.'), DateTime.utc(2026, 12, 2, 19, 2)));
    await tester.pump();
    await tester.pump();
    expect(refreshes, 1);
    expect(find.byKey(const Key('live_summary_skeleton')), findsNothing);
    expect(find.textContaining('stored before the rewrite'), findsNothing);
    expect(active, [true, false], reason: 'the page\'s stored summary takes over');
    unawaited(events.close());
  });

  testWidgets('on: a first summary (outline line and bare headings only) keeps its skeleton', (tester) async {
    ReliabilityExperiments.overrideForTesting({'summary_as_written'});
    final events = StreamController<SummaryStreamEvent>();
    await tester.pumpWidget(host(section(writing(summary: false), events.stream)));
    await tester.pump();
    expect(find.byKey(const Key('live_summary_skeleton')), findsOneWidget);
    expect(find.byKey(const Key('live_summary_kept')), findsNothing);
    expect(find.textContaining('The outline line.'), findsNothing);
    await tester.pumpWidget(const SizedBox());
    unawaited(events.close());
  });

  testWidgets('on: while another writer holds the summary the stored one stays, and polling goes on', (tester) async {
    ReliabilityExperiments.overrideForTesting({'summary_as_written'});
    var refreshes = 0;
    await tester.pumpWidget(host(section(writing(), Stream.value(const SummaryInProgress()), refresh: () async {
      refreshes++;
      return true;
    })));
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
    expect(refreshes, 1);
    expect(find.byKey(const Key('live_summary_kept')), findsOneWidget);
    expect(find.text('Writing your summary…'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a failed stream: off offers Try Again, on steps aside for the stored summary', (tester) async {
    for (final on in [false, true]) {
      ReliabilityExperiments.overrideForTesting(on ? {'summary_as_written'} : const {});
      final active = <bool>[];
      await tester.pumpWidget(host(section(writing(), Stream.value(const SummaryFailed('server')), active: active)));
      await tester.pump();
      await tester.pump();
      expect(find.byKey(const Key('live_summary_failed')), on ? findsNothing : findsOneWidget, reason: 'on=$on');
      expect(active, on ? [true, false] : [true], reason: 'on=$on');
      await tester.pumpWidget(const SizedBox());
    }
  });
}
