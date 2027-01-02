import 'dart:async';
import 'dart:io';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/widgets/live_running_length.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/services/agent_connect/agent_card_gate.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/transcript.dart';

import '../../integration_test/visual_audit/fakes.dart';
import '../helpers/home_fixture_env.dart';
import '../helpers/render_shells.dart';

const _title = "Emma's birthday party";
const _gist = 'Saturday at 3 in the park, Ben brings the cake';
const _last = 'Perfect, Ben can bring the cake.';
const _more = 'Oh, and can you pick up the balloons on Friday?';
const _brief = 'Let me just check';
final _start = DateTime(2026, 12, 26, 15, 30);
const _full = Size(393, 852);
const _small = Size(375, 667);

ServerConversation _party(String state, {String overview = _gist}) {
  final short = state == '4-short';
  final before = state == 'before';
  final ended = before || state == '1-ended';
  final writing = state == '3a-writing';
  final done = state == '3b-finished';
  final seconds = short
      ? 19
      : ended
          ? 684
          : 786;
  final finish = _start.add(Duration(seconds: seconds));
  return ServerConversation.fromJson({
    'id': 'party',
    'created_at': _start.toIso8601String(),
    'started_at': _start.toIso8601String(),
    'finished_at': finish.toIso8601String(),
    'source': 'omi',
    'kind': 'conversation',
    'tile_state': done
        ? 'done'
        : writing
            ? 'writing'
            : 'live',
    'status': done
        ? 'completed'
        : writing
            ? 'processing'
            : 'in_progress',
    'v3_recording_ids': ['party-recording'],
    'structured': {
      'title': short || before ? '' : _title,
      'overview': short || before || state == '2-talking' ? '' : overview,
      'emoji': done ? '🎂' : ''
    },
    'transcript_segments': [
      if (!short) ...[
        {'id': 's1', 'start': 0.0, 'end': 4.0, 'text': "Let's have Emma's party at the park.", 'is_user': true},
        {
          'id': 's2',
          'start': 674.0,
          'end': 679.0,
          'text': 'How about Saturday at three?',
          'is_user': false,
          'speaker': 'SPEAKER_01'
        },
        {'id': 's3', 'start': 680.0, 'end': 684.0, 'text': _last, 'is_user': true},
      ],
      if (!ended)
        {
          'id': 's4',
          'start': short ? 17.0 : 782.0,
          'end': seconds.toDouble(),
          'text': short ? _brief : _more,
          'is_user': true
        },
    ],
  });
}

Future<ConversationsV3Provider> _home(WidgetTester tester, ServerConversation item, Brightness theme, Size size,
    {ServerConversation? Function()? readLive, Future<List<ServerConversation>> Function()? readRecent}) async {
  final live = item.status == ConversationStatus.in_progress;
  final rows = [
    if (!live) item,
    for (final (id, title, emoji, minutes, length) in [
      ('coffee', 'Coffee with Alex', '☕', 75, 24),
      ('garden', 'Tomatoes for the balcony', '🍅', 195, 7),
      ('trip', 'Train tickets for Sunday', '🚆', 310, 16),
    ])
      ServerConversation.fromJson({
        'id': id,
        'created_at': _start.subtract(Duration(minutes: minutes)).toIso8601String(),
        'started_at': _start.subtract(Duration(minutes: minutes)).toIso8601String(),
        'finished_at': _start.subtract(Duration(minutes: minutes - length)).toIso8601String(),
        'structured': {'title': title, 'overview': '', 'emoji': emoji},
        'kind': 'conversation',
        'tile_state': 'done',
        'status': 'completed',
      }),
  ];
  // Home gets the compact live response. Only the detail request carries transcript text.
  final v3 = ConversationsV3Provider(fetchLive: () async {
    final current = readLive != null
        ? readLive()
        : live
            ? item
            : null;
    return ApiSuccess(ConversationsLiveRead.fromGeneratedWireJson({
      'v3': true,
      'conversation': current?.toJson()?..remove('transcript_segments'),
    }));
  });
  await v3.refresh();
  final list = (readRecent == null
      ? seededHomeConversationProvider(items: rows)
      : (ConversationProvider(
          conversationListFetcher: () async => (items: [...await readRecent(), ...rows], ok: true),
          isSignedIn: () => true)
        ..conversations = rows
        ..groupConversationsByDate()))
    ..conversationDetailsFetcherOverride = (_) async => item;
  final apps = AppProvider();
  final detail = ConversationDetailProvider(
      fetchEnabledSummaryApps: () async => [],
      fetchConversationResult: (_) async => (item: item, ok: true, inaccessible: false, transcriptUnavailable: false))
    ..setProviders(apps, list);
  addTearDown(() {
    detail.dispose();
    apps.dispose();
    list.dispose();
    v3.dispose();
  });
  final padding = size == _full ? const FakeViewPadding(top: 59, bottom: 34) : const FakeViewPadding(top: 20);
  tester.view.padding = padding;
  tester.view.viewPadding = padding;
  await pumpRenderApp(tester, Builder(builder: (context) {
    final theme = Theme.of(context);
    return Theme(
        data: theme.copyWith(
            textTheme: theme.textTheme.copyWith(
                bodyMedium: theme.textTheme.bodyMedium?.copyWith(fontFamilyFallback: const ['Evidence Emoji']))),
        child: const HomeRenderShell(requestInitialLoad: false));
  }), brightness: theme, viewport: size, providers: [
    ChangeNotifierProvider<DeviceProvider>(
        create: (_) => AuditDeviceProvider(connected: true, battery: 82, device: sampleRenderPendant)),
    ChangeNotifierProvider.value(value: v3),
    ChangeNotifierProvider<ConversationProvider>.value(value: list),
    ChangeNotifierProvider.value(value: apps),
    ChangeNotifierProvider.value(value: detail),
  ]);
  return v3;
}

void main() {
  // Exercise the earlier layout selected by the remote off switch.
  setUp(() => ExperimentalDesign.debugOverride = false);
  tearDown(() => ExperimentalDesign.debugOverride = null);

  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    Env.init(HomeFixtureEnv());
    await loadFonts();
    final emoji = File('/System/Library/Fonts/Apple Color Emoji.ttc');
    if (omiRenderOutput.isNotEmpty && emoji.existsSync()) {
      final loader = FontLoader('Evidence Emoji')
        ..addFont(emoji.readAsBytes().then((bytes) => ByteData.sublistView(bytes)));
      await loader.load();
    }
  });
  setUp(() async {
    // A connected pendant in Transcribe Later mode and an account-wide live row.
    // No second, local capture is competing for the same slot.
    SharedPreferences.setMockInitialValues({'uid': 'home-fixture', 'batchModeEnabled': true});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
    AgentCardGate.resetInstance(AgentCardGate(hasAnyConnection: () async => true));
  });
  tearDown(AgentCardGate.resetInstance);

  for (final theme in [Brightness.light, Brightness.dark]) {
    for (final size in [_full, _small]) {
      for (final state in ['before', '1-ended', '2-talking', '3a-writing', '3b-finished', '4-short']) {
        final name = '$state${size == _small ? '-small' : ''}-${theme.name}';
        testWidgets(name, (tester) async {
          final item = _party(state);
          final now = _start.add(Duration(
              seconds: switch (state) {
            'before' || '1-ended' => 744,
            '2-talking' => 786,
            '4-short' => 20,
            _ => 1230
          }));
          await withClock(Clock.fixed(now), () async {
            await _home(tester, item, theme, size);
            final row = find.byKey(const ValueKey('party'));
            final bounds = tester.getRect(row);
            // Including the normal 8pt gap above the 72pt card. Live and listed rows
            // have different parents, but must occupy exactly the same rectangle.
            expect(bounds, Rect.fromLTWH(0, size == _full ? 207 : 168, size.width, 80));
            expect(find.text(state == 'before' || state == '4-short' ? 'Listening' : _title), findsOneWidget);
            expect(find.text('Coffee with Alex'), findsOneWidget);
            expect(find.text('82%'), findsOneWidget);
            await captureRenderFrame(tester, name);
            switch (state) {
              case 'before':
                expect(find.text('Live · 12m 24s'), findsOneWidget);
              case '1-ended':
                expect(find.text(_gist), findsOneWidget);
                final line = tester.renderObject<RenderParagraph>(find.text(_gist));
                expect(line.didExceedMaxLines, size == _small);
                expect(find.byKey(const Key('conversation_tile_live')), findsOneWidget);
              case '2-talking':
                expect(find.text('Listening · 13m 6s'), findsOneWidget);
              case '3a-writing':
                expect(find.byKey(const Key('conversation_tile_writing')), findsOneWidget);
                expect(find.text('Writing summary…'), findsOneWidget);
              case '3b-finished':
                expect(find.text('🎂'), findsOneWidget);
                expect(find.textContaining(' · 13m'), findsOneWidget);
              case '4-short':
                expect(find.text('Live · 20s'), findsOneWidget);
            }
            await tester.pumpWidget(const SizedBox.shrink());
          });
        });
      }
    }
  }

  testWidgets('a quiet row picks up an overview-only refresh, then yields to fresh speech', (tester) async {
    var item = _party('1-ended', overview: '  ');
    final oldNow = LiveRunningLength.now;
    var now = _start.add(const Duration(minutes: 12, seconds: 24));
    LiveRunningLength.now = () => now;
    addTearDown(() => LiveRunningLength.now = oldNow);
    await withClock(Clock(() => now), () async {
      final provider = await _home(tester, item, Brightness.light, _full, readLive: () => item);
      final row = find.byKey(const Key('conversation_row_live_length'));
      String? line() => tester.widget<Text>(row).data;
      expect(line(), 'Listening · 12m 24s');
      item = _party('1-ended');
      await provider.refresh();
      await tester.pump();
      expect(line(), _gist);
      expect(tester.widget<Text>(row).maxLines, 1);
      expect(tester.widget<Text>(row).overflow, TextOverflow.ellipsis);
      item = _party('2-talking');
      now = _start.add(const Duration(minutes: 13, seconds: 6));
      await provider.refresh();
      await tester.pump();
      expect(line(), 'Listening · 13m 6s');
      now = now.add(const Duration(minutes: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(line(), 'Listening · 14m 6s', reason: 'the old gist is no longer current');
      item = _party('2-talking')
        ..structured.title = 'Party supplies'
        ..structured.overview = 'Pick up the balloons on Friday';
      await provider.refresh();
      await tester.pump();
      expect(line(), 'Pick up the balloons on Friday');
      expect(find.text('Party supplies'), findsOneWidget);
      expect(find.text(_title), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  testWidgets('a gist waits out the quiet minute on the live clock', (tester) async {
    var now = _start.add(const Duration(minutes: 12, seconds: 13));
    final oldNow = LiveRunningLength.now;
    LiveRunningLength.now = () => now;
    addTearDown(() => LiveRunningLength.now = oldNow);
    await withClock(Clock(() => now), () async {
      await _home(tester, _party('1-ended'), Brightness.light, _full);
      expect(find.text('Listening · 12m 13s'), findsOneWidget);
      now = now.add(const Duration(seconds: 1));
      await tester.pump(const Duration(seconds: 1));
      expect(find.text(_gist), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  testWidgets('the next live poll names the same card, then a listed successor beats a stale live read',
      (tester) async {
    await withClock(Clock.fixed(_start.add(const Duration(minutes: 13, seconds: 24))), () async {
      ServerConversation? item = _party('before');
      var reads = 0;
      final provider = await _home(tester, item, Brightness.light, _full, readLive: () {
        reads++;
        return item;
      });
      final row = find.byKey(const ValueKey('party'));
      final bounds = tester.getRect(row);
      final list = tester.element(row).read<ConversationProvider>();
      expect(find.text('Listening'), findsOneWidget);
      final initial = reads;
      item = _party('1-ended');
      await tester.pump(const Duration(seconds: 15));
      await tester.pump();
      expect(reads, initial + 1);
      expect(find.text(_gist), findsOneWidget);
      expect(tester.getRect(row), bounds);
      for (final state in ['3a-writing', '3b-finished']) {
        list.upsertConversation(_party(state), preserveHomeStep: false);
        await tester.pump();
        await tester.pump();
        expect(find.text(_gist), findsNothing);
        expect(find.text(state == '3a-writing' ? 'Writing summary…' : '🎂'), findsOneWidget);
        expect(find.text(_title), findsOneWidget);
        expect(tester.getRect(row), bounds);
      }
      item = null;
      await provider.refresh();
      await tester.pump();
      expect(tester.getRect(row), bounds);
      expect(find.text(_title), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  testWidgets('a closed card stays in place until the list has its finished row', (tester) async {
    await withClock(Clock.fixed(_start.add(const Duration(minutes: 16, seconds: 30))), () async {
      ServerConversation? item = _party('1-ended');
      final answer = Completer<List<ServerConversation>>();
      final provider =
          await _home(tester, item, Brightness.light, _full, readLive: () => item, readRecent: () => answer.future);
      final row = find.byKey(const ValueKey('party'));
      final bounds = tester.getRect(row);
      item = null;
      await provider.refresh();
      await tester.pump();
      await tester.pump();
      expect(tester.getRect(row), bounds, reason: 'the list has not answered yet');
      expect(find.text(_title), findsOneWidget);
      expect(find.text('Writing summary…'), findsOneWidget);
      answer.complete([_party('3b-finished')]);
      await tester.pump();
      await tester.pump();
      expect(find.text('🎂'), findsOneWidget);
      expect(find.text(_title), findsOneWidget);
      expect(tester.getRect(row), bounds);
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(seconds: 30)); // The list's own follow-up timer.
    });
  });

  testWidgets('a closed card the list does not have goes away', (tester) async {
    await withClock(Clock.fixed(_start.add(const Duration(minutes: 16, seconds: 30))), () async {
      ServerConversation? item = _party('1-ended');
      final provider =
          await _home(tester, item, Brightness.light, _full, readLive: () => item, readRecent: () async => []);
      item = null;
      await provider.refresh();
      await tester.pump();
      await tester.pump();
      await tester.pump();
      expect(find.text(_title), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  testWidgets('1-ended-largest-light', (tester) async {
    tester.platformDispatcher.textScaleFactorTestValue = 53 / 17;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
    await withClock(Clock.fixed(_start.add(const Duration(minutes: 12, seconds: 24))), () async {
      await _home(tester, _party('1-ended'), Brightness.light, _full);
      await captureRenderFrame(tester, '1-ended-largest-light');
      expect(find.text(_gist), findsOneWidget);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });

  testWidgets('tap-1-ended-light', (tester) async {
    await withClock(Clock.fixed(_start.add(const Duration(minutes: 12, seconds: 24))), () async {
      await _home(tester, _party('1-ended'), Brightness.light, _full);
      await tester.tap(find.text(_title));
      await settleRenderFrames(tester, frames: 12);
      expect(find.byType(ConversationDetailPage), findsOneWidget);
      expect(tester.widget<Text>(find.byKey(const Key('conversation_title_at_rest'))).data, _title);
      expect(find.text(_last, findRichText: true), findsOneWidget);
      expect(find.text(_gist, findRichText: true), findsNothing);
      // TranscriptWidget paints raw RichText without a family. It skips the theme and
      // falls back to the test engine's square glyphs. Supply the iOS system face only.
      if (omiRenderOutput.isNotEmpty) {
        final words = find.descendant(of: find.byType(TranscriptWidget), matching: find.byType(RichText));
        for (final paragraph in tester.renderObjectList<RenderParagraph>(words)) {
          if (paragraph.text.style?.fontFamily == null) {
            paragraph.text = TextSpan(style: const TextStyle(fontFamily: 'SF Pro Display'), children: [paragraph.text]);
          }
        }
        await tester.pump();
      }
      await captureRenderFrame(tester, 'tap-1-ended-light', precache: false);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  });
}
