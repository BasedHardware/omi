import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';
import 'package:omi/services/capture/capture_policy.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

/// The iOS ingress port: `Recording Started` waits for native audio evidence.
class _NativeIngress extends ChangeNotifier implements CaptureBleListeners, CaptureIngressPort {
  @override
  bool get supportsIngressHealth => true;
  @override
  CaptureIngressHealth? ingressHealth(String deviceId) => null;
  @override
  void addIngressListener(VoidCallback listener) => addListener(listener);
  @override
  void removeIngressListener(VoidCallback listener) => removeListener(listener);
  @override
  Future<void> setCaptureAuthorized(String deviceId, bool authorized) async {}
  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

class _RefusingConnection extends ScriptedDeviceConnection {
  @override
  Future<StreamSubscription?> getBleAudioBytesListener(
          {required void Function(List<int>) onAudioBytesReceived}) async =>
      null;
}

/// A pendant start that ends without a recording used to say only
/// `capture_unavailable`. Each silent early return now names its step on
/// `Recording Start Failed`, on the real controller in the capture replay world.
void main() {
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  late Directory directory;
  late CaptureReplayWorld world;

  Future<void> boot({bool muted = false, bool nativeIngress = false}) async {
    directory = await Directory.systemTemp.createTemp('capture_start_step_');
    CaptureReplayWorld.bleListenersForNextBoot = nativeIngress ? _NativeIngress() : null;
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      startTime: DateTime.utc(2026, 3, 1, 12),
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {
        if (muted) SharedPreferencesUtil.capturePolicyKey: const CapturePolicy(revision: 3, muted: true).encode(),
      },
      deviceMuteReader: (_) async => muted,
      deviceMuteWriter: (_, __) async {},
    );
  }

  tearDown(() async {
    CaptureReplayWorld.bleListenersForNextBoot = null;
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  List<Map<String, dynamic>> startFailures() => [
        for (final event in world.recordingEvents)
          if (event.name == RecordingLifecycleTelemetry.startFailedEvent) event.properties,
      ];

  Future<void> connect() async {
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  }

  test('no BLE connection for the pendant fails with no_connection', () async {
    await boot();

    await connect();

    expect(world.controller.recordingState, RecordingState.stop);
    final failure = startFailures().single;
    expect(failure['failure_class'], 'capture_unavailable');
    expect(failure['failure_step'], 'no_connection');
    expect(failure['recording_source'], 'pendant_live');
    expect(failure.keys, unorderedEquals(['recording_id', 'recording_source', 'failure_class', 'failure_step']));
  });

  test('a start that reaches audio reports no failure', () async {
    await boot();
    world.deviceConnection = ScriptedDeviceConnection();

    await connect();

    expect(world.controller.recordingState, RecordingState.deviceRecord);
    expect(startFailures(), isEmpty);
  });

  test('a muted pendant whose session ends unheard closes with capture_muted', () async {
    await boot(muted: true, nativeIngress: true);
    world.deviceConnection = ScriptedDeviceConnection();

    await connect();
    expect(world.controller.recordingState, RecordingState.pause);
    expect(world.deviceConnection!.openAudioSubscriptions, 0, reason: 'mute is still enforced');
    expect(startFailures(), isEmpty, reason: 'a muted start commits as paused');

    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();

    final failure = startFailures().single;
    expect(failure['failure_class'], 'pipeline_closed');
    expect(failure['failure_step'], 'capture_muted');
  });

  test('a session that ends before native audio is confirmed closes with awaiting_audio', () async {
    await boot(nativeIngress: true);
    world.deviceConnection = ScriptedDeviceConnection();

    await connect();
    expect(world.controller.recordingState, RecordingState.deviceRecord);
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
    expect(world.recordingEvents.map((event) => event.name), isNot(contains(RecordingLifecycleTelemetry.startedEvent)));

    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();

    final failure = startFailures().single;
    expect(failure['failure_class'], 'pipeline_closed');
    expect(failure['failure_step'], 'awaiting_audio');
  });

  test('a pendant that refuses the audio subscription fails with audio_subscribe_failed', () async {
    await boot();
    world.deviceConnection = _RefusingConnection();

    await connect();

    expect(world.controller.recordingState, RecordingState.stop);
    final failure = startFailures().single;
    expect(failure['failure_class'], 'capture_unavailable');
    expect(failure['failure_step'], 'audio_subscribe_failed');
  });
}
