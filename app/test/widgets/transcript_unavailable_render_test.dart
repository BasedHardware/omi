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

ServerConversation _row({bool cached = false}) => ServerConversation.fromJson({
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
    });

Future<ConversationOpen> _open(http.Response response) async => conversationOpenFrom(
    await ConversationApi(baseUrl: 'https://api.test/', send: (_) async => response).byId('planning'));

Future<ConversationDetailProvider> _pump(WidgetTester tester,
    {Brightness brightness = Brightness.dark,
    bool small = false,
    bool link = false,
    bool cached = false,
    ConversationTab tab = ConversationTab.transcript}) async {
  final initial = _row(cached: cached);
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
  if (small) {
    tester.platformDispatcher.textScaleFactorTestValue = 2;
    addTearDown(tester.platformDispatcher.clearTextScaleFactorTestValue);
  }
  await pumpRenderApp(
    tester,
    link ? const Scaffold(key: Key('home')) : ConversationDetailPage(conversation: initial, initialTab: tab),
    brightness: brightness,
    viewport: small ? const Size(320, 568) : defaultRenderViewport,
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
          if (!first) return ConversationOpenFound(_row(cached: true));
          first = false;
          return _open(_unreadable);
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
