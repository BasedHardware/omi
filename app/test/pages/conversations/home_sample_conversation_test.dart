import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;

import 'package:omi/backend/http/api_presentation.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/conversation_api_contract.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/gen/flags_wire.g.dart' show GeneratedClientFlag;
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/pages/conversations/conversations_page.dart';
import 'package:omi/pages/conversations/home/home_sample_conversation.dart';
import 'package:omi/pages/conversations/widgets/empty_conversations.dart';
import 'package:omi/pages/home/widgets/free_minutes_row.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart' show AuthSessionSnapshot;
import 'package:omi/services/experiments/default_on_flags.dart';
import 'package:omi/utils/analytics/registry/events.g.dart';

import '../../support/typed_conversation_screen.dart';

ServerConversation _real(String id) => ServerConversation(
    id: id,
    createdAt: DateTime.now().subtract(const Duration(hours: 1)),
    structured: Structured('Real $id', 'A real conversation', emoji: '🗣️', category: 'other'));

/// The conversation API double: every request Home or the sample page makes goes through [send].
class _Api {
  int status = 200;
  List<ServerConversation> rows = [];
  Completer<void>? held;
  final requests = <ApiRequest>[];

  Future<http.Response> send(ApiRequest request) async {
    requests.add(request);
    await held?.future;
    if (status != 200) return http.Response('{}', status);
    return http.Response.bytes(utf8.encode(jsonEncode([for (final row in rows) row.toJson()])), 200,
        headers: {'content-type': 'application/json; charset=utf-8'});
  }
}

/// Counts every dart:io HTTP client created while the sample page is open.
class _CountingHttpOverrides extends HttpOverrides {
  int clients = 0;

  @override
  HttpClient createHttpClient(SecurityContext? context) {
    clients++;
    return super.createHttpClient(context);
  }
}

class _Home {
  _Home(this.api, this.provider);
  final _Api api;
  final ConversationProvider provider;
}

final _events = <RegisteredEvent>[];

Future<_Home> _pump(
  WidgetTester tester, {
  String uid = 'owner-a',
  bool initializePreferences = true,
  _Api? api,
  void Function(ConversationProvider provider)? prepare,
}) async {
  tester.view.physicalSize = const Size(390, 844);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  final fake = api ?? _Api();
  final provider =
      composeTypedConversationProvider(ConversationApi(baseUrl: 'http://fixture.invalid/', send: fake.send));
  addTearDown(provider.dispose);
  prepare?.call(provider);
  final screen = await buildTypedConversationScreen(provider, initializePreferences: initializePreferences);
  SharedPreferencesUtil().uid = uid;
  await tester.pumpWidget(screen);
  await tester.pump();
  await tester.pump(const Duration(milliseconds: 300));
  return _Home(fake, provider);
}

Future<void> _load(WidgetTester tester, _Home home) async {
  await home.provider.forceRefreshConversations();
  await tester.pump();
  await tester.pump();
}

Future<void> _unmount(WidgetTester tester) async {
  await tester.pumpWidget(const SizedBox.shrink());
  await tester.pump(const Duration(seconds: 1));
}

final _row = find.byKey(const ValueKey('home_sample_conversation_row'));

void main() {
  setUp(() {
    HomeSampleConversation.resetSession();
    _events.clear();
    HomeSampleConversation.track = _events.add;
  });

  group('HomeSampleConversation.shows', () {
    bool shows({
      bool retired = false,
      bool defaultView = true,
      bool filtered = false,
      bool loadedEmpty = true,
      bool loading = false,
      bool loadFailed = false,
      bool hasListRows = false,
      int conversations = 0,
      bool explainingRecording = false,
    }) =>
        HomeSampleConversation.shows(
          retired: retired,
          defaultView: defaultView,
          filtered: filtered,
          loadedEmpty: loadedEmpty,
          loading: loading,
          loadFailed: loadFailed,
          hasListRows: hasListRows,
          conversations: conversations,
          explainingRecording: explainingRecording,
        );

    test('only for a loaded, empty, unfiltered Home', () {
      expect(shows(), isTrue);
      expect(shows(retired: true), isFalse);
      expect(shows(defaultView: false), isFalse, reason: 'search or selection');
      expect(shows(filtered: true), isFalse);
      expect(shows(loadedEmpty: false), isFalse, reason: 'not read yet, or read with rows');
      expect(shows(loading: true), isFalse);
      expect(shows(loadFailed: true), isFalse);
      expect(shows(hasListRows: true), isFalse, reason: 'a saved recording or a locked row is listed');
      expect(shows(conversations: 1), isFalse);
      expect(shows(explainingRecording: true), isFalse, reason: 'Home is explaining a recording');
    });
  });

  testWidgets('shows once the list has loaded empty, as its own row and never as a conversation', (tester) async {
    final home = await _pump(tester);
    expect(_row, findsNothing, reason: 'not before the list has been read');

    await _load(tester, home);
    expect(home.provider.apiViewState.phase, ApiViewPhase.empty);
    final l10n = AppLocalizations.of(tester.element(find.byType(ConversationsPage)));
    expect(_row, findsOneWidget);
    expect(find.descendant(of: _row, matching: find.text(l10n.homeSampleConversationTitle)), findsOneWidget);
    expect(find.descendant(of: _row, matching: find.text(l10n.homeSampleConversationLabel)), findsOneWidget);
    expect(find.byType(NoConversationsHero), findsNothing);
    // The list is still empty: the typed empty key is on the sample's place, once.
    expect(find.byKey(const ValueKey('omi.conversations.empty')), findsOneWidget);

    // Nothing that asks "has this account recorded" sees it.
    expect(home.provider.conversations, isEmpty);
    expect(home.provider.groupedConversations, isEmpty);
    expect(home.provider.processingConversations, isEmpty);
    expect(FreeMinutesWarning.ownsOmi(home.provider.conversations), isFalse);

    expect(_events.whereType<HomeSampleConversationShown>(), hasLength(1));
    await _unmount(tester);
  });

  testWidgets('not while the first read is in flight', (tester) async {
    final api = _Api()..held = Completer<void>();
    final home = await _pump(tester, api: api);
    unawaited(home.provider.forceRefreshConversations());
    await tester.pump();
    expect(home.provider.isLoadingConversations, isTrue);
    expect(_row, findsNothing);
    api.held!.complete();
    await tester.pump();
    await tester.pump();
    expect(_row, findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('not on a load error', (tester) async {
    final home = await _pump(tester, api: _Api()..status = 503);
    await _load(tester, home);
    expect(home.provider.apiViewState.phase, ApiViewPhase.error);
    expect(_row, findsNothing);
    expect(find.byKey(const ValueKey('omi.conversations.error')), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('not under a filter that is empty', (tester) async {
    final home = await _pump(tester, prepare: (p) => p.showStarredOnly = true);
    await _load(tester, home);
    expect(home.provider.hasActiveHomeFilter, isTrue);
    expect(_row, findsNothing);
    expect(find.byType(EmptyConversationsWidget), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('not with any real conversation, and never again on that account', (tester) async {
    final api = _Api()..rows = [_real('one')];
    final home = await _pump(tester, api: api);
    await _load(tester, home);
    expect(_row, findsNothing);
    expect(find.text('Real one'), findsOneWidget);
    expect(SharedPreferencesUtil().homeSampleConversationRetired('owner-a'), isTrue);
    await _unmount(tester);
  });

  testWidgets('second launch: the sample comes back and is counted again', (tester) async {
    var home = await _pump(tester);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    expect(_events.whereType<HomeSampleConversationShown>(), hasLength(1));
    await _unmount(tester);

    HomeSampleConversation.resetSession();
    home = await _pump(tester, initializePreferences: false);
    expect(_row, findsNothing);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    expect(_events.whereType<HomeSampleConversationShown>(), hasLength(2), reason: 'once per launch');
    await _unmount(tester);
  });

  for (final background in [false, true]) {
    testWidgets(
        'Home ${background ? 'opened in the background asks the flag store nothing' : 'asks the flag store once'}',
        (tester) async {
      var asks = 0;
      DefaultOnFlags.debugConfigure(
        session: () => const AuthSessionSnapshot(ownerUid: 'owner-a', generation: 1),
        isCurrent: (_) => true,
        fetch: () async {
          asks++;
          return const ApiSuccess(<GeneratedClientFlag>[]);
        },
      );
      addTearDown(DefaultOnFlags.debugReset);
      // Inactive, not paused: a paused test binding draws no frame, so Home's callback would not run at all.
      if (background) tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.inactive);
      addTearDown(() => tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed));
      final home = await _pump(tester);
      await _load(tester, home);
      expect(asks, background ? 0 : 1);
      await _unmount(tester);
    });
  }

  testWidgets('not while a later read is in flight', (tester) async {
    final api = _Api();
    final home = await _pump(tester, api: api);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    api.held = Completer<void>();
    unawaited(home.provider.forceRefreshConversations());
    await tester.pump();
    expect(home.provider.isLoadingConversations, isTrue);
    expect(_row, findsNothing);
    api.held!.complete();
    await tester.pump();
    await tester.pump();
    expect(_row, findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('not on the first frame of a new Home, before its own first read', (tester) async {
    // The provider already holds an empty read: a Home built again still waits for its own first read.
    final home = await _pump(tester);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    await _unmount(tester);

    final api = _Api();
    final provider =
        composeTypedConversationProvider(ConversationApi(baseUrl: 'http://fixture.invalid/', send: api.send));
    addTearDown(provider.dispose);
    await provider.forceRefreshConversations();
    expect(provider.apiViewState.phase, ApiViewPhase.empty);
    api.held = Completer<void>();
    await tester.pumpWidget(
        await buildTypedConversationScreen(provider, initializePreferences: false, requestInitialLoad: true));
    expect(_row, findsNothing, reason: 'bootstrapping');
    await tester.pump();
    expect(_row, findsNothing, reason: 'the first read is in flight');
    api.held!.complete();
    await tester.pump();
    await tester.pump();
    expect(_row, findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('Shown goes out once per account per launch, however often Home rebuilds or hides it', (tester) async {
    final api = _Api();
    final home = await _pump(tester, api: api);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    for (var i = 0; i < 3; i++) {
      await tester.pump(const Duration(minutes: 1));
      api.held = Completer<void>();
      unawaited(home.provider.forceRefreshConversations());
      await tester.pump();
      expect(_row, findsNothing);
      api.held!.complete();
      await tester.pump();
      await tester.pump();
      expect(_row, findsOneWidget);
    }
    expect(_events.whereType<HomeSampleConversationShown>(), hasLength(1));
    await _unmount(tester);
  });

  testWidgets('goes for good when a real conversation arrives', (tester) async {
    final api = _Api();
    final home = await _pump(tester, api: api);
    await _load(tester, home);
    expect(_row, findsOneWidget);

    api.rows = [_real('first')];
    await _load(tester, home);
    expect(_row, findsNothing);
    expect(find.text('Real first'), findsOneWidget);

    // The owner deletes it: Home is empty again, and the sample stays gone.
    api.rows = [];
    await _load(tester, home);
    expect(home.provider.conversations, isEmpty);
    expect(_row, findsNothing);
    expect(find.byType(NoConversationsHero), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('a swipe dismisses it for this account on this device only', (tester) async {
    var home = await _pump(tester, uid: 'owner-a');
    await _load(tester, home);
    expect(_row, findsOneWidget);
    await tester.drag(_row, const Offset(-500, 0));
    await tester.pumpAndSettle();
    expect(_row, findsNothing);
    expect(_events.whereType<HomeSampleConversationDismissed>(), hasLength(1));
    expect(SharedPreferencesUtil().homeSampleConversationRetired('owner-a'), isTrue);
    expect(find.byType(NoConversationsHero), findsOneWidget);
    await _unmount(tester);

    // The same account, Home built again: still gone.
    home = await _pump(tester, uid: 'owner-a', initializePreferences: false);
    await _load(tester, home);
    expect(_row, findsNothing);
    await _unmount(tester);

    // Another account on the same device still gets it.
    home = await _pump(tester, uid: 'owner-b', initializePreferences: false);
    await _load(tester, home);
    expect(SharedPreferencesUtil().homeSampleConversationRetired('owner-b'), isFalse);
    expect(_row, findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('opens a read-only page; nothing on it makes a request', (tester) async {
    final home = await _pump(tester);
    await _load(tester, home);
    final requestsBefore = home.api.requests.length;
    final overrides = _CountingHttpOverrides();

    await HttpOverrides.runZoned(() async {
      await tester.tap(_row);
      await tester.pumpAndSettle();
      expect(find.byType(SampleConversationPage), findsOneWidget);
      expect(_events.whereType<HomeSampleConversationOpened>(), hasLength(1));
      final l10n = AppLocalizations.of(tester.element(find.byType(SampleConversationPage)));
      expect(find.text(l10n.homeSampleConversationTitle), findsOneWidget);
      expect(find.text(l10n.homeSampleConversationSummary), findsOneWidget);
      expect(find.text(l10n.homeSampleConversationTask), findsOneWidget);
      // No share, reprocess, merge, delete or Ask Omi: the page has no menu, no bottom bar.
      expect(find.byIcon(Icons.more_horiz), findsNothing);
      expect(find.byIcon(Icons.ios_share), findsNothing);
      expect(find.text(l10n.askOmi), findsNothing);

      // The task's check is the page's own state.
      final toggle = find.byKey(const ValueKey('sample_conversation_task_toggle'));
      await tester.tap(toggle);
      await tester.pump();
      expect(find.byIcon(Icons.check_circle), findsOneWidget);
      await tester.tap(toggle);
      await tester.pump();
      expect(find.byIcon(Icons.radio_button_unchecked), findsOneWidget);
      // Long-pressing the task offers nothing.
      await tester.longPress(find.text(l10n.homeSampleConversationTask));
      await tester.pumpAndSettle();
      expect(find.text(l10n.addToTasks), findsNothing);

      await tester.tap(find.byKey(const Key('conversation_tab_transcript')));
      await tester.pumpAndSettle();
      expect(find.text(l10n.homeSampleConversationLine1), findsOneWidget);
      expect(find.text(l10n.homeSampleConversationLine2), findsOneWidget);
      expect(find.text(l10n.homeSampleConversationLine3), findsOneWidget);

      tester.state<NavigatorState>(find.byType(Navigator).first).pop();
      await tester.pumpAndSettle();
    }, createHttpClient: overrides.createHttpClient);

    expect(home.api.requests.length, requestsBefore, reason: 'the sample asks the server nothing');
    expect(overrides.clients, 0);
    expect(home.provider.conversations, isEmpty);
    expect(_row, findsOneWidget, reason: 'opening it does not dismiss it');
    await _unmount(tester);
  });
}
