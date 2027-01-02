import 'dart:async';
import 'dart:io';

import 'package:fake_async/fake_async.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:flutter/services.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/action_item.dart';
import 'package:omi/backend/http/api/memories.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/memory.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/ui/format/speaker_names.dart';
import 'package:omi/utils/conversations/conversation_title.dart';
import 'package:omi/gen/siri_pigeon.g.dart';
import 'package:omi/services/siri_integration.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/analytics/registry/events.g.dart' as siri_events;

class RecordingSiriHost extends SiriIndexApi {
  String? owner;
  List<SiriConversation> conversations = [];
  List<SiriMemory> memories = [];
  bool reconciledMemories = false;
  List<SiriTask> tasks = [];
  String? deletedType;
  List<String> deletedIds = [];

  @override
  Future<void> upsertConversations(String uid, List<SiriConversation> rows) async {
    owner = uid;
    conversations = rows;
  }

  @override
  Future<void> upsertMemories(String uid, List<SiriMemory> rows) async {
    owner = uid;
    memories = rows;
  }

  @override
  Future<void> reconcileMemories(String uid, List<SiriMemory> rows) async {
    reconciledMemories = true;
    owner = uid;
    memories = rows;
  }

  @override
  Future<void> upsertTasks(String uid, List<SiriTask> rows) async {
    owner = uid;
    tasks = rows;
  }

  @override
  Future<void> deleteEntities(String uid, String type, List<String> ids) async {
    owner = uid;
    deletedType = type;
    deletedIds = ids;
  }
}

class _RaceToken implements IdTokenResult {
  @override
  String? get token => 'fake-token';
  @override
  DateTime? get expirationTime => DateTime.now().add(const Duration(minutes: 5));
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _RaceUser implements User {
  _RaceUser([this.uid = 'owner-race']);
  @override
  final String uid;
  @override
  Future<IdTokenResult> getIdTokenResult([bool forceRefresh = false]) async => _RaceToken();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _RaceHost extends SiriIndexApi {
  final publishStarted = Completer<void>();
  final releasePublish = Completer<void>();
  String? owner;
  int generation = 0;
  final events = <String>[];
  bool hangPreparation = false;
  bool fenced = false;

  @override
  Future<void> publishSessionConfig(SiriSessionConfig config) async {
    publishStarted.complete();
    await releasePublish.future;
    events.add('publish');
    if (!fenced) owner = config.uid;
  }

  @override
  Future<void> prepareForSignOut() async {
    events.add('pending-wipe');
    fenced = true;
    if (hangPreparation) await Completer<void>().future;
    owner = null;
  }

  @override
  Future<int> wipe() async {
    owner = null;
    return ++generation;
  }

  @override
  Future<List<SiriTelemetryRecord>> takeTelemetry() async => [];
}

class _ColdOwnerHost extends SiriIndexApi {
  _ColdOwnerHost(this.owner);
  String? owner;
  int generation = 7;
  int wipes = 0;
  int publications = 0;

  @override
  Future<int?> generationForOwner(String uid) async => owner == uid ? generation : null;

  @override
  Future<int> wipe() async {
    wipes++;
    owner = null;
    return ++generation;
  }

  @override
  Future<void> publishSessionConfig(SiriSessionConfig config) async {
    expect(config.generation, generation);
    owner = config.uid;
    publications++;
  }

  @override
  Future<List<SiriTelemetryRecord>> takeTelemetry() async => [];
}

class _RefreshHost extends _ColdOwnerHost {
  _RefreshHost(super.owner);

  @override
  Future<bool> isEnabled() async => true;
  @override
  Future<SiriPendingRoute?> takePendingRoute() async => null;
  @override
  Future<void> reconcileTasks(String uid, List<SiriTask> rows, bool includeCompleted) async {}
  @override
  Future<void> reconcileConversations(String uid, List<SiriConversation> rows, int? coveredAfterMs) async {}
  @override
  Future<void> reconcileMemories(String uid, List<SiriMemory> rows) async {}
}

class _HungIndexHost extends SiriIndexApi {
  final release = Completer<void>();
  int calls = 0;

  @override
  Future<void> deleteEntities(String uid, String type, List<String> ids) async {
    calls++;
    await release.future;
  }
}

class _RefusingHost extends _CooldownHost {
  @override
  Future<void> deleteEntities(String uid, String type, List<String> ids) async => throw StateError('refused');
}

class _CooldownHost extends RecordingSiriHost {
  final firstDelete = Completer<void>();
  final deletions = <(String, String, List<String>)>[];
  int calls = 0;
  int repairs = 0;
  int repairFailuresRemaining = 0;
  int memoryReconciles = 0;
  int taskReconciles = 0;
  int conversationReconciles = 0;

  @override
  Future<void> deleteEntities(String uid, String type, List<String> ids) async {
    calls++;
    if (calls == 1) await firstDelete.future;
    deletions.add((uid, type, ids));
  }

  @override
  Future<void> reconcileMemories(String uid, List<SiriMemory> rows) async {
    memoryReconciles++;
    await super.reconcileMemories(uid, rows);
  }

  @override
  Future<void> reconcileTasks(String uid, List<SiriTask> rows, bool includeCompleted) async {
    taskReconciles++;
    tasks = rows;
  }

  @override
  Future<void> reconcileConversations(String uid, List<SiriConversation> rows, int? coveredAfterMs) async {
    conversationReconciles++;
    conversations = rows;
  }

  @override
  Future<void> repairOwnerIndex(String uid) async {
    repairs++;
    if (repairFailuresRemaining > 0) {
      repairFailuresRemaining--;
      throw StateError('Spotlight removal failed');
    }
    memories = [];
    tasks = [];
    conversations = [];
  }

  @override
  Future<int> wipe() async => 1;

  @override
  Future<void> publishSessionConfig(SiriSessionConfig config) async {}

  @override
  Future<List<SiriTelemetryRecord>> takeTelemetry() async => [];
}

class _TelemetryDrainHost extends SiriIndexApi {
  _TelemetryDrainHost(this.pending);

  final List<SiriTelemetryRecord> pending;
  int takes = 0;

  @override
  Future<List<SiriTelemetryRecord>> takeTelemetry() async {
    takes++;
    final rows = List<SiriTelemetryRecord>.of(pending);
    pending.clear();
    return rows;
  }
}

class _PendingRouteHost extends SiriIndexApi {
  SiriPendingRoute? pending;
  final acknowledgments = <bool>[];

  @override
  Future<SiriPendingRoute?> takePendingRoute() async => pending;

  @override
  Future<void> finishPendingRoute(String route, String uid, int generation, bool delivered) async {
    expect((route, uid, generation), (pending?.route, pending?.uid, pending?.generation));
    acknowledgments.add(delivered);
    if (delivered) pending = null;
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('pending Spotlight route is acknowledged only after its exact owner route opens', () async {
    final host = _PendingRouteHost()
      ..pending = SiriPendingRoute(route: '/conversation/c-1', uid: 'owner-a', generation: 4);
    final seen = <(String, String, int)>[];
    var delivered = false;
    final siri = SiriIntegration.forTest(
      host,
      'owner-a',
      routeOpener: (route, uid, generation) async {
        seen.add((route, uid, generation));
        return delivered;
      },
    );

    await siri.deliverPendingRoute();
    expect(host.acknowledgments, [false]);
    expect(host.pending, isNotNull);
    delivered = true;
    await siri.deliverPendingRoute();
    expect(host.acknowledgments, [false, true]);
    expect(host.pending, isNull);
    expect(seen, [('/conversation/c-1', 'owner-a', 4), ('/conversation/c-1', 'owner-a', 4)]);
  });

  test('native openChat telemetry maps to the registered Siri intent', () {
    final intent = siri_events.SiriIntentPerformedIntent.values.singleWhere((value) => value.name == 'openChat');
    expect(intent.wireName, 'open_chat');
    expect(siri_events.SiriIntentPerformedInvokedVia.appIntent.wireName, 'app_intent');
    expect(siri_events.SiriIntentPerformedInvokedVia.userActivity.wireName, 'user_activity');
  });

  test('launch telemetry drain waits for the analytics identity bind', () async {
    AnalyticsManager.resetForTesting();
    addTearDown(AnalyticsManager.resetForTesting);
    final host = _TelemetryDrainHost([
      SiriTelemetryRecord(
        kind: 'intent',
        intent: 'askOmi',
        outcome: 'ok',
        latencyMs: 5,
        entityCounts: 0,
        entryPath: 'unknown',
      ),
    ]);
    final siri = SiriIntegration.forTest(host, 'owner-a');

    expect(AnalyticsManager.identityKnown, isFalse, reason: 'cold start must begin unbound');
    siri.installEvents();
    await Future<void>.delayed(Duration.zero);
    expect(
      host.takes,
      0,
      reason: 'the destructive native drain must not run before identity binding'
          ' would discard the emitted events',
    );

    AnalyticsManager().bindIdentity('owner-a');
    await Future<void>.delayed(Duration.zero);
    await Future<void>.delayed(Duration.zero);
    expect(host.takes, 1, reason: 'the buffered launch telemetry drains once identity is bound');
  });

  test('launch telemetry drains immediately when identity is already bound', () async {
    AnalyticsManager.resetForTesting();
    addTearDown(AnalyticsManager.resetForTesting);
    AnalyticsManager().bindIdentity('owner-a');
    final host = _TelemetryDrainHost([
      SiriTelemetryRecord(
        kind: 'intent',
        intent: 'askOmi',
        outcome: 'ok',
        latencyMs: 5,
        entityCounts: 0,
        entryPath: 'unknown',
      ),
    ]);
    final siri = SiriIntegration.forTest(host, 'owner-a');

    siri.installEvents();
    await Future<void>.delayed(Duration.zero);
    expect(host.takes, 1);
  });

  test('removal repair retries keep a capped interval without a terminal attempt', () {
    const base = Duration(seconds: 1);
    expect(siriRemovalRetryDelay(base, 0), const Duration(seconds: 1));
    expect(siriRemovalRetryDelay(base, 8), const Duration(seconds: 256));
    expect(siriRemovalRetryDelay(base, 9), const Duration(seconds: 256));
    expect(siriRemovalRetryDelay(const Duration(seconds: 2), 100), const Duration(minutes: 5));
  });

  test('a hung native index call releases the Dart queue and starts a cooldown', () async {
    final host = _HungIndexHost();
    addTearDown(() => host.release.complete());
    final siri = SiriIntegration.forTest(host, 'owner-a', nativeTimeout: const Duration(milliseconds: 20));

    siri.queueDelete('memory', 'first');
    await siri.drainIndexForTest().timeout(const Duration(seconds: 1));
    siri.queueDelete('memory', 'second');
    await siri.drainIndexForTest().timeout(const Duration(seconds: 1));
    expect(host.calls, 1, reason: 'cooldown must not pile up calls behind a wedged native operation');
  });

  test('delete and newly locked memory submitted during cooldown reach Spotlight after cooldown', () {
    fakeAsync((time) {
      final host = _CooldownHost();
      final date = DateTime.now();
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        nativeTimeout: const Duration(milliseconds: 20),
        indexCooldown: const Duration(milliseconds: 80),
      );
      siri.queueDelete('memory', 'timed-out');
      time.flushMicrotasks();
      time.elapse(const Duration(milliseconds: 20));
      siri.queueDelete('memory', 'confirmed-delete');
      siri.queueDeleteMany('task', ['confirmed-batch-delete']);
      siri.queueUpsertMemories([
        Memory(
          id: 'newly-locked',
          uid: 'owner-a',
          content: 'Private',
          category: MemoryCategory.manual,
          createdAt: date,
          updatedAt: date,
          visibility: MemoryVisibility.private,
          isLocked: true,
        ),
      ]);
      time.flushMicrotasks();
      expect(host.calls, 1);
      // Advance timers and the cooldown clock together, without CI scheduling races.
      time.elapse(const Duration(milliseconds: 130));
      time.flushMicrotasks();
      expect(
        host.deletions.where((call) => call.$1 == 'owner-a' && call.$2 == 'memory').expand((call) => call.$3),
        containsAll(['confirmed-delete', 'newly-locked']),
      );
      expect(
        host.deletions.where((call) => call.$1 == 'owner-a' && call.$2 == 'task').expand((call) => call.$3),
        contains('confirmed-batch-delete'),
      );
      host.firstDelete.complete();
      time.flushMicrotasks();
    });
  });

  test('latest authoritative reconciliation for each type survives cooldown', () {
    fakeAsync((time) {
      final host = _CooldownHost();
      final date = DateTime.now();
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        nativeTimeout: const Duration(milliseconds: 20),
        indexCooldown: const Duration(milliseconds: 80),
      );
      siri.queueDelete('memory', 'trigger-timeout');
      time.flushMicrotasks();
      time.elapse(const Duration(milliseconds: 20));
      Memory memory(String id) => Memory(
            id: id,
            uid: 'owner-a',
            content: id,
            category: MemoryCategory.manual,
            createdAt: date,
            updatedAt: date,
            visibility: MemoryVisibility.private,
          );
      ActionItemWithMetadata task(String id) =>
          ActionItemWithMetadata(id: id, description: id, completed: false, createdAt: date);
      ServerConversation conversation(String id) => ServerConversation(
            id: id,
            createdAt: date,
            structured: Structured(id, id),
            status: ConversationStatus.completed,
          );
      unawaited(siri.reconcileMemories([memory('obsolete')]));
      time.flushMicrotasks();
      unawaited(siri.reconcileMemories([memory('current')]));
      time.flushMicrotasks();
      unawaited(siri.reconcileTasks([task('obsolete')], includeCompleted: true));
      time.flushMicrotasks();
      unawaited(siri.reconcileTasks([task('current')], includeCompleted: true));
      time.flushMicrotasks();
      unawaited(siri.reconcileConversations([conversation('obsolete')]));
      time.flushMicrotasks();
      unawaited(siri.reconcileConversations([conversation('current')]));
      time.flushMicrotasks();
      expect(host.memoryReconciles, 0);
      expect(host.taskReconciles, 0);
      expect(host.conversationReconciles, 0);
      // Advance timers and the cooldown clock together, without CI scheduling races.
      time.elapse(const Duration(milliseconds: 130));
      time.flushMicrotasks();
      expect(host.memories.map((row) => row.id), ['current']);
      expect(host.tasks.map((row) => row.id), ['current']);
      expect(host.conversations.map((row) => row.id), ['current']);
      expect(host.memoryReconciles, 1);
      expect(host.taskReconciles, 1);
      expect(host.conversationReconciles, 1);
      host.firstDelete.complete();
      time.flushMicrotasks();
    });
  });

  test('removal ledger cap requests an owner repair and fresh traversal', () {
    fakeAsync((time) {
      final host = _CooldownHost();
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        taskPageFetcher: ({required limit, required offset, required completed}) async =>
            const ApiSuccess(ActionItemsResponse(actionItems: [], hasMore: false)),
        conversationPageFetcher: ({required limit, required offset, required startDate}) async =>
            const ApiSuccess<List<ServerConversation>>([]),
        memoryPageFetcher: ({required limit, required offset, cursor}) async => const GetMemoriesResult([], true),
      );
      siri.queueDeleteMany('memory', List.generate(257, (i) => 'private-$i'));
      time.flushMicrotasks();
      expect(host.repairs, 1);
      time.elapse(const Duration(milliseconds: 30));
      time.flushMicrotasks();
      expect(host.memoryReconciles, 1, reason: 'repair refills from a fresh complete snapshot');
      expect(host.calls, 0, reason: 'an oversized id ledger is replaced by an owner index wipe');
    });
  });

  test('failed owner repair keeps the obligation and retries after cooldown', () {
    fakeAsync((time) {
      final host = _CooldownHost()..repairFailuresRemaining = 1;
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        retryBase: const Duration(milliseconds: 20),
        taskPageFetcher: ({required limit, required offset, required completed}) async =>
            const ApiSuccess(ActionItemsResponse(actionItems: [], hasMore: false)),
        conversationPageFetcher: ({required limit, required offset, required startDate}) async =>
            const ApiSuccess<List<ServerConversation>>([]),
        memoryPageFetcher: ({required limit, required offset, cursor}) async => const GetMemoriesResult([], true),
      );
      siri.queueDeleteMany('memory', List.generate(257, (i) => 'private-$i'));
      time.flushMicrotasks();
      expect(host.repairs, 1);
      expect(host.memoryReconciles, 0);
      time.elapse(const Duration(milliseconds: 100));
      time.flushMicrotasks();
      expect(host.repairs, 2);
      expect(host.memoryReconciles, 1);
    });
  });

  test('pending removals from the old account are discarded on account change', () {
    fakeAsync((time) {
      final host = _CooldownHost();
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        nativeTimeout: const Duration(milliseconds: 20),
        indexCooldown: const Duration(milliseconds: 80),
        sessionConfig: (user, token, generation) => SiriSessionConfig(
          uid: user.uid,
          generation: generation,
          baseUrl: 'http://127.0.0.1:8977',
          profile: 'local_dev',
          appVersion: 'test',
          appBuild: '0',
          deviceIdHash: 'test',
          token: token.token,
          tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
        ),
      );
      siri.queueDelete('memory', 'timed-out');
      time.flushMicrotasks();
      time.elapse(const Duration(milliseconds: 20));
      siri.queueDelete('memory', 'old-private');
      time.flushMicrotasks();
      unawaited(siri.accountChanged(_RaceUser('owner-b')));
      time.flushMicrotasks();
      time.elapse(const Duration(milliseconds: 130));
      time.flushMicrotasks();
      expect(host.deletions.where((call) => call.$3.contains('old-private')), isEmpty);
      host.firstDelete.complete();
      time.flushMicrotasks();
    });
  });

  test('same-owner session refresh retains pending removals', () {
    fakeAsync((time) {
      final host = _CooldownHost();
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        nativeTimeout: const Duration(milliseconds: 20),
        indexCooldown: const Duration(milliseconds: 80),
        sessionConfig: (user, token, generation) => SiriSessionConfig(
          uid: user.uid,
          generation: generation,
          baseUrl: 'http://127.0.0.1:8977',
          profile: 'local_dev',
          appVersion: 'test',
          appBuild: '0',
          deviceIdHash: 'test',
          token: token.token,
          tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
        ),
      );
      siri.queueDelete('memory', 'timed-out');
      time.flushMicrotasks();
      time.elapse(const Duration(milliseconds: 20));
      siri.queueDelete('memory', 'still-private');
      time.flushMicrotasks();
      unawaited(siri.accountChanged(_RaceUser('owner-a')));
      time.flushMicrotasks();
      time.elapse(const Duration(milliseconds: 130));
      time.flushMicrotasks();
      expect(host.deletions.where((call) => call.$3.contains('still-private')), isNotEmpty);
      host.firstDelete.complete();
      time.flushMicrotasks();
    });
  });

  test('iOS reindex callbacks do not bypass the owner-fenced Spotlight queue', () {
    final source = File('ios/Runner/SiriIntegration/SiriEntities.swift').readAsStringSync();
    for (final name in ['ConversationQuery', 'MemoryQuery', 'TaskQuery']) {
      final start = source.indexOf('struct $name: IndexedEntityQuery');
      expect(start, greaterThanOrEqualTo(0), reason: name);
      final end = source.indexOf('\n}', start);
      final query = source.substring(start, end);
      expect(query.contains('CSSearchableIndex(name:'), isFalse, reason: name);
      expect(query.contains('SiriSnapshotStore.shared.reindex'), isTrue, reason: name);
    }
  });
  TestWidgetsFlutterBinding.ensureInitialized();
  final now = DateTime.now();

  test('cold launch with the same owner retains the native index and generation', () async {
    final host = _ColdOwnerHost('owner-race');
    final siri = SiriIntegration.forTest(
      host,
      'owner-race',
      coldStart: true,
      sessionConfig: (user, token, generation) => SiriSessionConfig(
        uid: user.uid,
        generation: generation,
        baseUrl: 'http://127.0.0.1:8977',
        profile: 'local_dev',
        appVersion: 'test',
        appBuild: '0',
        deviceIdHash: 'test',
        token: token.token,
        tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
      ),
    );

    await siri.accountChanged(_RaceUser());
    expect(host.wipes, 0);
    expect(host.owner, 'owner-race');
    expect(host.publications, 1);
  });

  test('cold launch with a changed owner wipes the prior index before binding', () async {
    final host = _ColdOwnerHost('old-owner');
    final siri = SiriIntegration.forTest(
      host,
      'owner-race',
      coldStart: true,
      sessionConfig: (user, token, generation) => SiriSessionConfig(
        uid: user.uid,
        generation: generation,
        baseUrl: 'http://127.0.0.1:8977',
        profile: 'local_dev',
        appVersion: 'test',
        appBuild: '0',
        deviceIdHash: 'test',
        token: token.token,
        tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
      ),
    );

    await siri.accountChanged(_RaceUser());
    expect(host.wipes, 1);
    expect(host.owner, 'owner-race');
    expect(host.publications, 1);
  });

  group('the daily owner-wide refresh', () {
    late int requests;
    late bool online;

    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      requests = 0;
      online = true;
    });

    // A process start: nothing in memory, the native index and preferences as the last one left them.
    void launch(FakeAsync time, _ColdOwnerHost host, {String uid = 'owner-race'}) {
      final siri = SiriIntegration.forTest(
        host,
        uid,
        coldStart: true,
        sessionConfig: (user, token, generation) => SiriSessionConfig(
          uid: user.uid,
          generation: generation,
          baseUrl: 'http://127.0.0.1:8977',
          profile: 'local_dev',
          appVersion: 'test',
          appBuild: '0',
          deviceIdHash: 'test',
          token: token.token,
          tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
        ),
        taskPageFetcher: ({required limit, required offset, required completed}) async {
          requests++;
          return const ApiSuccess(ActionItemsResponse(actionItems: [], hasMore: false));
        },
        conversationPageFetcher: ({required limit, required offset, required startDate}) async {
          requests++;
          return online
              ? const ApiSuccess<List<ServerConversation>>([])
              : const ApiFailure<List<ServerConversation>>(ApiProblem(ApiProblemKind.transport));
        },
        memoryPageFetcher: ({required limit, required offset, cursor}) async {
          requests++;
          return const GetMemoriesResult([], true);
        },
      );
      requests = 0;
      unawaited(siri.accountChanged(_RaceUser(uid)));
      time.elapse(const Duration(seconds: 5));
    }

    test('runs once for an account however often the app starts that day', () {
      fakeAsync((time) {
        final host = _RefreshHost('owner-race');
        launch(time, host);
        expect(requests, 4);
        launch(time, host);
        expect(requests, 0);
        time.elapse(const Duration(hours: 23));
        launch(time, host);
        expect(requests, 0);
        time.elapse(const Duration(hours: 1));
        launch(time, host);
        expect(requests, 4);
        expect(host.wipes, 0);
      });
    });

    test('a page that never answered leaves the next launch to try again', () {
      fakeAsync((time) {
        final host = _RefreshHost('owner-race');
        online = false;
        launch(time, host);
        online = true;
        launch(time, host);
        expect(requests, 4);
        launch(time, host);
        expect(requests, 0);
      });
    });

    test('an index the phone emptied is filled again at once', () {
      fakeAsync((time) {
        final host = _RefreshHost('owner-race');
        launch(time, host);
        host.owner = null;
        launch(time, host);
        expect(host.wipes, 1);
        expect(requests, 4);
        launch(time, host, uid: 'owner-b');
        expect(requests, 4);
      });
    });
  });

  test('thousands of rows that left the index are removed in one call, without wiping it', () {
    fakeAsync((time) {
      final host = _CooldownHost()..firstDelete.complete();
      final siri = SiriIntegration.forTest(host, 'owner-a');
      final old = DateTime.now().subtract(const Duration(days: 90));
      siri.queueUpsertTasks([
        for (var i = 0; i < 5000; i++)
          ActionItemWithMetadata(id: 'old-$i', description: 'x', completed: true, completedAt: old, createdAt: old),
      ]);
      time.elapse(const Duration(minutes: 1));
      expect(host.repairs, 0);
      expect(host.deletions, hasLength(1));
      expect(host.deletions.single.$3, hasLength(5000));
    });
  });

  test('removals the phone keeps refusing still end in an owner repair', () {
    fakeAsync((time) {
      final host = _RefusingHost();
      final siri = SiriIntegration.forTest(
        host,
        'owner-a',
        taskPageFetcher: ({required limit, required offset, required completed}) async =>
            const ApiSuccess(ActionItemsResponse(actionItems: [], hasMore: false)),
        conversationPageFetcher: ({required limit, required offset, required startDate}) async =>
            const ApiSuccess<List<ServerConversation>>([]),
        memoryPageFetcher: ({required limit, required offset, cursor}) async => const GetMemoriesResult([], true),
      );
      unawaited(siri.deleteMany('task', List.generate(257, (i) => 'gone-$i')));
      time.elapse(const Duration(minutes: 1));
      expect(host.repairs, 1);
    });
  });

  test('Siri starts and stops device listening only when needed', () async {
    var listening = false;
    var starts = 0;
    var stops = 0;
    final siri = SiriIntegration.forTest(
      RecordingSiriHost(),
      'owner-device',
      listeningCapture: (
        start: () async {
          listening = true;
          starts++;
        },
        stop: () async {
          listening = false;
          stops++;
        },
        listening: () => listening,
      ),
    );

    await siri.setListening(true);
    await siri.setListening(true);
    expect(starts, 1);
    await siri.setListening(false);
    await siri.setListening(false);
    expect(stops, 1);
  });

  test('Siri does not report success when the start leaves capture idle', () async {
    final siri = SiriIntegration.forTest(
      RecordingSiriHost(),
      'owner-device',
      listeningCapture: (
        start: () async {},
        stop: () async => fail('capture was already idle'),
        listening: () => false,
      ),
    );

    await expectLater(
      siri.setListening(true),
      throwsA(isA<PlatformException>().having((error) => error.code, 'code', 'recording_off')),
    );
  });

  test('sign-out ordered after an in-flight native session publication', () async {
    final host = _RaceHost();
    final siri = SiriIntegration.forTest(
      host,
      'owner-race',
      sessionConfig: (user, token, generation) => SiriSessionConfig(
        uid: user.uid,
        generation: generation,
        baseUrl: 'http://127.0.0.1:8977',
        profile: 'local_dev',
        appVersion: 'test',
        appBuild: '0',
        deviceIdHash: 'test',
        token: token.token,
        tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
      ),
    );
    final signingIn = siri.accountChanged(_RaceUser());
    await host.publishStarted.future.timeout(const Duration(seconds: 5));
    final signingOut = siri.accountChanged(null);
    host.releasePublish.complete();
    await Future.wait([signingIn, signingOut]);
    expect(host.owner, isNull);
  });

  test('sign-out fence bypasses a stuck native publication', () async {
    final host = _RaceHost();
    final siri = SiriIntegration.forTest(
      host,
      'owner-race',
      sessionConfig: (user, token, generation) => SiriSessionConfig(
        uid: user.uid,
        generation: generation,
        baseUrl: 'http://127.0.0.1:8977',
        profile: 'local_dev',
        appVersion: 'test',
        appBuild: '0',
        deviceIdHash: 'test',
        token: token.token,
        tokenExpiresAtMs: token.expirationTime?.millisecondsSinceEpoch,
      ),
    );
    final signingIn = siri.accountChanged(_RaceUser());
    await host.publishStarted.future.timeout(const Duration(seconds: 5));
    final preparing = siri.prepareForSignOut();
    await Future<void>.delayed(Duration.zero);
    expect(host.events, ['pending-wipe']);
    host.releasePublish.complete();
    await Future.wait([signingIn, preparing]);
    expect(host.events, ['pending-wipe', 'publish']);
    expect(host.owner, isNull);
  });

  test('a hung Pigeon preparation releases the native queue for callback wipe', () async {
    final host = _RaceHost()..hangPreparation = true;
    final siri = SiriIntegration.forTest(host, 'owner-race', prepareTimeout: const Duration(milliseconds: 20));
    await expectLater(siri.prepareForSignOut(), throwsA(isA<TimeoutException>()));
    await siri.accountChanged(null).timeout(const Duration(seconds: 1));
    expect(host.events, ['pending-wipe']);
    expect(host.owner, isNull);
  });

  test('conversation projection sorts newest and excludes old or unfinished rows', () async {
    final host = RecordingSiriHost();
    final siri = SiriIntegration.forTest(host, 'owner-a');
    ServerConversation conversation(
      String id,
      int ageDays, {
      ConversationStatus status = ConversationStatus.completed,
    }) =>
        ServerConversation(
          id: id,
          createdAt: now.subtract(Duration(days: ageDays)),
          structured: Structured('Title $id', 'Summary $id'),
          status: status,
        );

    await siri.upsertConversations([
      conversation('older', 10),
      conversation('unfinished', 1, status: ConversationStatus.processing),
      conversation('too-old', 181),
      conversation('newest', 1),
    ]);

    expect(host.owner, 'owner-a');
    expect(host.conversations.map((row) => row.id), ['newest', 'older']);
    expect(host.conversations.first.title, 'Title newest');
    await siri.upsertConversations([conversation('newest', 1, status: ConversationStatus.processing)]);
    expect(host.deletedType, 'conversation');
    expect(host.deletedIds, ['newest']);
  });

  test('Siri updates the same entry with its date when the next list omits its name', () async {
    final host = RecordingSiriHost();
    final siri = SiriIntegration.forTest(host, 'owner-a');
    final now = DateTime.now();
    final loaded = ServerConversation(
      id: 'one',
      createdAt: now,
      structured: Structured('Plans', ''),
      status: ConversationStatus.completed,
      transcriptSegments: [
        TranscriptSegment(
            id: 's',
            text: 'Pack the blue blanket for the picnic.',
            speaker: null,
            isUser: false,
            personId: null,
            start: 0,
            end: 1,
            translations: []),
      ],
    );
    await siri.upsertConversations([loaded]);
    expect(host.conversations.single.title, 'Plans');
    final row = ServerConversation(
      id: loaded.id,
      createdAt: now,
      structured: Structured('', ''),
      status: ConversationStatus.completed,
    ).keepingTranscriptOf(loaded);
    await siri.upsertConversations([row]);
    expect(host.conversations.single.id, loaded.id);
    expect(host.conversations.single.title, recordingFallbackTitle(row, SpeakerNames.contextFreeL10n()));
  });

  test('memory projection sorts newest and drops expired or deleted rows', () async {
    final host = RecordingSiriHost();
    final siri = SiriIntegration.forTest(host, 'owner-b');
    Memory memory(
      String id,
      int ageDays, {
      bool deleted = false,
      DateTime? invalidAt,
      DateTime? expiresAt,
      MemoryLayer? layer = MemoryLayer.longTerm,
    }) =>
        Memory(
          id: id,
          uid: 'owner-b',
          content: 'Content $id',
          category: MemoryCategory.manual,
          createdAt: now.subtract(Duration(days: ageDays)),
          updatedAt: now,
          visibility: MemoryVisibility.private,
          deleted: deleted,
          invalidAt: invalidAt,
          expiresAt: expiresAt,
          layer: layer,
          layerIsExplicit: true,
        );

    await siri.upsertMemories([
      memory('older', 10),
      memory('expired', 2, invalidAt: now.subtract(const Duration(days: 1))),
      memory('compat-expired', 2, expiresAt: now.subtract(const Duration(days: 1))),
      memory('deleted', 1, deleted: true),
      memory('archived', 0, layer: MemoryLayer.archive),
      memory('newest', 0, expiresAt: now.add(const Duration(days: 1)), invalidAt: now.add(const Duration(days: 2))),
    ]);

    expect(host.owner, 'owner-b');
    expect(host.memories.map((row) => row.id), ['newest', 'older']);
    expect(host.memories.first.content, 'Content newest');
    expect(host.memories.first.expiresAtMs, now.add(const Duration(days: 1)).millisecondsSinceEpoch);
    await siri.upsertMemories([memory('newest', 0, layer: MemoryLayer.archive)]);
    expect(host.deletedType, 'memory');
    expect(host.deletedIds, ['newest']);
  });

  test('old-owner memory rows cannot clear the new owner snapshot', () async {
    final host = RecordingSiriHost();
    final siri = SiriIntegration.forTest(host, 'owner-b');
    await siri.reconcileMemories([
      Memory(
        id: 'old-owner-memory',
        uid: 'owner-a',
        content: 'Private',
        category: MemoryCategory.manual,
        createdAt: now,
        updatedAt: now,
        visibility: MemoryVisibility.private,
      ),
    ]);
    expect(host.reconciledMemories, isFalse);
  });

  test('task projection keeps active tasks and recent completions with owner UID', () async {
    final host = RecordingSiriHost();
    final siri = SiriIntegration.forTest(host, 'owner-c');
    ActionItemWithMetadata task(String id, bool completed, DateTime? completedAt) => ActionItemWithMetadata(
          id: id,
          description: 'Task $id',
          completed: completed,
          createdAt: now.subtract(const Duration(days: 45)),
          completedAt: completedAt,
        );

    await siri.upsertTasks([
      task('active', false, null),
      task('recent', true, now.subtract(const Duration(days: 1))),
      task('expired', true, now.subtract(const Duration(days: 31))),
    ]);
    expect(host.owner, 'owner-c');
    expect(host.tasks.map((row) => row.id), ['active', 'recent']);
    expect(host.tasks.last.completed, isTrue);

    await siri.upsertTasks([task('active', false, null).copyWith(status: 'cancelled')]);
    expect(host.deletedType, 'task');
    expect(host.deletedIds, ['active']);

    await siri.delete('task', 'active');
    expect(host.owner, 'owner-c');
    expect(host.deletedType, 'task');
    expect(host.deletedIds, ['active']);
  });

  test('Siri eligibility decision table covers every private-state field', () {
    final date = now.subtract(const Duration(days: 1));
    Memory memory({
      bool deleted = false,
      bool dismissed = false,
      bool locked = false,
      bool siriVisibilityValid = true,
      bool? userReview,
      MemoryLayer? layer = MemoryLayer.longTerm,
      bool layerIsExplicit = true,
      DateTime? invalidAt,
      String? ledgerStatus,
      String? supersededBy,
    }) =>
        Memory(
          id: 'memory',
          uid: 'owner',
          content: 'Visible',
          category: MemoryCategory.manual,
          createdAt: date,
          updatedAt: now,
          visibility: MemoryVisibility.private,
          deleted: deleted,
          isDismissed: dismissed,
          isLocked: locked,
          siriVisibilityValid: siriVisibilityValid,
          userReview: userReview,
          layer: layer,
          layerIsExplicit: layerIsExplicit,
          invalidAt: invalidAt,
          ledgerStatus: ledgerStatus,
          supersededBy: supersededBy,
        );
    final memoryCases = <(String, Memory, bool)>[
      ('eligible', memory(), true),
      ('empty id', memory()..id = '', false),
      ('missing tier', memory(layer: null, layerIsExplicit: false), true),
      ('unproven tier', memory(layerIsExplicit: false), true),
      ('deleted', memory(deleted: true), false),
      ('dismissed', memory(dismissed: true), false),
      ('locked', memory(locked: true), false),
      ('only for its owner', memory()..ownerOnly = true, false),
      ('rejected', memory(userReview: false), false),
      ('archive', memory(layer: MemoryLayer.archive), false),
      ('expired', memory(invalidAt: date), false),
      ('superseded status', memory(ledgerStatus: 'superseded'), false),
      ('superseded target', memory(supersededBy: 'replacement'), false),
      ('unknown visibility', memory(siriVisibilityValid: false), false),
    ];
    for (final (name, row, expected) in memoryCases) {
      expect(siriMemoryIsIndexable(row, now), expected, reason: name);
    }
    expect(
      Memory.fromJson(memory(dismissed: true).toJson()).isDismissed,
      isTrue,
      reason: 'wire dismissal must survive the Dart adapter',
    );

    ServerConversation conversation({
      String id = 'conversation',
      bool deleted = false,
      bool discarded = false,
      bool locked = false,
      bool siriVisibilityValid = true,
      ConversationStatus status = ConversationStatus.completed,
      DateTime? createdAt,
    }) =>
        ServerConversation(
          id: id,
          createdAt: createdAt ?? date,
          structured: Structured('Title', 'Summary'),
          deleted: deleted,
          discarded: discarded,
          isLocked: locked,
          siriVisibilityValid: siriVisibilityValid,
          status: status,
        );
    final conversationCases = <(String, ServerConversation, bool)>[
      ('eligible', conversation(), true),
      ('empty id', conversation(id: ''), false),
      ('deleted', conversation(deleted: true), false),
      ('discarded', conversation(discarded: true), false),
      ('locked', conversation(locked: true), false),
      ('processing', conversation(status: ConversationStatus.processing), false),
      ('aged', conversation(createdAt: now.subtract(const Duration(days: 181))), false),
      ('unknown visibility', conversation(siriVisibilityValid: false), false),
    ];
    for (final (name, row, expected) in conversationCases) {
      expect(siriConversationIsIndexable(row, now), expected, reason: name);
    }

    final malformedMemory = Memory.fromJson({...memory().toJson(), 'visibility': 'future-value'});
    expect(
      malformedMemory.visibility,
      MemoryVisibility.public,
      reason: 'ordinary Memories UI keeps its pre-Siri fallback',
    );
    expect(siriMemoryIsIndexable(malformedMemory, now), isFalse);
    final malformedConversation = ServerConversation.fromJson({
      ...conversation().toJson(),
      'visibility': 'future-value',
    });
    expect(
      malformedConversation.visibility,
      ConversationVisibility.private_,
      reason: 'ordinary Conversations UI keeps its pre-Siri fallback',
    );
    expect(siriConversationIsIndexable(malformedConversation, now), isFalse);

    ActionItemWithMetadata task({
      String id = 'task',
      bool completed = false,
      bool locked = false,
      String status = 'active',
      String? supersededBy,
      DateTime? completedAt,
    }) =>
        ActionItemWithMetadata(
          id: id,
          description: 'Visible',
          createdAt: date,
          completed: completed,
          completedAt: completedAt,
          isLocked: locked,
          status: status,
          supersededBy: supersededBy,
        );
    final taskCases = <(String, ActionItemWithMetadata, bool)>[
      ('eligible', task(), true),
      (
        'omitted status wire default',
        ActionItemWithMetadata.fromJson({'id': 'legacy-task', 'description': 'Legacy task', 'completed': false}),
        true,
      ),
      ('empty id', task(id: ''), false),
      ('locked', task(locked: true), false),
      ('cancelled', task(status: 'cancelled'), false),
      ('unknown status', task(status: 'processing'), false),
      ('superseded', task(supersededBy: 'replacement'), false),
      ('recent completion', task(completed: true, completedAt: date), true),
      ('old completion', task(completed: true, completedAt: now.subtract(const Duration(days: 31))), false),
    ];
    for (final (name, row, expected) in taskCases) {
      expect(siriTaskIsIndexable(row, now), expected, reason: name);
    }
    expect(siriMemoryIsIndexable(memory(), now, owner: 'other-owner'), false, reason: 'account owner');
  });
}
