// Owns one rule: an answer asked for by one account is not shown to, or saved for, the next one.
// Both ways an account leaves are covered: signing out, and a session that expires.

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/apps.dart';
import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/app.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/new_owner_offer.dart';
import 'package:omi/models/subscription.dart';
import 'package:omi/providers/app_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/auth/auth_token_result.dart';
import 'package:omi/services/auth_service.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/utils/platform/platform_manager.dart';

App _app(String id) => App(
      id: id,
      name: id,
      author: 'author',
      description: '',
      image: '',
      capabilities: {'chat'},
      status: 'approved',
      category: 'other',
      approved: true,
      ratingCount: 0,
      enabled: false,
      deleted: false,
      isPaid: false,
      isUserPaid: false,
    );

List<Map<String, dynamic>> _groups(List<App> apps) => [
      {
        'category': {'id': 'other', 'title': 'Other'},
        'data': apps,
      }
    ];

Map<String, dynamic> _conversationJson(String id) => {
      'id': id,
      'created_at': '2026-11-16T10:00:00Z',
      'started_at': '2026-11-16T10:00:00Z',
      'finished_at': '2026-11-16T10:05:00Z',
      'source': 'omi',
      'status': 'completed',
      'kind': 'conversation',
      'tile_state': 'done',
      'structured': {'title': 'Planning', 'overview': '', 'emoji': '🌳'},
      'transcript_segments': <Object>[],
    };

TranscriptSegment _words(String text) => TranscriptSegment(
    id: text, text: text, speaker: 'SPEAKER_00', isUser: false, personId: null, start: 0, end: 1, translations: []);

ServerConversation _conversation(String id) => ServerConversation.fromJson(_conversationJson(id));

class _Env implements EnvFields {
  @override
  String apiBaseUrl = '';

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

final class _Account implements AuthTokenGateway {
  @override
  AuthUserSnapshot get currentUser => const AuthUserSnapshot(uid: 'first');

  @override
  Future<RefreshedAuthToken?> forceRefresh() async =>
      RefreshedAuthToken(token: 'token', expirationTime: DateTime.now().add(const Duration(hours: 1)));

  @override
  Future<void> signOut() async {}
}

class _Actions extends NoopCaptureExternalActions {
  final added = <String>[];

  @override
  void upsertConversation(ServerConversation conversation) => added.add(conversation.id);
}

class _Ble implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  final env = _Env();

  setUpAll(() => Env.init(env));

  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'first'});
    await SharedPreferencesUtil.init();
    PlatformManager.initializeForLocalHarness();
  });

  group('app list', () {
    late AppProvider provider;

    setUp(() => provider = AppProvider()..getEnabledAppsOverride = () async => []);
    tearDown(() => provider.dispose());

    test('a catalog that loads late is dropped, and the next account loads its own', () async {
      final late = Completer<List<Map<String, dynamic>>>();
      provider.retrieveAppsGroupedOverride = () => late.future;
      final first = provider.getApps();
      provider.clearUserData();

      final own = Completer<List<Map<String, dynamic>>>();
      provider.retrieveAppsGroupedOverride = () => own.future;
      final second = provider.getApps();
      late.complete(_groups([_app('first')]));
      await first;
      await Future<void>.delayed(const Duration(milliseconds: 600)); // the saved copy is written after 500 ms
      expect(provider.apps, isEmpty);
      expect(SharedPreferencesUtil().appsList, isEmpty);

      own.complete(_groups([_app('second')]));
      await second;
      expect(provider.apps.single.id, 'second');
    });

    test('a list being shown when the account leaves is not saved', () async {
      provider.retrieveAppsGroupedOverride = () async => _groups([_app('first')]);
      final first = provider.getApps();
      while (provider.apps.isEmpty) {
        await Future<void>.delayed(Duration.zero);
      }
      provider.clearUserData();
      await first;
      await Future<void>.delayed(const Duration(milliseconds: 600));
      expect(provider.filteredApps, isEmpty);
      expect(SharedPreferencesUtil().appsList, isEmpty);
    });

    test('a load that ends after the account left does not write over the saved list', () async {
      provider.retrieveAppsGroupedOverride = () async => _groups([_app('first')]);
      final first = provider.getApps();
      while (provider.apps.isEmpty) {
        await Future<void>.delayed(Duration.zero);
      }
      provider.clearUserData();
      SharedPreferencesUtil().appsList = [_app('second')];
      await first;
      await Future<void>.delayed(const Duration(milliseconds: 600));
      expect(SharedPreferencesUtil().appsList.single.id, 'second');
    });

    for (final signedOut in [true, false]) {
      test('an app opened by its id is dropped when it loads late (${signedOut ? 'sign-out' : 'expiry'})', () async {
        final late = Completer<Map<String, dynamic>?>();
        provider.appDetailsOverride = (_) => late.future;
        final opened = provider.getAppFromId('app');
        signedOut ? provider.clearUserData() : SharedPreferencesUtil().uid = 'second';
        late.complete(_app('app').toJson());
        expect(await opened, isNull);

        provider.appDetailsOverride = (_) async => _app('app').toJson();
        expect((await provider.getAppFromId('app'))?.id, 'app');
      });
    }

    test('the next account does not wait for, or stop loading with, the previous one', () async {
      final late = Completer<List<Map<String, dynamic>>>();
      provider.retrieveAppsGroupedOverride = () => late.future;
      final first = provider.getApps();
      provider.clearUserData();
      expect(provider.isLoading, isFalse);
      final own = Completer<List<Map<String, dynamic>>>();
      provider.retrieveAppsGroupedOverride = () => own.future;
      final second = provider.getApps();
      late.complete(_groups([_app('first')]));
      await first;
      expect(provider.isLoading, isTrue);
      own.complete(_groups([_app('second')]));
      await second;
      expect(provider.isLoading, isFalse);
    });

    test('a refresh planned after a change is not made for the next account', () async {
      provider
        ..apps = [_app('app')]
        ..enableAppOverride = (_) async => (true, '');
      await provider.toggleApp('app', true, null);
      var asked = 0;
      provider
        ..retrieveAppsGroupedOverride = () async {
          asked++;
          return _groups([_app('first')]);
        }
        ..retrievePopularAppsOverride = (() async => [])
        ..clearUserData();
      await Future<void>.delayed(const Duration(milliseconds: 2300)); // the refresh is planned 2 s ahead
      expect(asked, 0);
    });

    test('an app left mid-change can be changed by the next account', () async {
      final late = Completer<(bool, String)>();
      provider
        ..apps = [_app('app')]
        ..appLoading = [false]
        ..enableAppOverride = (_) => late.future;
      final toggle = provider.toggleApp('app', true, 0);
      provider.clearUserData();
      late.complete((true, ''));
      await toggle;
      expect(provider.appLoading, isEmpty);
    });

    test('a catalog that fails late does not bring back the saved list', () async {
      final late = Completer<List<Map<String, dynamic>>>();
      provider.retrieveAppsGroupedOverride = () => late.future;
      final first = provider.getApps();
      provider.clearUserData();
      SharedPreferencesUtil().appsList = [_app('second')];
      late.completeError(StateError('offline'));
      await first;
      expect(provider.apps, isEmpty);
    });

    test('popular apps that load late are dropped, and the next account loads its own', () async {
      final late = Completer<List<App>>();
      provider.retrievePopularAppsOverride = () => late.future;
      final first = provider.getPopularApps();
      provider.clearUserData();
      provider.retrievePopularAppsOverride = () async => [_app('second')];
      await provider.getPopularApps();
      late.complete([_app('first')]);
      await first;
      expect(provider.popularApps.single.id, 'second');
    });

    test('popular apps that fail late do not empty the next list', () async {
      final late = Completer<List<App>>();
      provider.retrievePopularAppsOverride = () => late.future;
      final first = provider.getPopularApps();
      provider.clearUserData();
      provider.retrievePopularAppsOverride = () async => [_app('second')];
      await provider.getPopularApps();
      late.completeError(StateError('offline'));
      await first;
      expect(provider.popularApps.single.id, 'second');
    });

    for (final stage in ['catalog', 'popular apps']) {
      test('a refresh whose $stage arrive late is dropped', () async {
        final catalog = Completer<List<Map<String, dynamic>>>();
        final popular = Completer<List<App>>();
        provider
          ..retrieveAppsGroupedOverride = (() => catalog.future)
          ..retrievePopularAppsOverride = () => popular.future;
        final refresh = provider.refreshAppsAfterChange();
        if (stage == 'popular apps') {
          catalog.complete(_groups([_app('first')]));
          await pumpEventQueue();
        }
        provider.clearUserData();
        if (stage == 'catalog') catalog.complete(_groups([_app('first')]));
        popular.complete([_app('first')]);
        await refresh;
        await Future<void>.delayed(const Duration(milliseconds: 600));
        expect(provider.apps, isEmpty);
        expect(provider.popularApps, isEmpty);
        expect(SharedPreferencesUtil().appsList, isEmpty);
      });
    }

    test('an app switched on for one account is not marked on for the next', () async {
      final late = Completer<(bool, String)>();
      provider.enableAppOverride = (_) => late.future;
      final toggle = provider.toggleApp('app', true, null);
      provider.clearUserData();
      provider.apps = [_app('app')];
      SharedPreferencesUtil().appsList = [_app('app')];
      late.complete((true, ''));
      await toggle;
      expect(provider.apps.single.enabled, isFalse);
      expect(SharedPreferencesUtil().appsList.single.enabled, isFalse);
    });

    test('the search, the chosen chat app and a pending uninstall end with the account', () async {
      final late = Completer<({List<App> apps, Map<String, dynamic> pagination, Map<String, dynamic>? filters})>();
      provider
        ..searchAppsOverride = ((
                {query, category, minRating, capability, sort, myApps, installedApps, offset = 0, limit = 0}) =>
            late.future)
        ..setSelectedChatAppId('app')
        ..pendingDisables.add('app')
        ..searchApps('first');
      provider.clearUserData();
      late.complete((apps: [_app('first')], pagination: <String, dynamic>{}, filters: null));
      await pumpEventQueue();
      expect(provider.searchQuery, isEmpty);
      expect(provider.searchResults, isEmpty);
      expect(provider.selectedChatAppId, isEmpty);
      expect(provider.pendingDisables, isEmpty);
    });
  });

  test('Home drops the live conversation of an account that is signing out', () async {
    final late = Completer<ApiResult<ConversationsLiveRead>>();
    var asked = 0;
    final provider = ConversationsV3Provider(
      fetchLive: () {
        asked++;
        return late.future;
      },
      uid: () => 'first', // the uid goes only after the state is cleared
    );
    addTearDown(provider.dispose);
    final read = provider.refresh();
    final afterEnd = provider.refreshAfterManualFinish();
    provider.clearUserData();
    late.complete(ApiSuccess(
        ConversationsLiveRead.fromGeneratedWireJson({'v3': true, 'conversation': _conversationJson('first')})));
    await read;
    await afterEnd;
    expect(provider.live, isNull);
    expect(provider.liveOrEnding, isNull);
    expect(asked, 1);
  });

  for (final signedOut in [true, false]) {
    test('Home does not take a summary the previous account waited for (${signedOut ? 'sign-out' : 'expiry'})',
        () async {
      var uid = 'first';
      final answersFor = {
        for (final id in ['first', 'second']) id: Completer<({ConversationByIdResult result, bool settled})>(),
      };
      void answer(String id) =>
          answersFor[id]!.complete((result: (item: _conversation(id), ok: true, inaccessible: false), settled: true));
      final shown = <String>[];
      final provider = ConversationsV3Provider(
        fetchLive: () async => ApiSuccess(ConversationsLiveRead.fromGeneratedWireJson({'v3': true})),
        uid: () => uid,
        summaryWaitEnabled: () => true,
        summaryWait: (id, {untilOutline = false}) => answersFor[id]!.future,
      );
      addTearDown(provider.dispose);
      final answers = provider.summaryAnswers.listen((answer) => shown.add(answer.conversationId));
      addTearDown(answers.cancel);
      expect(provider.awaitSummaryAfterEnd('first'), isTrue);

      if (signedOut) {
        provider.clearUserData();
        answer('first');
        await pumpEventQueue();
        expect(shown, isEmpty);
      }
      uid = 'second';
      await provider.refresh();
      expect(provider.v3, isTrue);
      if (!signedOut) answer('first');
      await pumpEventQueue();
      expect(shown, isEmpty);
      expect(provider.awaitSummaryAfterEnd('second'), isTrue);
      answer('second');
      await pumpEventQueue();
      expect(shown, ['second']);
    });
  }

  test('the plan is asked for again when the account changes during a read', () async {
    final reads = <Completer<UserSubscriptionResponse?>>[];
    final provider = UsageProvider(subscriptionRequest: () {
      reads.add(Completer());
      return reads.last.future;
    });
    addTearDown(provider.dispose);
    final first = provider.fetchSubscription();
    await pumpEventQueue();
    provider.clearUserData();
    final second = provider.fetchSubscription();
    await pumpEventQueue();
    expect(reads, hasLength(2));
    reads.first.complete(null);
    await first;
    var answered = false;
    unawaited(provider.fetchSubscription().then((_) => answered = true));
    await pumpEventQueue();
    expect(reads, hasLength(2), reason: 'the third read joins the one that is running');
    expect(answered, isFalse);
    reads.last.complete(null);
    await second;
  });

  group('new-owner offer', () {
    const open = NewOwnerOffer(state: NewOwnerOfferState.open);

    test('is cleared, and a late read or start does not bring it back', () async {
      final provider = UsageProvider()..debugSetNewOwnerOffer(open);
      addTearDown(provider.dispose);
      final read = Completer<NewOwnerOffer?>();
      final start = Completer<NewOwnerOffer?>();
      final reading = provider.loadNewOwnerOffer(read: () => read.future);
      final starting = provider.startNewOwnerOffer(start: () => start.future);
      provider.clearUserData();
      expect(provider.newOwnerOffer, isNull);

      provider.debugSetNewOwnerOffer(const NewOwnerOffer(state: NewOwnerOfferState.open, priceId: 'second'));
      final own = Completer<NewOwnerOffer?>();
      var ownReads = 0;
      unawaited(provider.loadNewOwnerOffer(read: () {
        ownReads++;
        return own.future;
      }));
      read.complete(open);
      start.complete(open);
      expect(await reading, isNull);
      expect(await starting, isNull);
      expect(provider.newOwnerOffer?.priceId, 'second');
      expect(ownReads, 1);
      unawaited(provider.loadNewOwnerOffer(read: () async {
        ownReads++;
        return null;
      }));
      expect(ownReads, 1, reason: 'the second read joins the one that is running');
      own.complete(null);
    });
  });

  group('capture', () {
    late CaptureController controller;
    late _Actions actions;

    setUp(() {
      actions = _Actions();
      controller = CaptureController(
        externalActions: actions,
        bleListeners: _Ble(),
        connectivity: CaptureConnectivityBoundary(
          initiallyConnected: true,
          changes: const Stream.empty(),
          isConnected: () => true,
        ),
      );
    });

    tearDown(() async {
      CaptureController.inProgressConversationFetchForTesting = null;
      controller.dispose();
      await controller.lifetime.close();
    });

    for (final signedOut in [true, false]) {
      test('a conversation in progress that loads late is not opened (${signedOut ? 'sign-out' : 'expiry'})', () async {
        final late = Completer<({List<ServerConversation> items, bool ok, bool truncated})>();
        CaptureController.inProgressConversationFetchForTesting = () => late.future;
        controller.refreshInProgressConversations();
        if (signedOut) {
          await controller.clearUserData();
        } else {
          SharedPreferencesUtil().uid = 'second';
        }
        late.complete((items: [_conversation('first')], ok: true, truncated: false));
        await pumpEventQueue();
        expect(controller.speakerAssignmentConversation, isNull);
      });
    }

    for (final signedOut in [true, false]) {
      test('words that wait for the conversation stay with their account (${signedOut ? 'sign-out' : 'expiry'})',
          () async {
        final late = Completer<({List<ServerConversation> items, bool ok, bool truncated})>();
        CaptureController.inProgressConversationFetchForTesting = () => late.future;
        controller.onSegmentReceived([_words('first')]);
        await pumpEventQueue();
        if (signedOut) await controller.clearUserData();
        SharedPreferencesUtil().uid = 'second';
        late.complete((items: [_conversation('first')], ok: true, truncated: false));
        await pumpEventQueue();
        expect(controller.segments, isEmpty);
        expect(controller.hasTranscripts, isFalse);
      });
    }

    test('after an account left, the next words open their conversation again', () async {
      final late = Completer<({List<ServerConversation> items, bool ok, bool truncated})>();
      CaptureController.inProgressConversationFetchForTesting = () => late.future;
      controller.onSegmentReceived([_words('first')]);
      await pumpEventQueue();
      await controller.clearUserData();

      final own = Completer<({List<ServerConversation> items, bool ok, bool truncated})>();
      var loads = 0;
      CaptureController.inProgressConversationFetchForTesting = () {
        loads++;
        return own.future;
      };
      controller.onSegmentReceived([_words('second')]);
      await pumpEventQueue();
      late.complete((items: [_conversation('first')], ok: true, truncated: false));
      await pumpEventQueue();
      controller.onSegmentReceived([_words('third')]);
      await pumpEventQueue();
      expect(loads, 1, reason: 'the late answer does not end the load that is running');
      own.complete((items: [_conversation('second')], ok: true, truncated: false));
      await pumpEventQueue();
      expect(controller.speakerAssignmentConversation?.id, 'second');
    });

    test('a sign-out that failed keeps the words and the conversation', () async {
      SharedPreferencesUtil().uid = '';
      final late = Completer<({List<ServerConversation> items, bool ok, bool truncated})>();
      CaptureController.inProgressConversationFetchForTesting = () => late.future;
      controller.onSegmentReceived([_words('first')]);
      await pumpEventQueue();
      SharedPreferencesUtil().uid = 'first';
      late.complete((items: [_conversation('first')], ok: true, truncated: false));
      await pumpEventQueue();
      expect(controller.speakerAssignmentConversation?.id, 'first');
      expect(controller.segments.single.text, 'first');
    });

    test('the open conversation closes with the account', () async {
      controller.applyInProgressConversation(_conversation('first'));
      await controller.clearUserData();
      expect(controller.speakerAssignmentConversation, isNull);
    });
  });

  group('over a real request', () {
    late HttpServer server;
    late Completer<void> asked;
    late Completer<String> answer;

    setUp(() async {
      HttpOverrides.global = null;
      AuthService.installLocalHarnessTokenGateway(_Account());
      AuthService.instance.markAuthenticatedUser('first');
      asked = Completer<void>();
      answer = Completer<String>();
      server = await HttpServer.bind(InternetAddress.loopbackIPv4, 0);
      server.listen((request) async {
        asked.complete();
        request.response.write(await answer.future);
        await request.response.close();
      });
      env.apiBaseUrl = 'http://${server.address.host}:${server.port}/';
    });

    tearDown(() => server.close(force: true));

    test('popular apps are saved only for the account that asked', () async {
      final reading = retrievePopularApps();
      await asked.future;
      SharedPreferencesUtil().uid = 'second';
      answer.complete(jsonEncode([_app('first').toJson()]));
      expect(await reading, hasLength(1));
      expect(SharedPreferencesUtil().appsList, isEmpty);
    });

    test('deleting or publishing an app for one account leaves the list of the next alone', () async {
      final provider = AppProvider();
      addTearDown(provider.dispose);
      Future<void> settle(Future<void> Function() change) async {
        asked = Completer<void>();
        answer = Completer<String>();
        final changing = change();
        await asked.future;
        provider
          ..clearUserData()
          ..apps = [_app('app')..private = true];
        answer.complete('{}');
        await changing;
      }

      await settle(() => provider.deleteApp('app'));
      expect(provider.apps, hasLength(1));
      await settle(() => provider.toggleAppPublic('app', true));
      expect(provider.apps.single.private, isTrue);
    });

    for (final signedOut in [true, false]) {
      test('the last conversation is added only for the account that asked (${signedOut ? 'sign-out' : 'expiry'})',
          () async {
        final actions = _Actions();
        final controller = CaptureController(
          externalActions: actions,
          bleListeners: _Ble(),
          connectivity: CaptureConnectivityBoundary(
            initiallyConnected: true,
            changes: const Stream.empty(),
            isConnected: () => true,
          ),
        );
        addTearDown(() async {
          controller.dispose();
          await controller.lifetime.close();
        });
        controller.onMessageEventReceived(LastConversationEvent(memoryId: 'first'));
        await asked.future;
        if (signedOut) {
          await controller.clearUserData();
        } else {
          SharedPreferencesUtil().uid = 'second';
        }
        answer.complete(jsonEncode(_conversationJson('first')));
        await Future<void>.delayed(const Duration(milliseconds: 200));
        expect(actions.added, isEmpty);
      });
    }
  });
}
