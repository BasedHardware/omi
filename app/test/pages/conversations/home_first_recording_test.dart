// The setup ends a new person's first recording before Home exists, and the server lists its
// conversation minutes later. Home has to show it on its own, and keep the sample until it does.
import 'dart:async';
import 'dart:convert';

import 'package:clock/clock.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations_v3.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/http/conversation_api_contract.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/conversation_v3.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/coordinators/provider_capture_external_actions.dart';
import 'package:omi/pages/conversations/widgets/conversation_list_item.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/conversation_provider.dart';
import 'package:omi/providers/conversations_v3_provider.dart';
import 'package:omi/providers/message_provider.dart';
import 'package:omi/providers/people_provider.dart';
import 'package:omi/providers/usage_provider.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/experiments/home_sample_conversation_gate.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/widgets/shimmer_with_timeout.dart';

import '../../support/typed_conversation_screen.dart';

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _PhoneSync {
  int getInFlightSeconds() => 0;
  List<dynamic> getSessionUnsyncedWals(int start) => const [];
  List<dynamic> getSessionWals(int start) => const [];
  Future<void> finalizeCurrentSession() async {}

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _Syncs {
  final phone = _PhoneSync();
}

class _WalService implements IWalService {
  final _syncs = _Syncs();

  @override
  dynamic getSyncs() => _syncs;

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

ServerConversation _row(String id,
    {ConversationTileState tile = ConversationTileState.done,
    bool hidden = false,
    bool recording = false,
    ConversationStatus? status,
    DateTime? endedBy,
    DateTime? from,
    DateTime? to}) {
  final start = from ?? clock.now().subtract(const Duration(minutes: 1));
  return ServerConversation(
    id: id,
    createdAt: start,
    startedAt: start,
    finishedAt: to ?? start.add(const Duration(seconds: 25)),
    status:
        status ?? (tile == ConversationTileState.live ? ConversationStatus.in_progress : ConversationStatus.completed),
    structured: Structured('Title $id', 'Overview', emoji: '💬', category: 'other'),
    v3: ConversationV3Fields(
        kind: 'conversation', recording: recording, tileState: tile, homeHidden: hidden, manualCutAt: endedBy),
  );
}

/// The app of a new person: the real capture, list and Home, over a server that answers from [rows].
class _World {
  List<ServerConversation> rows = [];
  bool offline = false;

  /// Only the live read is refused; the list still answers.
  ApiProblem? liveProblem;
  Completer<void>? held;
  String uid = 'new-1';
  bool foreground = true;

  /// The server keeps an End whose conversation it does not have yet, at this instant.
  bool storesEnd = false;
  DateTime? storedEndAt;

  /// Holds the server's answer to an End.
  Completer<void>? heldEnd;

  /// Reads of the recent rows only: what Home's tick spends.
  int recentReads = 0;

  late final ConversationProvider conversations = composeTypedConversationProvider(ConversationApi(
    baseUrl: 'http://fixture.invalid/',
    send: (request) async {
      final from = DateTime.tryParse(Uri.parse(request.url).queryParameters['start_date'] ?? '');
      if (from != null) recentReads++;
      await held?.future;
      if (offline) return http.Response('{}', 503);
      // As the server does: by when a conversation started, not by when it was listed.
      final rows = this.rows.where((row) => from == null || !row.startedAt!.isBefore(from));
      return http.Response.bytes(utf8.encode(jsonEncode([for (final row in rows) row.toJson()])), 200,
          headers: {'content-type': 'application/json; charset=utf-8'});
    },
  ));

  late final ConversationsV3Provider v3 = ConversationsV3Provider(
    uid: () => uid,
    cached: '$uid:1',
    foreground: () => foreground,
    fetchLive: () async {
      final problem = liveProblem ?? (offline ? const ApiProblem(ApiProblemKind.transport) : null);
      return problem == null
          ? const ApiSuccess(ConversationsLiveRead(v3: true, conversation: null))
          : ApiFailure(problem);
    },
  );

  final _messages = MessageProvider();
  final _people = PeopleProvider();
  final _usage = UsageProvider();

  late final CaptureProvider capture = CaptureProvider(
    walService: _WalService(),
    connectivity:
        CaptureConnectivityBoundary(initiallyConnected: true, changes: const Stream.empty(), isConnected: () => true),
    bleListeners: _NoopBle(),
    authBoundary: CaptureAuthBoundary(isSignedIn: () => false, refreshIdToken: () async => null),
    inProgressConversationLoader: () async {},
    localSegmentStore: LocalSegmentStore.disabled(),
    processInProgressOutcome: () async {
      if (!storesEnd) return const InProgressProcessOutcome(absence: ProcessAbsence.transport);
      final at = storedEndAt = clock.now();
      await heldEnd?.future;
      return InProgressProcessOutcome(absence: ProcessAbsence.notFound, endStoredAt: at);
    },
    externalActions: ProviderCaptureExternalActions(
      conversationProvider: conversations,
      messageProvider: _messages,
      peopleProvider: _people,
      usageProvider: _usage,
      conversationsV3: v3,
    ),
  );

  /// What the setup does when the person carries on: the End its recording is closed with.
  Future<void> endInSetup(WidgetTester tester) async {
    await capture.forceProcessingCurrentConversation();
    await tester.pump();
    expect(conversations.processingConversations, isEmpty, reason: 'the End was answered: no placeholder is left');
  }

  Future<void> openHome(WidgetTester tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(await buildTypedConversationScreen(conversations,
        captureProvider: capture, conversationsV3: v3, initializePreferences: false, requestInitialLoad: true));
    for (var i = 0; i < 4; i++) {
      await tester.pump(const Duration(milliseconds: 100));
    }
  }

  Future<void> close(WidgetTester tester) async {
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pump(const Duration(seconds: 1));
    capture.dispose();
    conversations.dispose();
    v3.dispose();
    _messages.dispose();
    _people.dispose();
    _usage.dispose();
  }
}

/// Time on Home, one tick of its 15 s read at a time.
Future<void> _wait(WidgetTester tester, Duration time) async {
  for (var left = time.inSeconds; left > 0; left -= 5) {
    await tester.pump(const Duration(seconds: 5));
    await tester.pump();
  }
}

final _sample = find.byKey(const ValueKey('home_sample_conversation_row'));
List<String> _shown(WidgetTester tester) =>
    tester.widgetList<ConversationListItem>(find.byType(ConversationListItem)).map((r) => r.conversation.id).toList();

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({'uid': 'new-1'});
    await SharedPreferencesUtil.init();
    HomeSampleConversationGate.debugSetFlag(true);
  });
  tearDown(HomeSampleConversationGate.debugReset);

  for (final after in const [Duration(seconds: 5), Duration(seconds: 60), Duration(seconds: 140)]) {
    testWidgets('listed ${after.inSeconds} s after Home opened: the row comes up alone and the sample leaves with it',
        (tester) async {
      final world = _World();
      await world.endInSetup(tester);
      await world.openHome(tester);
      expect(_sample, findsOneWidget);

      await _wait(tester, after);
      expect(_sample, findsOneWidget, reason: 'nothing real is on Home yet');

      world.rows = [_row('first')];
      await _wait(tester, const Duration(seconds: 15));
      expect(_shown(tester), ['first']);
      expect(_sample, findsNothing);

      // Found: Home stops looking.
      final reads = world.recentReads;
      await _wait(tester, const Duration(minutes: 5));
      expect(world.recentReads, reads);
      await world.close(tester);
    });
  }

  for (final (name, rows) in [
    ('nothing', () => <ServerConversation>[]),
    ('hidden rows only', () => [_row('hidden', hidden: true)]),
  ]) {
    testWidgets('never listed, Home has $name: 40 reads for each End, then none, and the sample stays', (tester) async {
      final world = _World()..rows = rows();
      await world.endInSetup(tester);
      await world.openHome(tester);
      await _wait(tester, const Duration(minutes: 30));
      expect(world.recentReads, 40);

      await world.endInSetup(tester);
      await _wait(tester, const Duration(minutes: 30));
      expect(world.recentReads, 80);
      expect(_sample, findsOneWidget);
      await world.close(tester);
    });
  }

  testWidgets('in the background nothing is read; the row comes up after the return', (tester) async {
    final world = _World();
    await world.endInSetup(tester);
    await world.openHome(tester);

    void enter(List<AppLifecycleState> states) {
      world.foreground = states.last == AppLifecycleState.resumed;
      states.forEach(tester.binding.handleAppLifecycleStateChanged);
    }

    enter([AppLifecycleState.inactive, AppLifecycleState.hidden, AppLifecycleState.paused]);
    final reads = world.recentReads;
    await _wait(tester, const Duration(minutes: 20));
    expect(world.recentReads, reads);

    world.rows = [_row('first')];
    enter([AppLifecycleState.hidden, AppLifecycleState.inactive, AppLifecycleState.resumed]);
    await _wait(tester, const Duration(seconds: 15));
    expect(_shown(tester), ['first']);
    await world.close(tester);
  });

  testWidgets('covered by another page nothing is read; the row comes up after the return', (tester) async {
    final world = _World();
    await world.endInSetup(tester);
    await world.openHome(tester);
    final navigator = tester.state<NavigatorState>(find.byType(Navigator).first);
    unawaited(navigator.push(MaterialPageRoute<void>(builder: (_) => const Scaffold(body: Text('Settings')))));
    await _wait(tester, const Duration(seconds: 5));
    final reads = world.recentReads;
    await _wait(tester, const Duration(minutes: 5));
    expect(world.recentReads, reads);

    world.rows = [_row('first')];
    navigator.pop();
    await _wait(tester, const Duration(seconds: 20));
    expect(_shown(tester), ['first']);
    await world.close(tester);
  });

  testWidgets('another account does not look for the first one\'s recording', (tester) async {
    final world = _World();
    await world.endInSetup(tester);
    world.uid = 'new-2';
    SharedPreferencesUtil().uid = 'new-2';
    await world.openHome(tester);
    await _wait(tester, const Duration(minutes: 5));
    expect(world.recentReads, 0);
    expect(_sample, findsOneWidget);
    await world.close(tester);
  });

  for (final (next, reads) in [('new-2', 0), ('new-1', 40)]) {
    testWidgets('signed out, then $next signs in: $reads reads', (tester) async {
      final world = _World();
      await world.endInSetup(tester);
      world.uid = SharedPreferencesUtil().uid = '';
      expect(world.v3.firstRecordingEndedAt, isNull);
      expect(world.v3.takeFirstRecordingRead(), isFalse);

      world.uid = SharedPreferencesUtil().uid = next;
      await world.openHome(tester);
      await _wait(tester, const Duration(minutes: 30));
      expect(world.recentReads, reads);
      await world.close(tester);
    });
  }

  testWidgets('the server refuses only the live read: the row still comes up', (tester) async {
    final world = _World()..liveProblem = const ApiProblem(ApiProblemKind.server, statusCode: 500);
    await world.endInSetup(tester);
    await world.openHome(tester);
    await _wait(tester, const Duration(minutes: 1));
    world.rows = [_row('first')];
    await _wait(tester, const Duration(seconds: 15));
    expect(_shown(tester), ['first']);
    await world.close(tester);
  });

  testWidgets('a person without a recording keeps the sample, and Home reads nothing extra', (tester) async {
    final world = _World();
    await world.openHome(tester);
    await _wait(tester, const Duration(minutes: 5));
    expect(world.recentReads, 0);
    expect(_sample, findsOneWidget);
    await world.close(tester);
  });

  testWidgets('a person with conversations: an End costs no read', (tester) async {
    final world = _World()..rows = [_row('older')];
    await world.endInSetup(tester);
    await world.openHome(tester);
    expect(_shown(tester), ['older']);
    await _wait(tester, const Duration(minutes: 5));
    expect(world.recentReads, 0);
    await world.close(tester);
  });

  testWidgets('a read under way or refused (offline) leaves the sample where it is', (tester) async {
    final world = _World();
    await world.endInSetup(tester);
    await world.openHome(tester);

    world.held = Completer<void>();
    await _wait(tester, const Duration(seconds: 45));
    expect(world.recentReads, 1, reason: 'one look at a time: a slow answer is not dropped for a new one');
    expect(world.conversations.isLoadingConversations, isTrue);
    expect(_sample, findsOneWidget);
    expect(find.byType(ShimmerWithTimeout), findsNothing);

    world.offline = true;
    world.held!.complete();
    world.held = null;
    await _wait(tester, const Duration(minutes: 1));
    expect(_sample, findsOneWidget);
    expect(find.byKey(const ValueKey('omi.conversations.error')), findsNothing);

    world
      ..offline = false
      ..rows = [_row('first')];
    await _wait(tester, const Duration(seconds: 30));
    expect(_shown(tester), ['first']);
    await world.close(tester);
  });

  for (final (name, row) in [
    ('still in progress', () => _row('open', tile: ConversationTileState.live)),
    ('hidden from Home', () => _row('hidden', hidden: true)),
  ]) {
    testWidgets('a conversation $name is not a row yet: the sample stays until one is', (tester) async {
      final world = _World()..rows = [row()];
      await world.endInSetup(tester);
      await world.openHome(tester);
      await _wait(tester, const Duration(seconds: 30));
      expect(_shown(tester), isEmpty);
      expect(_sample, findsOneWidget);

      world.rows = [_row('first'), row()];
      await _wait(tester, const Duration(seconds: 15));
      expect(_shown(tester), ['first']);
      expect(_sample, findsNothing);
      await world.close(tester);
    });
  }

  // Home has rows and is open and untouched. "Finishing up…" gives up two minutes after the End, and
  // the server lists that End's conversation only later.
  group('an End on Home, listed after Finishing up… has gone', () {
    final finishing = find.byKey(const Key('home_finishing'));

    Future<_World> endOnHome(WidgetTester tester) async {
      final world = _World()
        ..storesEnd = true
        ..rows = [_row('older')];
      await world.openHome(tester);
      await world.capture.forceProcessingCurrentConversation(manualFinish: true);
      await tester.pump();
      await tester.pump();
      expect(finishing, findsOneWidget);
      await _wait(tester, const Duration(minutes: 2, seconds: 5));
      expect(finishing, findsNothing);
      expect(_shown(tester), ['older']);
      return world;
    }

    // As the server lists it: with the End's instant, or, seen on 2026-12-26 for one that came three
    // minutes later, without it, going on at the End and with its last words after it.
    for (final marked in [true, false]) {
      testWidgets('its row comes up alone (marked with the End: $marked)', (tester) async {
        final world = await endOnHome(tester);
        await _wait(tester, const Duration(seconds: 55));

        // Another conversation in between is not the one this End closed.
        final end = world.storedEndAt!;
        final other = _row('other', endedBy: end.subtract(const Duration(minutes: 1)));
        world.rows = [other, ...world.rows];
        await _wait(tester, const Duration(seconds: 15));
        expect(_shown(tester), contains('other'));

        final ended = _row('ended',
            endedBy: marked ? end : null,
            from: end.subtract(const Duration(seconds: 95)),
            to: end.add(Duration(seconds: marked ? -10 : 15)));
        world.rows = [ended, ...world.rows];
        await _wait(tester, const Duration(seconds: 15));
        expect(_shown(tester), contains('ended'));

        final reads = world.recentReads;
        await _wait(tester, const Duration(minutes: 5));
        expect(world.recentReads, reads, reason: 'found: Home stops looking');
        await world.close(tester);
      });
    }

    ServerConversation closedBy(DateTime end, String id, {Duration length = const Duration(minutes: 1)}) =>
        _row(id, endedBy: end, from: end.subtract(length), to: end.subtract(const Duration(seconds: 5)));

    // The server lists by start and caps a conversation at two hours.
    for (final minutes in [90, 120]) {
      testWidgets('it began $minutes minutes before the End: its row comes up', (tester) async {
        final world = await endOnHome(tester);
        await _wait(tester, const Duration(minutes: 7));
        world.rows = [closedBy(world.storedEndAt!, 'long', length: Duration(minutes: minutes)), ...world.rows];
        await _wait(tester, const Duration(seconds: 15));
        expect(_shown(tester), contains('long'));
        await world.close(tester);
      });
    }

    for (final (first, second) in [('A', 'B'), ('B', 'A')]) {
      testWidgets('two Ends a minute apart, $first listed before $second: both rows come up', (tester) async {
        final world = _World()
          ..storesEnd = true
          ..rows = [_row('older')];
        await world.openHome(tester);
        final ends = <String, DateTime>{};
        for (final id in ['A', 'B']) {
          await world.capture.forceProcessingCurrentConversation(manualFinish: true);
          ends[id] = world.storedEndAt!;
          await _wait(tester, const Duration(minutes: 1));
        }
        await _wait(tester, const Duration(minutes: 2));
        for (final id in [first, second]) {
          world.rows = [closedBy(ends[id]!, id, length: const Duration(seconds: 50)), ...world.rows];
          await _wait(tester, const Duration(minutes: 2));
          expect(_shown(tester), contains(id));
        }
        final reads = world.recentReads;
        await _wait(tester, const Duration(minutes: 5));
        expect(world.recentReads, reads, reason: 'both found: Home stops looking');
        await world.close(tester);
      });
    }

    for (final (name, row) in [
      (
        'still in progress',
        (DateTime at) => _row('not it',
            tile: ConversationTileState.live, status: ConversationStatus.completed, endedBy: at, from: at)
      ),
      ('that is a recording', (DateTime at) => _row('not it', recording: true, endedBy: at, from: at)),
    ]) {
      testWidgets('a row $name is not the ended one', (tester) async {
        final world = await endOnHome(tester);
        final end = world.storedEndAt!;
        world.rows = [row(end), ...world.rows];
        await _wait(tester, const Duration(minutes: 1));
        expect(world.conversations.conversations.map((c) => c.id), contains('not it'));

        world.rows = [closedBy(end, 'ended'), ...world.rows];
        await _wait(tester, const Duration(seconds: 15));
        expect(_shown(tester), contains('ended'));
        await world.close(tester);
      });
    }

    // The first End gets its answer only after the second one was tapped.
    testWidgets('an End replaced before its answer: its row comes up', (tester) async {
      final world = _World()
        ..storesEnd = true
        ..rows = [_row('older')];
      await world.openHome(tester);
      final answer = world.heldEnd = Completer<void>();
      unawaited(world.capture.forceProcessingCurrentConversation(manualFinish: true));
      await _wait(tester, const Duration(seconds: 15));
      final a = world.storedEndAt!;
      world.heldEnd = null;
      await world.capture.forceProcessingCurrentConversation(manualFinish: true);
      await _wait(tester, const Duration(seconds: 5));
      final b = world.storedEndAt!;
      expect(b, isNot(a));
      answer.complete();
      world.rows = [closedBy(b, 'B', length: const Duration(seconds: 10)), ...world.rows];
      await _wait(tester, const Duration(minutes: 3));
      expect(_shown(tester), contains('B'));

      world.rows = [closedBy(a, 'A'), ...world.rows];
      await _wait(tester, const Duration(seconds: 15));
      expect(_shown(tester), contains('A'));
      await world.close(tester);
    });

    testWidgets('the look-back counts from the earliest End still missing', (tester) async {
      final world = await endOnHome(tester);
      final a = world.storedEndAt!;
      for (var i = 0; i < 3; i++) {
        await _wait(tester, const Duration(minutes: 8));
        await world.capture.forceProcessingCurrentConversation(manualFinish: true);
        world.rows = [closedBy(world.storedEndAt!, 'n$i'), ...world.rows];
      }
      await _wait(tester, const Duration(minutes: 1));
      expect(_shown(tester), contains('n2'));

      world.rows = [closedBy(a, 'A', length: const Duration(hours: 2)), ...world.rows];
      await _wait(tester, const Duration(seconds: 15));
      expect(world.conversations.conversations.map((c) => c.id), contains('A'));
      await world.close(tester);
    });

    testWidgets('an End that never gets a conversation stops costing reads after an hour', (tester) async {
      final world = await endOnHome(tester);
      final costs = <int>[];
      for (var i = 0; i < 12; i++) {
        final reads = world.recentReads;
        await world.capture.forceProcessingCurrentConversation(manualFinish: true);
        world.rows = [closedBy(world.storedEndAt!, 'n$i'), ...world.rows];
        await _wait(tester, const Duration(minutes: 8));
        costs.add(world.recentReads - reads);
      }
      expect(costs.first, greaterThan(25), reason: 'still looked for');
      expect(costs.skip(8), everyElement(lessThanOrEqualTo(2)));
      await world.close(tester);
    });

    for (final late in [false, true]) {
      testWidgets('several Ends, then another account (last End ${late ? 'late' : 'still finishing'}): none is kept',
          (tester) async {
        final world = await endOnHome(tester);
        for (var i = 0; i < 2; i++) {
          await world.capture.forceProcessingCurrentConversation(manualFinish: true);
          await _wait(tester, const Duration(seconds: 40));
        }
        if (late) await _wait(tester, const Duration(minutes: 2));
        expect(world.v3.awaitsLateEnd(const []), isTrue);

        world.uid = SharedPreferencesUtil().uid = 'new-2';
        final reads = world.recentReads;
        await _wait(tester, const Duration(minutes: 15));
        expect(world.v3.awaitsLateEnd(const []), isFalse);
        expect(world.recentReads, reads);
        await world.close(tester);
      });
    }

    for (final problem in [ApiProblemKind.transport, ApiProblemKind.authTransient]) {
      testWidgets('no network for 12 minutes (${problem.name}): nothing is spent and the row comes up after it',
          (tester) async {
        final world = await endOnHome(tester);
        world
          ..offline = true
          ..liveProblem = ApiProblem(problem)
          ..rows = [closedBy(world.storedEndAt!, 'ended'), ...world.rows];
        final reads = world.recentReads;
        await _wait(tester, const Duration(minutes: 12));
        expect(world.recentReads - reads, lessThanOrEqualTo(1));
        world
          ..offline = false
          ..liveProblem = null;
        await _wait(tester, const Duration(seconds: 30));
        expect(_shown(tester), contains('ended'));
        await world.close(tester);
      });
    }

    testWidgets('never listed: Home stops after a fixed number of reads', (tester) async {
      final world = await endOnHome(tester);
      final reads = world.recentReads;
      await _wait(tester, const Duration(minutes: 30));
      expect(world.recentReads - reads, inInclusiveRange(39, 40));
      await world.close(tester);
    });

    testWidgets('another account does not look for it', (tester) async {
      final world = await endOnHome(tester);
      world.uid = 'new-2';
      final reads = world.recentReads;
      await _wait(tester, const Duration(minutes: 5));
      expect(world.recentReads, reads);
      await world.close(tester);
    });
  });
}
