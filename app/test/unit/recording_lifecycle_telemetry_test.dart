import 'package:omi/utils/logger.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/env/env.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/services/sockets/pure_socket.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:shared_preferences/shared_preferences.dart';

class _TestEnvFields implements EnvFields {
  @override
  String? get posthogApiKey => null;
  @override
  String? get apiBaseUrl => 'https://api.example.test/';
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

void main() {
  test('reconnect outcomes observe identity continuity without another start or gap recovery claim', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
        emitter: (name, properties) => events.add((name: name, properties: properties)), idFactory: () => 'retained');
    telemetry.prepare(source: 'pendant_live');
    telemetry.markStarted();
    telemetry.reconnectOutcome('reconnect_resumed');
    expect(telemetry.recordingId, 'retained');
    telemetry.markStarted();
    telemetry.reconnectOutcome('reconnect_grace_expired_fresh');
    telemetry.complete(reason: 'device_disconnected');
    expect(events.where((e) => e.name == RecordingLifecycleTelemetry.startedEvent), hasLength(1));
    expect(events.where((e) => e.name == 'Recording Observation').map((e) => e.properties['stage']),
        ['reconnect_resumed', 'reconnect_grace_expired_fresh']);
    expect(
        events.where((e) => e.name == 'Recording Observation').every((e) => e.properties['recording_id'] == 'retained'),
        isTrue);
  });
  test('Custom Live detection counts eligibility once per recording across reconnects', () {
    final stages = <String>[];
    final telemetry = RecordingLifecycleTelemetry(emitter: (name, properties) {
      if (name == 'Recording Observation') stages.add(properties['stage'] as String);
    });
    telemetry.prepare(source: 'pendant_live');
    telemetry.observeCustomLiveAudioEligibility();
    telemetry.observeCustomLiveAudioDetection(enabled: true);
    telemetry.reconnectOutcome('reconnect_resumed');
    telemetry.observeCustomLiveAudioEligibility();
    telemetry.observeCustomLiveAudioDetection(enabled: true);
    telemetry.complete(reason: 'user_stopped');
    telemetry.prepare(source: 'pendant_live');
    telemetry.observeCustomLiveAudioEligibility();
    telemetry.observeCustomLiveAudioDetection(enabled: false);
    expect(stages, [
      'custom_live_audio_detection_eligible',
      'custom_live_audio_detection_enabled',
      'reconnect_resumed',
      'custom_live_audio_detection_eligible',
      'custom_live_audio_detection_disabled',
    ]);
  });

  TestWidgetsFlutterBinding.ensureInitialized();

  setUpAll(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    try {
      Env.init(_TestEnvFields());
    } catch (_) {
      // Env is process-global and may already be initialized by another test.
    }
  });

  test('started and completed events share the recording UUID and measured duration', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    var now = DateTime.utc(2026, 8, 13, 12);
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-1',
      clock: () => now,
    );

    expect(telemetry.prepare(source: 'phone_mic_live'), 'recording-1');
    telemetry.markStarted();
    now = now.add(const Duration(milliseconds: 2750));
    telemetry.complete();

    expect(events.map((event) => event.name), [
      RecordingLifecycleTelemetry.requestedEvent,
      RecordingLifecycleTelemetry.startedEvent,
      RecordingLifecycleTelemetry.completedEvent,
    ]);
    expect(events.first.properties, {
      'recording_id': 'recording-1',
      'recording_source': 'phone_mic_live',
      'request_origin': 'unknown',
    });
    expect(events.last.properties, {
      'recording_id': 'recording-1',
      'recording_source': 'phone_mic_live',
      'duration_seconds': 2.75,
      'reason': 'user_stopped',
      'audio_observed': false,
      'audio_observation_coverage': 'dart_ingress',
      'transcript_observed': false,
      'audio_bytes_observed': 0,
      'socket_bytes_submitted': 0,
      'socket_error_count': 0,
      'socket_connection_count': 0,
    });
    expect(telemetry.recordingId, isNull);
  });

  test('observations aggregate once and fence a recording across accounts', () {
    var epoch = 1;
    final events = <Map<String, dynamic>>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (_, properties) => events.add(properties),
      identityEpoch: () => epoch,
    );
    telemetry.prepare(source: 'phone_mic_live');
    telemetry.markStarted();
    telemetry.observeAudio(120);
    telemetry.observeAudio(240);
    telemetry.observeSent(100);
    telemetry.observeTranscript();
    telemetry.observeTranscript();
    telemetry.observeSocketError();
    telemetry.complete();
    expect(events.where((e) => e['stage'] == 'audio'), hasLength(1));
    expect(events.where((e) => e['stage'] == 'transcript'), hasLength(1));
    expect(events.last['audio_bytes_observed'], 360);
    expect(events.last['socket_bytes_submitted'], 100);
    expect(events.last['socket_error_count'], 1);
    telemetry.prepare(source: 'phone_mic_live');
    telemetry.markStarted();
    final before = events.length;
    epoch++;
    telemetry.observeAudio(10);
    telemetry.complete();
    expect(events.length, before);
  });

  test('native batch coverage explicitly distinguishes unobserved audio from empty capture', () {
    for (final source in ['phone_mic_batch', 'phone_mic_batch_auto']) {
      final events = <Map<String, dynamic>>[];
      final telemetry = RecordingLifecycleTelemetry(emitter: (_, properties) => events.add(properties));
      telemetry.prepare(source: source);
      telemetry.markStarted();
      telemetry.complete();
      expect(events.last['audio_observed'], false);
      expect(events.last['audio_observation_coverage'], 'native_batch_unavailable');
      expect(events.last, isNot(contains('outcome')));
      expect(events.last, isNot(contains('audio_lost')));
    }
  });

  test('zero and negative byte callbacks do not manufacture ingress evidence', () {
    final events = <Map<String, dynamic>>[];
    final telemetry = RecordingLifecycleTelemetry(emitter: (_, properties) => events.add(properties));
    telemetry.prepare(source: 'phone_mic_live');
    telemetry.markStarted();
    telemetry.observeAudio(0);
    telemetry.observeAudio(-1);
    telemetry.observeSent(-1);
    telemetry.complete();
    expect(events.last['audio_bytes_observed'], 0);
    expect(events.last['socket_bytes_submitted'], 0);
    expect(events.where((event) => event['stage'] == 'audio'), isEmpty);
  });

  group('failure_step', () {
    List<Map<String, dynamic>> failures(void Function(RecordingLifecycleTelemetry telemetry) run) {
      final failed = <Map<String, dynamic>>[];
      run(RecordingLifecycleTelemetry(emitter: (name, properties) {
        if (name == RecordingLifecycleTelemetry.startFailedEvent) failed.add(properties);
      }));
      return failed;
    }

    test('names the step the pendant start last stopped at', () {
      final failed = failures((telemetry) {
        telemetry.prepare(source: 'pendant_live');
        telemetry.noteStartStep(RecordingStartStep.syncFenced, recordingId: telemetry.recordingId);
        telemetry.noteStartStep(RecordingStartStep.noConnection, recordingId: telemetry.recordingId);
        telemetry.failStart(failureClass: 'capture_unavailable');
      });
      expect(failed.single['failure_class'], 'capture_unavailable');
      expect(failed.single['failure_step'], 'no_connection');
    });

    test('only a muted session ends without a failure', () {
      final failed = failures((telemetry) {
        telemetry.prepare(source: 'pendant_live');
        telemetry.noteStartStep(RecordingStartStep.captureMuted, recordingId: telemetry.recordingId);
        telemetry.complete(reason: 'device_disconnected');
        telemetry.prepare(source: 'pendant_live');
        telemetry.noteStartStep(RecordingStartStep.captureMuted, recordingId: telemetry.recordingId);
        telemetry.failStart(failureClass: 'capture_unavailable');
        telemetry.prepare(source: 'pendant_batch');
        telemetry.noteStartStep(RecordingStartStep.awaitingAudio, recordingId: telemetry.recordingId);
        telemetry.complete(reason: 'device_disconnected');
      });
      expect(failed.map((event) => (event['failure_class'], event['failure_step'])), [
        ('pipeline_closed', 'awaiting_audio'),
      ]);
    });

    test('does not leak into the next recording, a phone recording or an unprepared session', () {
      final failed = failures((telemetry) {
        telemetry.noteStartStep(RecordingStartStep.noDevice, recordingId: telemetry.recordingId);
        telemetry.prepare(source: 'pendant_live');
        telemetry.failStart(failureClass: 'capture_unavailable');
        telemetry.prepare(source: 'pendant_live');
        telemetry.noteStartStep(RecordingStartStep.callActive, recordingId: telemetry.recordingId);
        telemetry.failStart(failureClass: 'capture_unavailable');
        telemetry.prepare(source: 'pendant_live');
        telemetry.failStart(failureClass: 'capture_unavailable');
        telemetry.prepare(source: 'phone_mic_live');
        telemetry.noteStartStep(RecordingStartStep.captureMuted, recordingId: telemetry.recordingId);
        telemetry.failStart(failureClass: 'capture_unavailable');
      });
      expect(failed.map((event) => event['failure_step']), [null, 'call_active', null, null]);
      expect(failed.where((event) => event.containsKey('failure_step')), hasLength(1));
    });

    test('an attempt that began under another recording, or under none, writes nothing', () {
      final failed = failures((telemetry) {
        final first = telemetry.prepare(source: 'pendant_live');
        telemetry.noteStartStep(RecordingStartStep.syncFenced, recordingId: first);
        telemetry.failStart(failureClass: 'capture_unavailable');
        final second = telemetry.prepare(source: 'pendant_live');
        expect(second, isNot(first));
        telemetry.noteStartStep(RecordingStartStep.awaitingAudio, recordingId: second);
        // The first recording's attempt ends late, and a check-only entry carries no recording.
        telemetry.noteStartStep(RecordingStartStep.deviceChanged, recordingId: first);
        telemetry.noteStartStep(RecordingStartStep.pendantSuspended, recordingId: null);
        telemetry.complete(reason: 'device_disconnected');
      });
      expect(failed.map((event) => event['failure_step']), ['sync_fenced', 'awaiting_audio']);
    });

    test('is a closed set of wire names', () {
      expect(RecordingStartStep.values.map((step) => step.wireName), [
        'sync_fenced',
        'no_device',
        'pendant_suspended',
        'pendant_not_owner',
        'call_active',
        'no_connection',
        'device_changed',
        'capture_muted',
        'capture_policy_changed',
        'audio_subscribe_failed',
        'awaiting_audio',
      ]);
    });
  });

  test('failStart without a prepared session emits nothing', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-unprepared',
    );

    telemetry.failStart(failureClass: 'capture_unavailable');

    expect(events, isEmpty);
    expect(telemetry.recordingId, isNull);
  });

  test('a denied capture emits a bounded start failure and no started event', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-denied',
    );

    telemetry.prepare(source: 'phone_mic_batch');
    telemetry.failStart(failureClass: 'permission_denied');

    expect(events.map((event) => event.name), [
      RecordingLifecycleTelemetry.requestedEvent,
      RecordingLifecycleTelemetry.startFailedEvent,
    ]);
    expect(events.last.properties, {
      'recording_id': 'recording-denied',
      'recording_source': 'phone_mic_batch',
      'failure_class': 'permission_denied',
    });
  });

  test('a prepared device start that never reaches capture emits capture_unavailable', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-unavailable',
    );

    telemetry.prepare(source: 'pendant_live');
    Logger.instance.talker.cleanHistory();
    telemetry.failStart(failureClass: 'capture_unavailable');
    expect(
        Logger.instance.talker.history.map((entry) => entry.message),
        contains(
          contains('failure_class=capture_unavailable source=pendant_live prepared=true started=false'),
        ));

    expect(events.map((event) => event.name), [
      RecordingLifecycleTelemetry.requestedEvent,
      RecordingLifecycleTelemetry.startFailedEvent,
    ]);
    expect(events.last.properties, {
      'recording_id': 'recording-unavailable',
      'recording_source': 'pendant_live',
      'failure_class': 'capture_unavailable',
    });
  });

  test('closing a prepared capture emits a bounded start failure', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-closed-before-start',
    );

    telemetry.prepare(source: 'pendant_live');
    telemetry.complete();

    expect(events.map((event) => event.name), [
      RecordingLifecycleTelemetry.requestedEvent,
      RecordingLifecycleTelemetry.startFailedEvent,
    ]);
    expect(events.last.properties['failure_class'], 'pipeline_closed');
  });

  test('Undo is not a start failure; after the mic started it reports a discard', () {
    final events = <({String name, Map<String, dynamic> properties})>[];
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (name, properties) => events.add((name: name, properties: properties)),
      idFactory: () => 'recording-discarded',
    );

    telemetry.prepare(source: 'phone_mic');
    telemetry.complete(reason: 'user_discarded');
    expect(events.last.name, RecordingLifecycleTelemetry.requestedEvent, reason: 'not a start failure');
    expect(telemetry.recordingId, isNull);

    telemetry.prepare(source: 'phone_mic');
    telemetry.markStarted();
    telemetry.complete(reason: 'user_discarded');
    expect(events.last.name, RecordingLifecycleTelemetry.completedEvent);
    expect(events.last.properties['reason'], 'user_discarded');
  });

  test('silent capture remains an attempted recording and repeated prepare is idempotent', () {
    final events = <String>[];
    final telemetry = RecordingLifecycleTelemetry(emitter: (name, _) => events.add(name));
    telemetry.prepare(source: 'pendant_live');
    telemetry.prepare(source: 'pendant_live');
    telemetry.subscriptionFailed();
    telemetry.complete();
    expect(events, ['Recording Requested', 'Recording Subscription Failed', 'Recording Start Failed']);
  });

  test('the recording UUID is attached to the authoritative listen request', () {
    final service = TranscriptSegmentSocketService.create(
      16000,
      BleAudioCodec.pcm16,
      'en',
      source: 'phone',
      clientConversationId: 'recording/with spaces',
    );

    final uri = Uri.parse((service.socket as PureSocket).url);
    expect(uri.path, '/v4/listen');
    expect(uri.queryParameters['client_conversation_id'], 'recording/with spaces');
  });

  test('request origin stays inside the proven caller set', () {
    final events = <Map<String, dynamic>>[];
    final telemetry = RecordingLifecycleTelemetry(emitter: (_, properties) => events.add(properties));
    telemetry.prepare(source: 'phone_mic_live', requestOrigin: 'explicit_user');
    telemetry.complete();
    expect(events.first['request_origin'], 'explicit_user');

    final rolled = RecordingLifecycleTelemetry(emitter: (_, properties) => events.add(properties));
    rolled.prepare(source: 'phone_mic_live', requestOrigin: 'automatic_roll');
    expect(events.last['request_origin'], 'automatic_roll');

    final invented = RecordingLifecycleTelemetry(emitter: (_, properties) => events.add(properties));
    invented.prepare(source: 'pendant_live', requestOrigin: 'user_probably');
    expect(events.last['request_origin'], 'unknown');
  });

  test('telemetry failures never escape into capture behavior', () {
    final telemetry = RecordingLifecycleTelemetry(
      emitter: (_, __) => throw StateError('analytics unavailable'),
      idFactory: () => 'recording-safe',
    );

    expect(() {
      telemetry.prepare(source: 'pendant_live');
      telemetry.markStarted();
      telemetry.complete();
    }, returnsNormally);
  });
}
