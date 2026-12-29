import 'dart:async';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/conversation.dart';
import 'package:omi/backend/schema/geolocation.dart';
import 'package:omi/models/custom_stt_config.dart';
import 'package:omi/models/stt_provider.dart';
import 'package:omi/models/transcription_allowance.dart';
import 'package:omi/providers/capture_provider.dart';
import 'package:omi/services/capture/stt_mode_resolver.dart';
import 'package:omi/services/freemium_transcription_service.dart';
import 'package:omi/services/sockets/transcription_service.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

class _RecordingSocketCapture extends CaptureProvider {
  CustomSttConfig? lastConfig;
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
    lastConfig = customSttConfig;
    return null;
  }
}

void main() {
  setUp(() async {
    SharedPreferences.setMockInitialValues({});
    await SharedPreferencesUtil.init();
    SharedPreferencesUtil().batchModeEnabled = false;
  });

  tearDown(SttModeResolver.debugResetInstance);

  Future<void> start(_RecordingSocketCapture capture, {BleAudioCodec codec = BleAudioCodec.opus}) {
    return capture.changeAudioRecordProfile(
      audioCodec: codec,
      sampleRate: 16000,
      source: ConversationSource.phone.name,
    );
  }

  test('display stays closed while resolving, after a failed open and on a blocked reconnect', () async {
    await SharedPreferencesUtil().saveString('uid', 'owner');
    final capture = _RecordingSocketCapture();
    bool allowed() => capture.liveWordsRoute.allowsDisplay(customSocket: capture.liveWordsUseCustomStt);
    for (final mode in ['managed', 'blocked']) {
      final entered = Completer<void>();
      final release = Completer<bool>();
      SttModeResolver.instance = SttModeResolver(
        flagReader: () => true,
        killSwitchReader: () {
          entered.complete();
          return release.future;
        },
        allowanceReader: () => TranscriptionAllowanceSnapshot(mode: mode, reason: 'fixture'),
      );
      final pending = start(capture);
      await entered.future.timeout(const Duration(seconds: 5));
      expect(allowed(), false);
      release.complete(false);
      await pending;
      expect(allowed(), false, reason: mode);
    }
    expect(capture.openCalls, 1);
  });

  test('pendant keeps its at-cap decision, then respects a cloud choice made while paused', () async {
    final directory = await Directory.systemTemp.createTemp('stt-pendant-');
    final world = await CaptureReplayWorld.boot(
      tempDir: directory,
      initialPrefs: {'uid': 'owner'},
      pendantCodec: BleAudioCodec.opus,
    );
    addTearDown(() async {
      await world.dispose();
      await directory.delete(recursive: true);
    });
    final link = ScriptedDeviceConnection();
    world.deviceConnection = link;
    SttModeResolver.instance = SttModeResolver(
      flagReader: () => true,
      killSwitchReader: () async => false,
      allowanceReader: () =>
          const TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted'),
      readinessReader: ({String? language}) async => FreemiumReadiness.ready,
      onDeviceConfigBuilder: () => const CustomSttConfig(provider: SttProvider.onDeviceWhisper),
    );
    await world.controller
        .streamDeviceRecording(device: BtDevice(id: 'pendant', type: DeviceType.omi, name: 'Omi', rssi: -40));
    expect(world.controller.transcribingOnPhoneAtCap, isTrue);
    expect(world.controller.transcribingOnPhone, isTrue);
    link.emitAudio(value: 1);
    expect(world.socket!.sentBinary, hasLength(1));

    await world.controller.pauseCapture();
    final connections = world.sockets.length;
    SttModeResolver.instance = SttModeResolver(flagReader: () => false);
    await SharedPreferencesUtil().saveCustomSttConfig(CustomSttConfig.defaultConfig);
    await world.controller.onTranscriptionSettingsChanged();
    expect(world.controller.isPaused, isTrue);
    expect(world.sockets, hasLength(connections));
    await world.controller.resumeCapture();
    expect(world.controller.transcribingOnPhone, isFalse);
    expect(world.socket!.sentBinary, isEmpty);
    link.emitAudio(value: 2);
    expect(world.socket!.sentBinary, hasLength(1));
  });

  test('entry: basic on_device + ready never opens a managed Omi socket', () async {
    SttModeResolver.instance = SttModeResolver(
      flagReader: () => true,
      allowanceReader: () =>
          const TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted'),
      readinessReader: ({String? language}) async => FreemiumReadiness.ready,
      onDeviceConfigBuilder: () =>
          const CustomSttConfig(provider: SttProvider.onDeviceWhisper, identity: SttModeResolver.freemiumOnDeviceId),
    );
    final capture = _RecordingSocketCapture();
    await start(capture);

    expect(capture.openCalls, 1);
    expect(capture.lastConfig, isNotNull);
    expect(capture.lastConfig!.provider, SttProvider.onDeviceWhisper);
    expect(capture.lastConfig!.isEnabled, isTrue);
    // The switch at the cap is the permanent phone choice: persisted and pinned before the socket opens.
    expect(SharedPreferencesUtil().customSttConfig.sttConfigId, capture.lastConfig!.sttConfigId);
    expect(SharedPreferencesUtil().paywallOnDeviceSttConfigId, capture.lastConfig!.sttConfigId);
    expect(capture.lastConfig!.sendRawAudioToOmi, isFalse);
  });

  var prepared = 0;
  setUp(() => prepared = 0);

  test('entry: not-ready basic keeps today\'s Omi socket (server holds the audio) and prepares the model', () async {
    SttModeResolver.instance = SttModeResolver(
      flagReader: () => true,
      allowanceReader: () => const TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'subscription_inactive'),
      readinessReader: ({String? language}) async => FreemiumReadiness.requiresSetup,
      onDeviceConfigBuilder: () => const CustomSttConfig(provider: SttProvider.onDeviceWhisper),
      killSwitchReader: () async => false,
      prepareOnDevice: ({String? language}) => prepared++,
    );
    final capture = _RecordingSocketCapture();
    await start(capture);

    expect(capture.openCalls, 1);
    expect(capture.lastConfig, isNull, reason: 'not ready falls back to the Omi default socket, as with the flag off');
    expect(prepared, 1);
  });

  test('entry: unsupported codec + on_device keeps today\'s Omi socket', () async {
    SttModeResolver.instance = SttModeResolver(
      flagReader: () => true,
      allowanceReader: () =>
          const TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted'),
      readinessReader: ({String? language}) async => FreemiumReadiness.ready,
      onDeviceConfigBuilder: () =>
          const CustomSttConfig(provider: SttProvider.onDeviceWhisper, identity: SttModeResolver.freemiumOnDeviceId),
    );
    final capture = _RecordingSocketCapture();
    await start(capture, codec: BleAudioCodec.aac);

    expect(capture.openCalls, 1);
    expect(capture.lastConfig, isNull);
  });

  test('entry: flag off still opens today\'s managed socket for basic', () async {
    SttModeResolver.instance = SttModeResolver(
      flagReader: () => false,
      allowanceReader: () =>
          const TranscriptionAllowanceSnapshot(mode: 'on_device', reason: 'plan_allowance_exhausted'),
      readinessReader: ({String? language}) async => FreemiumReadiness.ready,
      onDeviceConfigBuilder: () => const CustomSttConfig(provider: SttProvider.onDeviceWhisper),
    );
    final capture = _RecordingSocketCapture();
    await start(capture);

    expect(capture.openCalls, 1);
    expect(capture.lastConfig, isNull, reason: 'flag off keeps the Omi default socket');
  });
}
