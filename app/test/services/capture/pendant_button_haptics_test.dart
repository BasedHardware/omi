import 'dart:async';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/env/env.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/voice_question_result.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/capture_external_actions.dart';
import 'package:omi/services/capture/pendant_button_haptics.dart';
import 'package:omi/services/services.dart';
import 'package:omi/services/sockets/transcription_service.dart';
import 'package:omi/utils/platform/platform_manager.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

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
  }) async =>
      null;
}

class _ScriptedVoiceActions extends NoopCaptureExternalActions {
  _ScriptedVoiceActions({this.triggerFirstChunk = false, this.triggerNoSpeech = false, this.throwError = false});

  final bool triggerFirstChunk;
  final bool triggerNoSpeech;
  final bool throwError;

  @override
  Future<VoiceQuestionResult> sendVoiceMessageStreamToServer(
    List<List<int>> data, {
    required void Function() onFirstChunkRecived,
    required Future<void> Function() onNoSpeech,
    required BleAudioCodec codec,
    required bool playResponseAudio,
  }) async {
    if (throwError) throw StateError('network down');
    if (triggerNoSpeech) {
      await onNoSpeech();
      return const VoiceQuestionResult.failed(VoiceQuestionFailure.noSpeech);
    }
    if (triggerFirstChunk) onFirstChunkRecived();
    return const VoiceQuestionResult.answered('Done');
  }
}

BtDevice _omiDevice() => BtDevice(name: 'Omi', id: 'pendant-1', type: DeviceType.omi, rssi: -45);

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
    } catch (_) {}
    try {
      await ServiceManager.init();
    } catch (_) {}
  });

  setUp(() async {
    SharedPreferences.setMockInitialValues({'deviceIdHash': 'test-device-hash'});
    await SharedPreferencesUtil.init();
    await PlatformManager.initializeServices();
  });

  group('PendantButtonHaptics unit behavior', () {
    test('retries transient BLE failures with bounded backoff and succeeds', () async {
      final delays = <Duration>[];
      final haptics = PendantButtonHaptics(delay: (d) async => delays.add(d));
      final attempts = <int>[];
      var remainingFailures = 2;

      final ok = await haptics.playPulse(
        level: pendantHapticMediumLevel,
        write: (level) async {
          attempts.add(level);
          if (remainingFailures-- > 0) return false;
          return true;
        },
      );

      expect(ok, isTrue);
      expect(attempts, [2, 2, 2]);
      expect(delays, pendantHapticRetryDelays);
      haptics.dispose();
    });

    test('separates failure double-buzz pulses by more than the 100ms motor duration', () async {
      final delays = <Duration>[];
      final haptics = PendantButtonHaptics(delay: (d) async => delays.add(d));
      final levels = <int>[];

      final ok = await haptics.playFailureDoublePulse(
        write: (level) async {
          levels.add(level);
          return true;
        },
      );

      expect(ok, isTrue);
      expect(levels, [pendantHapticShortLevel, pendantHapticShortLevel]);
      expect(delays, [pendantHapticShortPulseGap]);
      expect(pendantHapticShortPulseGap.inMilliseconds, greaterThan(100));
      haptics.dispose();
    });

    test('a newer gesture cancels pending retries of a superseded pulse', () async {
      final gate = Completer<void>();
      final haptics = PendantButtonHaptics(delay: (_) => gate.future);
      final levels = <int>[];

      final first = haptics.playPulse(
        level: pendantHapticShortLevel,
        write: (level) async {
          levels.add(level);
          return false; // force retry wait on gate
        },
      );
      await Future<void>.delayed(Duration.zero);

      final second = haptics.playPulse(
        level: pendantHapticMediumLevel,
        write: (level) async {
          levels.add(level);
          return true;
        },
      );
      gate.complete();

      expect(await second, isTrue);
      expect(await first, isFalse);
      expect(levels, [pendantHapticShortLevel, pendantHapticMediumLevel]);
      haptics.dispose();
    });

    test('stops retrying immediately when shouldContinue becomes false', () async {
      var connected = true;
      final haptics = PendantButtonHaptics(delay: (_) async {
        connected = false;
      });
      var attempts = 0;

      final ok = await haptics.playPulse(
        level: pendantHapticShortLevel,
        shouldContinue: () => connected,
        write: (_) async {
          attempts++;
          return false;
        },
      );

      expect(ok, isFalse);
      expect(attempts, 1);
      haptics.dispose();
    });
  });

  group('CaptureController single-tap voice question haptics', () {
    test('confirms start, submit, and answer first chunk with pendant vibrations', () async {
      final levels = <int>[];
      final provider = _NoSocketCaptureProvider(
        externalActions: _ScriptedVoiceActions(triggerFirstChunk: true),
        audioCodecLoader: (_) async => BleAudioCodec.opus,
        speakerHaptic: (_, level) async {
          levels.add(level);
          return true;
        },
      );
      provider.updateRecordingDevice(_omiDevice());

      provider.handleButtonEventForTesting('pendant-1', 1);
      provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
      provider.handleButtonEventForTesting('pendant-1', 1);
      await Future<void>.delayed(const Duration(milliseconds: 20));

      expect(levels, [pendantHapticShortLevel, pendantHapticShortLevel, pendantHapticMediumLevel]);
      provider.dispose();
    });

    test('plays failure double-buzz when server reports no speech', () async {
      final levels = <int>[];
      final provider = _NoSocketCaptureProvider(
        externalActions: _ScriptedVoiceActions(triggerNoSpeech: true),
        audioCodecLoader: (_) async => BleAudioCodec.opus,
        speakerHaptic: (_, level) async {
          levels.add(level);
          return true;
        },
      );
      provider.updateRecordingDevice(_omiDevice());

      provider.handleButtonEventForTesting('pendant-1', 1);
      provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
      provider.handleButtonEventForTesting('pendant-1', 1);
      await Future<void>.delayed(const Duration(milliseconds: 280));

      expect(levels, [1, 1, 1, 1]);
      provider.dispose();
    });

    test('plays failure double-buzz when voice question submission throws', () async {
      final levels = <int>[];
      final provider = _NoSocketCaptureProvider(
        externalActions: _ScriptedVoiceActions(throwError: true),
        audioCodecLoader: (_) async => BleAudioCodec.opus,
        speakerHaptic: (_, level) async {
          levels.add(level);
          return true;
        },
      );
      provider.updateRecordingDevice(_omiDevice());

      provider.handleButtonEventForTesting('pendant-1', 1);
      provider.addVoiceCommandBytesForTesting(<int>[1, 2, 3]);
      provider.handleButtonEventForTesting('pendant-1', 1);
      await Future<void>.delayed(const Duration(milliseconds: 280));

      expect(levels, [1, 1, 1, 1]);
      provider.dispose();
    });

    test('plays failure double-buzz without submit buzz when no speech frames were captured', () async {
      final levels = <int>[];
      final provider = _NoSocketCaptureProvider(
        externalActions: _ScriptedVoiceActions(),
        audioCodecLoader: (_) async => BleAudioCodec.opus,
        speakerHaptic: (_, level) async {
          levels.add(level);
          return true;
        },
      );
      provider.updateRecordingDevice(_omiDevice());

      provider.handleButtonEventForTesting('pendant-1', 1);
      provider.handleButtonEventForTesting('pendant-1', 1);
      await Future<void>.delayed(const Duration(milliseconds: 280));

      expect(levels, [1, 1, 1]);
      provider.dispose();
    });
  });

  group('CaptureController double-tap pendant haptics', () {
    test('confirms pause (with retry), resume, star/unstar, and stays silent when blocked by Omi call', () async {
      final dir = await Directory.systemTemp.createTemp('pendant_haptics_');
      final world = await CaptureReplayWorld.boot(
        tempDir: dir,
        pendantCodec: BleAudioCodec.opus,
        initialPrefs: {'uid': 'owner'},
        deviceMuteReader: (_) async => null,
        deviceMuteWriter: (_, __) async {},
      );
      addTearDown(() async {
        await world.dispose();
        dir.deleteSync(recursive: true);
      });

      final connection = ScriptedDeviceConnection();
      world.deviceConnection = connection;
      final pendant = _omiDevice();
      await world.controller.streamDeviceRecording(device: pendant);
      await world.settle();

      // Pause with a simulated transient BLE drop -> retries and confirms level 1.
      SharedPreferencesUtil().doubleTapAction = 1;
      connection.failNextHapticWrites = 1;
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      await world.elapse(pendantHapticRetryDelays.first);
      await world.settle();
      expect(world.controller.isPaused, isTrue);
      expect(connection.hapticLevels, [pendantHapticShortLevel, pendantHapticShortLevel]);

      // Resume confirms level 2.
      connection.hapticLevels.clear();
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      expect(world.controller.isPaused, isFalse);
      expect(connection.hapticLevels, [pendantHapticMediumLevel]);

      // Star confirms level 2; unstar confirms level 1.
      connection.hapticLevels.clear();
      SharedPreferencesUtil().doubleTapAction = 2;
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      expect(connection.hapticLevels, [pendantHapticMediumLevel, pendantHapticShortLevel]);

      // End & Process (doubleTapAction == 0) confirms level 1 when admitted.
      connection.hapticLevels.clear();
      SharedPreferencesUtil().doubleTapAction = 0;
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      expect(connection.hapticLevels, [pendantHapticShortLevel]);

      // Disabled Omi button actions stay completely silent.
      connection.hapticLevels.clear();
      SharedPreferencesUtil().omiButtonActionsEnabled = false;
      SharedPreferencesUtil().doubleTapAction = 2;
      world.controller.handleButtonEventForTesting(pendant.id, 2);
      await world.settle();
      expect(connection.hapticLevels, isEmpty);
    });
  });
}
