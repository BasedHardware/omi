// The states a main screen can be in besides its happy one: empty, loading, offline, failed, one item,
// thousands of items, very long text, each plan, and each pendant condition. Everything is invented.
import 'dart:async';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:provider/provider.dart';
import 'package:provider/single_child_widget.dart';

import 'package:omi/backend/http/action_items_api_contract.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/http/api/search.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/conversation_api_contract.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/daily_summary.dart';
import 'package:omi/backend/schema/schema.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/pages/action_items/action_items_page.dart';
import 'package:omi/pages/chat/page.dart';
import 'package:omi/pages/conversation_detail/conversation_detail_provider.dart';
import 'package:omi/pages/conversation_detail/page.dart';
import 'package:omi/pages/episodes/live_episode_page.dart';
import 'package:omi/pages/home/device.dart';
import 'package:omi/pages/memories/page.dart';
import 'package:omi/pages/search/global_search.dart';
import 'package:omi/pages/settings/profile.dart';
import 'package:omi/pages/settings/usage_page.dart';
import 'package:omi/providers/action_items_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/connectivity_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/device_provider.dart';
import 'package:omi/providers/home_provider.dart';
import 'package:omi/providers/memories_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/widgets/conversation_bottom_bar.dart' show ConversationTab;

import '../demo_billing.dart';
import '../fakes.dart';
import '../harness.dart';
import '../home_shell.dart';
import 'capture.dart' show AuditCaptureProvider, AuditLive;
import 'search.dart' show AuditSearchSource;

const _longLine = 'Go through the quarterly plan with everyone who missed the first review, write down what each team '
    'still needs, and send one combined list before the end of the week so that nobody has to ask twice';
const _longWord = 'https://example.invalid/a/really/long/address/without/any/spaces/'
    'abcdefghijklmnopqrstuvwxyzabcdefghijklmnopqrstuvwxyz';

class _Offline extends ChangeNotifier implements ConnectivityProvider {
  @override
  bool get isConnected => false;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

SingleChildWidget _offline() => ChangeNotifierProvider<ConnectivityProvider>.value(value: _Offline());

/// A connected pendant for the device page. Its paired copy has no id, so the page does not ask the
/// BLE link for the lights and microphone levels: there is no link here.
class _LinkedDevice extends AuditDeviceProvider {
  _LinkedDevice({super.battery = 72, super.charging, String name = 'Omi'})
      : super(connected: true, device: _pendant(name));
  @override
  BtDevice? get pairedDevice => BtDevice(id: '', name: device!.name, type: DeviceType.omi, rssi: -40);
}

/// A paired pendant this phone cannot reach.
class _AwayDevice extends AuditDeviceProvider {
  _AwayDevice({this.connecting = false}) : super(device: _pendant('Omi'));
  final bool connecting;
  @override
  bool get isConnecting => connecting;
}

BtDevice _pendant(String name) => BtDevice(id: 'pendant-1', name: name, type: DeviceType.omi, rssi: -40);

Future<T> _never<T>() => Completer<T>().future;

// ---- Home ----

Future<void> _home(
  AuditRun a,
  ConversationProvider conversations, {
  DeviceProvider? device,
  bool load = false,
  UserSubscriptionResponse? plan,
  List<SingleChildWidget> more = const [],
  required String action,
}) async {
  await a.pump(
    HomeRenderShell(requestInitialLoad: load),
    scaffold: false,
    providers: [
      ChangeNotifierProvider<ConversationProvider>.value(value: conversations),
      ChangeNotifierProvider<DeviceProvider>.value(value: device ?? AuditDeviceProvider()),
      ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(AuditLive.idle)),
      if (plan != null) ChangeNotifierProvider<UsageProvider>.value(value: _usage(plan)),
      ...more,
    ],
  );
  await a.shot(action);
}

/// What the app's own HTTP layer sees: [status], or a dropped connection when null.
ApiSend _answers(int? status) =>
    (_) async => status == null ? throw const SocketException('offline') : http.Response('{}', status);

/// The production composition after its first read failed.
Future<ConversationProvider> _failing(AuditRun a, {int? status = 500}) async {
  final provider = createProductionConversationProvider(send: _answers(status));
  await a.tester.runAsync(provider.fetchConversations);
  return provider;
}

ServerConversation _conversation(
  int i, {
  String title = 'Weekly sync',
  String overview = 'Overview',
  ConversationStatus status = ConversationStatus.completed,
  List<TranscriptSegment> segments = const [],
  List<ActionItem> tasks = const [],
  bool locked = false,
}) {
  final at = DateTime.now().subtract(Duration(minutes: 20 + i * 37));
  return ServerConversation(
    id: 'state-$i',
    createdAt: at,
    startedAt: at,
    finishedAt: at.add(const Duration(minutes: 14)),
    status: status,
    isLocked: locked,
    structured: Structured(title, overview, emoji: '📅', category: 'work')..actionItems = tasks,
    transcriptSegments: segments,
  );
}

// ---- Tasks ----

Future<void> _tasks(
  AuditRun a,
  Future<ActionItemsResponse?> Function() load,
  String action, {
  bool wait = true,
}) async {
  final tasks = ActionItemsProvider(
    getActionItems: ({
      int limit = 100,
      int offset = 0,
      bool? completed,
      String? conversationId,
      DateTime? startDate,
      DateTime? endDate,
      DateTime? dueStartDate,
      DateTime? dueEndDate,
    }) =>
        load(),
  );
  if (wait) await a.tester.runAsync(tasks.ensureLoaded);
  await _pumpTasks(a, tasks, action);
}

Future<void> _pumpTasks(AuditRun a, ActionItemsProvider tasks, String action) async {
  await a.pump(
    const HomeRenderShell(tasks: ActionItemsPage()),
    scaffold: false,
    providers: [
      ChangeNotifierProvider<ActionItemsProvider>.value(value: tasks),
      ChangeNotifierProvider<HomeProvider>(create: (_) => HomeProvider()..setIndex(HomeProvider.tasksTab)),
      ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(AuditLive.idle)),
    ],
  );
  await a.shot(action);
}

ActionItemWithMetadata _task(int i, String text, {bool done = false, int? dueInDays}) => ActionItemWithMetadata(
      id: 'task-$i',
      description: text,
      completed: done,
      sortOrder: i * 1000,
      createdAt: DateTime.now().subtract(Duration(minutes: i)),
      dueAt: dueInDays == null ? null : DateTime.now().add(Duration(days: dueInDays)),
    );

// ---- Memories ----

Future<void> _memories(AuditRun a, Future<GetMemoriesResult> Function() load, String action) async {
  final memories = MemoriesProvider(
    fetchMemoriesRequest: ({limit = 100, offset = 0, thisDeviceOnly = false}) => load(),
  );
  await a.pump(
    const MemoriesPage(),
    providers: [ChangeNotifierProvider<MemoriesProvider>.value(value: memories)],
  );
  await a.shot(action);
}

Memory _memory(int i, String text) => Memory(
      id: 'memory-$i',
      uid: 'audit',
      content: text,
      category: MemoryCategory.interesting,
      createdAt: DateTime.now().subtract(Duration(hours: i)),
      updatedAt: DateTime.now().subtract(Duration(hours: i)),
      visibility: MemoryVisibility.private,
    );

// ---- One conversation ----

Future<void> _detail(
  AuditRun a,
  ServerConversation conversation,
  String action, {
  bool transcript = true,
  List<SingleChildWidget> more = const [],
}) async {
  a.server.conversations.add(conversation.toJson());
  Widget page(ConversationTab tab) =>
      ConversationDetailPage(key: ValueKey(tab), conversation: conversation, initialTab: tab);
  final providers = [
    ChangeNotifierProvider<ConversationProvider>.value(
      value: ConversationProvider(isSignedIn: () => true)..conversations = [conversation],
    ),
    ChangeNotifierProvider(
      create: (_) => ConversationDetailProvider()..selectedDate = conversationLocalDayKey(conversation.createdAt),
    ),
    ...more,
  ];
  await a.pump(page(ConversationTab.summary), providers: providers);
  await a.shot('$action: Summary', step: 'summary');
  if (!transcript) return;
  await a.tap(find.byKey(const Key('conversation_tab_transcript')));
  await a.shot('$action: Transcript', step: 'transcript');
}

TranscriptSegment _line(int i, String text) => TranscriptSegment(
      id: '$i',
      text: text,
      speaker: 'SPEAKER_${i % 3}',
      isUser: i % 3 == 0,
      personId: null,
      start: i * 4.0,
      end: i * 4.0 + 4,
      translations: [],
    );

// ---- Plans ----

UserSubscriptionResponse _plan(
  String plan, {
  int used = 0,
  int limit = 0,
  Map<String, Object?> subscription = const {},
  Map<String, Object?> more = const {},
}) =>
    UserSubscriptionResponse.fromJson({
      ...demoFreeSubscription.toJson(),
      'subscription': {'plan': plan, 'status': 'active', ...subscription},
      'transcription_seconds_used': used,
      'transcription_seconds_limit': limit,
      ...more,
    });

int _inDays(int days) => DateTime.now().add(Duration(days: days, hours: 1)).millisecondsSinceEpoch ~/ 1000;

UserSubscriptionResponse get _freeUsedUp => _plan('basic', used: 7200, limit: 7200);
UserSubscriptionResponse get _trial => _plan('unlimited_v2', subscription: {
      'trial_start': _inDays(-2),
      'trial_end': _inDays(1),
      'current_period_end': _inDays(1),
      'stripe_subscription_id': 'sub_audit',
      'current_price_id': 'price_unlimited_v2_year',
    });
UserSubscriptionResponse get _paid => _plan('unlimited_v2', used: 412000, subscription: {
      'current_period_end': _inDays(20),
      'stripe_subscription_id': 'sub_audit',
      'current_price_id': 'price_unlimited_v2_month',
    });
UserSubscriptionResponse get _ending => _plan('plus', used: 60000, limit: 90000, subscription: {
      'current_period_end': _inDays(3),
      'cancel_at_period_end': true,
      'stripe_subscription_id': 'sub_audit',
      'current_price_id': 'price_plus_month',
    });

class _PlanUsage extends DemoBillingUsage {
  _PlanUsage(UserSubscriptionResponse plan) {
    debugSetSubscription(plan);
  }
}

UsageProvider _usage(UserSubscriptionResponse plan) => _PlanUsage(plan);

AuditScenario _planScenario(String id, String title, UserSubscriptionResponse Function() plan) => AuditScenario(
      id: 'states-plan-$id',
      title: 'Plan & Usage: $title',
      page: 'lib/pages/settings/usage_page.dart (UsagePage)',
      state: 'A local plan snapshot and catalog; no payment request',
      run: (a) async {
        await a.pump(
          const UsagePage(),
          scaffold: false,
          providers: [ChangeNotifierProvider<UsageProvider>.value(value: _usage(plan()))],
        );
        // The first scrollable is the row of periods.
        await a.scrollSeries('Open Plan & Usage',
            scrollable: find.byWidgetPredicate((w) => w is Scrollable && w.axisDirection == AxisDirection.down).first);
      },
    );

// ---- Device ----

AuditScenario _deviceScenario(String id, String title, DeviceProvider Function() device, {AuditLive? live}) =>
    AuditScenario(
      id: 'states-device-$id',
      title: 'Device page: $title',
      page: 'lib/pages/home/device.dart (ConnectedDevice)',
      state: 'No BLE behind it',
      run: (a) async {
        await a.pump(const ConnectedDevice(), providers: [
          ChangeNotifierProvider<DeviceProvider>.value(value: device()),
          if (live != null) ChangeNotifierProvider<CaptureProvider>.value(value: AuditCaptureProvider(live)),
        ]);
        await a.scrollSeries('Open the device page');
      },
    );

// ---- Search ----

class _SearchState extends AuditSearchSource {
  const _SearchState(this.kind);
  final String kind;

  static const _down = ApiFailure<Never>(ApiProblem(ApiProblemKind.server, statusCode: 503));

  @override
  Future<ConversationSearchResult> conversations(String query,
          {String? speakerId, DateTime? startDate, DateTime? endDate, bool includeNoise = false}) =>
      switch (kind) {
        'loading' => _never(),
        'failed' => Future.value(const ConversationSearchResult.failure(statusCode: 503)),
        _ => Future.value(const ConversationSearchResult(
            items: [], currentPage: 1, totalPages: 1, outcome: ConversationSearchResultOutcome.success)),
      };

  Future<ApiResult<List<T>>> _list<T>() => switch (kind) {
        'loading' => _never(),
        'failed' => Future.value(_down),
        _ => Future.value(ApiSuccess(List<T>.empty())),
      };

  @override
  Future<ApiResult<List<DailySummary>>> recaps(String query) => _list();
  @override
  Future<ApiResult<List<ActionItemWithMetadata>>> tasks(String query) => _list();
  @override
  Future<ApiResult<List<MemorySearchHit>>> memories(String query) => _list();
}

AuditScenario _searchScenario(String kind, String query) => AuditScenario(
      id: 'states-search-$kind',
      title: 'Search: $kind',
      page: 'lib/pages/search/global_search.dart (GlobalSearchPage)',
      state: 'Every search source answers "$kind"',
      run: (a) async {
        await a.pump(GlobalSearchPage(initialQuery: query, source: _SearchState(kind)), scaffold: false);
        await a.shot('Search for "$query"');
      },
    );

// ---- Chat ----

String _message(String id, String sender, String text) =>
    '{"id":"$id","created_at":"2026-09-29T10:00:00Z","text":"$text","sender":"$sender","type":"text"}';

AuditScenario _state(
  String id,
  String title,
  String page,
  Future<void> Function(AuditRun a) run, {
  Map<String, Object> prefs = const {},
}) =>
    AuditScenario(id: 'states-$id', title: title, page: page, state: title, prefs: prefs, run: run);

const _homePage = 'lib/pages/conversations/conversations_page.dart (ConversationsPage)';
const _tasksPage = 'lib/pages/action_items/action_items_page.dart (ActionItemsPage)';
const _memoriesPage = 'lib/pages/memories/page.dart (MemoriesPage)';
const _detailPage = 'lib/pages/conversation_detail/page.dart (ConversationDetailPage)';
const _chatPage = 'lib/pages/chat/page.dart (ChatPage)';
const _livePage = 'lib/pages/episodes/live_episode_page.dart (LiveEpisodePage)';

/// The live page before the first word, and after a long monologue.
class _LiveWords extends AuditCaptureProvider {
  _LiveWords(this.words) : super(AuditLive.pendant);
  final List<TranscriptSegment> words;
  @override
  List<TranscriptSegment> get segments => words;
}

Future<void> _live(AuditRun a, List<TranscriptSegment> words, String action) async {
  await a.pump(const LiveEpisodePage(), scaffold: false, providers: [
    ChangeNotifierProvider<CaptureProvider>.value(value: _LiveWords(words)),
    ChangeNotifierProvider<DeviceProvider>.value(
      value: AuditDeviceProvider(connected: true, battery: 72, device: _pendant('Omi')),
    ),
  ]);
  await a.shot(action);
}

final statesScenarios = <AuditScenario>[
  _state('home-empty', 'Home: a new account with nothing recorded', _homePage, (a) async {
    final provider = seededHomeConversationProvider(items: []);
    await a.tester.runAsync(provider.fetchConversations);
    await _home(a, provider, action: 'Open Home with no conversations');
  }),
  _state('home-loading', 'Home: the first read has not answered', _homePage, (a) async {
    await _home(
      a,
      ConversationProvider(conversationListFetcher: _never, isSignedIn: () => true),
      load: true,
      action: 'Open Home while the first read is running',
    );
  }),
  _state('home-failed', 'Home: the first read failed', _homePage, (a) async {
    await _home(a, await _failing(a), action: 'Open Home after a failed read');
  }),
  _state('home-offline', 'Home: offline with nothing saved', _homePage, (a) async {
    await _home(a, await _failing(a, status: null), more: [_offline()], action: 'Open Home offline');
  }),
  _state('home-one', 'Home: one conversation', _homePage, (a) async {
    await _home(a, seededHomeConversationProvider(items: [_conversation(0)]), action: 'Open Home');
  }),
  _state('home-long-text', 'Home: very long titles, a processing and a failed conversation', _homePage, (a) async {
    await _home(
      a,
      seededHomeConversationProvider(items: [
        _conversation(0, title: _longLine),
        _conversation(1, title: _longWord),
        _conversation(2, title: '', status: ConversationStatus.processing),
        _conversation(3, title: 'A recording that failed', status: ConversationStatus.failed),
        _conversation(4, title: 'اجتماع الفريق الأسبوعي حول خطة الإطلاق'),
      ]),
      action: 'Open Home',
    );
  }),
  _state('home-many', 'Home: 5,000 conversations', _homePage, (a) async {
    await _home(
      a,
      seededHomeConversationProvider(items: [for (var i = 0; i < 5000; i++) _conversation(i, title: 'Meeting $i')]),
      action: 'Open Home',
    );
  }),
  for (final (id, title, device) in <(String, String, DeviceProvider Function())>[
    (
      'pendant-low',
      'pendant battery low',
      () => AuditDeviceProvider(connected: true, battery: 6, device: _pendant('Omi'))
    ),
    ('pendant-away', 'pendant not connected', _AwayDevice.new),
    ('pendant-connecting', 'pendant connecting', () => _AwayDevice(connecting: true)),
  ])
    _state('home-$id', 'Home: $title', _homePage, (a) async {
      await _home(a, seededHomeConversationProvider(), device: device(), action: 'Open Home');
    }),
  for (final (id, plan) in <(String, UserSubscriptionResponse Function())>[
    ('free-used-up', () => _freeUsedUp),
    ('trial', () => _trial),
    ('paid', () => _paid),
  ])
    _state('home-$id', 'Home on this plan: $id', _homePage, (a) async {
      await _home(a, seededHomeConversationProvider(), plan: plan(), action: 'Open Home');
    }),
  _state('tasks-empty', 'Tasks: none', _tasksPage,
      (a) => _tasks(a, () async => const ActionItemsResponse(actionItems: []), 'Open Tasks')),
  _state('tasks-loading', 'Tasks: loading', _tasksPage, (a) => _tasks(a, _never, 'Open Tasks', wait: false)),
  for (final (id, title, status) in const [
    ('failed', 'the read failed', 500),
    ('offline', 'offline with nothing saved', null),
    ('signed-out', 'the sign-in expired', 401),
  ])
    _state('tasks-$id', 'Tasks: $title', _tasksPage, (a) async {
      final tasks = createProductionActionItemsProvider(send: _answers(status));
      await a.tester.runAsync(tasks.ensureLoaded);
      await _pumpTasks(a, tasks, 'Open Tasks');
    }),
  _state('tasks-one', 'Tasks: one', _tasksPage,
      (a) => _tasks(a, () async => ActionItemsResponse(actionItems: [_task(0, 'Call the dentist')]), 'Open Tasks')),
  _state(
      'tasks-long-text',
      'Tasks: long text, overdue, due today and done',
      _tasksPage,
      (a) => _tasks(
          a,
          () async => ActionItemsResponse(actionItems: [
                _task(0, _longLine, dueInDays: -2),
                _task(1, _longWord, dueInDays: 0),
                _task(2, 'Buy milk', dueInDays: 1),
                _task(3, _longLine, dueInDays: 40),
                _task(4, 'Send the invoice', done: true),
              ]),
          'Open Tasks')),
  _state(
      'tasks-many',
      'Tasks: 5,000',
      _tasksPage,
      (a) => _tasks(
          a,
          () async =>
              ActionItemsResponse(actionItems: [for (var i = 0; i < 5000; i++) _task(i, 'Follow up on item $i')]),
          'Open Tasks')),
  _state('memories-empty', 'Memories: none', _memoriesPage,
      (a) => _memories(a, () async => const GetMemoriesResult([], true), 'Open Memories')),
  _state('memories-loading', 'Memories: loading', _memoriesPage, (a) => _memories(a, _never, 'Open Memories')),
  _state(
      'memories-failed',
      'Memories: the read failed',
      _memoriesPage,
      (a) => _memories(
          a,
          () async =>
              const GetMemoriesResult([], true, statusCode: 503, failureReason: MemoriesFetchFailureReason.httpError),
          'Open Memories')),
  _state(
      'memories-long-text',
      'Memories: one short and two very long',
      _memoriesPage,
      (a) => _memories(
          a,
          () async => GetMemoriesResult(
              [_memory(0, 'Likes tea.'), _memory(1, '$_longLine. $_longLine.'), _memory(2, _longWord)], true),
          'Open Memories')),
  _state(
      'memories-many',
      'Memories: 5,000',
      _memoriesPage,
      (a) => _memories(
          a,
          () async => GetMemoriesResult([for (var i = 0; i < 5000; i++) _memory(i, 'Remembered fact number $i')], true),
          'Open Memories')),
  _state('conversation-writing', 'Conversation: notes still being written', _detailPage, (a) async {
    await _detail(
      a,
      _conversation(0,
          title: '', overview: '', status: ConversationStatus.processing, segments: [_line(0, 'Hello there.')]),
      'Open a conversation while its notes are being written',
    );
  }),
  _state('conversation-failed', 'Conversation: notes failed', _detailPage, (a) async {
    await _detail(
      a,
      _conversation(0,
          title: '', overview: '', status: ConversationStatus.failed, segments: [_line(0, 'Hello there.')]),
      'Open a conversation whose notes failed',
    );
  }),
  _state('conversation-empty', 'Conversation: finished with no summary and no words', _detailPage, (a) async {
    await _detail(a, _conversation(0, title: '', overview: ''), 'Open a conversation with nothing in it');
  }),
  _state('conversation-offline', 'Conversation: offline', _detailPage, (a) async {
    await _detail(a, _conversation(0, overview: 'We moved the launch to Friday.', segments: [_line(0, 'Hello there.')]),
        'Open a conversation offline',
        more: [_offline()]);
  }),
  _state('conversation-long-text', 'Conversation: a very long title, summary, task and line', _detailPage, (a) async {
    await _detail(
      a,
      _conversation(
        0,
        title: _longLine,
        overview: '## $_longLine\n- $_longLine\n- $_longWord\n\n| Topic | Owner | Due |\n|---|---|---|\n'
            '| $_longLine | Priya | Friday |\n\n```\n$_longWord\n```',
        tasks: [ActionItem(_longLine), ActionItem(_longWord)],
        segments: [_line(0, '$_longLine $_longLine'), _line(1, _longWord), _line(2, 'Yes.')],
      ),
      'Open a conversation with very long text',
    );
  }),
  _state('conversation-many-lines', 'Conversation: 5,000 transcript lines', _detailPage, (a) async {
    await _detail(
      a,
      _conversation(0, overview: 'A very long day.', segments: [for (var i = 0; i < 5000; i++) _line(i, 'Line $i.')]),
      'Open a very long conversation',
    );
  }),
  _state('chat-offline', 'Ask Omi: offline, nothing asked yet', _chatPage, (a) async {
    await a.pump(const ChatPage(), providers: [_offline()]);
    await a.shot('Open Ask Omi offline');
  }),
  _state('chat-send-failed', 'Ask Omi: a question the server refused', _chatPage, (a) async {
    await a.pump(const ChatPage());
    a.server.failNext('POST', '/v2/messages', status: 500);
    await a.enterText(find.byKey(const ValueKey('omi.chat.input')), 'What did I promise Alex?');
    await a.tap(find.byKey(const ValueKey('omi.chat.send')));
    await a.shot('Send a question that fails');
  }),
  _state('chat-history-failed', 'Ask Omi: the history read failed', _chatPage, (a) async {
    for (var i = 0; i < 4; i++) {
      a.server.failNext('GET', '/v2/messages', status: 400);
    }
    await a.pump(const ChatPage());
    await a.shot('Open Ask Omi after a failed history read');
  }),
  _state('chat-long-text', 'Ask Omi: long messages, a table and code', _chatPage, (a) async {
    a.server.failNext('GET', '/v2/messages',
        status: 200,
        body: '[${_message('m2', 'ai', '## $_longLine\\n\\n- $_longLine\\n- $_longWord\\n\\n| Topic | Owner |\\n|---|---|\\n'
            '| $_longLine | Priya |\\n\\n```\\n$_longWord\\n```')},${_message('m1', 'human', '$_longLine $_longWord')}]');
    await a.pump(const ChatPage());
    await a.shot('Open Ask Omi on long messages');
  }),
  _state('chat-draft-long', 'Ask Omi: a very long draft', _chatPage, (a) async {
    await a.pump(const ChatPage());
    await a.enterText(find.byKey(const ValueKey('omi.chat.input')), '$_longLine. ' * 5);
    await a.shot('Type a very long question');
  }),
  _searchScenario('loading', 'launch'),
  _searchScenario('failed', 'launch'),
  _searchScenario('nothing', 'a very long search that matches nothing at all in this account'),
  _deviceScenario('low', 'battery low', () => _LinkedDevice(battery: 6)),
  _deviceScenario('charging', 'charging', () => _LinkedDevice(battery: 55, charging: true)),
  _deviceScenario('paused', 'paused', _LinkedDevice.new, live: AuditLive.pendantPaused),
  _deviceScenario('away', 'not connected', _AwayDevice.new),
  _deviceScenario('none', 'no pendant', AuditDeviceProvider.new),
  _deviceScenario('long-name', 'a very long name', () => _LinkedDevice(name: 'The pendant I keep in my work bag')),
  _planScenario('free', 'free, minutes left', () => demoFreeSubscription),
  _planScenario('free-used-up', 'free, no minutes left', () => _freeUsedUp),
  _planScenario('trial', 'trial ending tomorrow', () => _trial),
  _planScenario('paid', 'paid', () => _paid),
  _planScenario('ending', 'paid, cancelled, three days left', () => _ending),
  _state(
      'settings-long-identity', 'Account: a very long name and email', 'lib/pages/settings/profile.dart (ProfilePage)',
      (a) async {
    await a.pump(const ProfilePage());
    await a.scrollSeries('Open Account');
  }, prefs: const {
    'givenName': 'Maximiliana-Alexandrina',
    'familyName': 'Featherstonehaugh-Wolfeschlegelsteinhausen',
    'email': 'maximiliana.alexandrina.featherstonehaugh@very-long-company-name.example',
  }),
  _state('live-no-words', 'Recording: nothing heard yet', _livePage, (a) => _live(a, const [], 'Open the live page')),
  _state('live-long-text', 'Recording: long lines from three people', _livePage,
      (a) => _live(a, [for (var i = 0; i < 9; i++) _line(i, i.isEven ? _longLine : _longWord)], 'Open the live page')),
];
