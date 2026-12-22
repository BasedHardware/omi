import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/backend/schema/phone_call.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';
import 'package:omi/services/capture/capture_policy.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/services/capture/recording_lifecycle_telemetry.dart';
import 'package:omi/services/wals/sync_wake_scope.dart';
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

/// The pendant identity changes while the audio subscription is opening.
class _SwappedConnection extends ScriptedDeviceConnection {
  _SwappedConnection(this.swap);
  final void Function() swap;

  @override
  Future<StreamSubscription?> getBleAudioBytesListener({
    required void Function(List<int>) onAudioBytesReceived,
  }) {
    swap();
    return super.getBleAudioBytesListener(onAudioBytesReceived: onAudioBytesReceived);
  }
}

/// Holds one audio subscription request open until the test releases it, then refuses it.
class _HeldConnection extends ScriptedDeviceConnection {
  Completer<void>? hold;
  final held = Completer<void>();

  @override
  Future<StreamSubscription?> getBleAudioBytesListener({
    required void Function(List<int>) onAudioBytesReceived,
  }) async {
    final gate = hold;
    if (gate == null) return super.getBleAudioBytesListener(onAudioBytesReceived: onAudioBytesReceived);
    hold = null;
    held.complete();
    await gate.future;
    return null;
  }
}

/// A pendant start that ends without a recording used to say only
/// `capture_unavailable`. Each silent early return now names its step on
/// `Recording Start Failed`, on the real controller in the capture replay world.
void main() {
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  late Directory directory;
  late CaptureReplayWorld world;

  Future<void> boot({bool muted = false, bool nativeIngress = false, bool batch = false}) async {
    directory = await Directory.systemTemp.createTemp('capture_start_step_');
    CaptureReplayWorld.bleListenersForNextBoot = nativeIngress ? _NativeIngress() : null;
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      startTime: DateTime.utc(2026, 3, 1, 12),
      pendantCodec: BleAudioCodec.opus,
      initialPrefs: {
        if (batch) 'batchModeEnabled': true,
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

  /// Raises a sync pass the first time the start asks for the pendant link, as a wake mid-start does.
  Completer<void> raiseSyncPassMidStart(ScriptedDeviceConnection connection) {
    final release = Completer<void>();
    Future<void>? pass;
    world.deviceConnectionOverride = (_) async {
      pass ??= SyncWakeScope.run(() => release.future);
      return connection;
    };
    addTearDown(() async {
      if (!release.isCompleted) release.complete();
      await pass;
    });
    return release;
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

  test('a muted pendant whose session ends unheard is not a start failure', () async {
    await boot(muted: true, nativeIngress: true);
    world.deviceConnection = ScriptedDeviceConnection();

    await connect();
    expect(world.controller.recordingState, RecordingState.pause);
    expect(world.deviceConnection!.openAudioSubscriptions, 0, reason: 'mute is still enforced');

    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();

    expect(startFailures(), isEmpty);
  });

  test('muting while audio is unconfirmed is not a failure; unmuting and staying unheard is', () async {
    await boot(nativeIngress: true);
    world.deviceConnection = ScriptedDeviceConnection();

    await connect();
    await world.controller.pauseDeviceRecording();
    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();
    expect(startFailures(), isEmpty);

    await world.controller.resumeDeviceRecording();
    await connect();
    await world.controller.pauseDeviceRecording();
    await world.controller.resumeDeviceRecording();
    await world.settle();
    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();

    expect(startFailures().single['failure_step'], 'awaiting_audio');
  });

  test('a batch pendant lost before audio is still a failure, though the disconnect mutes capture', () async {
    await boot(nativeIngress: true, batch: true);
    world.deviceConnection = ScriptedDeviceConnection();
    await connect();

    world.controller.updateRecordingDevice(null);
    await world.settle();

    expect(world.controller.isPaused, isTrue, reason: 'the batch disconnect writes the mute policy');
    expect(startFailures().single['failure_step'], 'awaiting_audio');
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

  test('a pendant that changes while its audio subscription opens fails with device_changed', () async {
    await boot();
    final connection = _SwappedConnection(() => world.controller.updateRecordingDevice(null));
    world.deviceConnection = connection;

    await connect();

    expect(connection.openAudioSubscriptions, 0, reason: 'the stale subscription is still cancelled');
    final failure = startFailures().first;
    expect(failure['failure_class'], 'capture_unavailable');
    expect(failure['failure_step'], 'device_changed');
  });

  test('a call that begins while the start reads the codec fails with call_active', () async {
    await boot();
    world.deviceConnection = ScriptedDeviceConnection();
    world.audioCodecRead = (_) async {
      world.omiCall.value = PhoneCallState.active;
      return null;
    };

    await connect();

    expect(world.deviceConnection!.openAudioSubscriptions, 0, reason: 'the call still keeps the pendant silent');
    final failure = startFailures().first;
    expect(failure['failure_step'], 'call_active');
  });

  test('a sync pass that rises mid-start names sync_fenced if the session ends first', () async {
    await boot();
    final connection = ScriptedDeviceConnection();
    raiseSyncPassMidStart(connection);

    await connect();
    expect(connection.openAudioSubscriptions, 0, reason: 'the fence still holds the uplink');
    expect(startFailures(), isEmpty, reason: 'the start is deferred, not failed');

    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();

    final failure = startFailures().single;
    expect(failure['failure_class'], 'pipeline_closed');
    expect(failure['failure_step'], 'sync_fenced');
  });

  test('opening Home during reconnect grace keeps the step of the retained recording', () async {
    await boot(nativeIngress: true);
    world.deviceConnection = ScriptedDeviceConnection();
    await connect();
    final recording = world.controller.activeRecordingId;

    // The link drops and the recording is retained for the reconnect window.
    world.controller.updateRecordingDevice(null, reconnectDeviceId: pendant.id);
    await world.settle();
    expect(world.controller.activeRecordingId, recording);
    expect(startFailures(), isEmpty);

    // HomePage asks on every entry with no device: a check, not a start.
    await world.controller.streamDeviceRecording();
    await world.settle();
    expect(world.controller.activeRecordingId, recording);

    await world.elapse(const Duration(seconds: 121));
    await world.controller.streamDeviceRecording();
    await world.settle();

    final failure = startFailures().single;
    expect(failure['recording_id'], recording);
    expect(failure['failure_class'], 'pipeline_closed');
    expect(failure['failure_step'], 'awaiting_audio');
  });

  test('a stale start attempt does not rename the step of the next recording', () async {
    await boot(nativeIngress: true);
    final connection = _HeldConnection();
    final pass = raiseSyncPassMidStart(connection);

    // Recording one is fenced by the pass. The re-drive after the pass is held inside its audio subscription.
    await connect();
    final first = world.controller.activeRecordingId;
    final release = Completer<void>();
    connection.hold = release;
    pass.complete();
    await connection.held.future;

    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();
    world.deviceConnectionOverride = null;
    world.deviceConnection = connection;
    await connect();
    final second = world.controller.activeRecordingId;
    expect(second, isNot(first));
    expect(world.controller.recordingState, RecordingState.deviceRecord);

    // The held attempt of recording one now ends: refused subscription, changed pendant.
    release.complete();
    await world.settle();
    await world.controller.stopStreamDeviceRecording(cleanDevice: true);
    await world.settle();

    expect(startFailures().map((failure) => (failure['recording_id'], failure['failure_step'])), [
      (first, 'sync_fenced'),
      (second, 'awaiting_audio'),
    ]);
  });
}
