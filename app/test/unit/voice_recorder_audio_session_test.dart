import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/providers/voice_recorder_provider.dart';
import 'package:omi/services/audio_sources/microphone_access.dart';
import 'package:omi/services/services.dart';

/// Mic double: stop() reports the recorder stopped synchronously, as the
/// background recorder's 'stopped' state update eventually does.
class _FakeMic implements IMicRecorderService {
  bool failStart = false;
  int stopCalls = 0;
  Function()? _onStop;

  @override
  Future<void> start({
    required Function(Uint8List bytes) onByteReceived,
    Function()? onRecording,
    Function()? onStop,
    Function()? onInitializing,
    Function()? onStalled,
    Function(bool began)? onInterruption,
  }) async {
    if (failStart) throw StateError('Microphone is busy (held by conversation)');
    _onStop = onStop;
  }

  @override
  Future<void> startBatch({
    Function()? onStop,
    Function(bool began)? onInterruption,
    Function()? onBatchStalled,
    Function(String code, String message)? onError,
  }) async {
    throw UnsupportedError('batch capture is not used by the voice recorder');
  }

  @override
  void stop() {
    stopCalls++;
    _onStop?.call();
    _onStop = null;
  }

  @override
  void probeStallAfterForeground() {}
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  const pathProviderChannel = MethodChannel('plugins.flutter.io/path_provider');
  const permissionsChannel = MethodChannel('flutter.baseflow.com/permissions/methods');
  const audioSessionChannel = MethodChannel('com.omi.ios/audioSession');

  final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
  late Directory tempDir;
  late List<String> sessionCalls;
  Object? deactivateError;

  int deactivations() => sessionCalls.where((m) => m == 'deactivate').length;

  VoiceRecorderProvider createProvider(_FakeMic mic) {
    final provider = VoiceRecorderProvider(mic: mic, configuresIosAudioSession: true);
    addTearDown(() async {
      try {
        await provider.discardRecording();
      } finally {
        provider.dispose();
      }
    });
    return provider;
  }

  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    tempDir = Directory.systemTemp.createTempSync('voice_recorder_audio_session_');
    sessionCalls = [];
    deactivateError = null;

    messenger.setMockMethodCallHandler(pathProviderChannel, (MethodCall call) async {
      if (call.method == 'getApplicationSupportDirectory') return tempDir.path;
      if (call.method == 'getTemporaryDirectory') return tempDir.path;
      return null;
    });
    messenger.setMockMethodCallHandler(permissionsChannel, (MethodCall call) async {
      if (call.method == 'checkPermissionStatus') return 1;
      if (call.method == 'requestPermissions') {
        return {for (final permission in call.arguments as List<dynamic>) permission: 1};
      }
      return null;
    });
    messenger.setMockMethodCallHandler(audioSessionChannel, (MethodCall call) async {
      sessionCalls.add(call.method);
      if (call.method == 'deactivate' && deactivateError != null) throw deactivateError!;
      return true;
    });
  });

  tearDown(() {
    messenger.setMockMethodCallHandler(pathProviderChannel, null);
    messenger.setMockMethodCallHandler(permissionsChannel, null);
    messenger.setMockMethodCallHandler(audioSessionChannel, null);
    if (tempDir.existsSync()) tempDir.deleteSync(recursive: true);
  });

  group('VoiceRecorderProvider iOS audio session', () {
    test('stopping a voice note deactivates the session it configured, once', () async {
      final mic = _FakeMic();
      final provider = createProvider(mic);
      await provider.startRecording();
      expect(sessionCalls, ['configureForBluetooth']);

      // Too-short audio: stop, then close without transcription.
      await provider.processRecording();

      expect(mic.stopCalls, 1);
      expect(provider.state, VoiceRecorderState.idle);
      expect(sessionCalls, ['configureForBluetooth', 'deactivate']);
    });

    test('discarding a recording deactivates the session', () async {
      final mic = _FakeMic();
      final provider = createProvider(mic);
      await provider.startRecording();

      await provider.discardRecording();

      expect(deactivations(), 1);
    });

    test('closing an active recording deactivates the session', () async {
      final mic = _FakeMic();
      final provider = createProvider(mic);
      await provider.startRecording();

      provider.close();
      await pumpEventQueue();

      expect(mic.stopCalls, 1);
      expect(deactivations(), 1);
    });

    test('a failed mic start after configuring unwinds the session', () async {
      final mic = _FakeMic()..failStart = true;
      final provider = createProvider(mic);

      await provider.startRecording();

      expect(provider.state, VoiceRecorderState.idle);
      expect(sessionCalls, ['configureForBluetooth', 'deactivate']);
    });

    test('a deactivate PlatformException is swallowed and retried later', () async {
      deactivateError = PlatformException(code: 'AUDIO_SESSION_ERROR', message: 'busy');
      final mic = _FakeMic();
      final provider = VoiceRecorderProvider(mic: mic, configuresIosAudioSession: true);
      await provider.startRecording();

      await provider.processRecording();
      // Let close's fire-and-forget attempt settle before counting.
      await pumpEventQueue();
      expect(provider.state, VoiceRecorderState.idle);
      final failedAttempts = deactivations();
      expect(failedAttempts, greaterThanOrEqualTo(1));

      // iOS accepts the next attempt: the session is released, not leaked.
      deactivateError = null;
      provider.dispose();
      await pumpEventQueue();
      expect(deactivations(), failedAttempts + 1);
    });

    test('a missing native channel (non-iOS) is tolerated', () async {
      messenger.setMockMethodCallHandler(audioSessionChannel, (MethodCall call) async {
        sessionCalls.add(call.method);
        if (call.method == 'deactivate') throw MissingPluginException();
        return true;
      });
      final mic = _FakeMic();
      final provider = createProvider(mic);
      await provider.startRecording();

      await provider.processRecording();

      expect(provider.state, VoiceRecorderState.idle);
      expect(deactivations(), 1);
    });

    test('no deactivate when configuring the session failed', () async {
      messenger.setMockMethodCallHandler(audioSessionChannel, (MethodCall call) async {
        sessionCalls.add(call.method);
        throw PlatformException(code: 'AUDIO_SESSION_ERROR');
      });
      final mic = _FakeMic();
      final provider = createProvider(mic);
      await provider.startRecording();

      await provider.processRecording();

      expect(sessionCalls, ['configureForBluetooth']);
    });

    test('waits for the mic to be free before deactivating', () async {
      final mic = _FakeMic();
      final provider = VoiceRecorderProvider(mic: mic, configuresIosAudioSession: true);
      await provider.startRecording();

      // Another recorder (a conversation, or ours still stopping) holds the mic:
      // a voice note must not tear the session down under it.
      final lease = MicrophoneAccess.acquire();
      await provider.discardRecording();
      expect(deactivations(), 0);

      MicrophoneAccess.release(lease);
      provider.dispose();
      await pumpEventQueue();
      expect(deactivations(), 1);
    });

    test('off iOS the session channel is never touched', () async {
      final mic = _FakeMic();
      final provider = VoiceRecorderProvider(mic: mic, configuresIosAudioSession: false);
      addTearDown(provider.dispose);
      await provider.startRecording();

      await provider.discardRecording();

      expect(sessionCalls, isEmpty);
    });
  });
}
