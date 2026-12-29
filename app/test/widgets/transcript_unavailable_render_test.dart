import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversation_open.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversation_detail/widgets/conversation_detail_header.dart';
import 'package:omi/pages/home/home_deep_links.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/platform/platform_manager.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart';
import 'package:omi/widgets/transcript.dart';

import '../helpers/home_fixture_env.dart';
import '../helpers/render_shells.dart';

const _message = "We can't load this transcript right now.";
final _unreadable = http.Response('{"detail":"transcript_unavailable"}', 503);

Map<String, dynamic> _json({bool cached = false}) => {
      'id': 'planning',
      'created_at': '2026-12-10T14:00:00Z',
      'started_at': '2026-12-10T14:00:00Z',
      'finished_at': '2026-12-10T14:08:00Z',
      'status': 'completed',
      'source': 'omi',
      'structured': {
        'title': 'Herb beds',
        'overview': 'The herbs will go by the window.',
        'category': 'other',
        'emoji': '',
        'action_items': ['Pick up basil seeds'],
      },
      'transcript_segments': [
        if (cached)
          {
            'id': 'first',
            'start': 0,
            'end': 2,
            'text': 'Basil needs sunlight.',
            'speaker': 'SPEAKER_00',
            'is_user': true
          },
      ],
    };

ServerConversation _row({bool cached = false}) => ServerConversation.fromJson(_json(cached: cached));

http.Response _partial({bool summary = true, Map<String, dynamic> override = const {}}) {
  final fields = _json()..remove('transcript_segments');
  if (!summary) fields['structured'] = {'title': 'Herb beds', 'overview': ''};
  return http.Response(
      jsonEncode({
        'detail': 'transcript_unavailable',
        'conversation': {...fields, 'transcript_unavailable': true, ...override},
      }),
      503);
}

Future<ConversationOpen> _open(http.Response response) => openConversationById('planning',
    api: ConversationApi(
        baseUrl: 'https://api.test/',
        send: (request) async {
          expect(request.headers['X-Omi-Transcript-Preview'], '1');
          return response;
        }));

Future<ConversationDetailProvider> _pump(WidgetTester tester,
    {Brightness brightness = Brightness.dark,
    bool small = false,
    bool link = false,
    http.Response? linkResponse,
    http.Response? retryResponse,
    bool cached = false,
    bool rail = false,
    ConversationTab tab = ConversationTab.transcript}) async {
  final initial = rail
      ? ServerConversation.fromJson({
          ..._json(cached: cached),
          'photos': [
            {'id': 'photo', 'base64': '', 'created_at': '2026-12-10T14:01:00Z', 'description': 'A window box'},
          ],
        })
      : _row(cached: cached);
  final list = ConversationProvider(isSignedIn: () => false)..conversationDetailsFetcherOverride = (_) async => initial;
  if (!link || cached) {
    list.conversations = [initial];
    list.ensureConversationInGroup(initial);
  }
  final apps = AppProvider();
  var first = true;
  final detail = ConversationDetailProvider(
      fetchEnabledSummaryApps: () async => [],
      fetchConversationResult: (_) async {
        if (first && !link) {
          first = false;
          return conversationDetailResult(_unreadable);
        }
        return (item: _row(cached: true), ok: true, inaccessible: false, transcriptUnavailable: false);
      })
    ..setProviders(apps, list);
  addTearDown(() {
    detail.dispose();
    list.dispose();
    apps.dispose();
  });
  tester.view.padding =
      tester.view.viewPadding = small ? const FakeViewPadding(top: 20) : const FakeViewPadding(top: 47, bottom: 34);
  if (rail) tester.view.padding = tester.view.viewPadding = const FakeViewPadding(right: 84, bottom: 34);
  final panes = OmiPanesController();
  final page = ConversationDetailPage(conversation: initial, initialTab: tab);
  if (small) {
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  }
  await pumpRenderApp(
    tester,
    link
        ? const Scaffold(key: Key('home'))
        : rail
            ? OmiPanes(
                controller: panes,
                enabled: ValueNotifier(true),
                child: OmiPaneHost(primary: page, companion: (_) => const SizedBox(), sideRail: true))
            : page,
    brightness: brightness,
    viewport: small
        ? const Size(320, 568)
        : rail
            ? const Size(466, 678)
            : defaultRenderViewport,
    providers: [
      ChangeNotifierProvider.value(value: list),
      ChangeNotifierProvider.value(value: detail),
      ChangeNotifierProvider.value(value: apps),
    ],
  );
  if (link) {
    await openHomeDeepLink(
        tester.element(find.byKey(const Key('home'))), const HomeDeepLink('conversation', id: 'planning'),
        currentUid: () => 'owner',
        openSettings: () async {},
        conversationById: (_) async {
          if (!first && retryResponse != null) return _open(retryResponse);
          if (!first) return ConversationOpenFound(_row(cached: true));
          first = false;
          return _open(linkResponse ?? _unreadable);
        });
    await settleRenderFrames(tester, frames: 10);
  }
  return detail;
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  setUpAll(() async {
    Env.init(HomeFixtureEnv());
    await loadFonts();
  });
  setUp(() async {
    SharedPreferences.setMockInitialValues({'has_first_conversation': true});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  test('only the detail code on 503 selects transcript recovery', () async {
    for (final response in [
      null,
      http.Response('busy', 503),
      http.Response('{"detail":"other"}', 503),
      for (final status in [401, 402, 404, 500]) http.Response(_unreadable.body, status)
    ]) {
      final result = conversationDetailResult(response);
      expect(result.transcriptUnavailable, isFalse);
      expect(result.inaccessible, [401, 402, 404].contains(response?.statusCode));
      if (response != null) expect(await _open(response), isNot(isA<ConversationOpenTranscriptUnavailable>()));
    }
    expect(conversationDetailResult(_unreadable).ok, isFalse);
    expect(conversationDetailResult(_unreadable).item, isNull);
  });

  test('only a marked preview for this conversation can be shown', () async {
    for (final invalid in [
      {'id': 'other'},
      {'transcript_unavailable': false},
      {'is_locked': true},
      {'deleted': true},
      {'transcript_segments': []},
      {'transcript_segments_compressed': true},
      {'created_at': 'invalid'},
    ]) {
      final opened = await _open(_partial(override: invalid)) as ConversationOpenTranscriptUnavailable;
      expect(opened.preview, isNull);
    }
    final opened = await _open(_partial()) as ConversationOpenTranscriptUnavailable;
    expect(opened.preview!.transcriptSegmentsLoaded, isFalse);
  });

  for (final brightness in [Brightness.light, Brightness.dark]) {
    for (final scene in ['held', 'link', 'large']) {
      final link = scene == 'link';
      testWidgets('$scene ${brightness.name} shows one retry in the real page', (tester) async {
        final detail = await _pump(tester, brightness: brightness, small: scene == 'large', link: link);
        expect(find.text(_message), findsOneWidget);
        expect(find.byType(OmiBackButton), findsOneWidget);
        expect(find.text('Herb beds'), link ? findsNothing : findsWidgets);
        final retry = find.text('Try Again');
        expect(retry, findsOneWidget);
        await Scrollable.ensureVisible(tester.element(retry), alignment: 0.95);
        await settleRenderFrames(tester);
        await captureRenderFrame(tester, 'detail-$scene-${brightness.name}', precache: false);
        await tester.tap(retry);
        await settleRenderFrames(tester, frames: 10);
        expect(find.text(_message), findsNothing);
        expect(detail.conversation.transcriptSegments.single.text, 'Basil needs sunlight.');
        if (!link) expect(find.byType(TranscriptWidget), findsOneWidget);
        await tester.pumpWidget(const SizedBox());
      });
    }
  }

  for (final brightness in [Brightness.light, Brightness.dark]) {
    testWidgets('uncached link shows read-only summary and transcript retry in ${brightness.name}', (tester) async {
      final detail = await _pump(tester, brightness: brightness, link: true, linkResponse: _partial());
      expect(find.text('Herb beds'), findsOneWidget);
      expect(find.byKey(const Key('conversation_when')), findsOneWidget);
      expect(find.textContaining('The herbs will go by the window.', findRichText: true), findsOneWidget);
      expect(find.textContaining('Pick up basil seeds', findRichText: true), findsOneWidget);
      expect(find.byType(EditableText), findsNothing);
      final task = find.byKey(Key('conversation-action-item-toggle-${'Pick up basil seeds'.hashCode}'));
      expect(tester.widget<IconButton>(task).onPressed, isNull);
      await tester.longPress(find.textContaining('Pick up basil seeds', findRichText: true));
      await settleRenderFrames(tester);
      expect(find.text('Show in Transcript'), findsNothing);
      expect(find.byKey(const Key('conversation_share')), findsNothing);
      expect(find.byKey(const Key('conversation_more')), findsNothing);
      expect(find.byType(ConversationBottomBar), findsNothing);
      expect(find.byType(TranscriptWidget), findsNothing);
      expect(find.text(_message), findsNothing);
      final list = tester.element(find.text('Herb beds')).read<ConversationProvider>();
      expect(list.conversations, isEmpty);
      expect(detail.conversationOrNull, isNull);
      await captureRenderFrame(tester, 'detail-link2-summary-${brightness.name}', precache: false);
      await tester.tap(find.byKey(const Key('conversation_tab_transcript')));
      await settleRenderFrames(tester, frames: 10);
      expect(find.text(_message), findsOneWidget);
      expect(find.byType(OmiBackButton), findsOneWidget);
      await captureRenderFrame(tester, 'detail-link2-transcript-${brightness.name}', precache: false);
      await tester.tap(find.text('Try Again'));
      await settleRenderFrames(tester, frames: 10);
      expect(find.text(_message), findsNothing);
      expect(find.byType(TranscriptWidget), findsOneWidget);
      expect(detail.conversation.transcriptSegments.single.text, 'Basil needs sunlight.');
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('no summary yet keeps the title and both tabs', (tester) async {
    await _pump(tester, link: true, linkResponse: _partial(summary: false));
    expect(find.text('Herb beds'), findsOneWidget);
    expect(find.text('No summary yet'), findsOneWidget);
    await tester.tap(find.byKey(const Key('conversation_tab_transcript')));
    await settleRenderFrames(tester, frames: 10);
    expect(find.text(_message), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('retry can recover only the summary without writing it to Home', (tester) async {
    final detail = await _pump(tester, link: true, retryResponse: _partial());
    await tester.tap(find.text('Try Again'));
    await settleRenderFrames(tester, frames: 10);
    expect(find.text('Herb beds'), findsOneWidget);
    expect(detail.conversationOrNull, isNull);
    await tester.pumpWidget(const SizedBox());
  });

  for (final status in [402, 404]) {
    testWidgets('a $status on retry retires the preview', (tester) async {
      await _pump(tester, link: true, linkResponse: _partial(), retryResponse: http.Response('{}', status));
      expect(find.text('Herb beds'), findsOneWidget);
      await tester.tap(find.byKey(const Key('conversation_tab_transcript')));
      await settleRenderFrames(tester, frames: 10);
      await tester.tap(find.text('Try Again'));
      await settleRenderFrames(tester, frames: 10);
      expect(find.text('Herb beds'), findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('a partial result cannot displace cached words or enter refresh results', (tester) async {
    expect(conversationDetailResult(_partial()).item, isNull);
    final detail = await _pump(tester, link: true, cached: true, linkResponse: _partial());
    expect(detail.conversation.transcriptSegments.single.text, 'Basil needs sunlight.');
    expect(find.text(_message), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('summary and tasks remain readable', (tester) async {
    await _pump(tester, tab: ConversationTab.summary);
    expect(find.textContaining('The herbs will go by the window.', findRichText: true), findsWidgets);
    expect(find.textContaining('Pick up basil seeds', findRichText: true), findsWidgets);
    expect(find.text(_message), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('no text editing, speaker assignment, share, ask, copy or export without a transcript', (tester) async {
    final detail = await _pump(tester);
    expect(detail.canReprocess, isFalse);
    final l10n = AppLocalizations.of(tester.element(find.byType(ConversationDetailPage)));
    expect(find.byType(TranscriptWidget), findsNothing);
    expect(tester.widget<ConversationDetailHeader>(find.byType(ConversationDetailHeader)).onSelectPeople, isNull);
    expect(find.byKey(const Key('conversation_share')), findsNothing);
    expect(find.text(l10n.askOmi), findsNothing);
    expect(tester.widget<ConversationBottomBar>(find.byType(ConversationBottomBar)).askOmiBeside, isTrue);
    await tester.tap(find.byKey(const Key('conversation_more')));
    await settleRenderFrames(tester);
    expect(find.text(l10n.copySummary), findsOneWidget);
    expect(find.text(l10n.visibility), findsNothing);
    expect(find.text(l10n.copyTranscript), findsNothing);
    expect(find.text(l10n.exportTranscript), findsNothing);
    expect(find.text(l10n.reprocessShort), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  for (final cached in [false, true]) {
    testWidgets('the side rail ${cached ? 'offers' : 'leaves out'} Ask Omi ${cached ? 'with' : 'without'} a transcript',
        variant: TargetPlatformVariant.only(TargetPlatform.iOS), (tester) async {
      await _pump(tester, rail: true, cached: cached);
      expect(find.byType(OmiSideRail), findsWidgets);
      expect(find.byKey(const Key('conversation_rail_ask_omi')), cached ? findsOneWidget : findsNothing);
      expect(find.byKey(const Key('conversation_share')), cached ? findsOneWidget : findsNothing);
      await tester.pumpWidget(const SizedBox());
    });
  }

  testWidgets('a link keeps the cached transcript and back returns to Home', (tester) async {
    final detail = await _pump(tester, link: true, cached: true);
    expect(find.byType(ConversationDetailPage), findsOneWidget);
    expect(find.text(_message), findsNothing);
    expect(detail.conversation.transcriptSegments.single.text, 'Basil needs sunlight.');
    await tester.tap(find.byType(OmiBackButton));
    await settleRenderFrames(tester, frames: 10);
    expect(find.byKey(const Key('home')), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a link with no copy can go back without retrying', (tester) async {
    await _pump(tester, link: true);
    await tester.tap(find.byType(OmiBackButton));
    await settleRenderFrames(tester, frames: 10);
    expect(find.byKey(const Key('home')), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets('a failed refresh leaves cached lines in view', (tester) async {
    final detail = await _pump(tester, cached: true);
    await detail.refreshConversation(trackLoad: true, read: (_) async => conversationDetailResult(_unreadable));
    await settleRenderFrames(tester);
    expect(detail.transcriptUnavailable, isFalse);
    expect(find.text(_message), findsNothing);
    expect(find.byType(TranscriptWidget), findsOneWidget);
    expect(detail.conversation.transcriptSegments.single.text, 'Basil needs sunlight.');
    await tester.pumpWidget(const SizedBox());
  });
}
