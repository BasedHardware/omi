import 'dart:async';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/http/api/conversations.dart';
import 'package:omi/backend/http/api_result.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/message.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/empty_recording_notice.dart';
import 'package:omi/services/capture/end_request_timing.dart';
import 'package:omi/services/capture/local_segment_store.dart';
import 'package:omi/services/wals/wal_interfaces.dart';
import 'package:omi/utils/reliability_experiments.dart';

import '../support/crashlytics_recorder.dart';

class _RecordingActions extends NoopCaptureExternalActions {
  final processing = <ServerConversation>[];
  final upserted = <ServerConversation>[];
  final ended = <(String, String?)>[];
  ServerConversation? manualFinishRow;
  bool? manualFinishFailed;
  ProcessAbsence? manualFinishAbsence;

  @override
  void onManualFinishStarted(ServerConversation placeholder, String? recordingId,
      {String? liveConversationId, String? captureId}) {
    manualFinishRow = placeholder;
  }

  @override
  void onManualFinishSettled(ServerConversation placeholder, InProgressProcessOutcome? outcome,
      {required bool showFailure}) {
    if (!identical(placeholder, manualFinishRow)) return;
    manualFinishFailed = outcome?.response?.conversation == null && showFailure;
    manualFinishAbsence = outcome?.absence;
  }

  @override
  void onEndAccepted(ServerConversation saved, {String? liveConversationId}) {
    ended.add((saved.id, liveConversationId));
  }

  @override
  void addProcessingConversation(ServerConversation conversation) {
    processing.removeWhere((item) => item.id == conversation.id);
    processing.add(conversation);
  }

  @override
  void removeProcessingConversation(String conversationId) {
    processing.removeWhere((item) => item.id == conversationId);
  }

  @override
  void upsertConversation(ServerConversation conversation) {
    upserted.add(conversation);
  }
}

class _GatedPhoneSync {
  _GatedPhoneSync(Completer<void> finalizeGate, {this.stampError, List<Completer<void>> laterFinalizeGates = const []})
      : finalizeGates = [finalizeGate, ...laterFinalizeGates];

  /// One gate per drain, in call order; later drains reuse the last gate.
  final List<Completer<void>> finalizeGates;
  final Object? stampError;
  var _finalizeCalls = 0;
  var stampCalls = 0;

  Future<void> finalizeCurrentSession() {
    final call = _finalizeCalls++;
    return finalizeGates[call < finalizeGates.length ? call : finalizeGates.length - 1].future;
  }

  /// (session start, conversation id) of every link the controller asked for, in order.
  final stamped = <(int, String)>[];

  Future<void> stampConversationId(int start, String id, {String? recordingSessionId}) async {
    stampCalls++;
    stamped.add((start, id));
    if (stampError != null) throw stampError!;
  }

  int getInFlightSeconds() => 0;

  List<dynamic> getSessionUnsyncedWals(int start) => const [];
}

class _Syncs {
  _Syncs(this.phone);
  final _GatedPhoneSync phone;
}

class _GatedWal implements IWalService {
  _GatedWal(this.phone);
  final _GatedPhoneSync phone;

  @override
  dynamic getSyncs() => _Syncs(phone);

  @override
  dynamic noSuchMethod(Invocation invocation) => null;
}

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _ThrowingRemovalActions extends _RecordingActions {
  _ThrowingRemovalActions(this.error);

  final Object error;

  @override
  void removeProcessingConversation(String conversationId) => throw error;
}

Future<void> _flushEventQueue() async {
  await Future<void>.delayed(Duration.zero);
  await Future<void>.delayed(Duration.zero);
}

Future<({List<Object> unhandled, Object? harnessError})> _runInGuardedZone(Future<void> Function() body) async {
  final unhandled = <Object>[];
  final done = Completer<void>();
  Object? harnessError;
  runZonedGuarded(() async {
    try {
      await body();
    } catch (e) {
      harnessError = e;
    } finally {
      await _flushEventQueue();
      done.complete();
    }
  }, (error, stackTrace) => unhandled.add(error));
  await done.future;
  return (unhandled: unhandled, harnessError: harnessError);
}

CaptureProvider _provider({
  required _RecordingActions actions,
  required Completer<void> finalizeGate,
  Future<CreateConversationResponse?> Function()? process,
  InProgressConversationRequestSender? processRequestSender,
  List<Completer<void>> laterFinalizeGates = const [],
  _GatedPhoneSync? phone,
}) {
  final resolvedPhone = phone ?? _GatedPhoneSync(finalizeGate, laterFinalizeGates: laterFinalizeGates);
  return CaptureProvider(
    externalActions: actions,
    walService: _GatedWal(resolvedPhone),
    processInProgressConversation: process,
    processRequestSender: processRequestSender,
    connectivity: CaptureConnectivityBoundary(
      initiallyConnected: true,
      changes: const Stream.empty(),
      isConnected: () => true,
    ),
    bleListeners: _NoopBle(),
    inProgressConversationLoader: () async {},
    localSegmentStore: LocalSegmentStore.disabled(),
  );
}

ServerConversation _conversation({
  required String id,
  String title = '',
  String emoji = '',
  ConversationStatus status = ConversationStatus.completed,
}) {
  return ServerConversation(
    id: id,
    createdAt: DateTime.utc(2026),
    structured: Structured(title, '', emoji: emoji),
    status: status,
  );
}

late CrashlyticsRecorder crashlytics;

void _expectSingleReport(String exception) {
  expect(crashlytics.recordErrors, hasLength(1));
  final args = crashlytics.recordErrors.single.arguments as Map<dynamic, dynamic>;
  expect(args['exception'], exception);
  expect(args['fatal'], isFalse);
  expect(args['stackTraceElements'], isNotEmpty);
}

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    crashlytics = await installCrashlyticsRecorder();
  });

  setUp(() async {
    crashlytics.reset();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
  });

  test('manual Finish serializes its optional window in the outbound POST', () async {
    Env.overrideApiBaseUrl('https://finish.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    final requests = <ApiRequest>[];
    final actions = _RecordingActions();
    final provider = _provider(
      actions: actions,
      finalizeGate: Completer<void>()..complete(),
      processRequestSender: (request) async {
        requests.add(request);
        return http.Response('', 404);
      },
    );
    addTearDown(provider.dispose);

    await provider.forceProcessingCurrentConversation(manualFinish: true, liveConversationId: 'window-1');
    await _flushEventQueue();
    await provider.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    final result = await provider.finishCaptureWithOutcome(liveConversationId: 'window-2');

    expect(requests.map((request) => request.method), ['POST', 'POST', 'POST']);
    expect(requests.map((request) => request.url).toSet(), {'https://finish.test/v1/conversations'});
    expect(requests.map((request) => request.body), [
      '{"live_conversation_id":"window-1"}',
      '{}',
      '{"live_conversation_id":"window-2"}',
    ]);
    expect(result.absence, ProcessAbsence.notFound);
  });

  test('end_open_conversation: every End carries the moment it was asked for; off, no header is sent', () async {
    Env.overrideApiBaseUrl('https://finish.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final requests = <ApiRequest>[];
    final finalize = Completer<void>();
    final provider = _provider(
      actions: _RecordingActions(),
      finalizeGate: finalize,
      laterFinalizeGates: [Completer<void>()..complete()],
      processRequestSender: (request) async {
        requests.add(request);
        return http.Response('', 404);
      },
    );
    addTearDown(provider.dispose);

    ReliabilityExperiments.overrideForTesting(const {});
    final baseline = provider.forceProcessingCurrentConversation(manualFinish: true);
    finalize.complete();
    await baseline;
    await _flushEventQueue();
    expect(requests.single.headers.containsKey(endedAtHeader), isFalse);

    ReliabilityExperiments.overrideForTesting({'end_open_conversation'});
    final before = DateTime.now();
    await provider.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    await provider.finishCaptureWithOutcome(liveConversationId: 'window-2');
    final after = DateTime.now();
    expect(requests, hasLength(3));
    for (final request in requests.skip(1)) {
      final sent = double.parse(request.headers[endedAtHeader]!);
      expect(sent, greaterThanOrEqualTo(before.millisecondsSinceEpoch / 1000 - 0.001));
      expect(sent, lessThanOrEqualTo(after.millisecondsSinceEpoch / 1000 + 0.001));
    }
  });

  test('end_checkpoint: a lost End request retries its original ID and lane', () async {
    Env.overrideApiBaseUrl('https://finish.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final requests = <ApiRequest>[];
    final provider = _provider(
      actions: _RecordingActions(),
      finalizeGate: Completer<void>()..complete(),
      processRequestSender: (request) async {
        requests.add(request);
        return requests.length == 2 ? null : http.Response('', 404);
      },
    );
    addTearDown(provider.dispose);

    ReliabilityExperiments.overrideForTesting(const {});
    await provider.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    expect(requests.single.headers.containsKey(endIdHeader), isFalse, reason: 'off: no checkpoint');

    ReliabilityExperiments.overrideForTesting({'end_checkpoint'});
    await provider.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    final checkpointed = requests.last.headers;
    expect(checkpointed[endIdHeader], isNotEmpty);
    expect(checkpointed[endLaneHeader], 'none', reason: 'no socket and no batch lane carried audio');
    expect(checkpointed.containsKey(endedAtHeader), isTrue, reason: 'the checkpoint stamps the End time too');
    await provider.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    expect(requests.last.headers[endIdHeader], checkpointed[endIdHeader]);
    expect(requests.last.headers[endedAtHeader], checkpointed[endedAtHeader]);
    await provider.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    expect(requests.last.headers[endIdHeader], isNot(checkpointed[endIdHeader]));
  });

  test('a different conversation window gets a fresh checkpoint after a lost End', () async {
    Env.overrideApiBaseUrl('https://finish.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    ReliabilityExperiments.overrideForTesting({'end_checkpoint'});
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final requests = <ApiRequest>[];
    final provider = _provider(
      actions: _RecordingActions(),
      finalizeGate: Completer<void>()..complete(),
      processRequestSender: (request) async {
        requests.add(request);
        return null;
      },
    );
    addTearDown(provider.dispose);

    for (final window in ['ending', 'successor']) {
      await provider.forceProcessingCurrentConversation(manualFinish: true, liveConversationId: window);
      await _flushEventQueue();
    }
    expect(requests, hasLength(2));
    expect(requests.first.headers[endIdHeader], isNotEmpty);
    expect(requests.last.headers[endIdHeader], isNot(requests.first.headers[endIdHeader]));
  });

  // Nik, 2026-11-30 (TestFlight 1.0.603 build 1658, pendant, v3, an 84 minute conversation): End spun and
  // nothing else happened. No End request reached the server; the phone's file queue had not finished.
  test('end_open_conversation: an End leaves while the phone file queue is still held; off, it waits', () async {
    Env.overrideApiBaseUrl('https://finish.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final previousWait = CaptureController.endDiskWait;
    CaptureController.endDiskWait = const Duration(milliseconds: 20);
    addTearDown(() => CaptureController.endDiskWait = previousWait);
    final requests = <ApiRequest>[];
    final held = Completer<void>();
    final provider = _provider(
      actions: _RecordingActions(),
      finalizeGate: held,
      processRequestSender: (request) async {
        requests.add(request);
        return http.Response('', 404);
      },
    );
    addTearDown(provider.dispose);

    ReliabilityExperiments.overrideForTesting(const {});
    final waiting = provider.forceProcessingCurrentConversation(manualFinish: true);
    await Future<void>.delayed(const Duration(milliseconds: 80));
    expect(requests, isEmpty, reason: 'off: the request waits for the disk');
    held.complete();
    await waiting;
    await _flushEventQueue();
    expect(requests, hasLength(1));
  });

  test('end_open_conversation: an End whose file queue never answers still reaches the server', () async {
    Env.overrideApiBaseUrl('https://finish.test/');
    addTearDown(Env.clearApiBaseUrlOverride);
    addTearDown(() => ReliabilityExperiments.overrideForTesting(null));
    final previousWait = CaptureController.endDiskWait;
    CaptureController.endDiskWait = const Duration(milliseconds: 20);
    addTearDown(() => CaptureController.endDiskWait = previousWait);
    final requests = <ApiRequest>[];
    final actions = _RecordingActions();
    final provider = _provider(
      actions: actions,
      finalizeGate: Completer<void>(),
      processRequestSender: (request) async {
        requests.add(request);
        return http.Response('', 404);
      },
    );
    addTearDown(provider.dispose);

    ReliabilityExperiments.overrideForTesting({'end_open_conversation'});
    await provider.forceProcessingCurrentConversation(manualFinish: true, liveConversationId: 'window-1');
    await _flushEventQueue();

    expect(requests, hasLength(1), reason: 'the End does not wait behind the held queue');
    expect(requests.single.headers.containsKey(endedAtHeader), isTrue);
    expect(actions.manualFinishRow, isNotNull);
  });

  test('adds the processing placeholder before finalizeCurrentSession completes', () async {
    final finalize = Completer<void>();
    final actions = _RecordingActions();
    final processStarted = Completer<void>();
    final provider = _provider(
      actions: actions,
      finalizeGate: finalize,
      process: () {
        processStarted.complete();
        return Completer<CreateConversationResponse?>().future;
      },
    );
    addTearDown(provider.dispose);

    final pending = provider.forceProcessingCurrentConversation();

    expect(actions.processing.map((conversation) => conversation.id), ['0']);
    expect(actions.processing.single.status, ConversationStatus.processing);
    expect(actions.manualFinishRow, isNull, reason: 'a coordinator close must remain silent');
    expect(finalize.isCompleted, isFalse);
    expect(processStarted.isCompleted, isFalse);

    finalize.complete();
    await pending;
  });

  test('removes the id 0 placeholder when processing returns null', () async {
    final finalize = Completer<void>();
    final actions = _RecordingActions();
    final provider = _provider(actions: actions, finalizeGate: finalize, process: () async => null);
    addTearDown(provider.dispose);

    final pending = provider.forceProcessingCurrentConversation();
    expect(actions.processing.map((conversation) => conversation.id), ['0']);

    finalize.complete();
    await pending;
    await Future<void>.delayed(Duration.zero);

    expect(actions.processing, isEmpty);
    expect(actions.upserted, isEmpty);
  });

  for (final status in [ConversationStatus.processing, ConversationStatus.in_progress]) {
    test('Process Now tracks an exact recording as closed only after acceptance (${status.name})', () async {
      final provider = _provider(
        actions: _RecordingActions(),
        finalizeGate: Completer<void>()..complete(),
        process: () async => CreateConversationResponse(
          messages: [],
          conversation: _conversation(id: 'recording-1', status: status),
        ),
      );
      addTearDown(provider.dispose);

      expect(provider.hasClosedServerRecording('recording-1'), isFalse);
      await provider.forceProcessingCurrentConversation(manualFinish: true);
      await _flushEventQueue();

      expect(provider.hasClosedServerRecording('recording-1'), status == ConversationStatus.processing);
      expect(provider.hasClosedServerRecording('recording-2'), isFalse);
    });
  }

  test('pendant double tap publishes manual finish before the drain and reports an unanswered request', () async {
    final finalize = Completer<void>();
    final actions = _RecordingActions();
    final provider = _provider(actions: actions, finalizeGate: finalize, process: () async => null);
    addTearDown(provider.dispose);
    SharedPreferencesUtil().omiButtonActionsEnabled = true;
    SharedPreferencesUtil().doubleTapAction = 0;

    provider.handleButtonEventForTesting('synthetic-pendant', 2);
    expect(actions.manualFinishRow, same(actions.processing.single));
    expect(actions.manualFinishFailed, isNull);

    finalize.complete();
    await _flushEventQueue();
    expect(actions.manualFinishFailed, isTrue);
    expect(actions.manualFinishAbsence, ProcessAbsence.transport);
    expect(actions.processing, isEmpty);
  });

  test('a conversation that changes during the drain removes the skeleton without processing', () async {
    final finalize = Completer<void>();
    final actions = _RecordingActions();
    var processed = false;
    final provider = _provider(
      actions: actions,
      finalizeGate: finalize,
      process: () async {
        processed = true;
        return null;
      },
    );
    addTearDown(provider.dispose);

    final pending = provider.forceProcessingCurrentConversation();
    expect(actions.processing.map((conversation) => conversation.id), ['0']);
    // Another path (a server-finished conversation or a batch cut) moves on.
    provider.startNewOfflineRecording();
    finalize.complete();
    await expectLater(pending, completes);
    await Future<void>.delayed(Duration.zero);

    expect(actions.processing, isEmpty);
    expect(processed, isFalse);
    expect(actions.upserted, isEmpty);
  });

  test('a stale drain keeps the skeleton a newer request is still showing', () async {
    final firstDrain = Completer<void>();
    final secondDrain = Completer<void>();
    final actions = _RecordingActions();
    var processCalls = 0;
    final provider = _provider(
      actions: actions,
      finalizeGate: firstDrain,
      laterFinalizeGates: [secondDrain],
      process: () {
        processCalls++;
        return Completer<CreateConversationResponse?>().future;
      },
    );
    addTearDown(provider.dispose);

    final first = provider.forceProcessingCurrentConversation();
    // The conversation moves on during the first drain and the next one is processed.
    provider.startNewOfflineRecording();
    final second = provider.forceProcessingCurrentConversation();

    firstDrain.complete();
    await first;
    expect(actions.processing.map((conversation) => conversation.id), ['0']);

    secondDrain.complete();
    await second;
    expect(processCalls, 1);
    expect(actions.processing.map((conversation) => conversation.id), ['0']);
  });

  test('every accepted End reports its conversation once, with the window it named; an unanswered one does not',
      () async {
    final finalize = Completer<void>()..complete();
    final actions = _RecordingActions();
    final provider = _provider(
      actions: actions,
      finalizeGate: finalize,
      process: () async => CreateConversationResponse(
          messages: <ServerMessage>[], conversation: _conversation(id: 'real', status: ConversationStatus.processing)),
    );
    addTearDown(provider.dispose);

    // The shared path behind Finish, Wrap Up and the record button's stop: no manual-finish flag.
    await provider.forceProcessingCurrentConversation();
    await _flushEventQueue();
    expect(actions.ended, [('real', null)]);

    // End Conversation and a pendant double-tap: the manual finish, here naming its window.
    await provider.forceProcessingCurrentConversation(manualFinish: true, liveConversationId: 'window');
    await _flushEventQueue();
    expect(actions.ended, [('real', null), ('real', 'window')]);

    final unanswered = _RecordingActions();
    final silent = _provider(actions: unanswered, finalizeGate: finalize, process: () async => null);
    addTearDown(silent.dispose);
    await silent.forceProcessingCurrentConversation(manualFinish: true);
    await _flushEventQueue();
    expect(unanswered.ended, isEmpty);
  });

  test('a contentless completed response settles into the real row', () async {
    final finalize = Completer<void>();
    final actions = _RecordingActions();
    final contentless = _conversation(id: 'real', status: ConversationStatus.completed);
    final provider = _provider(
      actions: actions,
      finalizeGate: finalize,
      process: () async => CreateConversationResponse(messages: <ServerMessage>[], conversation: contentless),
    );
    addTearDown(provider.dispose);

    final pending = provider.forceProcessingCurrentConversation();
    finalize.complete();
    await pending;
    await Future<void>.delayed(Duration.zero);

    expect(actions.processing, isEmpty);
    expect(actions.upserted.map((conversation) => conversation.id), ['real']);
  });

  test('replaces the placeholder with the completed row once title and emoji arrive', () async {
    final finalize = Completer<void>();
    final actions = _RecordingActions();
    final ready = _conversation(id: 'ready', title: 'Weekly standup', emoji: '🧠');
    final provider = _provider(
      actions: actions,
      finalizeGate: finalize,
      process: () async => CreateConversationResponse(messages: <ServerMessage>[], conversation: ready),
    );
    addTearDown(provider.dispose);

    final pending = provider.forceProcessingCurrentConversation();
    finalize.complete();
    await pending;
    await Future<void>.delayed(Duration.zero);

    expect(actions.processing, isEmpty);
    expect(actions.upserted.map((conversation) => conversation.id), ['ready']);
  });

  test('a failed process request is handled by the in-flight listener without an unhandled zone error', () async {
    final sentinel = StateError('process-boom');
    final deterministicStack = StackTrace.fromString('#0      _fail (package:omi/fake.dart:1:1)');
    final finalize = Completer<void>();
    late Completer<CreateConversationResponse?> processGate;
    final provider = _provider(actions: _RecordingActions(), finalizeGate: finalize, process: () => processGate.future);

    final outcome = await _runInGuardedZone(() async {
      processGate = Completer<CreateConversationResponse?>();
      final pending = provider.forceProcessingCurrentConversation();
      finalize.complete();
      await pending;
      processGate.completeError(sentinel, deterministicStack);
      await _flushEventQueue();
      provider.dispose();
    });

    expect(outcome.harnessError, isNull);
    expect(outcome.unhandled, isEmpty);
    _expectSingleReport('capture_process_now: StateError');
    final elements = crashlytics.recordErrors.single.arguments['stackTraceElements'] as List<dynamic>;
    expect(elements.single['file'], 'package:omi/fake.dart');
  });

  test('a throwing processing-list update does not escape as an unhandled zone error', () async {
    final sentinel = StateError('remove-boom');
    final finalize = Completer<void>();
    final provider = _provider(
      actions: _ThrowingRemovalActions(sentinel),
      finalizeGate: finalize,
      process: () async => null,
    );

    final outcome = await _runInGuardedZone(() async {
      final pending = provider.forceProcessingCurrentConversation();
      finalize.complete();
      await pending;
      await _flushEventQueue();
      provider.dispose();
    });

    expect(outcome.harnessError, isNull);
    expect(outcome.unhandled, isEmpty);
    _expectSingleReport('capture_process_now: StateError');
  });

  test('a failed WAL stamp after processing reports once without an unhandled zone error', () async {
    final sentinel = StateError('stamp-boom');
    final finalize = Completer<void>();
    final phone = _GatedPhoneSync(finalize, stampError: sentinel);
    final contentless = _conversation(id: 'real', status: ConversationStatus.completed);
    final provider = _provider(
      actions: _RecordingActions(),
      finalizeGate: finalize,
      process: () async => CreateConversationResponse(messages: <ServerMessage>[], conversation: contentless),
      phone: phone,
    );
    provider.testSessionStartSeconds = 777;

    final outcome = await _runInGuardedZone(() async {
      final pending = provider.forceProcessingCurrentConversation();
      finalize.complete();
      await pending;
      await _flushEventQueue();
      provider.dispose();
    });

    expect(phone.stampCalls, 1);
    expect(outcome.harnessError, isNull);
    expect(outcome.unhandled, isEmpty);
    _expectSingleReport('capture_process_now: StateError');
  });

  test('a failed middle drain cannot let a later server close bypass an unresolved predecessor', () async {
    final sentinel = StateError('middle-drain-boom');
    late _GatedPhoneSync phone;
    late int stampsBeforeFirstDrain;
    final outcome = await _runInGuardedZone(() async {
      final firstDrain = Completer<void>();
      final secondDrain = Completer<void>();
      final thirdDrain = Completer<void>()..complete();
      phone = _GatedPhoneSync(firstDrain, laterFinalizeGates: [secondDrain, thirdDrain]);
      final provider = _provider(
        actions: _RecordingActions(),
        finalizeGate: firstDrain,
        phone: phone,
        process: () async => null,
      );
      try {
        provider.testSessionStartSeconds = 777;
        provider.onMessageEventReceived(ConversationProcessingStartedEvent(memory: _conversation(id: 'a')));

        provider.testSessionStartSeconds = 778;
        final second = provider.forceProcessingCurrentConversation();
        final expectedFailure = expectLater(second, throwsA(same(sentinel)));
        secondDrain.completeError(sentinel, StackTrace.fromString('#0      _fail (package:omi/fake.dart:1:1)'));
        await expectedFailure;

        provider.testSessionStartSeconds = 779;
        provider.onMessageEventReceived(ConversationProcessingStartedEvent(memory: _conversation(id: 'c')));
        await _flushEventQueue();
        stampsBeforeFirstDrain = phone.stampCalls;

        firstDrain.complete();
        await _flushEventQueue();
      } finally {
        if (!firstDrain.isCompleted) firstDrain.complete();
        if (!secondDrain.isCompleted) secondDrain.complete();
        provider.dispose();
      }
    });

    expect(stampsBeforeFirstDrain, 0, reason: 'the failed middle slot must retain the first close as its predecessor');
    expect(phone.stampCalls, 2, reason: 'both valid closes stamp after the first drain completes');
    expect(outcome.harnessError, isNull);
    expect(outcome.unhandled, isEmpty);
    _expectSingleReport('capture_process_now: StateError');
  });

  test('a Crashlytics transport failure stays contained and the original error remains consumed', () async {
    final sentinel = StateError('process-boom');
    crashlytics.recordErrorFailure = PlatformException(code: 'unavailable', message: 'transport down');
    final finalize = Completer<void>();
    late Completer<CreateConversationResponse?> processGate;
    final provider = _provider(actions: _RecordingActions(), finalizeGate: finalize, process: () => processGate.future);

    final outcome = await _runInGuardedZone(() async {
      processGate = Completer<CreateConversationResponse?>();
      final pending = provider.forceProcessingCurrentConversation();
      finalize.complete();
      await pending;
      processGate.completeError(sentinel);
      await _flushEventQueue();
      provider.dispose();
    });

    expect(outcome.harnessError, isNull);
    expect(outcome.unhandled, isEmpty);
    expect(crashlytics.recordErrors, hasLength(1));
  });

  // Reliability experiment end_before_index_save. "Drain" is the phone writing the ended conversation's
  // files and its file list (finalizeCurrentSession in this narrow fake; the snapshot in production).
  group('end_before_index_save', () {
    const off = {'end_open_conversation'};
    const on = {'end_open_conversation', 'end_before_index_save'};
    late Duration previousWait;
    late List<Map<String, Object?>> timings;

    setUp(() {
      previousWait = CaptureController.endDiskWait;
      timings = [];
      EndRequestTiming.observerForTesting = timings.add;
    });
    tearDown(() {
      CaptureController.endDiskWait = previousWait;
      EndRequestTiming.observerForTesting = null;
      ReliabilityExperiments.overrideForTesting(null);
    });

    CreateConversationResponse answer(String id) =>
        CreateConversationResponse(messages: <ServerMessage>[], conversation: _conversation(id: id));

    test('off: the request waits for the drain; on: it leaves before the drain completes', () async {
      CaptureController.endDiskWait = const Duration(seconds: 5);
      for (final flags in [off, on]) {
        ReliabilityExperiments.overrideForTesting(flags);
        final drain = Completer<void>();
        final actions = _RecordingActions();
        var sent = 0;
        final provider = _provider(
          actions: actions,
          finalizeGate: drain,
          process: () async {
            sent++;
            return answer('c1');
          },
        );
        final pending = provider.forceProcessingCurrentConversation(manualFinish: true);
        expect(actions.processing.map((row) => row.id), ['0'], reason: 'the Processing row never waits');
        await Future<void>.delayed(const Duration(milliseconds: 60));
        expect(sent, flags == on ? 1 : 0, reason: '$flags');
        drain.complete();
        await pending;
        await _flushEventQueue();
        expect(sent, 1);
        expect(timings.last['sent_before_drain'], flags == on);
        expect(timings.last['drain'], 'none');
        expect(timings.last['answer'], 'answered');
        expect(timings.last['tap_to_send_ms'], isA<int>());
        expect(timings.last['tap_to_drain_ms'], isA<int>());
        provider.dispose();
      }
      expect(timings, hasLength(2), reason: 'one timing line per End, flag on or off');
    });

    // Each script ends one conversation and returns what the phone linked, flag off and on.
    Future<List<(int, String)>> run(
      Set<String> flags, {
      required Future<void> Function(Completer<void> drain, Completer<CreateConversationResponse?> reply) script,
      Duration wait = const Duration(seconds: 5),
    }) async {
      CaptureController.endDiskWait = wait;
      ReliabilityExperiments.overrideForTesting(flags);
      final drain = Completer<void>();
      final reply = Completer<CreateConversationResponse?>();
      final phone = _GatedPhoneSync(drain);
      final provider = _provider(
        actions: _RecordingActions(),
        finalizeGate: drain,
        phone: phone,
        process: () => reply.future,
      );
      provider.testSessionStartSeconds = 777;
      final pending = provider.forceProcessingCurrentConversation(manualFinish: true);
      await script(drain, reply);
      await pending;
      await _flushEventQueue();
      provider.dispose();
      return phone.stamped;
    }

    test('the answer arrives before the drain: the files are linked after the drain, to the same id as off', () async {
      // Off cannot answer before the drain (the request has not left), so its order is drain, answer.
      final baseline = await run(off, script: (drain, reply) async {
        drain.complete();
        await _flushEventQueue();
        reply.complete(answer('c1'));
      });
      final early = await run(on, script: (drain, reply) async {
        reply.complete(answer('c1'));
        await _flushEventQueue();
        expect(drain.isCompleted, isFalse);
        drain.complete();
      });
      expect(baseline, [(777, 'c1')]);
      expect(early, baseline);
    });

    test('nothing is linked while the drain is still running, even with the answer in', () async {
      CaptureController.endDiskWait = const Duration(seconds: 5);
      ReliabilityExperiments.overrideForTesting(on);
      final drain = Completer<void>();
      final phone = _GatedPhoneSync(drain);
      final provider =
          _provider(actions: _RecordingActions(), finalizeGate: drain, phone: phone, process: () async => answer('c1'));
      addTearDown(provider.dispose);
      provider.testSessionStartSeconds = 777;
      await provider.forceProcessingCurrentConversation(manualFinish: true);
      await _flushEventQueue();
      expect(phone.stamped, isEmpty);
      drain.complete();
      await _flushEventQueue();
      expect(phone.stamped, [(777, 'c1')]);
    });

    test('the answer arrives after the drain: same link as off', () async {
      Future<void> script(Completer<void> drain, Completer<CreateConversationResponse?> reply) async {
        drain.complete();
        await _flushEventQueue();
        reply.complete(answer('c1'));
      }

      final baseline = await run(off, script: script);
      expect(baseline, [(777, 'c1')]);
      expect(await run(on, script: script), baseline);
    });

    test('a drain slower than the bound: the request is out either way and the link is the same', () async {
      Future<void> script(Completer<void> drain, Completer<CreateConversationResponse?> reply) async {
        await Future<void>.delayed(const Duration(milliseconds: 80));
        reply.complete(answer('c1'));
        await _flushEventQueue();
        drain.complete();
      }

      const bound = Duration(milliseconds: 20);
      final baseline = await run(off, script: script, wait: bound);
      expect(baseline, [(777, 'c1')]);
      expect(await run(on, script: script, wait: bound), baseline);
      expect(timings.map((timing) => timing['sent_before_drain']), [true, true]);
    });

    test('a failed drain after the request left: the End is answered, nothing is linked, one report', () async {
      ReliabilityExperiments.overrideForTesting(on);
      late _GatedPhoneSync phone;
      final actions = _RecordingActions();
      final outcome = await _runInGuardedZone(() async {
        // Created inside the guarded zone: an error does not cross into another error zone.
        final drain = Completer<void>();
        phone = _GatedPhoneSync(drain);
        final provider =
            _provider(actions: actions, finalizeGate: drain, phone: phone, process: () async => answer('c1'));
        provider.testSessionStartSeconds = 777;
        await provider.forceProcessingCurrentConversation(manualFinish: true);
        await _flushEventQueue();
        drain.completeError(StateError('disk'), StackTrace.fromString('#0      _fail (package:omi/fake.dart:1:1)'));
        await _flushEventQueue();
        provider.dispose();
      });
      expect(outcome.harnessError, isNull);
      expect(outcome.unhandled, isEmpty);
      expect(phone.stamped, isEmpty, reason: 'the files stay unlinked and recoverable, as after a late failure today');
      expect(actions.ended.map((end) => end.$1), ['c1']);
      expect(actions.manualFinishFailed, isFalse);
      expect(timings.single['drain'], 'error');
      _expectSingleReport('capture_process_now: StateError');
    });

    test('the capture changes during the drain: the End already left for the ended conversation and links it',
        () async {
      ReliabilityExperiments.overrideForTesting(on);
      final drain = Completer<void>();
      final phone = _GatedPhoneSync(drain, laterFinalizeGates: [Completer<void>()..complete()]);
      final actions = _RecordingActions();
      var sent = 0;
      final provider = _provider(
        actions: actions,
        finalizeGate: drain,
        phone: phone,
        process: () async {
          sent++;
          return answer('c1');
        },
      );
      addTearDown(provider.dispose);
      provider.testSessionStartSeconds = 777;
      await provider.forceProcessingCurrentConversation(manualFinish: true);
      expect(sent, 1);
      provider.startNewOfflineRecording();
      drain.complete();
      await _flushEventQueue();
      expect(sent, 1, reason: 'no second request');
      expect(phone.stamped, [(777, 'c1')], reason: 'the cut reserved at the End, not the capture that followed');
      expect(actions.ended.map((end) => end.$1), ['c1']);
    });

    test('a server close during the drain is reconciled like one that arrives while a request is in flight', () async {
      ReliabilityExperiments.overrideForTesting(on);
      final drain = Completer<void>();
      final phone = _GatedPhoneSync(drain, laterFinalizeGates: [Completer<void>()..complete()]);
      final reply = Completer<CreateConversationResponse?>();
      var sent = 0;
      final provider = _provider(
        actions: _RecordingActions(),
        finalizeGate: drain,
        phone: phone,
        process: () {
          sent++;
          return reply.future;
        },
      );
      addTearDown(provider.dispose);
      provider.testSessionStartSeconds = 777;
      await provider.forceProcessingCurrentConversation(manualFinish: true);
      provider.testSessionStartSeconds = 778;
      provider.onMessageEventReceived(ConversationProcessingStartedEvent(memory: _conversation(id: 'c1')));
      reply.complete(answer('c1'));
      drain.complete();
      await _flushEventQueue();
      expect(sent, 1);
      expect(phone.stamped, [(777, 'c1')], reason: 'the End owns its cut; audio after it stays unlinked');
    });

    for (final (name, status) in [('404', 404), ('server error', 500)]) {
      test('a $name answer links nothing and clears the Processing row, as off', () async {
        Env.overrideApiBaseUrl('https://finish.test/');
        addTearDown(Env.clearApiBaseUrlOverride);
        final results = <Set<String>, (List<(int, String)>, int, ProcessAbsence?)>{};
        for (final flags in [off, on]) {
          CaptureController.endDiskWait = const Duration(seconds: 5);
          ReliabilityExperiments.overrideForTesting(flags);
          final drain = Completer<void>();
          final phone = _GatedPhoneSync(drain);
          final actions = _RecordingActions();
          final provider = _provider(
            actions: actions,
            finalizeGate: drain,
            phone: phone,
            processRequestSender: (request) async => http.Response('', status),
          );
          provider.testSessionStartSeconds = 777;
          final pending = provider.forceProcessingCurrentConversation(manualFinish: true);
          await _flushEventQueue();
          drain.complete();
          await pending;
          await _flushEventQueue();
          results[flags] = (phone.stamped, actions.processing.length, actions.manualFinishAbsence);
          provider.dispose();
        }
        expect(results[on]!.$1, results[off]!.$1);
        expect(results[on]!.$2, results[off]!.$2);
        expect(results[on]!.$3, results[off]!.$3);
        expect(results[on]!.$1, isEmpty);
        expect(results[on]!.$2, 0);
      });
    }

    test('a request that throws is contained and links nothing', () async {
      ReliabilityExperiments.overrideForTesting(on);
      final drain = Completer<void>();
      final phone = _GatedPhoneSync(drain);
      final actions = _RecordingActions();
      final provider = _provider(
          actions: actions, finalizeGate: drain, phone: phone, process: () async => throw StateError('network'));
      provider.testSessionStartSeconds = 777;
      final outcome = await _runInGuardedZone(() async {
        await provider.forceProcessingCurrentConversation(manualFinish: true);
        await _flushEventQueue();
        drain.complete();
        await _flushEventQueue();
        provider.dispose();
      });
      expect(outcome.harnessError, isNull);
      expect(outcome.unhandled, isEmpty);
      expect(phone.stamped, isEmpty);
      expect(actions.processing, isEmpty);
      expect(timings.single['answer'], 'error');
    });

    test('a second End while the first is in flight: both leave at once and link in order, as off', () async {
      final results = <Set<String>, List<(int, String)>>{};
      for (final flags in [off, on]) {
        CaptureController.endDiskWait = const Duration(milliseconds: 20);
        ReliabilityExperiments.overrideForTesting(flags);
        final firstDrain = Completer<void>();
        final secondDrain = Completer<void>();
        final phone = _GatedPhoneSync(firstDrain, laterFinalizeGates: [secondDrain]);
        final replies = [Completer<CreateConversationResponse?>(), Completer<CreateConversationResponse?>()];
        var sent = 0;
        final provider = _provider(
          actions: _RecordingActions(),
          finalizeGate: firstDrain,
          phone: phone,
          process: () => replies[sent++].future,
        );
        provider.testSessionStartSeconds = 777;
        final first = provider.forceProcessingCurrentConversation(manualFinish: true);
        if (flags == on) expect(sent, 1, reason: 'on: out before any timer or disk work');
        await first;
        provider.testSessionStartSeconds = 778;
        final second = provider.forceProcessingCurrentConversation(manualFinish: true);
        if (flags == on) expect(sent, 2);
        await second;
        expect(sent, 2);
        // The second answer and drain land first; the first close still links first.
        replies[1].complete(answer('c2'));
        secondDrain.complete();
        await _flushEventQueue();
        expect(phone.stamped, isEmpty, reason: 'the later close waits for the earlier one');
        replies[0].complete(answer('c1'));
        firstDrain.complete();
        await _flushEventQueue();
        results[flags] = phone.stamped;
        provider.dispose();
      }
      expect(results[off], [(777, 'c1'), (778, 'c2')]);
      expect(results[on], results[off]);
    });

    test('without an End time the flag changes nothing: the request still waits for the drain', () async {
      ReliabilityExperiments.overrideForTesting({'end_before_index_save'});
      final drain = Completer<void>();
      var sent = 0;
      final provider = _provider(
        actions: _RecordingActions(),
        finalizeGate: drain,
        process: () async {
          sent++;
          return null;
        },
      );
      addTearDown(provider.dispose);
      final pending = provider.forceProcessingCurrentConversation(manualFinish: true);
      await Future<void>.delayed(const Duration(milliseconds: 60));
      expect(sent, 0);
      drain.complete();
      await pending;
      expect(sent, 1);
    });
  });
}
