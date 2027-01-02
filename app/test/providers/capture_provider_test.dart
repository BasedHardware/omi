import 'package:omi/backend/http/api/recording_speakers.dart';
import 'dart:async';
import 'dart:io';

import 'package:connectivity_plus_platform_interface/connectivity_plus_platform_interface.dart';
import 'package:fake_async/fake_async.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_localizations/flutter_localizations.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:geolocator/geolocator.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/backend/schema/message_event.dart';
import 'package:omi/backend/schema/structured.dart';
import 'package:omi/backend/schema/transcript_segment.dart';
import 'package:omi/env/env.dart';
import 'package:omi/l10n/app_localizations.dart';
import 'package:omi/app_globals.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/capture/capture_controller.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/conversation_location_capture.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/utils/enums.dart';

import '../support/crashlytics_recorder.dart';

/// Fake external actions that tracks people-refresh calls.
class MockCaptureExternalActions extends NoopCaptureExternalActions {
  int setPeopleCallCount = 0;
  int fetchSubscriptionCallCount = 0;
  Completer<void>? _setPeopleCompleter;
  bool assignmentResult = false;
  Completer<bool>? assignmentCompleter;
  int assignmentCalls = 0;
  int? assignedSpeaker;
  (String, String)? assignedVoice;
  List<String>? assignedIds;
  String? assignedTapped;
  @override
  Future<bool> assignSpeaker(String conversationId, List<String> ids, String personId,
      {int? speakerId, (String, String)? voice, String? tappedSegmentId}) async {
    assignmentCalls++;
    assignedSpeaker = speakerId;
    assignedVoice = voice;
    assignedIds = ids;
    assignedTapped = tappedSegmentId;
    return assignmentCompleter == null ? assignmentResult : await assignmentCompleter!.future;
  }

  bool? outOfCreditsOverride;
  String? topConversationIdOverride;

  @override
  bool? get isOutOfCredits => outOfCreditsOverride;

  @override
  String? get topConversationId => topConversationIdOverride;

  @override
  Future<void> refreshPeople() async {
    setPeopleCallCount++;
    if (_setPeopleCompleter != null) {
      // Simulate async work - wait for completer
      await _setPeopleCompleter!.future;
    }
  }

  /// Set a completer to control when setPeople completes
  void setSetPeopleCompleter(Completer<void> completer) {
    _setPeopleCompleter = completer;
  }

  @override
  Future<void> fetchSubscription() async {
    fetchSubscriptionCallCount++;
  }
}

class _NoopBle implements CaptureBleListeners {
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}

  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

CaptureProvider _seamedProvider(CaptureExternalActions actions) {
  return CaptureProvider(
    externalActions: actions,
    connectivity: CaptureConnectivityBoundary(
      initiallyConnected: true,
      changes: const Stream.empty(),
      isConnected: () => true,
    ),
    bleListeners: _NoopBle(),
    inProgressConversationLoader: () async {},
  );
}

class _TestConnectivityPlatform extends ConnectivityPlatform {
  @override
  Future<List<ConnectivityResult>> checkConnectivity() async {
    return [ConnectivityResult.none];
  }

  @override
  Stream<List<ConnectivityResult>> get onConnectivityChanged => const Stream.empty();
}

TranscriptSegment _segment(String id, String text) {
  return TranscriptSegment(
    id: id,
    text: text,
    speaker: 'SPEAKER_00',
    isUser: false,
    personId: null,
    start: 0.0,
    end: 1.0,
    translations: [],
  );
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

BtDevice _device({required String id, required DeviceType type, String name = 'TestDevice'}) =>
    BtDevice(id: id, name: name, type: type, rssi: -50);

/// CaptureProvider whose socket opening is held on a per-call gate, so a
/// connection attempt can be kept in flight while another caller tries to
/// start one, and each attempt can be released independently.
class _GatedSocketCaptureProvider extends CaptureProvider {
  final List<Completer<void>> gates = [];
  final List<_IdentifiedSocketService> sockets = [];
  int? lastSubscribedId;
  bool returnSockets = false;

  int get openCalls => gates.length;

  @override
  Future<TranscriptSegmentSocketService?> openConversationSocket({
    required BleAudioCodec codec,
    required int sampleRate,
    required String language,
    required bool force,
    String? source,
    String? clientConversationId,
    CustomSttConfig? customSttConfig,
    Geolocation? geolocation,
    bool localPreview = false,
  }) async {
    final gate = Completer<void>();
    gates.add(gate);
    await gate.future;
    if (!returnSockets) return null;
    final socket = _IdentifiedSocketService(gates.length - 1, (id) => lastSubscribedId = id);
    sockets.add(socket);
    return socket;
  }

  void release(int attempt) => gates[attempt].complete();

  void releaseAll() {
    for (final gate in gates) {
      if (!gate.isCompleted) gate.complete();
    }
  }
}

class _NullSocketCaptureProvider extends CaptureProvider {
  @override
  Future<TranscriptSegmentSocketService?> openConversationSocket({
    required BleAudioCodec codec,
    required int sampleRate,
    required String language,
    required bool force,
    String? source,
    String? clientConversationId,
    CustomSttConfig? customSttConfig,
    Geolocation? geolocation,
    bool localPreview = false,
  }) async =>
      null;
}

class _CountingSocketCaptureProvider extends CaptureProvider {
  _CountingSocketCaptureProvider({super.audioCodecLoader});

  int openCalls = 0;

  @override
  Future<TranscriptSegmentSocketService?> openConversationSocket({
    required BleAudioCodec codec,
    required int sampleRate,
    required String language,
    required bool force,
    String? source,
    String? clientConversationId,
    CustomSttConfig? customSttConfig,
    Geolocation? geolocation,
    bool localPreview = false,
  }) async {
    openCalls++;
    return null;
  }
}

class _CountingConversationLocationCapture extends ConversationLocationCapture {
  int calls = 0;
  final List<bool> promptIfDeniedArgs = [];

  @override
  Future<Geolocation?> captureAndUpload({bool promptIfDenied = true}) async {
    calls++;
    promptIfDeniedArgs.add(promptIfDenied);
    return Geolocation(latitude: 1, longitude: 2, time: DateTime.utc(2026));
  }
}

class _HangingConversationLocationCapture extends ConversationLocationCapture {
  int calls = 0;
  final Completer<Geolocation?> _done = Completer<Geolocation?>();

  @override
  Future<Geolocation?> captureAndUpload({bool promptIfDenied = true}) async {
    calls++;
    return _done.future;
  }

  @override
  Future<Geolocation?> capture({bool promptIfDenied = true}) async {
    calls++;
    return _done.future;
  }

  @override
  Future<void> uploadCompatibilitySnapshot(Geolocation geolocation) async {}

  void complete() {
    if (!_done.isCompleted) {
      _done.complete(Geolocation(latitude: 1, longitude: 2, time: DateTime.utc(2026)));
    }
  }
}

class _IdentifiedSocketService extends TranscriptSegmentSocketService {
  _IdentifiedSocketService(this.id, this.onSubscribed)
      : super.withSocket(16000, BleAudioCodec.pcm16, 'en', _TrackingSocket());

  final int id;
  final void Function(int id) onSubscribed;

  @override
  void subscribe(Object context, ITransctiptSegmentSocketServiceListener listener) {
    onSubscribed(id);
    throw StateError('test socket subscribed');
  }
}

class _TrackingSocket implements IPureSocket {
  @override
  PureSocketStatus get status => PureSocketStatus.connected;

  @override
  Future<bool> connect() async => true;

  @override
  Future<void> disconnect() async {}

  @override
  Future<void> stop() async {}

  @override
  void send(dynamic message) {}

  @override
  void setListener(IPureSocketListener listener) {}

  @override
  void onMessage(dynamic message) {}

  @override
  void onConnected() {}

  @override
  void onClosed() {}

  @override
  void onError(Object err, StackTrace trace) {}
}

/// Minimal EnvFields stub so Env-backed code paths (e.g. native BLE stream
/// config reading Env.apiBaseUrl) don't hit a LateInitializationError.
class _TestEnvFields implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => null;
  @override
  String? get intercomAppId => null;
  @override
  String? get intercomIOSApiKey => null;
  @override
  String? get intercomAndroidApiKey => null;
  @override
  String? get googleClientId => null;
  @override
  String? get googleClientSecret => null;
  @override
  bool? get useWebAuth => false;
  @override
  bool? get useAuthCustomToken => false;
}

late CrashlyticsRecorder crashlytics;

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    crashlytics = await installCrashlyticsRecorder();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (MethodCall call) async {
        if (call.method == 'getApplicationDocumentsDirectory') return Directory.systemTemp.path;
        return null;
      },
    );
    ConnectivityPlatform.instance = _TestConnectivityPlatform();
    try {
      Env.init(_TestEnvFields());
    } catch (_) {
      // Env._instance is late final — ignore if already initialized in this isolate.
    }
    try {
      await ServiceManager.init();
    } catch (_) {
      // Ignore if already initialized by another test.
    }
  });

  setUp(() => crashlytics.reset());

  // ------------------------------------------------------------------ //
  // Existing tests (preserved verbatim from the original file)          //
  // ------------------------------------------------------------------ //

  test('held audio event reaches capture state and never changes WAL custody', () async {
    final provider = CaptureProvider(
      externalActions: MockCaptureExternalActions(),
      inProgressConversationLoader: () async {},
      conversationLocationCapture: _CountingConversationLocationCapture(),
    );
    provider.onMessageEventReceived(MessageEvent.fromJson({
      'type': 'stt_cap_live_held',
      'session_id': 'connection-1',
      'held_seconds': 125,
      'paused': true,
    }));
    await Future<void>.delayed(Duration.zero);
    expect(provider.liveHeldAudio.heldSeconds, 125);
    expect(provider.liveHeldAudio.paused, isTrue);
    provider.onMessageEventReceived(MessageEvent.fromJson({
      'type': 'stt_cap_live_held',
      'session_id': 'connection-1',
      'held_seconds': 125,
      'paused': false,
    }));
    await Future<void>.delayed(Duration.zero);
    expect(provider.liveHeldAudio.paused, isFalse);
    expect(provider.liveHeldAudio.heldSeconds, 125);
    provider.onConnected();
    await Future<void>.delayed(Duration.zero);
    expect(provider.liveHeldAudio.sessionId, isNull);
    expect(provider.liveHeldAudio.heldSeconds, 0);
    provider.onMessageEventReceived(MessageEvent.fromJson({
      'type': 'stt_cap_live_held',
      'session_id': 'connection-2',
      'held_seconds': 3,
      'paused': true,
    }));
    await Future<void>.delayed(Duration.zero);
    expect(provider.liveHeldAudio.sessionId, 'connection-2');
    expect(provider.liveHeldAudio.heldSeconds, 3);
    provider.dispose();
  });

  test('live whole-recording rename fences reused ids across reconnect scopes', () async {
    final actions = MockCaptureExternalActions()..assignmentResult = true;
    final provider = CaptureProvider(
        externalActions: actions,
        inProgressConversationLoader: () async {},
        conversationLocationCapture: _CountingConversationLocationCapture());
    provider.applyInProgressConversation(ServerConversation.fromJson({
      'id': 'scoped',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'status': 'in_progress',
      'transcript_segments': [],
    }));
    final a = _segment('a', 'first')..speakerIdScope = 'stream:1';
    final b = _segment('b', 'reconnect')..speakerIdScope = 'stream:2';
    provider.onSegmentReceived([a, b]);
    await Future<void>.delayed(Duration.zero);
    expect(
        await provider.assignSpeakerToConversation(0, 'maya', 'Maya', ['a', 'b'],
            applyToSpeaker: true, tappedSegmentId: 'a'),
        isTrue);
    expect(actions.assignedTapped, 'a');
    expect(a.personId, 'maya');
    expect(b.personId, isNull);
    expect(actions.assignedIds, ['a']);
    expect(actions.assignedVoice, ('stream:1', 'SPEAKER_0'));
    final later = _segment('later', 'same scope')..speakerIdScope = 'stream:1';
    final other = _segment('other', 'another reconnect')..speakerIdScope = 'stream:2';
    provider.onSegmentReceived([later, other]);
    await Future<void>.delayed(Duration.zero);
    expect(later.personId, 'maya');
    expect(other.personId, isNull);
    provider.dispose();
  });

  test('live whole voice from a tapped line keeps a sibling named to someone else, as the server does', () async {
    final actions = MockCaptureExternalActions()..assignmentResult = true;
    final provider = CaptureProvider(
        externalActions: actions,
        inProgressConversationLoader: () async {},
        conversationLocationCapture: _CountingConversationLocationCapture());
    provider.applyInProgressConversation(ServerConversation.fromJson({
      'id': 'scoped',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'status': 'in_progress',
      'transcript_segments': [],
    }));
    final a = _segment('a', 'first')..speakerIdScope = 'stream:1';
    final b = _segment('b', 'named')
      ..speakerIdScope = 'stream:1'
      ..personId = 'sam'
      ..speakerLabelSource = 'manual';
    provider.onSegmentReceived([a, b]);
    await Future<void>.delayed(Duration.zero);
    expect(
        await provider.assignSpeakerToConversation(0, 'maya', 'Maya', ['a', 'b'],
            applyToSpeaker: true, tappedSegmentId: 'a'),
        isTrue);
    expect((a.personId, b.personId), ('maya', 'sam'));
    expect(actions.assignedIds, ['a']);
    expect(actions.assignedTapped, 'a');
    // No voice default either: the server wrote none, so the voice's next line stays unnamed.
    final later = _segment('later', 'same scope')..speakerIdScope = 'stream:1';
    provider.onSegmentReceived([later]);
    await Future<void>.delayed(Duration.zero);
    expect(later.personId, isNull);
    provider.dispose();
  });

  test('live renames queue while the first is in flight and both persist', () async {
    final actions = MockCaptureExternalActions()..assignmentCompleter = Completer<bool>();
    final provider = CaptureProvider(
        externalActions: actions,
        inProgressConversationLoader: () async {},
        conversationLocationCapture: _CountingConversationLocationCapture());
    provider.applyInProgressConversation(ServerConversation.fromJson({
      'id': 'queued',
      'started_at': null,
      'finished_at': null,
      'created_at': '2026-09-21T00:00:00Z',
      'structured': {},
      'status': 'in_progress',
      'transcript_segments': [_segment('a', 'one').toJson(), _segment('b', 'two').toJson()],
    }));
    provider.onSegmentReceived([_segment('a', 'one')]);
    await Future<void>.delayed(Duration.zero);
    final first = provider.assignSpeakerToConversation(0, 'maya', 'Maya', ['a']);
    expect(await provider.assignSpeakerToConversation(0, 'sam', 'Sam', ['missing']), isFalse);
    final second = provider.assignSpeakerToConversation(0, 'sam', 'Sam', ['b']);
    expect(provider.segments.map((s) => s.personId), ['maya', 'sam']);
    await Future<void>.delayed(Duration.zero);
    expect(actions.assignmentCalls, 1);
    actions.assignmentCompleter!.complete(true);
    expect(await first, isTrue);
    expect(await second, isTrue);
    expect(actions.assignmentCalls, 2);
    expect(provider.segments.map((s) => s.personId), ['maya', 'sam']);
    provider.dispose();
  });

  test('overlapping live renames stay protected until the last save finishes', () async {
    final firstGate = Completer<bool>();
    final secondGate = Completer<bool>();
    final actions = MockCaptureExternalActions()..assignmentCompleter = firstGate;
    final provider = CaptureProvider(
        externalActions: actions,
        inProgressConversationLoader: () async {},
        conversationLocationCapture: _CountingConversationLocationCapture());
    provider.applyInProgressConversation(ServerConversation.fromJson({
      'id': 'overlap',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'status': 'in_progress',
      'transcript_segments': [_segment('a', 'one').toJson()],
    }));
    provider.onSegmentReceived([_segment('a', 'one')]);
    await Future<void>.delayed(Duration.zero);
    final first = provider.assignSpeakerToConversation(0, 'maya', 'Maya', ['a']);
    await Future<void>.delayed(Duration.zero);
    final second = provider.assignSpeakerToConversation(0, 'sam', 'Sam', ['a']);
    actions.assignmentCompleter = secondGate;
    firstGate.complete(true);
    expect(await first, isTrue);
    expect(provider.taggingSegmentIds, contains('a'));
    expect(provider.segments.single.personId, 'sam');
    secondGate.complete(true);
    expect(await second, isTrue);
    expect(provider.taggingSegmentIds, isEmpty);
    expect(provider.segments.single.personId, 'sam');
    provider.dispose();
  });

  test('overlapping failed live saves restore committed labels and keep each error specific', () async {
    for (final firstSaved in [false, true]) {
      final firstGate = Completer<bool>();
      final secondGate = Completer<bool>();
      final actions = MockCaptureExternalActions()..assignmentCompleter = firstGate;
      final provider = CaptureProvider(
          externalActions: actions,
          inProgressConversationLoader: () async {},
          conversationLocationCapture: _CountingConversationLocationCapture());
      provider.applyInProgressConversation(ServerConversation.fromJson({
        'id': 'failed-overlap',
        'created_at': '2026-09-21T00:00:00Z',
        'started_at': null,
        'finished_at': null,
        'structured': {},
        'status': 'in_progress',
        'transcript_segments': [_segment('a', 'one').toJson()],
      }));
      provider.onSegmentReceived([_segment('a', 'one')]);
      await Future<void>.delayed(Duration.zero);
      final outcomes = <({bool saved, int lines, bool stale, bool limited, bool partial, bool coverageComplete})>[];
      final first = provider.assignSpeakerToConversation(0, 'maya', 'Maya', ['a'], onSettled: outcomes.add);
      await Future<void>.delayed(Duration.zero);
      final second = provider.assignSpeakerToConversation(0, 'sam', 'Sam', ['a'], onSettled: outcomes.add);
      actions.assignmentCompleter = secondGate;
      if (firstSaved) {
        firstGate.complete(true);
      } else {
        firstGate.completeError(const StaleSpeakerException());
      }
      expect(await first, firstSaved);
      expect(provider.segments.single.personId, 'sam');
      expect(provider.taggingSegmentIds, contains('a'));
      expect(outcomes.single.stale, !firstSaved);
      if (firstSaved) {
        secondGate.completeError(const StaleSpeakerException());
      } else {
        secondGate.complete(false);
      }
      expect(await second, isFalse);
      expect(provider.segments.single.personId, firstSaved ? 'maya' : null);
      expect(provider.taggingSegmentIds, isEmpty);
      expect(outcomes.last.stale, firstSaved);
      provider.dispose();
    }
  });

  test('manual save requires acknowledgment and respects selected scope', () async {
    final actions = MockCaptureExternalActions();
    final conversation = ServerConversation.fromJson({
      'id': 'manual-conversation',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'status': 'in_progress',
      'transcript_segments': [_segment('a', 'one').toJson(), _segment('b', 'two').toJson()],
    });
    final provider = CaptureProvider(
        externalActions: actions,
        inProgressConversationLoader: () async {},
        conversationLocationCapture: _CountingConversationLocationCapture());
    provider.applyInProgressConversation(conversation);
    provider.onSegmentReceived([_segment('a', 'one')]);
    await Future<void>.delayed(Duration.zero);
    expect(await provider.assignSpeakerToConversation(0, 'new', 'New', ['a']), isFalse);
    expect(provider.segments.every((s) => s.personId == null), isTrue);
    expect(await provider.assignSpeakerToConversation(0, '', 'Creation failed', ['a']), isFalse);
    expect(actions.assignmentCalls, 1);
    actions.assignmentResult = true;
    expect(await provider.assignSpeakerToConversation(0, 'new', 'New', ['a']), isTrue);
    expect(provider.segments.first.personId, 'new');
    expect(provider.segments.last.personId, isNull);
    expect(actions.assignedSpeaker, isNull);
    provider.onSegmentReceived([_segment('a', 'individual revision')]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.segments.first.personId, 'new');
    expect(provider.segments.last.personId, isNull);
    expect(await provider.assignSpeakerToConversation(0, 'user', 'Me', ['a', 'b'], applyToSpeaker: true), isTrue);
    expect(actions.assignedSpeaker, 0);
    expect(provider.segments.every((s) => s.isUser && s.personId == null), isTrue);
    provider.onSegmentReceived([_segment('c', 'later')]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.segments.last.isUser, isTrue);
    expect(provider.segments.last.personId, isNull);
    // The newest live line is revised after its first delivery. A stale wire
    // label must not replace the manual choice made for this voice.
    provider.onSegmentReceived([_segment('c', 'later revised')]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.segments.last.text, 'later revised');
    expect(provider.segments.last.isUser, isTrue);
    expect(provider.segments.last.speakerLabelSource, 'manual');
    provider.onMessageEventReceived(TranslationEvent(segments: [_segment('c', 'translated')]));
    await Future<void>.delayed(Duration.zero);
    expect(provider.segments.last.isUser, isTrue);
    provider.applyInProgressConversation(ServerConversation.fromJson({
      'id': 'manual-conversation',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'transcript_segments': [_segment('c', 'server refresh').toJson()],
    }));
    expect(provider.segments.single.isUser, isTrue);
    provider.onSegmentReceived([
      _segment('c', 'another acknowledged manual edit')
        ..personId = 'another-person'
        ..speakerLabelSource = 'manual'
    ]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.segments.single.isUser, isFalse);
    expect(provider.segments.single.personId, 'another-person');
    provider.applyInProgressConversation(ServerConversation.fromJson({
      'id': 'next-conversation',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'transcript_segments': [_segment('different-scope', 'another voice').toJson()],
    }));
    provider.onSegmentReceived([_segment('next-line', 'new scope')]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.segments.every((s) => !s.isUser && s.personId == null), isTrue);
    provider.dispose();
  });

  test('manual acknowledgment after rollover cannot paint the next conversation', () async {
    final actions = MockCaptureExternalActions()..assignmentCompleter = Completer<bool>();
    final conversation = ServerConversation.fromJson({
      'id': 'old',
      'created_at': '2026-09-21T00:00:00Z',
      'started_at': null,
      'finished_at': null,
      'structured': {},
      'transcript_segments': [_segment('a', 'one').toJson()],
    });
    final provider = CaptureProvider(
        externalActions: actions,
        inProgressConversationLoader: () async {},
        conversationLocationCapture: _CountingConversationLocationCapture());
    provider.applyInProgressConversation(conversation);
    provider.onSegmentReceived([_segment('a', 'one')]);
    await Future<void>.delayed(Duration.zero);
    final pending = provider.assignSpeakerToConversation(0, 'new', 'New', ['a']);
    provider.onMessageEventReceived(ConversationProcessingStartedEvent(memory: conversation));
    provider.segments = [_segment('next', 'next')];
    actions.assignmentCompleter!.complete(true);
    expect(await pending, isTrue);
    expect(provider.segments.single.personId, isNull);
    provider.dispose();
  });

  test('name-only suggestions stay local and malformed or stale suggestions cannot rewrite manual labels', () {
    final actions = MockCaptureExternalActions();
    final provider = CaptureProvider(externalActions: actions);
    provider.segments = [_segment('candidate', 'hello'), _segment('manual', 'hello')..personId = 'saved'];
    Map<String, dynamic> payload = {
      'type': 'speaker_label_suggestion',
      'speaker_id': 0,
      'person_id': '',
      'person_name': 'Alex',
      'segment_id': 'candidate'
    };
    provider.onMessageEventReceived(MessageEvent.fromJson(payload));
    expect(provider.suggestionsBySegmentId['candidate']?.personName, 'Alex');
    expect(provider.segments.first.personId, isNull);
    expect(actions.assignmentCalls, 0);
    for (final invalid in [
      {...payload, 'speaker_id': '0'},
      {...payload, 'speaker_id': null},
      {...payload, 'person_id': 42},
      {...payload, 'person_name': false},
      {...payload, 'segment_id': []},
      {...payload, 'segment_id': 'old-conversation'},
      {...payload, 'speaker_id': 9}
    ]) {
      provider.onMessageEventReceived(MessageEvent.fromJson(invalid));
    }
    expect(provider.segments.first.personId, isNull);
    provider.onMessageEventReceived(MessageEvent.fromJson({...payload, 'person_id': 'inferred'}));
    expect(provider.segments.first.personId, 'inferred');
    expect(actions.setPeopleCallCount, 1);
    expect(provider.segments.last.personId, 'saved');
    provider.onMessageEventReceived(SegmentsDeletedEvent(segmentIds: ['candidate']));
    expect(provider.suggestionsBySegmentId, isEmpty);
    provider.dispose();
  });

  test('removes segments and related state on deletion event', () {
    final provider = CaptureProvider();
    final first = _segment('a', 'one');
    final second = _segment('b', 'two');

    provider.segments = [first, second];
    provider.suggestionsBySegmentId['a'] = SpeakerLabelSuggestionEvent(
      speakerId: 1,
      personId: 'p1',
      personName: 'Test',
      segmentId: 'a',
    );
    provider.taggingSegmentIds = ['a', 'b'];
    provider.hasTranscripts = true;

    provider.onMessageEventReceived(SegmentsDeletedEvent(segmentIds: ['a']));

    expect(provider.segments.length, 1);
    expect(provider.segments.first.id, 'b');
    expect(provider.suggestionsBySegmentId.containsKey('a'), false);
    expect(provider.taggingSegmentIds.contains('a'), false);
    expect(provider.hasTranscripts, true);
  });

  group('live transcript refresh ordering', () {
    late CaptureProvider provider;
    late List<Completer<List<ServerConversation>>> reads;

    ServerConversation snapshot(String text, {String id = 'live', List<int>? excluded}) => ServerConversation(
          excludedSpeakers: excluded,
          id: id,
          createdAt: DateTime.utc(2026),
          structured: Structured('Live', 'Live'),
          transcriptSegments: [_segment('a', text)],
        );

    setUp(() {
      reads = [];
      CaptureController.inProgressConversationFetchForTesting = () async {
        final read = Completer<List<ServerConversation>>();
        reads.add(read);
        return (items: await read.future, ok: true, truncated: false);
      };
      provider = CaptureProvider(
        externalActions: MockCaptureExternalActions(),
        excludeSpeaker: (_, __) async => true,
        conversationLocationCapture: _CountingConversationLocationCapture(),
      );
    });

    tearDown(() {
      CaptureController.inProgressConversationFetchForTesting = null;
      provider.dispose();
    });

    test('first read keeps a later line even when the server still has no transcript', () async {
      provider.onSegmentReceived([_segment('a', 'first')]);
      provider.onSegmentReceived([_segment('b', 'second')..start = 2]);
      reads.single.complete([]);
      await _flushEventQueue();
      expect(provider.segments.map((line) => line.text), ['first', 'second']);
    });

    test('a quiet start keeps both live lines when the empty conversation rolls over', () async {
      provider.applyInProgressConversation(snapshot('', id: 'empty')..transcriptSegments.clear());
      provider.onSegmentReceived([_segment('a', 'first')]);
      provider.onSegmentReceived([_segment('b', 'second')..start = 2]);
      reads.single.complete([snapshot('first')]);
      await _flushEventQueue();
      expect(provider.segments.map((line) => line.text), ['first', 'second']);
    });

    test('a read for a new conversation cannot carry over words from the previous one', () async {
      provider.applyInProgressConversation(snapshot('previous'));
      unawaited(provider.refreshInProgressConversations());
      provider.onSegmentReceived([_segment('b', 'previous tail')]);
      reads.single.complete([snapshot('next', id: 'next')]);
      await _flushEventQueue();
      expect(provider.segments.single.text, 'next');
    });

    test('live words already present at refresh keep an empty snapshot from crossing conversations', () async {
      provider.onSegmentReceived([_segment('b', 'previous')]);
      reads.single.complete([snapshot('')..transcriptSegments.clear()]);
      await _flushEventQueue();
      unawaited(provider.refreshInProgressConversations());
      provider.onSegmentReceived([_segment('b', 'previous revised')]);
      reads.last.complete([snapshot('next', id: 'next')]);
      await _flushEventQueue();
      expect(provider.segments.single.text, 'next');
    });

    test('first read keeps the latest revision and loads earlier history', () async {
      provider.onSegmentReceived([_segment('b', 'part')..start = 2]);
      provider.onSegmentReceived([_segment('b', 'partial sentence')..start = 2]);
      final stale = snapshot('earlier');
      stale.transcriptSegments.add(_segment('b', 'part')..start = 2);
      reads.single.complete([stale]);
      await _flushEventQueue();
      expect(provider.segments.map((line) => line.text), ['earlier', 'partial sentence']);
    });

    test('a server correction wins over the initial live text, even with the same id', () async {
      provider.onSegmentReceived([_segment('a', 'part')]);
      provider.onSegmentReceived([_segment('a', 'draft')]);
      reads.single.complete([snapshot('corrected')]);
      await _flushEventQueue();
      expect(provider.segments.single.text, 'corrected');
    });

    test('a translation and a deletion during a reconnect read survive its stale snapshot', () async {
      final initial = snapshot('hello');
      initial.transcriptSegments.add(_segment('b', 'removed'));
      provider.applyInProgressConversation(initial);
      provider.onConnectionStateChanged(false);
      provider.onConnectionStateChanged(true);
      unawaited(provider.refreshInProgressConversations());
      provider.onMessageEventReceived(TranslationEvent(segments: [
        _segment('a', 'hello')..translations = [const Translation(lang: 'es', text: 'hola')],
      ]));
      provider.onMessageEventReceived(SegmentsDeletedEvent(segmentIds: ['b']));
      provider.onMessageEventReceived(TranslationEvent(segments: [_segment('b', 'removed')]));
      reads.single.complete([initial]);
      await _flushEventQueue();
      expect(provider.segments.map((s) => s.id), ['a']);
      expect(provider.segments.single.translations.single.text, 'hola');
    });

    test('a later read can remove a live line missing from the first snapshot', () async {
      provider.onSegmentReceived([_segment('b', 'temporary')..start = 2]);
      reads.single.complete([snapshot('history')]);
      await _flushEventQueue();
      expect(provider.segments.map((s) => s.id), ['a', 'b']);
      unawaited(provider.refreshInProgressConversations());
      reads.last.complete([snapshot('history')]);
      await _flushEventQueue();
      expect(provider.segments.single.id, 'a');
    });

    test('live recognition survives an older unnamed snapshot without overriding a manual name', () async {
      provider.onSegmentReceived([
        _segment('a', 'first')
          ..personId = 'recognized'
          ..speakerLabelSource = 'auto',
        _segment('b', 'second')..isUser = true,
        _segment('c', 'third')..isUser = true,
      ]);
      final stale = snapshot('first');
      stale.transcriptSegments.addAll([
        _segment('b', 'second'),
        _segment('c', 'third')
          ..personId = 'chosen'
          ..speakerLabelSource = 'manual',
      ]);
      reads.single.complete([stale]);
      await _flushEventQueue();
      expect(provider.segments.first.personId, 'recognized');
      expect(provider.segments.first.speakerLabelSource, 'auto');
      expect(provider.segments[1].isUser, isTrue);
      expect(provider.segments.last.isUser, isFalse);
      expect(provider.segments.last.personId, 'chosen');
    });

    test('a speaker assignment during a read survives without a new text event', () async {
      provider.applyInProgressConversation(snapshot('first'));
      unawaited(provider.refreshInProgressConversations());
      provider.onMessageEventReceived(
        SpeakerLabelSuggestionEvent(speakerId: 0, personId: 'user', personName: 'You', segmentId: 'a'),
      );
      expect(provider.segments.single.isUser, isTrue);
      reads.single.complete([snapshot('first')]);
      await _flushEventQueue();
      expect(provider.segments.single.isUser, isTrue);
    });

    test('a server exclusion blocks recognition on both matching and live-only lines', () async {
      provider.onSegmentReceived([
        _segment('a', 'first')..isUser = true,
        _segment('b', 'second')..personId = 'recognized',
      ]);
      reads.single.complete([
        snapshot('first', excluded: [0])
      ]);
      await _flushEventQueue();
      expect(provider.segments.map((s) => s.text), ['first', 'second']);
      expect(provider.segments.every((s) => !s.isUser && s.personId == null), isTrue);
    });

    test('a refresh cannot rename an excluded voice or lose its new line', () async {
      provider.applyInProgressConversation(snapshot('first'));
      unawaited(provider.refreshInProgressConversations());
      expect(await provider.excludeSpeakerFromConversation(0, ['a']), isTrue);
      provider.onSegmentReceived([_segment('b', 'second')..isUser = true]);
      provider.onMessageEventReceived(TranslationEvent(segments: [_segment('b', 'second')..isUser = true]));
      expect(provider.segments.last.isUser, isFalse);
      final stale = snapshot('first');
      stale.transcriptSegments.single
        ..isUser = true
        ..speakerLabelSource = 'manual';
      reads.single.complete([stale]);
      await _flushEventQueue();
      expect(provider.segments.map((line) => line.isUser), [false, false]);
    });

    test('closing the window retires its first read before the next line arrives', () async {
      provider.onSegmentReceived([_segment('a', 'old')]);
      provider.onMessageEventReceived(ConversationProcessingStartedEvent(memory: snapshot('old')));
      provider.onSegmentReceived([_segment('b', 'next')]);
      reads.first.complete([snapshot('old')]);
      await _flushEventQueue();
      expect(provider.segments.single.text, 'next');
      reads.last.complete([snapshot('next history', id: 'next')]);
      await _flushEventQueue();
      expect(provider.segments.map((s) => s.text), containsAll(['next history', 'next']));
    });

    test('a slower earlier refresh cannot replace a newer successful refresh', () async {
      unawaited(provider.refreshInProgressConversations());
      unawaited(provider.refreshInProgressConversations());
      reads.last.complete([snapshot('new')]);
      await _flushEventQueue();
      reads.first.complete([snapshot('old')]);
      await _flushEventQueue();
      expect(provider.segments.single.text, 'new');
    });
  });

  test('first transcript refreshes conversation location without a foreground task', () async {
    final locationCapture = _CountingConversationLocationCapture();
    final provider = CaptureProvider(
      conversationLocationCapture: locationCapture,
      inProgressConversationLoader: () async {},
    );

    provider.onSegmentReceived([_segment('first', 'hello')]);
    await Future<void>.delayed(Duration.zero);

    expect(locationCapture.calls, 1);
    expect(locationCapture.promptIfDeniedArgs, [false]);
    provider.dispose();
  });

  test('streamDeviceRecording does not wait for location capture', () async {
    final locationCapture = _HangingConversationLocationCapture();
    final provider = CaptureProvider(conversationLocationCapture: locationCapture);

    await provider.streamDeviceRecording().timeout(
          const Duration(seconds: 2),
          onTimeout: () => fail('streamDeviceRecording blocked on location capture'),
        );
    expect(locationCapture.calls, 1);
    locationCapture.complete();
    provider.dispose();
  });

  test('homepage no-device streamDeviceRecording is check-only', () async {
    final locationCapture = _CountingConversationLocationCapture();
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-check-only',
    );
    final provider = CaptureProvider(conversationLocationCapture: locationCapture, recordingTelemetry: telemetry);

    await provider.streamDeviceRecording();
    expect(locationCapture.calls, 1);
    expect(locationCapture.promptIfDeniedArgs, [false]);
    expect(events, isEmpty, reason: 'a no-device homepage entry must not emit Recording Start Failed');
    expect(telemetry.recordingId, isNull);
    provider.dispose();
  });

  test('a connected pendant checks denied location silently unless started by the user', () async {
    SharedPreferencesUtil().batchModeEnabled = true;
    addTearDown(() => SharedPreferencesUtil().batchModeEnabled = false);
    var checks = 0;
    var requests = 0;
    final location = ConversationLocationCapture(
      isLocationServiceEnabled: () async => true,
      checkPermission: () async {
        checks++;
        return LocationPermission.denied;
      },
      requestPermission: () async {
        requests++;
        return LocationPermission.deniedForever;
      },
    );
    final device = _device(id: 'omi-1', type: DeviceType.omi);
    final provider = CaptureProvider(conversationLocationCapture: location);
    addTearDown(provider.dispose);
    await provider.streamDeviceRecording(device: device);
    expect(checks, 1);
    expect(requests, 0);
    await provider.streamDeviceRecording(device: device, userInitiated: true);
    expect(requests, 1);
  });

  test('failed device streamDeviceRecording emits capture_unavailable', () async {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-device-fail',
    );
    // Batch mode skips the transcription socket, so this stays hermetic: a
    // device is requested, but no BLE connection exists, so start cannot
    // reach deviceRecord.
    SharedPreferencesUtil().batchModeEnabled = true;
    addTearDown(() => SharedPreferencesUtil().batchModeEnabled = false);
    final provider = CaptureProvider(recordingTelemetry: telemetry);

    await provider.streamDeviceRecording(
      device: _device(id: 'omi-1', type: DeviceType.omi),
    );

    expect(events.map((event) => event.name),
        [RecordingLifecycleTelemetry.requestedEvent, RecordingLifecycleTelemetry.startFailedEvent]);
    expect(events.last.properties['failure_class'], 'capture_unavailable');
    expect(events.last.properties['recording_id'], 'recording-device-fail');
    provider.dispose();
  });

  test('active capture identity survives deletion of the first segment', () {
    final provider = CaptureProvider();
    provider.testSessionStartSeconds = 12345;
    provider.segments = [_segment('first', 'one'), _segment('second', 'two')];

    final captureIdentity = provider.activeCaptureSessionId;
    provider.onMessageEventReceived(SegmentsDeletedEvent(segmentIds: ['first']));

    expect(captureIdentity, startsWith('live-12345-'));
    expect(provider.activeCaptureSessionId, captureIdentity);
    expect(provider.segments.single.id, 'second');
  });

  group('metricsNotifyEnabled', () {
    test('defaults to not notifying on metrics update', () {
      final provider = CaptureProvider();
      // By default, metrics notify is disabled
      // We can verify this by checking that the provider was created successfully
      // and bleReceiveRateKbps/wsSendRateKbps are accessible (default 0)
      expect(provider.bleReceiveRateKbps, 0.0);
      expect(provider.wsSendRateKbps, 0.0);
    });

    test('addMetricsListener() enables metrics notifications on first listener', () {
      final provider = CaptureProvider();
      var notifyCount = 0;
      provider.addListener(() => notifyCount++);

      provider.addMetricsListener();

      // Should notify when first listener is added
      expect(notifyCount, 1);
    });

    test('removeMetricsListener() handles multiple listeners correctly', () {
      final provider = CaptureProvider();
      var notifyCount = 0;
      provider.addListener(() => notifyCount++);

      // Add two listeners
      provider.addMetricsListener();
      provider.addMetricsListener();
      expect(notifyCount, 1); // Only first add triggers notification

      // Remove one listener - metrics should still be enabled
      provider.removeMetricsListener();
      // Provider still has one listener, so metrics are still enabled

      // Remove second listener - metrics now disabled
      provider.removeMetricsListener();

      // Verify count doesn't go negative
      provider.removeMetricsListener();
    });
  });

  group('metricsNotifyEnabled gating', () {
    test('metrics update does NOT call listeners when no metrics listeners registered', () {
      final provider = CaptureProvider();
      var notifyCount = 0;
      provider.addListener(() => notifyCount++);

      // Don't add any metrics listeners - should NOT notify on metrics update
      final initialCount = notifyCount;
      provider.calculateMetricsForTesting();

      // Should not have triggered additional notifications
      expect(notifyCount, initialCount);
    });

    test('metrics update DOES call listeners when at least one metrics listener registered', () {
      final provider = CaptureProvider();
      var notifyCount = 0;
      provider.addListener(() => notifyCount++);

      // Add a metrics listener - this triggers one notification
      provider.addMetricsListener();
      final countAfterAdd = notifyCount;

      // Now metrics update should notify
      provider.calculateMetricsForTesting();

      // Should have triggered an additional notification
      expect(notifyCount, greaterThan(countAfterAdd));
    });
  });

  group('segmentsPhotosVersion', () {
    test('increments on translation event', () {
      final provider = CaptureProvider();
      final segment = _segment('a', 'hello');
      provider.segments = [segment];

      final initialVersion = provider.segmentsPhotosVersion;

      // Simulate translation event
      provider.onMessageEventReceived(
        TranslationEvent(
          segments: [
            TranscriptSegment(
              id: 'a',
              text: 'hello (translated)',
              speaker: 'SPEAKER_00',
              isUser: false,
              personId: null,
              start: 0.0,
              end: 1.0,
              translations: [],
            ),
          ],
        ),
      );

      expect(provider.segmentsPhotosVersion, greaterThan(initialVersion));
    });

    test('increments on segments deleted event', () {
      final provider = CaptureProvider();
      provider.segments = [_segment('a', 'one'), _segment('b', 'two')];

      final initialVersion = provider.segmentsPhotosVersion;

      provider.onMessageEventReceived(SegmentsDeletedEvent(segmentIds: ['a']));

      expect(provider.segmentsPhotosVersion, greaterThan(initialVersion));
    });

    test('increments on new segment received', () {
      final provider = CaptureProvider();
      provider.segments = [_segment('seed', 'seed')];
      final initialVersion = provider.segmentsPhotosVersion;

      provider.onSegmentReceived([_segment('x', 'new')]);

      expect(provider.segmentsPhotosVersion, greaterThan(initialVersion));
    });

    test('increments on photo processing event and updates id', () {
      final provider = CaptureProvider();
      provider.photos = [ConversationPhoto(id: 'temp-photo', base64: 'img', createdAt: DateTime.now())];
      final initialVersion = provider.segmentsPhotosVersion;

      provider.onMessageEventReceived(PhotoProcessingEvent(tempId: 'temp-photo', photoId: 'permanent-photo'));

      expect(provider.photos.first.id, 'permanent-photo');
      expect(provider.segmentsPhotosVersion, greaterThan(initialVersion));
    });

    test('increments on photo described event and updates description', () {
      final provider = CaptureProvider();
      provider.photos = [ConversationPhoto(id: 'photo-1', base64: 'img', createdAt: DateTime.now())];
      final initialVersion = provider.segmentsPhotosVersion;

      provider.onMessageEventReceived(PhotoDescribedEvent(photoId: 'photo-1', description: 'desc', discarded: true));

      expect(provider.photos.first.description, 'desc');
      expect(provider.photos.first.discarded, true);
      expect(provider.segmentsPhotosVersion, greaterThan(initialVersion));
    });
  });

  group('SpeakerLabelSuggestionEvent', () {
    test('retains a name-only suggestion without assigning a person', () {
      final provider = CaptureProvider();
      provider.segments = [_segment('seg1', 'hello')];

      // Wire contract: person_id_for_client can withhold assignment while supplying a name.
      final event = SpeakerLabelSuggestionEvent(speakerId: 0, personId: '', personName: 'Alice', segmentId: 'seg1');

      provider.onMessageEventReceived(event);

      expect(provider.suggestionsBySegmentId['seg1']?.personName, 'Alice');
      expect(provider.segments.first.personId, isNull);
    });

    test('replacing a near match removes the old chip across segments of the same speaker', () {
      final provider = CaptureProvider();
      provider.segments = [_segment('seg1', 'hello'), _segment('seg2', 'later')];
      provider.onMessageEventReceived(SpeakerLabelSuggestionEvent(
          speakerId: 0, personId: '', personName: 'Maya', segmentId: 'seg1', suggestedPersonId: 'maya'));
      provider.onMessageEventReceived(SpeakerLabelSuggestionEvent(
          speakerId: 0, personId: '', personName: 'Sam', segmentId: 'seg2', suggestedPersonId: 'sam'));
      expect(provider.suggestionsBySegmentId.keys, ['seg2']);
      expect(provider.suggestionsBySegmentId['seg2']?.suggestedPersonId, 'sam');
      expect(provider.segments.every((segment) => segment.personId == null), isTrue);
    });

    test('a wire retraction clears every stale chip for that speaker even after its segment leaves', () {
      final provider = CaptureProvider();
      provider.segments = [_segment('seg1', 'hello')];
      provider.onMessageEventReceived(SpeakerLabelSuggestionEvent(
          speakerId: 0, personId: '', personName: 'Maya', segmentId: 'seg1', suggestedPersonId: 'maya'));
      provider.suggestionsBySegmentId['other'] = SpeakerLabelSuggestionEvent(
          speakerId: 1, personId: '', personName: 'Other', segmentId: 'other', suggestedPersonId: 'other');
      provider.segments = [];
      final retraction = SpeakerLabelSuggestionEvent.fromJson(
          {'speaker_id': 0, 'person_id': '', 'person_name': '', 'segment_id': 'new', 'retracted': true});
      provider.onMessageEventReceived(retraction);
      expect(provider.suggestionsBySegmentId.keys, ['other']);
    });

    test('auto-applies assignment when personId is provided', () {
      final provider = CaptureProvider();
      // Create segment with speakerId 1 to match the event
      final segment = TranscriptSegment(
        id: 'seg1',
        text: 'hello',
        speaker: 'SPEAKER_01',
        isUser: false,
        personId: null,
        start: 0.0,
        end: 1.0,
        translations: [],
      );
      provider.segments = [segment];

      // New app path: personId is provided, auto-apply to segment
      final event = SpeakerLabelSuggestionEvent(
        speakerId: 1,
        personId: 'person-123',
        personName: 'Alice',
        segmentId: 'seg1',
      );

      provider.onMessageEventReceived(event);

      // Suggestion should NOT be stored (auto-applied instead)
      expect(provider.suggestionsBySegmentId.containsKey('seg1'), false);
      // Segment should be updated with personId
      expect(provider.segments.first.personId, 'person-123');
    });

    test('ignores suggestion for segments being tagged', () {
      final provider = CaptureProvider();
      provider.segments = [_segment('seg-tagging', 'text')];
      provider.taggingSegmentIds = ['seg-tagging'];

      final event = SpeakerLabelSuggestionEvent(
        speakerId: 1,
        personId: 'person-456',
        personName: 'Bob',
        segmentId: 'seg-tagging',
      );

      provider.onMessageEventReceived(event);

      // Should not store suggestion for segment being tagged
      expect(provider.suggestionsBySegmentId.containsKey('seg-tagging'), false);
    });

    test('ignores suggestion for already assigned segments', () {
      final provider = CaptureProvider();
      final assignedSegment = TranscriptSegment(
        id: 'seg-assigned',
        text: 'hello',
        speaker: 'SPEAKER_00',
        isUser: false,
        personId: 'existing-person',
        start: 0.0,
        end: 1.0,
        translations: [],
      );
      provider.segments = [assignedSegment];

      final event = SpeakerLabelSuggestionEvent(
        speakerId: 1,
        personId: 'new-person',
        personName: 'NewPerson',
        segmentId: 'seg-assigned',
      );

      provider.onMessageEventReceived(event);

      // Should not store suggestion for already assigned segment
      expect(provider.suggestionsBySegmentId.containsKey('seg-assigned'), false);
    });
  });

  group('People cache refresh', () {
    TranscriptSegment _segmentWithPerson(String id, String? personId) {
      return TranscriptSegment(
        id: id,
        text: 'text',
        speaker: 'SPEAKER_00',
        isUser: false,
        personId: personId,
        start: 0.0,
        end: 1.0,
        translations: [],
      );
    }

    test('triggers setPeople when segment has unknown personId', () {
      final provider = CaptureProvider();
      final mockExternalActions = MockCaptureExternalActions();
      provider.updateExternalActions(mockExternalActions);

      // Pre-populate segments to skip platform-specific initialization code
      provider.segments = [_segmentWithPerson('seed', null)];

      // Segment with personId that's not in cache (cachedPeople is empty)
      final segments = [_segmentWithPerson('seg1', 'unknown-person-id')];

      provider.onSegmentReceived(segments);

      // Should have triggered setPeople
      expect(mockExternalActions.setPeopleCallCount, 1);
    });

    test('does not trigger refresh for segments without personId', () {
      final provider = CaptureProvider();
      final mockExternalActions = MockCaptureExternalActions();
      provider.updateExternalActions(mockExternalActions);

      // Pre-populate segments to skip platform-specific initialization code
      provider.segments = [_segmentWithPerson('seed', null)];

      final segments = [_segmentWithPerson('seg2', null)];

      provider.onSegmentReceived(segments);

      // Should NOT trigger setPeople (no personId to check)
      expect(mockExternalActions.setPeopleCallCount, 0);
    });

    test('does not trigger multiple refreshes while one is in-flight', () async {
      final provider = CaptureProvider();
      final mockExternalActions = MockCaptureExternalActions();

      // Set up a completer to control when setPeople completes
      final completer = Completer<void>();
      mockExternalActions.setSetPeopleCompleter(completer);

      provider.updateExternalActions(mockExternalActions);

      // Pre-populate segments to skip platform-specific initialization code
      provider.segments = [_segmentWithPerson('seed', null)];

      // First segment with unknown personId
      final segments1 = [_segmentWithPerson('seg-a', 'unknown-1')];
      provider.onSegmentReceived(segments1);

      // Should trigger first call
      expect(mockExternalActions.setPeopleCallCount, 1);

      // Second segment with different unknown personId while first is still in-flight
      final segments2 = [_segmentWithPerson('seg-b', 'unknown-2')];
      provider.onSegmentReceived(segments2);

      // Should NOT trigger another call (first is still in-flight)
      expect(mockExternalActions.setPeopleCallCount, 1);

      // Complete the first call
      completer.complete();
      await Future.delayed(Duration.zero); // Let the future complete

      // Third segment - now a new call should be allowed
      final segments3 = [_segmentWithPerson('seg-c', 'unknown-3')];
      provider.onSegmentReceived(segments3);

      // Should trigger a new call
      expect(mockExternalActions.setPeopleCallCount, 2);
    });

    test('a failed refresh from unknown-person segments reschedules without an unhandled zone error', () async {
      final sentinel = StateError('people-refresh-boom');
      final deterministicStack = StackTrace.fromString('#0      _fail (package:omi/fake.dart:1:1)');
      final actions = MockCaptureExternalActions();
      final provider = _seamedProvider(actions);
      provider.segments = [_segmentWithPerson('seed', null)];

      final outcome = await _runInGuardedZone(() async {
        final first = Completer<void>();
        actions.setSetPeopleCompleter(first);
        provider.onSegmentReceived([_segmentWithPerson('seg-a', 'seg-person-a')]);
        expect(actions.setPeopleCallCount, 1);
        provider.onSegmentReceived([_segmentWithPerson('seg-b', 'seg-person-b')]);
        expect(actions.setPeopleCallCount, 1);
        first.completeError(sentinel, deterministicStack);
        await _flushEventQueue();
        final second = Completer<void>();
        actions.setSetPeopleCompleter(second);
        provider.onSegmentReceived([_segmentWithPerson('seg-c', 'seg-person-c')]);
        expect(actions.setPeopleCallCount, 2);
        second.complete();
        await _flushEventQueue();
        provider.dispose();
      });

      expect(outcome.harnessError, isNull);
      expect(outcome.unhandled, isEmpty);
      expect(crashlytics.recordErrors, hasLength(1));
      final args = crashlytics.recordErrors.single.arguments as Map<dynamic, dynamic>;
      expect(args['exception'], 'capture_people_refresh_segments: StateError');
      expect(args['fatal'], isFalse);
      expect(args['stackTraceElements'], isNotEmpty);
    });

    test('a failed refresh from a speaker suggestion reschedules without an unhandled zone error', () async {
      final sentinel = StateError('people-refresh-boom');
      final deterministicStack = StackTrace.fromString('#0      _fail (package:omi/fake.dart:1:1)');
      final actions = MockCaptureExternalActions();
      final provider = _seamedProvider(actions);
      provider.segments = [
        _segmentWithPerson('seg-a', null),
        _segmentWithPerson('seg-b', null)..speakerId = 1,
        _segmentWithPerson('seg-c', null)..speakerId = 2,
      ];

      final outcome = await _runInGuardedZone(() async {
        final first = Completer<void>();
        actions.setSetPeopleCompleter(first);
        provider.onMessageEventReceived(
            SpeakerLabelSuggestionEvent(speakerId: 0, personId: 'suggested-a', personName: 'A', segmentId: 'seg-a'));
        expect(actions.setPeopleCallCount, 1);
        provider.onMessageEventReceived(
            SpeakerLabelSuggestionEvent(speakerId: 1, personId: 'suggested-b', personName: 'B', segmentId: 'seg-b'));
        expect(actions.setPeopleCallCount, 1);
        first.completeError(sentinel, deterministicStack);
        await _flushEventQueue();
        expect(crashlytics.recordErrors, hasLength(1));
        final second = Completer<void>();
        actions.setSetPeopleCompleter(second);
        provider.onMessageEventReceived(
            SpeakerLabelSuggestionEvent(speakerId: 2, personId: 'suggested-c', personName: 'C', segmentId: 'seg-c'));
        expect(actions.setPeopleCallCount, 2);
        second.complete();
        await _flushEventQueue();
        provider.dispose();
      });

      expect(outcome.harnessError, isNull);
      expect(outcome.unhandled, isEmpty);
      expect(crashlytics.recordErrors, hasLength(1));
      final args = crashlytics.recordErrors.single.arguments as Map<dynamic, dynamic>;
      expect(args['exception'], 'capture_people_refresh_suggestion: StateError');
      expect(args['fatal'], isFalse);
      expect(args['stackTraceElements'], isNotEmpty);
    });

    test('a suggestion joining a segment-owned refresh attaches no second error observer', () async {
      final sentinel = StateError('people-refresh-boom');
      final deterministicStack = StackTrace.fromString('#0      _fail (package:omi/fake.dart:1:1)');
      final actions = MockCaptureExternalActions();
      final provider = _seamedProvider(actions);
      provider.segments = [
        _segmentWithPerson('seed', null),
        _segmentWithPerson('seg-b', null)..speakerId = 1,
      ];

      final outcome = await _runInGuardedZone(() async {
        final gate = Completer<void>();
        actions.setSetPeopleCompleter(gate);
        provider.onSegmentReceived([_segmentWithPerson('seg-a', 'seg-person-a')]);
        expect(actions.setPeopleCallCount, 1);
        provider.onMessageEventReceived(
            SpeakerLabelSuggestionEvent(speakerId: 1, personId: 'suggested-b', personName: 'B', segmentId: 'seg-b'));
        expect(actions.setPeopleCallCount, 1);
        gate.completeError(sentinel, deterministicStack);
        await _flushEventQueue();
        provider.dispose();
      });

      expect(outcome.harnessError, isNull);
      expect(outcome.unhandled, isEmpty);
      expect(crashlytics.recordErrors, hasLength(1));
      expect(crashlytics.recordErrors.single.arguments['exception'], 'capture_people_refresh_segments: StateError');
    });
  });

  group('external actions port', () {
    test('repeated external-action updates do not schedule duplicate startup recovery', () {
      fakeAsync((async) {
        final provider = CaptureProvider();
        final pendingTimersBeforeUpdates = async.pendingTimers.length;

        provider.updateExternalActions(MockCaptureExternalActions());
        provider.updateExternalActions(MockCaptureExternalActions());

        expect(async.pendingTimers, hasLength(pendingTimersBeforeUpdates));
      });
    });

    test('topConversationId delegates through external actions', () {
      final provider = CaptureProvider();
      final mockExternalActions = MockCaptureExternalActions()..topConversationIdOverride = 'conversation-1';

      provider.updateExternalActions(mockExternalActions);

      expect(provider.topConversationId, 'conversation-1');
    });

    test('bare provider does not reset freemium threshold when usage state is unknown', () async {
      final provider = CaptureProvider();
      provider.onMessageEventReceived(
        FreemiumThresholdReachedEvent(remainingSeconds: 120, action: FreemiumAction.setupOnDeviceStt),
      );

      expect(provider.freemiumThresholdReached, isTrue);
      await provider.checkCreditsAndResetThresholdIfNeeded();

      expect(provider.freemiumThresholdReached, isTrue);
    });

    test('resets freemium threshold when wired usage state reports credits restored', () async {
      final provider = CaptureProvider();
      final mockExternalActions = MockCaptureExternalActions()..outOfCreditsOverride = false;
      provider.updateExternalActions(mockExternalActions);
      provider.onMessageEventReceived(
        FreemiumThresholdReachedEvent(remainingSeconds: 120, action: FreemiumAction.setupOnDeviceStt),
      );

      await provider.checkCreditsAndResetThresholdIfNeeded();

      expect(mockExternalActions.fetchSubscriptionCallCount, 1);
      expect(provider.freemiumThresholdReached, isFalse);
    });
  });

  group('onClosed warning snackbar', () {
    Future<void> _pumpAppWithScaffold(WidgetTester tester) async {
      await tester.pumpWidget(
        MaterialApp(
          navigatorKey: globalNavigatorKey,
          localizationsDelegates: const [
            AppLocalizations.delegate,
            GlobalMaterialLocalizations.delegate,
            GlobalWidgetsLocalizations.delegate,
            GlobalCupertinoLocalizations.delegate,
          ],
          supportedLocales: AppLocalizations.supportedLocales,
          home: const Scaffold(body: SizedBox.shrink()),
        ),
      );
      await tester.pump();
    }

    testWidgets('does not show reconnecting warning when not phone mic recording', (tester) async {
      final provider = CaptureProvider();
      provider.onConnectionStateChanged(true);
      provider.updateRecordingState(RecordingState.stop);

      await _pumpAppWithScaffold(tester);

      provider.onClosed();
      await tester.pump();

      final context = tester.element(find.byType(Scaffold));
      final expectedText = AppLocalizations.of(context).transcriptionPausedReconnecting;

      expect(find.byType(SnackBar), findsNothing);
      expect(find.text(expectedText), findsNothing);
      provider.dispose();
    });
  });

  group('terminal live transcription status', () {
    test('preserves server STT failure across socket close until ready', () {
      final provider = CaptureProvider();
      final failure = MessageServiceStatusEvent(
        status: 'stt_failed',
        outcome: 'upstream_error',
        provider: 'deepgram',
        retryable: true,
        reason: 'connection_lost',
      );

      provider.onMessageEventReceived(failure);
      expect(provider.terminalTranscriptionFailure?.outcome, 'upstream_error');
      expect(provider.terminalTranscriptionFailure?.retryable, isTrue);

      provider.onClosed();
      expect(provider.terminalTranscriptionFailure?.status, 'stt_failed');

      provider.onMessageEventReceived(MessageServiceStatusEvent(status: 'ready'));
      expect(provider.terminalTranscriptionFailure, isNull);
      provider.dispose();
    });

    test('parses legacy and populated service-status payloads additively', () {
      final legacy = MessageServiceStatusEvent.fromJson({'type': 'service_status', 'status': 'ready'});
      final failed = MessageServiceStatusEvent.fromJson({
        'type': 'service_status',
        'status': 'stt_failed',
        'outcome': 'timeout',
        'provider': 'parakeet',
        'retryable': true,
        'reason': 'send_failed',
      });

      expect(legacy.outcome, isNull);
      expect(failed.outcome, 'timeout');
      expect(failed.provider, 'parakeet');
      expect(failed.retryable, isTrue);
      expect(failed.reason, 'send_failed');
    });
  });

  // Regression coverage for issue #6499: before this change, a socket drop
  // during phone-mic recording (e.g. triggered by an iOS audio session
  // interruption from an incoming call) left recordingState stuck at `record`,
  // so the UI kept claiming the session was live while the pipeline was dead.
  group('onClosed recordingState reflection (#6499)', () {
    test('leaves deviceRecord state untouched when socket drops', () {
      final provider = CaptureProvider();
      provider.onConnectionStateChanged(true);
      provider.updateRecordingState(RecordingState.deviceRecord);

      provider.onClosed();

      expect(provider.recordingState, RecordingState.deviceRecord);
      provider.updateRecordingState(RecordingState.stop);
      provider.dispose();
    });

    test('leaves stop state untouched when onClosed fires after user stop', () {
      final provider = CaptureProvider();
      provider.onConnectionStateChanged(true);
      provider.updateRecordingState(RecordingState.stop);

      provider.onClosed();

      expect(provider.recordingState, RecordingState.stop);
      expect(provider.keepAliveScheduledForTesting, isFalse);
      provider.dispose();
    });

    test('schedules reconnect only for an active device capture', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      provider.updateRecordingState(RecordingState.deviceRecord);

      provider.onClosed();

      expect(provider.keepAliveScheduledForTesting, isTrue);
      provider.updateRecordingState(RecordingState.stop);
      provider.onClosed();
      expect(provider.keepAliveScheduledForTesting, isFalse);
      provider.dispose();
    });

    test('does not reconnect after device capture stops while codec lookup is pending', () async {
      final codec = Completer<BleAudioCodec>();
      final provider = _CountingSocketCaptureProvider(audioCodecLoader: (_) => codec.future);
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      provider.updateRecordingState(RecordingState.deviceRecord);

      final reconnect = provider.reconnectActiveCaptureForTesting();
      await Future<void>.delayed(Duration.zero);
      provider.updateRecordingState(RecordingState.stop);
      codec.complete(BleAudioCodec.opus);
      await reconnect;

      expect(provider.openCalls, 0);
      provider.dispose();
    });

    test('system audio capture remains eligible for websocket reconnect', () async {
      final provider = _CountingSocketCaptureProvider();
      provider.updateRecordingState(RecordingState.systemAudioRecord);

      await provider.reconnectActiveCaptureForTesting();

      expect(provider.openCalls, 1);
      provider.dispose();
    });

    test('onConnected does not alter stop state', () {
      final provider = CaptureProvider();
      provider.onConnectionStateChanged(true);
      provider.updateRecordingState(RecordingState.stop);

      provider.onConnected();

      expect(provider.recordingState, RecordingState.stop);
      provider.dispose();
    });
  });

  // ------------------------------------------------------------------ //
  // Issue #7548: Background Mode fail-closed guardrail tests           //
  // ------------------------------------------------------------------ //

  group('hasNativeBleAudioRoute', () {
    test('returns false when no device connected', () {
      final provider = CaptureProvider();
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('returns false for empty device id (stale sentinel)', () {
      final provider = CaptureProvider();
      // Simulate an Omi device with empty id — should be rejected to avoid
      // false positive where a sentinel device is treated as available.
      provider.updateRecordingDevice(_device(id: '', type: DeviceType.omi));
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('returns true for Omi device with non-empty id', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      expect(provider.hasNativeBleAudioRoute, isTrue);
      provider.dispose();
    });

    test('returns true for OpenGlass device with non-empty id', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: '11:22:33:44:55:66', type: DeviceType.openglass));
      expect(provider.hasNativeBleAudioRoute, isTrue);
      provider.dispose();
    });

    test('returns true for Friend Pendant device with non-empty id', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.friendPendant));
      expect(provider.hasNativeBleAudioRoute, isTrue);
      provider.dispose();
    });

    test('returns false for Apple Watch', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.appleWatch));
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('returns false for Bee', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.bee));
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('returns false for Fieldy', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.fieldy));
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('returns true for Limitless (flash-drain route) but no background-stream route', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.limitless));
      expect(provider.hasNativeBleAudioRoute, isTrue);
      expect(provider.hasNativeBackgroundStreamRoute, isFalse);
      provider.dispose();
    });

    test('returns false for Plaud', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.plaud));
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });
  });

  // Reviewer item 1 (PR #27791): a wrong key during capture must put the
  // capture controller itself into Omi's existing no-audio, action-required
  // state, and recover once the right key decodes. The classifiers are unit
  // tested in bee_encrypted_audio; these drive the live capture controller.
  group('Bee capture state in the capture controller', () {
    const beeId = 'AA:BB:CC:DD:EE:FF';

    setUp(() => BeeDeviceConnection.encryptionStatus.value = const {});
    tearDown(() => BeeDeviceConnection.encryptionStatus.value = const {});

    test('a wrong key reads as no-audio and action-required, then the right key ends it', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: beeId, type: DeviceType.bee));

      // A key that will not decrypt: capture must not read as listening, and the
      // user is sent to the key page (Omi's no-audio, action-required state).
      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.keyDoesNotDecrypt};
      expect(provider.pendantCaptureVerified, isFalse);
      expect(provider.pendantCaptureActionRequired, isTrue);

      // No key at all is the same user action.
      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.needsFullToken};
      expect(provider.pendantCaptureVerified, isFalse);
      expect(provider.pendantCaptureActionRequired, isTrue);

      // The right key decodes: ready clears the action and reads as listening,
      // with no reconnect.
      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.ready};
      expect(provider.pendantCaptureActionRequired, isFalse);
      expect(provider.pendantCaptureVerified, isTrue);

      provider.dispose();
    });

    test('awaiting the first decrypted audio is a wait, not a user action', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: beeId, type: DeviceType.bee));

      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.awaitingAudio};
      expect(provider.pendantCaptureActionRequired, isFalse);
      expect(provider.pendantCaptureVerified, isFalse);

      provider.dispose();
    });

    test('the handshake window (connected, no frames yet) is a wait, never listening', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: beeId, type: DeviceType.bee));

      // Connected, the encrypted handshake running (no key, nonce or decoded
      // audio yet): the window that used to read as live at zero audio. It must
      // not read as verified, and it is a wait, not a user action.
      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.connecting};
      expect(provider.pendantCaptureVerified, isFalse);
      expect(provider.pendantCaptureActionRequired, isFalse);

      provider.dispose();
    });

    test('connected with no usable key (and a wrong key) is action-required, never listening', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: beeId, type: DeviceType.bee));

      for (final status in [
        BeeEncryptionStatus.sealedNoKey,
        BeeEncryptionStatus.needsFullToken,
        BeeEncryptionStatus.wrongDevice,
        BeeEncryptionStatus.keyDoesNotDecrypt,
        BeeEncryptionStatus.installRejected,
        BeeEncryptionStatus.noSecureIds,
      ]) {
        BeeDeviceConnection.encryptionStatus.value = {beeId: status};
        expect(provider.pendantCaptureVerified, isFalse, reason: '$status must not read as listening');
        expect(provider.pendantCaptureActionRequired, isTrue, reason: '$status needs the user');
      }

      provider.dispose();
    });

    test('only a decrypting key reads as listening (recovery)', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: beeId, type: DeviceType.bee));

      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.keyDoesNotDecrypt};
      expect(provider.pendantCaptureVerified, isFalse);

      BeeDeviceConnection.encryptionStatus.value = {beeId: BeeEncryptionStatus.ready};
      expect(provider.pendantCaptureVerified, isTrue);
      expect(provider.pendantCaptureActionRequired, isFalse);

      provider.dispose();
    });
  });

  group('setBackgroundModeEnabled', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      SharedPreferencesUtil().batchModeEnabled = false;
      SharedPreferencesUtil().backgroundModeEnabled = false;
      await SharedPreferencesUtil().saveBool('nativeBleStreamingEnabled', false);
      await SharedPreferencesUtil().saveBool('nativeBleForegroundReady', false);
      await SharedPreferencesUtil().remove('nativeBleStreamConfig');
    });

    test('disable clears realtime prefs and stale config when batch mode is off', () async {
      final provider = CaptureProvider();
      // Pre-set prefs to true to verify they get cleared
      SharedPreferencesUtil().backgroundModeEnabled = true;
      await SharedPreferencesUtil().saveBool('nativeBleStreamingEnabled', true);
      await SharedPreferencesUtil().saveBool('nativeBleForegroundReady', true);
      await SharedPreferencesUtil().saveString('nativeBleStreamConfig', '{"test": true}');

      final result = await provider.setBackgroundModeEnabled(false);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleForegroundReady'), isFalse);
      expect(SharedPreferencesUtil().getString('nativeBleStreamConfig'), isEmpty);
      provider.dispose();
    });

    test('disable keeps native config when batch mode still needs it without a live route', () async {
      final provider = CaptureProvider();
      SharedPreferencesUtil().batchModeEnabled = true;
      SharedPreferencesUtil().backgroundModeEnabled = true;
      await SharedPreferencesUtil().saveBool('nativeBleStreamingEnabled', true);
      await SharedPreferencesUtil().saveBool('nativeBleForegroundReady', true);
      await SharedPreferencesUtil().saveString('nativeBleStreamConfig', '{"test": true}');

      final result = await provider.setBackgroundModeEnabled(false);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleForegroundReady'), isFalse);
      expect(SharedPreferencesUtil().getString('nativeBleStreamConfig'), '{"test": true}');
      provider.dispose();
    });

    test('enable rejects when no device connected', () async {
      final provider = CaptureProvider();

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      provider.dispose();
    });

    test('enable rejects for device with no native route (Apple Watch)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.appleWatch));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      provider.dispose();
    });

    test('enable rejects for device with no native route (Bee)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.bee));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      provider.dispose();
    });

    test('enable rejects for device with no native route (Fieldy)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.fieldy));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      provider.dispose();
    });

    test('enable rejects for device with no native route (Limitless)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.limitless));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      provider.dispose();
    });

    test('enable rejects for device with no native route (Plaud)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.plaud));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      provider.dispose();
    });

    test('enable rejects for empty-id Omi device (stale sentinel)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: '', type: DeviceType.omi));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      provider.dispose();
    });

    test('enable accepts for Omi device with valid id', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);
      // Batch mode is off by default, so nativeBleStreamingEnabled should be true
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isTrue);
      provider.dispose();
    });

    test('keeps native Omi background audio disabled when Custom STT raw forwarding is off', () async {
      await SharedPreferencesUtil().saveCustomSttConfig(
        const CustomSttConfig(provider: SttProvider.onDeviceWhisper, sendRawAudioToOmi: false),
      );
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      provider.dispose();
    });

    test('enable preserves foreground-ready when foreground streaming is already active', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      await SharedPreferencesUtil().saveBool('nativeBleForegroundReady', true);

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isTrue);
      expect(SharedPreferencesUtil().getBool('nativeBleForegroundReady'), isTrue);
      provider.dispose();
    });

    test('enable accepts for OpenGlass device with valid id', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: '11:22:33:44:55:66', type: DeviceType.openglass));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isTrue);
      provider.dispose();
    });

    test('enable accepts for Friend Pendant device with valid id', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.friendPendant));

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isTrue);
      provider.dispose();
    });

    test('enable with batch mode on sets backgroundModeEnabled but not nativeBleStreaming', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      SharedPreferencesUtil().batchModeEnabled = true;

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);
      // Batch mode is on, so native streaming should stay false
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      provider.dispose();
    });

    test('rejected enable clears stale config', () async {
      final provider = CaptureProvider();
      // No device connected — should reject
      await SharedPreferencesUtil().saveString('nativeBleStreamConfig', '{"stale": true}');
      await SharedPreferencesUtil().saveBool('nativeBleStreamingEnabled', true);
      await SharedPreferencesUtil().saveBool('nativeBleForegroundReady', true);
      SharedPreferencesUtil().backgroundModeEnabled = true;

      final result = await provider.setBackgroundModeEnabled(true);

      expect(result, isFalse);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      expect(SharedPreferencesUtil().getBool('nativeBleForegroundReady'), isFalse);
      expect(SharedPreferencesUtil().getString('nativeBleStreamConfig'), isEmpty);
      provider.dispose();
    });

    test('enable/disable cycle works for valid device', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));

      // Enable
      expect(await provider.setBackgroundModeEnabled(true), isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isTrue);

      // Disable
      expect(await provider.setBackgroundModeEnabled(false), isTrue);
      expect(SharedPreferencesUtil().backgroundModeEnabled, isFalse);

      provider.dispose();
    });
  });

  group('unsupported Custom STT codec privacy recovery', () {
    setUp(() async {
      SharedPreferences.setMockInitialValues({});
      await SharedPreferencesUtil.init();
      await SharedPreferencesUtil().saveCustomSttConfig(
        const CustomSttConfig(provider: SttProvider.onDeviceWhisper, sendRawAudioToOmi: false),
      );
      await SharedPreferencesUtil().saveBool('nativeBleStreamingEnabled', true);
    });

    tearDown(() async {
      await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    });

    test('disables native Omi audio and schedules a websocket retry', () {
      fakeAsync((async) {
        final provider = _NullSocketCaptureProvider();
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);
        var completed = false;

        provider.changeAudioRecordProfile(audioCodec: BleAudioCodec.lc3FS1030).then((_) => completed = true);
        async.flushMicrotasks();

        expect(completed, isTrue);
        expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
        // The keepalive and continuity watchdog also own periodic timers.
        expect(
          async.pendingTimers.any((timer) => !timer.isPeriodic && timer.duration == const Duration(seconds: 1)),
          isTrue,
        );
        provider.dispose();
      });
    });

    test('does not schedule a websocket retry when capture is idle', () {
      fakeAsync((async) {
        final provider = CaptureProvider();
        final timersBefore = async.pendingTimers.length;

        provider.changeAudioRecordProfile(audioCodec: BleAudioCodec.lc3FS1030);
        async.flushMicrotasks();

        expect(async.pendingTimers.length, timersBefore);
        provider.dispose();
      });
    });
  });

  group('stale reconciliation — hasNativeBleAudioRoute after device switch', () {
    test('switching from valid device to no device clears route', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      expect(provider.hasNativeBleAudioRoute, isTrue);

      provider.updateRecordingDevice(null);
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('switching from Omi to Apple Watch clears route', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      expect(provider.hasNativeBleAudioRoute, isTrue);

      provider.updateRecordingDevice(_device(id: '11:22:33:44:55:66', type: DeviceType.appleWatch));
      expect(provider.hasNativeBleAudioRoute, isFalse);
      provider.dispose();
    });

    test('switching from no-route device to Omi gains route', () {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.fieldy));
      expect(provider.hasNativeBleAudioRoute, isFalse);

      provider.updateRecordingDevice(_device(id: '11:22:33:44:55:66', type: DeviceType.omi));
      expect(provider.hasNativeBleAudioRoute, isTrue);
      provider.dispose();
    });
  });

  group('Background Mode + batch mode interaction', () {
    setUp(() {
      SharedPreferencesUtil().batchModeEnabled = false;
      SharedPreferencesUtil().backgroundModeEnabled = false;
    });

    test('enable background, then enable batch: streaming should be false', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));

      await provider.setBackgroundModeEnabled(true);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isTrue);

      // setBatchMode turns batch on
      await provider.setBatchMode(true);
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      provider.dispose();
    });

    test('batch on, then enable background: streaming should be false (batch wins)', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
      SharedPreferencesUtil().batchModeEnabled = true;

      await provider.setBackgroundModeEnabled(true);
      // setBackgroundModeEnabled with batch mode on should keep nativeBleStreaming false
      expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);
      provider.dispose();
    });
  });

  // ------------------------------------------------------------------ //
  // Device mute persistence: a double-tap mute must survive an app      //
  // kill/restart, otherwise the device silently resumes recording on    //
  // the next reconnect (Featurebase: "If I turn off recording why       //
  // doesn't it stay off?", "Cv1 unmutes on disconnect/reconnect").      //
  // ------------------------------------------------------------------ //
  group('device mute persistence', () {
    setUp(() async {
      await SharedPreferencesUtil().setCaptureMuted(false);
    });

    test('constructor restores the shared muted capture policy', () async {
      await SharedPreferencesUtil().setCaptureMuted(true);

      final provider = CaptureProvider();

      // _isPaused restored from prefs so the reconnect path re-applies the mute
      // instead of resuming capture.
      expect(provider.isPaused, isTrue);
      provider.dispose();
    });

    test('constructor leaves recording unpaused when capture policy permits it', () async {
      await SharedPreferencesUtil().setCaptureMuted(false);

      final provider = CaptureProvider();

      expect(provider.isPaused, isFalse);
      provider.dispose();
    });

    test('pauseDeviceRecording cannot confirm mute without a device connection', () async {
      final provider = CaptureProvider();
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));

      await expectLater(provider.pauseDeviceRecording(), throwsStateError);

      expect(provider.isPaused, isFalse);
      expect(SharedPreferencesUtil().capturePolicy.muted, isFalse);
      provider.dispose();
    });

    test('pauseDeviceRecording persists local mute after the pendant acknowledges', () async {
      final written = <bool>[];
      final provider = CaptureProvider(
        deviceMuteWriter: (id, muted) async {
          expect(SharedPreferencesUtil().capturePolicy.muted, isFalse);
          written.add(muted);
        },
      );
      provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));

      await provider.pauseDeviceRecording();

      expect(written, [true]);
      expect(provider.isPaused, isTrue);
      expect(SharedPreferencesUtil().capturePolicy.muted, isTrue);
      provider.dispose();
    });

    test('reconnect restores paused UI from device mute state', () async {
      await SharedPreferencesUtil().setCaptureMuted(false);
      final provider = CaptureProvider();
      expect(provider.isPaused, isFalse);

      expect(await provider.applyReconnectMute(deviceMuted: true), isTrue);
      expect(provider.isPaused, isTrue);
      expect(SharedPreferencesUtil().deviceMuted, isTrue);
      provider.dispose();
    });

    test('reconnect stays paused when device mute is unknown and local mute is set', () async {
      await SharedPreferencesUtil().setCaptureMuted(true);
      final provider = CaptureProvider();
      expect(await provider.applyReconnectMute(deviceMuted: null), isTrue);
      expect(provider.isPaused, isTrue);
      provider.dispose();
    });

    test('reconnect unpauses when the device reports unmuted', () async {
      await SharedPreferencesUtil().setCaptureMuted(true);
      final provider = CaptureProvider();
      expect(provider.isPaused, isTrue);
      expect(await provider.applyReconnectMute(deviceMuted: false), isFalse);
      expect(provider.isPaused, isFalse);
      expect(SharedPreferencesUtil().deviceMuted, isFalse);
      provider.dispose();
    });
  });

  // Regression coverage for issue #6311: before this change
  // `transcriptServiceReady` was `_transcriptServiceReady && _isConnected`, so a
  // transient ConnectivityService flicker (WiFi↔cellular handoff, brief DNS
  // hiccup) flipped the header to "Recording, reconnecting" even while the
  // transcript WebSocket was alive and segments were flowing. The socket
  // lifecycle is the authoritative signal; a connectivity change must never
  // change transcript-service readiness.
  group('transcriptServiceReady is socket-driven, not connectivity-driven (#6311)', () {
    test('connectivity flicker does not toggle readiness of a ready socket', () {
      final provider = CaptureProvider();

      // Drive the provider into the socket-subscribed state (the scenario the
      // old getter got wrong): onConnected mirrors the transcript WebSocket
      // subscribing, which sets _transcriptServiceReady = true.
      provider.onConnected();
      expect(provider.transcriptServiceReady, isTrue);

      // A connectivity flicker must not toggle readiness off. Before the fix
      // this ANDed _isConnected=false into the getter and manufactured a false
      // "Recording, reconnecting" over a healthy socket.
      provider.onConnectionStateChanged(false);
      expect(provider.transcriptServiceReady, isTrue, reason: 'ready socket must survive a connectivity flicker');

      // And it must not depend on connectivity coming back either.
      provider.onConnectionStateChanged(true);
      expect(provider.transcriptServiceReady, isTrue);

      // A socket close is the only thing that should end readiness.
      provider.onClosed();
      expect(provider.transcriptServiceReady, isFalse, reason: 'socket close must end transcript readiness');
      provider.dispose();
    });
  });

  // Regression coverage for issue #11305: the keep-alive reconnect callback is
  // async, so a tick could call _initiateWebsocket() again while the previous
  // attempt was still connecting. The capture log showed reconnect attempts 24
  // and 25 overlapping (12s apart, both reaching service-ready), which opens
  // duplicate /v4/listen sessions and races the controller state.
  group('no duplicate transcription connection attempt (#11305)', () {
    Future<void> settle() async {
      for (var i = 0; i < 50; i++) {
        await Future<void>.delayed(Duration.zero);
      }
    }

    setUp(() {
      // Batch mode short-circuits the socket entirely; an earlier test leaves
      // the shared preference on.
      SharedPreferencesUtil().batchModeEnabled = false;
    });

    Future<void> startAttempt(
      _GatedSocketCaptureProvider provider, {
      BleAudioCodec codec = BleAudioCodec.pcm16,
      int sampleRate = 16000,
    }) =>
        provider.changeAudioRecordProfile(
          audioCodec: codec,
          sampleRate: sampleRate,
          source: ConversationSource.phone.name,
        );

    test('drops a reconnect attempt while one is still in flight', () async {
      final provider = _GatedSocketCaptureProvider();

      final first = startAttempt(provider);
      await settle();
      expect(provider.openCalls, 1, reason: 'the first attempt must reach the socket service');

      // Second attempt arrives before the first completes: previously it opened
      // a second socket, now it is dropped.
      await startAttempt(provider);
      expect(provider.openCalls, 1, reason: 'an overlapping attempt must not open a second socket');

      provider.release(0);
      await first;

      // The guard clears once the attempt finishes, so reconnects still work.
      final next = startAttempt(provider);
      await settle();
      expect(provider.openCalls, 2, reason: 'a later attempt must connect again');

      provider.releaseAll();
      await next;
      provider.dispose();
    });

    test('does not drop an attempt with different parameters', () async {
      final provider = _GatedSocketCaptureProvider();

      final first = startAttempt(provider);
      await settle();
      expect(provider.openCalls, 1);

      // A different codec is a new intent (e.g. the user starts phone mic while
      // a device reconnect is in flight), not the same attempt repeated.
      final other = startAttempt(provider, codec: BleAudioCodec.opus, sampleRate: 16000);
      await settle();
      expect(provider.openCalls, 2, reason: 'a differently configured attempt must not be gated');

      provider.releaseAll();
      await first;
      await other;
      provider.dispose();
    });
  });

  group('in-progress conversation poll cycle', () {
    // The socket starts this cycle on every connect. Restarting an already
    // running cycle put its attempt counter back to zero, so a connection that
    // reconnects more often than the give-up window kept the app polling
    // GET /v1/conversations?...&statuses=in_progress indefinitely instead of
    // ever reaching the cap.
    test('a reconnect mid-cycle does not reset the attempt counter', () {
      fakeAsync((async) {
        final provider = CaptureProvider(inProgressConversationLoader: () async => []);
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);

        provider.startInProgressConversationRefreshForTesting();
        async.elapse(const Duration(seconds: 10));
        async.flushMicrotasks();

        final attemptsBeforeReconnect = provider.inProgressConversationRefreshAttemptsForTesting;
        expect(attemptsBeforeReconnect, greaterThan(0));

        // Simulate a socket reconnect landing while the cycle is still running.
        provider.startInProgressConversationRefreshForTesting();

        expect(
          provider.inProgressConversationRefreshAttemptsForTesting,
          attemptsBeforeReconnect,
          reason: 'a reconnect must not restart an already-running poll cycle',
        );

        provider.dispose();
      });
    });

    // SCA-9445: a locked phone kept polling GET /v1/conversations?statuses=in_progress every 2 s for its
    // first minute after each connect. The read only refreshes what the screen shows.
    test('locking stops the poll: no reads while in the background, one catch-up read on resume', () {
      fakeAsync((async) {
        var loadCalls = 0;
        final provider = CaptureProvider(inProgressConversationLoader: () async {
          loadCalls++;
        });
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);

        provider.startInProgressConversationRefreshForTesting();
        async.elapse(const Duration(seconds: 4));
        async.flushMicrotasks();
        expect(loadCalls, 2);

        provider.onAppLifecycleChanged(AppLifecycleState.inactive);
        provider.onAppLifecycleChanged(AppLifecycleState.paused);
        expect(provider.inProgressConversationRefreshActiveForTesting, isFalse, reason: 'no timer while hidden');
        async.elapse(const Duration(minutes: 10));
        async.flushMicrotasks();
        expect(loadCalls, 2, reason: 'zero background display reads');

        provider.onAppLifecycleChanged(AppLifecycleState.resumed);
        async.flushMicrotasks();
        expect(loadCalls, 3, reason: 'one catch-up read on resume');
        expect(provider.inProgressConversationRefreshActiveForTesting, isTrue);
        async.elapse(const Duration(seconds: 2));
        async.flushMicrotasks();
        expect(loadCalls, 4, reason: 'then the normal foreground cadence');

        provider.dispose();
      });
    });

    for (final resumeFirst in [false, true]) {
      test('locking during the Android transcript drain allows one catch-up (resume first: $resumeFirst)', () {
        fakeAsync((async) {
          final drain = Completer<List<String>>();
          var drains = 0, loads = 0;
          final provider = CaptureProvider(
            nativeTranscriptDrain: () => ++drains == 1 ? drain.future : Future.value([]),
            inProgressConversationLoader: () async => loads++,
          );
          provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
          provider.updateRecordingState(RecordingState.deviceRecord);
          provider.startInProgressConversationRefreshForTesting();
          async.elapse(const Duration(seconds: 2));
          expect(drains, 1);
          provider.onAppLifecycleChanged(AppLifecycleState.paused);
          if (!resumeFirst) drain.complete([]);
          async.flushMicrotasks();
          async.elapse(const Duration(minutes: 10));
          expect(loads, 0, reason: 'the native drain finished while hidden');
          provider.onAppLifecycleChanged(AppLifecycleState.resumed);
          async.flushMicrotasks();
          if (resumeFirst) {
            drain.complete([]);
            async.flushMicrotasks();
          }
          expect(loads, 1);
          expect(drains, 2);
          provider.dispose();
        });
      });
    }

    test('resume drains native events queued while hidden even after a Dart segment filled the screen (review F13)',
        () {
      fakeAsync((async) {
        final nativeQueue = <String>[];
        var drains = 0;
        var notifications = 0;
        final provider = CaptureProvider(
          inProgressConversationLoader: () async {},
          nativeTranscriptDrain: () async {
            drains++;
            final messages = List<String>.of(nativeQueue);
            nativeQueue.clear();
            return messages;
          },
        );
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);
        provider.startInProgressConversationRefreshForTesting();
        async.elapse(const Duration(seconds: 2));
        async.flushMicrotasks();
        expect(drains, 1);

        provider.onAppLifecycleChanged(AppLifecycleState.paused);
        // The native socket caches a server event after the last drain; then a Dart segment arrives.
        nativeQueue.add(
            '{"type":"conversation_session","conversation_id":"c1","status":"completed","recording_session_id":"s1"}');
        provider.onSegmentReceived([_segment('a', 'hello')]);
        async.flushMicrotasks();
        expect(provider.segments, isNotEmpty);
        provider.addListener(() => notifications++);

        provider.onAppLifecycleChanged(AppLifecycleState.resumed);
        async.flushMicrotasks();
        expect(nativeQueue, isEmpty, reason: 'the queued native event is handled on resume, not at the next connect');
        expect(drains, 2);
        expect(notifications, greaterThan(0));
        provider.dispose();
      });
    });

    test('a connect while locked defers the poll to resume instead of starting it', () {
      fakeAsync((async) {
        var loadCalls = 0;
        final provider = CaptureProvider(inProgressConversationLoader: () async {
          loadCalls++;
        });
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);
        provider.onAppLifecycleChanged(AppLifecycleState.paused);

        provider.startInProgressConversationRefreshForTesting(); // a socket reconnect in the background
        expect(provider.inProgressConversationRefreshActiveForTesting, isFalse);
        async.elapse(const Duration(minutes: 5));
        async.flushMicrotasks();
        expect(loadCalls, 0);

        provider.onAppLifecycleChanged(AppLifecycleState.resumed);
        async.flushMicrotasks();
        expect(loadCalls, 1);
        provider.dispose();
      });
    });

    test('a capture that ended while locked does not poll on resume', () {
      fakeAsync((async) {
        var loadCalls = 0;
        final provider = CaptureProvider(inProgressConversationLoader: () async {
          loadCalls++;
        });
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);
        provider.onAppLifecycleChanged(AppLifecycleState.paused);
        provider.startInProgressConversationRefreshForTesting();
        provider.updateRecordingDevice(null);
        provider.updateRecordingState(RecordingState.stop);
        provider.onAppLifecycleChanged(AppLifecycleState.resumed);
        async.elapse(const Duration(minutes: 1));
        async.flushMicrotasks();
        expect(loadCalls, 0);
        provider.dispose();
      });
    });

    test('the cycle self-terminates at its cap when nothing interrupts it', () {
      fakeAsync((async) {
        var loadCalls = 0;
        final provider = CaptureProvider(inProgressConversationLoader: () async {
          loadCalls++;
        });
        provider.updateRecordingDevice(_device(id: 'AA:BB:CC:DD:EE:FF', type: DeviceType.omi));
        provider.updateRecordingState(RecordingState.deviceRecord);

        provider.startInProgressConversationRefreshForTesting();
        async.elapse(const Duration(seconds: 90));
        async.flushMicrotasks();

        expect(provider.inProgressConversationRefreshActiveForTesting, isFalse);
        expect(loadCalls, 30);

        provider.dispose();
      });
    });
  });
}
