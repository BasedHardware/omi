/// Every conversation action records one `Conversation Action` event with only its action and the
/// surface it came from (David, 2026-09-24: learn which actions earn their place).
library;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/conversation_action_analytics.dart';
import 'package:omi/pages/conversations/conversation_actions.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/services/experiments/experimental_design.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';

import '../helpers/conversation_analytics_adapter.dart';

ServerConversation _conversation(String id) => ServerConversation(
      id: id,
      createdAt: DateTime(2026, 9, 20, 10),
      structured: Structured('Design review', 'Overview', emoji: '🧠'),
      status: ConversationStatus.completed,
    );

void main() {
  late ConversationAnalyticsAdapter adapter;

  setUp(() async {
    AnalyticsManager.resetForTesting();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    adapter = ConversationAnalyticsAdapter();
    AnalyticsManager.configure(adapter);
    await AnalyticsManager.init();
  });
  tearDown(AnalyticsManager.resetForTesting);

  Future<List<Map<String, Object>>> actions() async {
    await AnalyticsManager.flushPending(force: true);
    // The manager adds its own provenance to every event (app_*, plus the
    // churn-instrumentation platform/trigger classification); the event itself
    // carries only these.
    return adapter.events
        .where((e) => e.$1 == 'Conversation Action')
        .map((e) => Map<String, Object>.fromEntries(
              e.$2.entries.where((p) => !p.key.startsWith('app_') && p.key != 'platform' && p.key != 'trigger'),
            ))
        .toList();
  }

  test('the event carries only the action and the surface, for every action and surface', () async {
    const surfaces = ConversationActionSurface.values;
    for (final (i, action) in ConversationActionAction.values.indexed) {
      trackConversationAction(action, surfaces[i % surfaces.length]);
    }
    final events = await actions();
    expect(events, hasLength(ConversationActionAction.values.length));
    expect(events.map((e) => e['surface']).toSet(), surfaces.map((s) => s.wireName).toSet());
    for (final properties in events) {
      expect(properties.keys.toSet(), {'action', 'surface'});
    }
    expect(events.first, {'action': 'ask_omi', 'surface': 'top_bar'});
  });

  test('Ask opened carries only the state the conversation was in', () async {
    ServerConversation of(ConversationStatus status, [ConversationTileState? tile]) => ServerConversation(
          id: 'c',
          createdAt: DateTime(2026, 9, 20, 10),
          structured: Structured('Design review', 'Overview', emoji: '🧠'),
          status: status,
          v3: tile == null ? null : ConversationV3Fields(kind: 'conversation', tileState: tile),
        );
    const live = ConversationAskOpenedConversationState.live;
    const finishing = ConversationAskOpenedConversationState.finishing;
    const finished = ConversationAskOpenedConversationState.finished;
    // On a v3 account the tile state decides.
    expect(conversationAskState(of(ConversationStatus.in_progress, ConversationTileState.live), v3: true), live);
    expect(conversationAskState(of(ConversationStatus.completed, ConversationTileState.transcribing), v3: true),
        finishing);
    expect(conversationAskState(of(ConversationStatus.completed, ConversationTileState.writing), v3: true), finishing);
    expect(conversationAskState(of(ConversationStatus.completed, ConversationTileState.done), v3: true), finished);
    expect(conversationAskState(of(ConversationStatus.completed, ConversationTileState.failed), v3: true), finished);
    // Off v3 a stale tile state is ignored and the conversation's own status decides.
    expect(conversationAskState(of(ConversationStatus.completed, ConversationTileState.live), v3: false), finished);
    expect(conversationAskState(of(ConversationStatus.in_progress), v3: false), live);
    expect(conversationAskState(of(ConversationStatus.processing), v3: true), finishing);
    expect(conversationAskState(of(ConversationStatus.completed), v3: true), finished);

    trackConversationAskOpened(live);
    await AnalyticsManager.flushPending(force: true);
    final sent = adapter.events.where((e) => e.$1 == 'Conversation Ask Opened').toList();
    expect(sent, hasLength(1));
    expect(
      Map.fromEntries(
          sent.single.$2.entries.where((p) => !p.key.startsWith('app_') && p.key != 'platform' && p.key != 'trigger')),
      {'conversation_state': 'live'},
    );
  });

  group('conversation page', () {
    late ConversationProvider conversations;
    late AppProvider apps;
    late ConversationDetailProvider detail;
    late FolderProvider folders;
    late ServerConversation item;

    setUp(() {
      conversations = ConversationProvider(isSignedIn: () => false);
      apps = AppProvider();
      detail = ConversationDetailProvider();
      folders = FolderProvider(foldersFetcher: () async => []);
      item = _conversation('detail-1');
      conversations.conversations = [item];
      conversations.conversationDetailsFetcherOverride = (id) async => item;
      detail.setProviders(apps, conversations);
      detail.setCachedConversation(item);
    });

    Future<void> pumpPage(WidgetTester tester) async {
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
          ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
          ChangeNotifierProvider<AppProvider>.value(value: apps),
          ChangeNotifierProvider<FolderProvider>.value(value: folders),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: ConversationDetailPage(conversation: item),
        ),
      ));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 300));
    }

    testWidgets('Star, Share and the overflow each record their surface', (tester) async {
      await pumpPage(tester);

      await tester.tap(find.byKey(const Key('conversation_star')));
      await tester.pump();
      await tester.tap(find.byKey(const Key('conversation_share')));
      await tester.pump();
      // Share asks before making a private conversation public; leave it private.
      await tester.tap(find.text('Cancel'));
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const Key('conversation_more')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Rename'));
      await tester.pumpAndSettle();

      final events = await tester.runAsync(actions);
      expect(events, [
        {'action': 'star', 'surface': 'top_bar'},
        {'action': 'share', 'surface': 'top_bar'},
        {'action': 'rename', 'surface': 'overflow'},
      ]);
      await tester.pumpWidget(const SizedBox());
    });
    testWidgets('experimental design, iPhone: the overflow opens the hold menu\'s card under the button',
        (tester) async {
      ExperimentalDesign.debugOverride = true;
      addTearDown(() => ExperimentalDesign.debugOverride = null);
      debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
      await pumpPage(tester);

      final more = find.byKey(const Key('conversation_more'));
      await tester.tap(more);
      await tester.pumpAndSettle();
      final card = find.byKey(const Key('glass_button_menu'));
      expect(card, findsOneWidget);
      // Under the button, ending on its right edge; Delete is listed last.
      expect(tester.getTopLeft(card).dy, greaterThan(tester.getBottomLeft(more).dy));
      expect(tester.getTopRight(card).dx, tester.getTopRight(more).dx);
      expect(find.descendant(of: card, matching: find.text('Delete')), findsOneWidget);

      // A tap elsewhere closes it and does nothing.
      await tester.tapAt(const Offset(5, 400));
      await tester.pumpAndSettle();
      expect(card, findsNothing);

      await tester.tap(more);
      await tester.pumpAndSettle();
      await tester.tap(find.descendant(of: card, matching: find.text('Rename')));
      await tester.pumpAndSettle();
      expect(card, findsNothing);
      final events = await tester.runAsync(actions);
      expect(events, [
        {'action': 'rename', 'surface': 'overflow'},
      ]);
      debugDefaultTargetPlatformOverride = null;
      await tester.pumpWidget(const SizedBox());
    });
  });

  group('conversation row', () {
    late ConversationProvider provider;

    setUp(() {
      provider = ConversationProvider(
        conversationListFetcher: () async => (items: <ServerConversation>[], ok: true),
        isSignedIn: () => true,
      );
    });
    tearDown(() => provider.dispose());

    Future<void> pumpRow(WidgetTester tester, ServerConversation conversation) async {
      provider.conversations = [conversation];
      await tester.pumpWidget(MultiProvider(
        providers: [
          ChangeNotifierProvider<ConversationProvider>.value(value: provider),
          ChangeNotifierProvider<ConnectivityProvider>(create: (_) => ConnectivityProvider()),
        ],
        child: MaterialApp(
          localizationsDelegates: AppLocalizations.localizationsDelegates,
          supportedLocales: AppLocalizations.supportedLocales,
          home: Scaffold(
            body: ConversationListItem(conversation: conversation, date: DateTime(2026, 9, 20), conversationIdx: 0),
          ),
        ),
      ));
    }

    testWidgets('a long-press menu choice records row_long_press', (tester) async {
      await pumpRow(tester, _conversation('a'));
      await tester.longPress(find.byType(ConversationListItem));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const ValueKey('conversation_action_select')));
      await tester.pumpAndSettle();
      expect(await tester.runAsync(actions), [
        {'action': 'select', 'surface': 'row_long_press'},
      ]);
    });

    for (final confirmed in [false, true]) {
      testWidgets('the selection toolbar records one confirmation only on Delete: $confirmed', (tester) async {
        await pumpRow(tester, _conversation('a'));
        provider.conversations.add(_conversation('b'));
        provider.selectedConversationIds.addAll(['a', 'b']);
        final result = confirmAndDeleteSelectedConversations(tester.element(find.byType(ConversationListItem)));
        await tester.pumpAndSettle();
        expect(await tester.runAsync(adapter.deleteConfirmations), isEmpty);
        await tester.tap(find.text(confirmed ? 'Delete' : 'Cancel'));
        await tester.pumpAndSettle();
        if (confirmed) {
          await tester.tap(find.text('Undo'));
          await tester.pumpAndSettle();
        }
        await result;
        expect(
            await tester.runAsync(adapter.deleteConfirmations),
            confirmed
                ? [
                    {'surface': 'selection_toolbar', 'count': 2}
                  ]
                : isEmpty);
      });
    }

    testWidgets('a swipe to delete records row_swipe', (tester) async {
      await pumpRow(tester, _conversation('b'));
      await tester.fling(find.byKey(const ValueKey('conversation_card')), const Offset(-600, 0), 2000);
      await tester.pumpAndSettle();
      // The confirm is a menu from the row's delete button; a tap outside it cancels.
      expect(find.text('Delete Conversation'), findsOneWidget);
      await tester.tapAt(const Offset(10, 400));
      await tester.pumpAndSettle();
      expect(await tester.runAsync(actions), [
        {'action': 'delete', 'surface': 'row_swipe'},
      ]);
    });
  });
}
