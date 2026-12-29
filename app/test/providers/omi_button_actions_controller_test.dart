import 'package:omi/models/voice_question_result.dart';
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/providers/device_onboarding_provider.dart';
import 'package:omi/services/bridges/ble_bridge.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/capture_mute_source.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/models.dart' show buttonServiceUuid, buttonTriggerCharacteristicUuid;
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/utils/analytics/analytics_manager.dart';
import 'package:omi/utils/debug_log_manager.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../support/recording_analytics.dart';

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

class _NoSocketCaptureProvider extends CaptureProvider {
  _NoSocketCaptureProvider({
    super.externalActions,
    super.audioCodecLoader,
    super.speakerHaptic,
    super.deviceConnectionLoader,
    super.inProgressConversationLoader,
    super.processInProgressConversation,
  });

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
    // Tests must never open a real transcription socket: connecting would hit
    // buildHeaders → AuthService.isSignedIn → FirebaseAuth, none of which are
    // testable without platform plugins.
    return null;
  }
}

class _ButtonActionProbe extends _NoSocketCaptureProvider {
  final ends = <({bool manualFinish, int? packet})>[];
  final pauses = <CaptureMuteSource>[];

  @override
  Future<void> forceProcessingCurrentConversation({
    bool manualFinish = false,
    String? liveConversationId,
    int? pendantEndPacket,
    DateTime? tappedAt,
  }) async {
    ends.add((manualFinish: manualFinish, packet: pendantEndPacket));
  }

  @override
  Future<void> pauseDeviceRecording({CaptureMuteSource source = CaptureMuteSource.other}) async {
    pauses.add(source);
  }
}

class _SlowUnmute extends _NoSocketCaptureProvider {
  _SlowUnmute({super.deviceConnectionLoader});

  final block = Completer<void>();
  bool muted = true;
  int toggles = 0;

  @override
  bool get isPaused => muted;

  @override
  Future<void> resumeDeviceRecording({CaptureMuteSource source = CaptureMuteSource.other}) async {
    toggles++;
    muted = false;
    await block.future;
  }

  @override
  Future<void> pauseDeviceRecording({CaptureMuteSource source = CaptureMuteSource.other}) async {
    toggles++;
    muted = true;
  }
}

class _ButtonLink implements DeviceConnection {
  final events = StreamController<List<int>>.broadcast(sync: true);
  bool available = true;
  final pulses = <int>[];

  @override
  Future<bool> performPlayToSpeakerHaptic(int level) async {
    pulses.add(level);
    return true;
  }

  @override
  Future<StreamSubscription?> getBleButtonListener({required void Function(List<int>) onButtonReceived}) async =>
      available ? events.stream.listen(onButtonReceived) : null;

  @override
  bool get supportsButtonTaps => false;

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _RecordingCaptureExternalActions extends NoopCaptureExternalActions {
  int sendCount = 0;
  int finishes = 0;

  @override
  void onLiveFinalized() => finishes++;

  void Function()? firstChunk;

  @override
  Future<VoiceQuestionResult> sendVoiceMessageStreamToServer(
    List<List<int>> data, {
    required void Function() onFirstChunkRecived,
    required Future<void> Function() onNoSpeech,
    required BleAudioCodec codec,
    required bool playResponseAudio,
    String? source,
  }) async {
    sendCount++;
    firstChunk = onFirstChunkRecived;
    return const VoiceQuestionResult.answered("Test answer");
  }
}

BtDevice _device(DeviceType type) => BtDevice(name: 'test-device', id: 'test-id', type: type, rssi: -40);

void main() {
  setUpAll(() async {
    TestWidgetsFlutterBinding.ensureInitialized();
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('plugins.flutter.io/path_provider'),
      (call) async => Directory.systemTemp.path,
    );
    TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger.setMockMethodCallHandler(
      const MethodChannel('dev.fluttercommunity.plus/package_info'),
      (call) async => {'appName': 'omi', 'packageName': 'com.omi.test', 'version': '0.0.0', 'buildNumber': '1'},
    );
    try {
      Env.init(_TestEnvFields());
    } catch (_) {
      // Env._instance is late final — ignore if already initialized in this isolate.
    }
    try {
      await ServiceManager.init();
    } catch (_) {
      // Already initialized by another test in this isolate.
    }
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'deviceIdHash': 'test-device-hash'});
    await SharedPreferencesUtil.init();
    // buildHeaders reads PlatformManager.deviceIdHash, a late field set only
    // by initializeServices(). A test host has no device identifier, so it
    // takes the stored value.
    await PlatformManager.initializeServices();
  });

  test('a pendant press and its question reach the shared debug log', () async {
    // A user's shared log showed transcription but no trace of the button, because
    // presses were only ever logged at debug level, which never reaches the file.
    await DebugLogManager.setEnabled(true);
    addTearDown(() => DebugLogManager.setEnabled(false));
    await DebugLogManager.clear();
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, __) async => true,
    );
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    provider.handleButtonEventForTesting('test-id', 1);

    final expected = [
      {'type': 'pendant_button_event', 'state': 1},
      {'type': 'pendant_voice_question', 'phase': 'started'},
      {'type': 'pendant_button_event', 'state': 1},
      {'type': 'pendant_voice_question', 'phase': 'submitted', 'frames': 1, 'auto_submitted': false},
    ];
    var events = <Map<String, dynamic>>[];
    for (var attempt = 0; attempt < 100 && events.length < expected.length; attempt++) {
      await Future<void>.delayed(const Duration(milliseconds: 20));
      final files = await DebugLogManager.listLogFiles();
      final lines = files.isEmpty ? <String>[] : await files.first.readAsLines();
      events = [
        for (final line in lines)
          if ((jsonDecode(line) as Map<String, dynamic>)['type'] case final String type
              when type.startsWith('pendant_'))
            jsonDecode(line) as Map<String, dynamic>,
      ];
    }
    expect([
      for (final e in events)
        Map.fromEntries(e.entries.where((entry) => entry.key != 'timestamp' && entry.key != 'level')),
    ], expected);
    expect(actions.sendCount, 1);
    provider.dispose();
  });

  test('disabled Omi actions still deliver tutorial button events in Ask Omi mode', () async {
    await SharedPreferencesUtil().saveDoubleTapAction(3);
    final onboarding = DeviceOnboardingProvider()..startOnboarding();
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.deviceOnboardingProvider = onboarding;
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().omiButtonActionsEnabled = false;

    provider.handleButtonEventForTesting('test-id', 1);
    expect(onboarding.voiceSessionActive, isTrue);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    // No audio was ever captured for this session (the test never feeds BLE
    // bytes in), so this is the same "pressed twice without speaking" case as
    // #20789: the dropped question resets the step instead of sticking on
    // "processing" forever.
    provider.handleButtonEventForTesting('test-id', 1);
    expect(onboarding.questionSent, isFalse);
    expect(onboarding.questionFailed, isTrue);
    expect(onboarding.voiceSessionActive, isFalse);

    provider.dispose();
    onboarding.dispose();
  });

  test('a tutorial question sent by the 15 s timeout moves the tutorial on (#20786)', () async {
    final onboarding = DeviceOnboardingProvider()..startOnboarding();
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, __) async => true,
    );
    provider.deviceOnboardingProvider = onboarding;
    provider.updateRecordingDevice(_device(DeviceType.omi));

    // One press and some speech, then no second press: the timeout ends the session.
    provider.handleButtonEventForTesting('test-id', 1);
    expect(onboarding.voiceSessionActive, isTrue);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    provider.endVoiceCommandSessionForTesting('test-id', autoSubmitted: true);
    await Future<void>.delayed(Duration.zero);

    expect(actions.sendCount, 1);
    expect(onboarding.voiceSessionActive, isFalse);
    expect(onboarding.questionSent, isTrue);
    provider.dispose();
    onboarding.dispose();
  });

  test('disabled Omi actions still deliver tutorial double-press events', () {
    final onboarding = DeviceOnboardingProvider()..startOnboarding();
    onboarding.goToStep(DeviceOnboardingProvider.doublePressStep);
    onboarding.selectDoubleTapAction(1);
    final provider = _NoSocketCaptureProvider();
    provider.deviceOnboardingProvider = onboarding;
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().omiButtonActionsEnabled = false;

    provider.handleButtonEventForTesting('test-id', 2);

    expect(onboarding.doublePressCount, 1);
    provider.dispose();
    onboarding.dispose();
  });

  test('capability-normalized OpenGlass identity bypasses the Omi-only gate', () async {
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
    );
    // Glass units can advertise as DeviceType.omi under a name without any
    // "glass" hint. DeviceProvider normalizes them after getDeviceInfo() reads
    // hasImageStream and pushes the paired device, so the recording device the
    // gate sees must be the OpenGlass-typed one.
    final discovery = _device(DeviceType.omi);
    provider.updateRecordingDevice(discovery.copyWith(type: DeviceType.openglass));
    SharedPreferencesUtil().omiButtonActionsEnabled = false;

    await provider.processVoiceCommandBytesForTesting('test-id', [
      <int>[1],
    ]);

    expect(actions.sendCount, 1);
    provider.dispose();
  });

  test('disabling actions cancels an active voice session', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    provider.cancelActiveVoiceSession();

    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    provider.dispose();
  });

  Future<RecordingAnalytics> recordAnalytics() async {
    AnalyticsManager.resetForTesting();
    addTearDown(AnalyticsManager.resetForTesting);
    final analytics = RecordingAnalytics();
    AnalyticsManager.configure(analytics.adapter);
    await AnalyticsManager.init();
    return analytics;
  }

  test('a missing button listener reports only the configured question gesture', () async {
    final analytics = await recordAnalytics();
    final transport = NativeBleTransport('TEST-ID');
    addTearDown(transport.dispose);
    void tap(int state) => BleBridge.instance.onCharacteristicValueUpdated(
          transport.deviceId,
          buttonServiceUuid,
          buttonTriggerCharacteristicUuid,
          Uint8List.fromList([state, 0, 0, 0, 9]),
        );

    tap(2);
    await SharedPreferencesUtil().saveDoubleTapAction(3);
    tap(1);
    tap(3);
    await AnalyticsManager.flushPending(force: true);
    expect(analytics.names, isNot(contains('Pendant Voice Question Dropped')));
    tap(2);
    await AnalyticsManager.flushPending(force: true);
    analytics.expectSingle('Pendant Voice Question Dropped', {'reason': 'no_button_listener'});
  });

  test('Ask Omi only responds to double taps while idle and recording', () async {
    await SharedPreferencesUtil().saveDoubleTapAction(3);
    final analytics = await recordAnalytics();
    final actions = _RecordingCaptureExternalActions();
    final link = _ButtonLink();
    addTearDown(link.events.close);
    final provider = _NoSocketCaptureProvider(
      deviceConnectionLoader: (_) async => link,
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      processInProgressConversation: () async => null,
    );
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    await provider.streamButton('test-id');

    for (final state in [1, 3]) {
      link.events.add([state, 0, 0, 0]);
      expect(provider.hasVoiceCommandSessionForTesting, isFalse);
      expect(link.pulses, isEmpty);
    }
    link.events.add([2, 0, 0, 0, 9]);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    expect(link.pulses, [2]);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    for (final state in [1, 3, 5]) {
      link.events.add([state, 0, 0, 0]);
      expect(provider.hasVoiceCommandSessionForTesting, isTrue);
      expect(link.pulses, [2]);
      expect(actions.sendCount, 0);
    }
    link.events.add([2, 0, 0, 0]);
    expect(link.pulses, [2, 1]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    expect(actions.sendCount, 1);
    expect(actions.finishes, 0);
    expect(provider.isPaused, isFalse);
    expect(provider.isConversationMarkedForStarring, isFalse);
    await AnalyticsManager.flushPending(force: true);
    expect(analytics.names, isNot(contains('Pendant Voice Question Dropped')));
    expect(analytics.names, isNot(contains('Omi Double Tap')));
  });

  test('modern single-tap release does not immediately submit the voice question', () async {
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, __) async => true,
    );
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    provider.handleButtonEventForTesting('test-id', 5);

    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    expect(actions.sendCount, 0);

    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    provider.handleButtonEventForTesting('test-id', 1);
    await Future<void>.delayed(Duration.zero);

    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    expect(actions.sendCount, 1);
    provider.dispose();
  });

  test('a double tap pulses immediately, and a repeated Finish stays suppressed without a pulse', () async {
    final link = _ButtonLink();
    addTearDown(link.events.close);
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      deviceConnectionLoader: (_) async => link,
      externalActions: actions,
      processInProgressConversation: () async => null,
    );
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    await provider.streamButton('test-id');

    link.events.add([2, 0, 0, 0]);
    expect(link.pulses, [1]);
    await Future<void>.delayed(Duration.zero);
    link.events.add([2, 0, 0, 0]);
    await Future<void>.delayed(Duration.zero);
    expect(link.pulses, [1]);
    expect(actions.finishes, 1);
  });

  test('busy mute does not acknowledge an ignored toggle', () async {
    final link = _ButtonLink();
    addTearDown(link.events.close);
    final provider = _SlowUnmute(deviceConnectionLoader: (_) async => link);
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().doubleTapAction = 1;
    await provider.streamButton('test-id');

    link.events.add([2, 0, 0, 0]);
    await Future<void>.delayed(Duration.zero);
    expect(provider.muted, isFalse);
    link.events.add([2, 0, 0, 0]);
    provider.block.complete();
    await Future<void>.delayed(Duration.zero);
    expect(link.pulses, [1]);
    expect(provider.toggles, 1);
    expect(provider.muted, isFalse);
  });

  test('a temporary listener miss on resume does not silence the connected button', () async {
    final link = _ButtonLink();
    addTearDown(link.events.close);
    final actions = _RecordingCaptureExternalActions();
    var lookups = 0;
    final provider = _NoSocketCaptureProvider(
      deviceConnectionLoader: (_) async {
        lookups++;
        return link;
      },
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
    );
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    await provider.streamButton('test-id');
    for (final available in [true, false, true]) {
      link.available = available;
      await provider.streamButton('test-id');
      link.events.add([1, 0, 0, 0]);
      expect(provider.hasVoiceCommandSessionForTesting, isTrue);
      provider.addVoiceCommandBytesForTesting([1, 2, 3]);
      link.events.add([1, 0, 0, 0]);
      await pumpEventQueue();
      actions.firstChunk!();
    }
    expect(actions.sendCount, 3);
    expect(link.pulses, [2, 1, 2, 1, 2, 1]);
    expect(lookups, 4, reason: 'presses use the notifying link without a fresh connection lookup');
    provider.updateRecordingDevice(null);
    link.events.add([1, 0, 0, 0]);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
  });

  test('stopping before audio arrives says that nothing was sent', () {
    final actions = _RecordingCaptureExternalActions();
    final pulses = <int>[];
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      speakerHaptic: (_, level) async {
        pulses.add(level);
        return true;
      },
    );
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    provider.handleButtonEventForTesting('test-id', 1);
    provider.handleButtonEventForTesting('test-id', 1);
    expect(pulses, [2, 3]);
    expect(actions.sendCount, 0);
  });

  test('a failure pulse whose link lookup outlasts its press is not played', () async {
    final link = _ButtonLink();
    addTearDown(link.events.close);
    final lookup = Completer<DeviceConnection?>();
    var lookups = 0;
    final provider =
        _NoSocketCaptureProvider(deviceConnectionLoader: (_) => lookups++ == 0 ? Future.value(link) : lookup.future);
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    await provider.streamButton('test-id');
    for (var tap = 0; tap < 3; tap++) {
      link.events.add([1, 0, 0, 0]);
      await pumpEventQueue();
    }
    expect(link.pulses, [2, 2], reason: 'an empty question, then a new one');
    lookup.complete(link);
    await pumpEventQueue();
    expect(link.pulses, [2, 2]);
  });

  test('second tap pulses before codec lookup completes and a late reply stays silent', () async {
    final actions = _RecordingCaptureExternalActions();
    final codec = Completer<BleAudioCodec>();
    final stopWrite = Completer<bool>();
    final pulses = <int>[];
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) => codec.future,
      speakerHaptic: (_, level) async {
        pulses.add(level);
        if (pulses.length == 1) return true;
        return stopWrite.future;
      },
    );
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    expect(pulses, [2]);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    provider.handleButtonEventForTesting('test-id', 1);
    expect(pulses, [2, 1]);
    expect(actions.sendCount, 0);

    codec.complete(BleAudioCodec.opus);
    await Future<void>.delayed(Duration.zero);
    expect(actions.sendCount, 1);
    stopWrite.complete(true);
    actions.firstChunk!();
    expect(pulses, [2, 1]);
  });

  test('legacy long-press release still submits the voice question', () async {
    final actions = _RecordingCaptureExternalActions();
    final pulses = <int>[];
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, level) async {
        pulses.add(level);
        return true;
      },
    );
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 3);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    provider.handleButtonEventForTesting('test-id', 5);
    await Future<void>.delayed(Duration.zero);

    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    expect(actions.sendCount, 1);
    expect(pulses, [1]);
    actions.firstChunk!();
    expect(pulses, [1, 2]);
    provider.dispose();
  });

  test('tap just after auto-submit is ignored, then a later tap starts a new question', () async {
    var now = DateTime.utc(2026, 9, 27, 12);
    final actions = _RecordingCaptureExternalActions();
    final pulses = <int>[];
    final provider = CaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, level) async {
        pulses.add(level);
        return true;
      },
      now: () => now,
    );
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
    provider.endVoiceCommandSessionForTesting('test-id', autoSubmitted: true);
    await Future<void>.delayed(Duration.zero);
    expect(actions.sendCount, 1);
    expect(pulses, [2]);
    actions.firstChunk!();
    expect(pulses, [2, 2]);

    now = now.add(const Duration(milliseconds: 500));
    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);

    now = now.add(const Duration(seconds: 3));
    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    provider.dispose();
  });

  test('disabling actions during codec lookup prevents voice submission', () async {
    final codecRequested = Completer<void>();
    final codec = Completer<BleAudioCodec>();
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) {
        codecRequested.complete();
        return codec.future;
      },
    );
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().omiButtonActionsEnabled = true;

    final processing = provider.processVoiceCommandBytesForTesting('test-id', [
      <int>[1],
    ]);
    await codecRequested.future;
    provider.cancelActiveVoiceSession();
    codec.complete(BleAudioCodec.opus);
    await processing;

    expect(actions.sendCount, 0);
    provider.dispose();
  });

  test('exiting onboarding cancels the tutorial voice session and timeout cannot submit', () async {
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, __) async => true,
    );
    final onboarding = DeviceOnboardingProvider()..startOnboarding();
    provider.deviceOnboardingProvider = onboarding;
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().omiButtonActionsEnabled = false;

    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    // Wrapper teardown (dispose/skip/complete all funnel through it): cancel,
    // then detach the onboarding provider.
    provider.cancelActiveVoiceSession();
    provider.deviceOnboardingProvider = null;
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);

    // Even if the 15s timer had already fired, ending must not submit.
    provider.endVoiceCommandSessionForTesting('test-id');
    await Future<void>.delayed(Duration.zero);

    expect(actions.sendCount, 0);
    provider.dispose();
    onboarding.dispose();
  });

  test('stale onboarding exemption cannot submit after onboarding exits', () async {
    final actions = _RecordingCaptureExternalActions();
    final provider = _NoSocketCaptureProvider(
      externalActions: actions,
      audioCodecLoader: (_) async => BleAudioCodec.opus,
      speakerHaptic: (_, __) async => true,
    );
    final onboarding = DeviceOnboardingProvider()..startOnboarding();
    provider.deviceOnboardingProvider = onboarding;
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().omiButtonActionsEnabled = false;

    // Session started during onboarding (step-1 fall-through), with audio buffered.
    provider.handleButtonEventForTesting('test-id', 1);
    provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);

    // Worst case: teardown missed the cancel — onboarding exits with the
    // session still live. The started-during-onboarding exemption must not
    // apply anymore.
    provider.deviceOnboardingProvider = null;
    provider.endVoiceCommandSessionForTesting('test-id');
    await Future<void>.delayed(Duration.zero);

    expect(actions.sendCount, 0);
    provider.dispose();
    onboarding.dispose();
  });

  test('streamDeviceRecording does not downgrade a normalized OpenGlass type', () async {
    final provider = _NoSocketCaptureProvider(inProgressConversationLoader: () async {});
    final discovery = _device(DeviceType.omi);
    provider.updateRecordingDevice(discovery.copyWith(type: DeviceType.openglass));

    await provider.streamDeviceRecording(device: discovery);

    expect(provider.recordingDevice?.id, discovery.id);
    expect(provider.recordingDevice?.type, DeviceType.openglass);
    provider.dispose();
  });

  test('cancelTutorialOwnedVoiceSession no-ops when the session is not tutorial-owned', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    provider.cancelTutorialOwnedVoiceSession();
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    provider.dispose();
  });

  test('cancelTutorialOwnedVoiceSession cancels a tutorial-owned session', () {
    final onboarding = DeviceOnboardingProvider()..startOnboarding();
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.deviceOnboardingProvider = onboarding;
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().omiButtonActionsEnabled = false;

    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    provider.cancelTutorialOwnedVoiceSession();
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    provider.dispose();
    onboarding.dispose();
  });

  test('trailing release after a tap-started question does not end the session', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    // Firmware sends code 5 ~40 ms after every tap; must not kill tap-started sessions.
    provider.handleButtonEventForTesting('test-id', 5);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    provider.dispose();
  });

  test('legacy hold then release ends the voice session', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.updateRecordingDevice(_device(DeviceType.omi));

    provider.handleButtonEventForTesting('test-id', 3);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    provider.handleButtonEventForTesting('test-id', 5);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    provider.dispose();
  });

  test('remapped single tap to mute does not open a voice session', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().singleTapAction = 2; // mute

    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    provider.dispose();
  });

  test('progressive taps path fires ask on single when higher taps are off', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    provider.deviceHasButtonTapsForTesting = true;
    SharedPreferencesUtil().tripleTapAction = 3; // off
    SharedPreferencesUtil().doubleTapAction = 4; // off

    provider.handleButtonTapsForTesting('test-id', [1, 1]);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    // Legacy stream must not double-fire when taps capability is set.
    provider.handleButtonEventForTesting('test-id', 1);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);

    // A second progressive tap ends the session.
    provider.handleButtonTapsForTesting('test-id', [1, 1]);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    provider.dispose();
  });
  test('progressive double tap preserves upstream Ask Omi setting', () {
    final provider = _NoSocketCaptureProvider(speakerHaptic: (_, __) async => true);
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    provider.deviceHasButtonTapsForTesting = true;
    SharedPreferencesUtil().doubleTapAction = 3;
    SharedPreferencesUtil().tripleTapAction = 3;
    provider.handleButtonTapsForTesting('test-id', [1, 1]);
    provider.handleButtonTapsForTesting('test-id', [2, 1]);
    expect(provider.hasVoiceCommandSessionForTesting, isFalse);
    provider.handleButtonTapsForTesting('test-id', [1, 1]);
    provider.handleButtonTapsForTesting('test-id', [1, 2]);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
    provider.handleButtonEventForTesting('test-id', 2);
    expect(provider.hasVoiceCommandSessionForTesting, isTrue);
  });

  test('a CV1 double-tap End waits for the matching checkpoint', () {
    final provider = _ButtonActionProbe();
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    provider.deviceHasButtonTapsForTesting = true;
    SharedPreferencesUtil().doubleTapAction = 0;
    SharedPreferencesUtil().tripleTapAction = 3;

    provider.handleButtonTapsForTesting('test-id', [1, 1, 7, 0, 0, 0, 0, 0]);
    provider.handleButtonTapsForTesting('test-id', [1, 2, 7, 0, 0, 0, 0, 0]);
    provider.handleButtonEventForTesting('test-id', 2, pendantEndPacket: 9);
    expect(provider.ends, isEmpty);

    // An unrelated END cannot consume this sequence's checkpoint.
    provider.handleButtonTapsForTesting('test-id', [2, 2, 6, 0, 9, 0, 1, 0]);
    expect(provider.ends, isEmpty);
    provider.handleButtonTapsForTesting('test-id', [2, 2, 7, 0, 42, 0, 1, 0]);
    expect(provider.ends, [(manualFinish: true, packet: 42)]);
  });

  test('a progressive double-tap mute preserves pendant attribution', () {
    final provider = _ButtonActionProbe();
    addTearDown(provider.dispose);
    provider.updateRecordingDevice(_device(DeviceType.omi));
    SharedPreferencesUtil().doubleTapAction = 1;
    SharedPreferencesUtil().tripleTapAction = 0;

    provider.handleButtonTapsForTesting('test-id', [1, 1]);
    provider.handleButtonTapsForTesting('test-id', [1, 2]);
    expect(provider.pauses, isEmpty);
    provider.handleButtonTapsForTesting('test-id', [2, 2]);
    expect(provider.pauses, [CaptureMuteSource.pendantDoubleTap]);
  });
}
