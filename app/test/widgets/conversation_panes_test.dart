import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:provider/provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/chat/chat_route.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/folder_provider.dart';
import 'package:omi/providers/integration_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/ui/ui.dart';
import 'package:omi/utils/other/temp.dart';
import 'package:omi/utils/platform/platform_manager.dart';

// The real conversation rows and pages in two panes. There is one detail provider for all of them.

ServerConversation _conversation(String id, String title) => ServerConversation(
      id: id,
      createdAt: DateTime(2026, 12, 20, 10),
      structured: Structured(title, 'Summary of $title.'),
      status: ConversationStatus.completed,
    );

class _App {
  final alpha = _conversation('alpha', 'Alpha plan');
  final beta = _conversation('beta', 'Beta review');
  final panes = OmiPanesController();
  final navigator = GlobalKey<NavigatorState>();
  late final ConversationProvider conversations;
  late final ConversationDetailProvider detail;

  Future<void> pump(WidgetTester tester, {Size size = const Size(890, 626)}) async {
    tester.view.devicePixelRatio = 1;
    tester.view.physicalSize = size;
    addTearDown(tester.view.reset);
    ServerConversation byId(String id) => [alpha, beta].firstWhere((c) => c.id == id);
    conversations = ConversationProvider(isSignedIn: () => false)
      ..conversations = [alpha, beta]
      ..groupConversationsByDate()
      ..conversationDetailsFetcherOverride = (id) async => byId(id);
    final apps = AppProvider();
    detail = ConversationDetailProvider(
      fetchConversation: (id) async => byId(id),
      fetchEnabledSummaryApps: () async => [],
      fetchSuggestedSummaryApps: (_) async => [],
    )..setProviders(apps, conversations);
    addTearDown(() {
      detail.dispose();
      conversations.dispose();
      apps.dispose();
    });
    await tester.pumpWidget(MultiProvider(
      providers: [
        ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
        ChangeNotifierProvider<ConversationDetailProvider>.value(value: detail),
        ChangeNotifierProvider<AppProvider>.value(value: apps),
        ChangeNotifierProvider(create: (_) => FolderProvider(foldersFetcher: () async => [])),
        ChangeNotifierProvider(create: (_) => ConnectivityProvider()),
        ChangeNotifierProvider(create: (_) => PeopleProvider(loadPeople: () async => null)),
        ChangeNotifierProvider(
          create: (_) => IntegrationProvider(
            fetchStatus: (_) async => null,
            saveStatus: (_, __) async => false,
            deleteStatus: (_) async => false,
            persistPref: (_, __) async {},
          ),
        ),
      ],
      child: MaterialApp(
        navigatorKey: navigator,
        navigatorObservers: [panes],
        theme: buildOmiTheme(),
        localizationsDelegates: AppLocalizations.localizationsDelegates,
        supportedLocales: AppLocalizations.supportedLocales,
        builder: (_, child) => OmiPanes(controller: panes, child: child!),
        onGenerateRoute: (_) => omiPageRoute<void>(
          builder: (_) => OmiPaneHost(
            primary: Scaffold(
              body: ListView(children: [
                for (final (index, conversation) in [alpha, beta].indexed)
                  ConversationListItem(
                    key: ValueKey('row-${conversation.id}'),
                    conversation: conversation,
                    date: DateTime(2026, 12, 20),
                    conversationIdx: index,
                  ),
              ]),
            ),
            companion: (_) => const Scaffold(body: Text('Ask Omi at rest')),
          ),
        ),
      ),
    ));
    await settle(tester);
  }

  /// The pages keep timers and quiet animations running, so `pumpAndSettle` would not return.
  Future<void> settle(WidgetTester tester) async {
    for (var i = 0; i < 20; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> tapRow(WidgetTester tester, String id) async {
    await tester.tap(find.byKey(ValueKey('row-$id')));
    await settle(tester);
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 5));
  }
}

/// Which conversation pages are on screen, by the conversation they were opened for.
List<String> _pages(WidgetTester tester) => [
      for (final element in find.byType(ConversationDetailPage).evaluate())
        if (OmiPanes.isVisible(element)) (element.widget as ConversationDetailPage).conversation.id,
    ];

Finder _inPane(String text, {required bool leading}) => find.byElementPredicate((element) {
      if (element.widget is! RichText) return false;
      final box = element.renderObject;
      if (!(element.widget as RichText).text.toPlainText().contains(text)) return false;
      if (box is! RenderBox || !box.attached) return false;
      return (box.localToGlobal(Offset.zero).dx < 445) == leading;
    });

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  testWidgets('a row opens beside the list, is marked, and the next row takes its place', (tester) async {
    final app = _App();
    await app.pump(tester);
    expect(_pages(tester), isEmpty, reason: 'no conversation opens on its own');
    expect(find.text('Ask Omi at rest'), findsOneWidget);

    bool marked(String id) => tester
        .widgetList<Semantics>(find.descendant(of: find.byKey(ValueKey('row-$id')), matching: find.byType(Semantics)))
        .any((s) => s.properties.selected ?? false);

    await app.tapRow(tester, 'alpha');
    expect(_pages(tester), ['alpha']);
    expect([marked('alpha'), marked('beta')], [true, false]);
    expect(app.detail.conversationOrNull?.id, 'alpha');

    await app.tapRow(tester, 'beta');
    expect(_pages(tester), ['beta']);
    expect([marked('alpha'), marked('beta')], [false, true]);
    expect(app.detail.conversationOrNull?.id, 'beta');
    expect(_inPane('Beta review', leading: false), findsWidgets);
    expect(tester.takeException(), isNull);
    await app.close(tester);
  });

  testWidgets('docked, the page keeps its header and title below the status area', (tester) async {
    tester.view.padding = const FakeViewPadding(top: 82, bottom: 20);
    tester.view.viewPadding = const FakeViewPadding(top: 82, bottom: 20);
    final app = _App();
    await app.pump(tester);
    await app.tapRow(tester, 'alpha');
    final page = find.byType(ConversationDetailPage);
    expect(MediaQuery.paddingOf(tester.element(page)).top, 82);
    expect(tester.getRect(find.descendant(of: page, matching: find.byType(OmiBackButton)).first).top,
        greaterThanOrEqualTo(82));
    final titles = _inPane('Alpha plan', leading: false);
    expect(titles, findsWidgets);
    for (final title in titles.evaluate()) {
      final box = title.renderObject! as RenderBox;
      expect(box.localToGlobal(Offset.zero).dy, greaterThanOrEqualTo(82));
    }
    expect(tester.takeException(), isNull);
    await app.close(tester);
  });

  testWidgets('a page closed under another conversation does not give its row that one\'s title', (tester) async {
    final app = _App();
    await app.pump(tester);
    await app.tapRow(tester, 'alpha');
    routeToPage(tester.element(find.byType(ConversationDetailPage)), ConversationDetailPage(conversation: app.beta));
    await app.settle(tester);
    expect(app.detail.conversationOrNull?.id, 'beta');
    // Alpha's row resumes while the provider still holds Beta.
    app.navigator.currentState!.popUntil((route) => route.isFirst);
    await app.settle(tester);
    expect(app.alpha.structured.title, 'Alpha plan');
    expect(app.conversations.conversations.map((c) => c.structured.title), ['Alpha plan', 'Beta review']);
    await app.close(tester);
  });

  testWidgets('a title changed on the page still reaches the row it was opened from', (tester) async {
    final app = _App();
    await app.pump(tester, size: const Size(466, 678));
    await app.tapRow(tester, 'alpha');
    app.conversations.groupedConversations[conversationLocalDayKey(app.alpha.createdAt)] = [
      _conversation('alpha', 'Alpha plan, renamed'),
      app.beta,
    ];
    app.navigator.currentState!.pop();
    await app.settle(tester);
    expect(app.conversations.conversations.firstWhere((c) => c.id == 'alpha').structured.title, 'Alpha plan, renamed');
    await app.close(tester);
  });

  for (final size in const [Size(890, 626), Size(466, 678)]) {
    testWidgets('back from a cited conversation, the first page shows its own again at $size', (tester) async {
      final app = _App();
      await app.pump(tester, size: size);
      await app.tapRow(tester, 'alpha');
      late BuildContext chat;
      app.navigator.currentState!.push(ChatSheetRoute<void>(
        builder: (_) => Scaffold(body: Builder(builder: (context) {
          chat = context;
          return const Text('Chat');
        })),
      ));
      await app.settle(tester);
      routeToPage(chat, ConversationDetailPage(conversation: app.beta));
      await app.settle(tester);
      expect(_pages(tester), ['beta']);
      expect(app.detail.conversationOrNull?.id, 'beta');

      app.navigator.currentState!.pop();
      await app.settle(tester);
      if (size.width > 680) {
        expect(_pages(tester), ['alpha'], reason: 'beside the chat it was asked from');
        expect(app.detail.conversationOrNull?.id, 'alpha');
        expect(_inPane('Alpha plan', leading: true), findsWidgets);
        expect(_inPane('Beta review', leading: true), findsNothing);
      }
      app.navigator.currentState!.pop();
      await app.settle(tester);
      expect(_pages(tester), ['alpha']);
      expect(app.detail.conversationOrNull?.id, 'alpha');
      expect(tester.takeException(), isNull);
      await app.close(tester);
    });
  }
}
