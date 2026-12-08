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
import 'package:omi/services/experiments/home_sample_conversation_gate.dart';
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

typedef _Reply = ApiResult<List<GeneratedClientFlag>>;

_Reply _rule(bool on) => ApiSuccess([GeneratedClientFlag(key: HomeSampleConversationGate.enabledFlag, enabled: on)]);
const _Reply _noRule = ApiSuccess(<GeneratedClientFlag>[GeneratedClientFlag(key: 'other-flag', enabled: true)]);
const _Reply _failed = ApiFailure(ApiProblem(ApiProblemKind.transport));

/// The signed-in session and the flag store, as the gate sees them. Each ask is answered with
/// [reply] at once; a null [reply] leaves it waiting in [asks].
class _Flags {
  AuthSessionSnapshot? session = const AuthSessionSnapshot(ownerUid: 'owner-a', generation: 1);
  DateTime now = DateTime(2026, 12, 8, 9);
  _Reply? reply = _rule(true);
  final asks = <({AuthSessionSnapshot? session, Completer<_Reply> answer})>[];
  final changes = StreamController<int>.broadcast(sync: true);

  void install() => HomeSampleConversationGate.debugConfigure(
        session: () => session,
        isCurrent: (s) => session != null && session!.ownerUid == s.ownerUid && session!.generation == s.generation,
        fetch: () {
          final answer = Completer<_Reply>();
          asks.add((session: session, answer: answer));
          if (reply case final r?) answer.complete(r);
          return answer.future;
        },
        sessionChanges: () => changes.stream,
        now: () => now,
      );

  /// A new sign-in: [uid] gets a new session generation.
  void signIn(String uid) {
    final generation = (session?.generation ?? 0) + 1;
    session = AuthSessionSnapshot(ownerUid: uid, generation: generation);
    changes.add(generation);
  }

  /// A new app process: nothing asked yet, a new session for the same account.
  void relaunch() {
    final uid = session!.ownerUid;
    asks.clear();
    install();
    session = AuthSessionSnapshot(ownerUid: uid, generation: session!.generation + 1);
  }
}

late _Flags _flags;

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
  if (_flags.session?.ownerUid != uid) _flags.signIn(uid);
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
    _flags = _Flags()..install();
    _events.clear();
    HomeSampleConversation.track = _events.add;
  });
  tearDown(HomeSampleConversationGate.debugReset);

  group('HomeSampleConversation.shows', () {
    bool shows({
      bool flagOn = true,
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
          flagOn: flagOn,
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

    test('only for a loaded, empty, unfiltered Home with the flag on', () {
      expect(shows(), isTrue);
      expect(shows(flagOn: false), isFalse);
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

  for (final (name, reply) in [
    ('off', _rule(false)),
    ('missing', _noRule),
    ('request failed', _failed),
    ('not answered yet', null),
  ]) {
    testWidgets('not with the flag $name: today\'s empty Home', (tester) async {
      _flags.reply = reply;
      final home = await _pump(tester);
      await _load(tester, home);
      expect(_flags.asks, hasLength(1));
      expect(_row, findsNothing);
      expect(find.byType(NoConversationsHero), findsOneWidget, reason: 'the empty state is unchanged');
      expect(_events, isEmpty);
      await _unmount(tester);
    });
  }

  testWidgets('signed out or anonymous: no request, no sample', (tester) async {
    final home = await _pump(tester);
    _flags.session = null;
    await _load(tester, home);
    expect(_flags.asks, isEmpty);
    expect(_row, findsNothing);
    await _unmount(tester);
  });

  testWidgets('asks only once the list has landed empty, and only while Home could show the sample', (tester) async {
    final home = await _pump(tester);
    expect(_flags.asks, isEmpty, reason: 'nothing read yet: no request');
    await _load(tester, home);
    expect(_flags.asks, hasLength(1));

    // An account with a conversation never asks.
    await _unmount(tester);
    HomeSampleConversationGate.debugReset();
    _flags = _Flags()..install();
    final full = await _pump(tester, uid: 'owner-c', api: _Api()..rows = [_real('one')]);
    await _load(tester, full);
    await tester.pump(const Duration(minutes: 20));
    expect(_flags.asks, isEmpty);
    await _unmount(tester);
  });

  testWidgets('cold start: an answer that lands after the empty list brings the sample in, no pull', (tester) async {
    _flags.reply = null;
    final home = await _pump(tester);
    await _load(tester, home);
    expect(_flags.asks, hasLength(1));
    expect(_row, findsNothing, reason: 'answer pending: today\'s Home');
    expect(find.byType(NoConversationsHero), findsOneWidget);
    _flags.asks.single.answer.complete(_rule(true));
    await tester.pump();
    await tester.pump();
    expect(_row, findsOneWidget);
    expect(find.byType(NoConversationsHero), findsNothing);
    await _unmount(tester);
  });

  testWidgets('cold start: first answer off or missing, a later one on: the sample shows without a pull',
      (tester) async {
    _flags.reply = _noRule;
    final home = await _pump(tester);
    await _load(tester, home);
    expect(_row, findsNothing);

    // Inside 15 minutes Home's minute rebuilds ask nothing.
    _flags.reply = _rule(true);
    _flags.now = _flags.now.add(const Duration(minutes: 14));
    await tester.pump(const Duration(minutes: 1));
    await tester.pump();
    expect(_flags.asks, hasLength(1));
    expect(_row, findsNothing);

    // After 15 minutes the next rebuild asks again, and the answer is on.
    _flags.now = _flags.now.add(const Duration(minutes: 1));
    await tester.pump(const Duration(minutes: 1));
    await tester.pump();
    expect(_flags.asks, hasLength(2));
    expect(_row, findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('rollback: a rule turned off removes the row at the next ask, within 15 minutes', (tester) async {
    final home = await _pump(tester);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    _flags.reply = _rule(false);
    _flags.now = _flags.now.add(HomeSampleConversationGate.refreshEvery);
    await tester.pump(const Duration(minutes: 1));
    await tester.pump();
    expect(_flags.asks, hasLength(2));
    expect(_row, findsNothing);
    expect(find.byType(NoConversationsHero), findsOneWidget);
    await _unmount(tester);
  });

  testWidgets('second launch: the new session asks again and the sample comes back without a pull', (tester) async {
    var home = await _pump(tester);
    await _load(tester, home);
    expect(_row, findsOneWidget);
    expect(_events.whereType<HomeSampleConversationShown>(), hasLength(1));
    await _unmount(tester);

    // Next launch: a new process and session; the first answer is still on its way.
    HomeSampleConversation.resetSession();
    _flags
      ..relaunch()
      ..reply = null;
    home = await _pump(tester, initializePreferences: false);
    expect(_row, findsNothing);
    expect(_flags.asks, isEmpty);
    await _load(tester, home);
    expect(_flags.asks, hasLength(1));
    expect(_flags.asks.single.session?.generation, 2);
    expect(_row, findsNothing, reason: 'the last launch\'s answer is not this one\'s');
    _flags.asks.single.answer.complete(_rule(true));
    await tester.pump();
    await tester.pump();
    expect(_row, findsOneWidget);
    expect(_events.whereType<HomeSampleConversationShown>(), hasLength(2), reason: 'once per launch');
    await _unmount(tester);
  });

  testWidgets('an answer for another session or account is dropped', (tester) async {
    _flags.reply = null;
    final home = await _pump(tester);
    await _load(tester, home);
    expect(_flags.asks, hasLength(1));
    // owner-a signs out and owner-b signs in while the request is out.
    _flags.signIn('owner-b');
    SharedPreferencesUtil().uid = 'owner-b';
    _flags.asks.single.answer.complete(_rule(true));
    await tester.pump();
    await tester.pump();
    expect(HomeSampleConversationGate.enabled, isFalse);
    expect(_row, findsNothing);
    await _unmount(tester);
  });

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
    // The gate already answered on for this session, and the provider already holds an empty read:
    // a Home built again still waits for its own first read.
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
