import 'dart:async';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/preferences.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/capture/capture_ingress_health.dart';
import 'package:omi/services/capture/capture_seams.dart';
import 'package:omi/utils/enums.dart';

import '../../support/capture/capture_replay_world.dart';
import '../../support/capture/scripted_device_connection.dart';

/// The iOS ingress port, holding the capture authorization native holds.
class _NativeIngress extends ChangeNotifier implements CaptureBleListeners, CaptureIngressPort {
  final writes = <bool>[];
  bool get authorized => writes.isNotEmpty && writes.last;
  bool failing = false;

  @override
  bool get supportsIngressHealth => true;
  @override
  CaptureIngressHealth? ingressHealth(String deviceId) => null;
  @override
  void addIngressListener(VoidCallback listener) => addListener(listener);
  @override
  void removeIngressListener(VoidCallback listener) => removeListener(listener);
  @override
  Future<void> setCaptureAuthorized(String deviceId, bool authorized) async {
    if (failing) throw StateError('native call failed');
    writes.add(authorized);
  }

  @override
  void addBatchRecordingFinalizedListener(void Function(String) callback) {}
  @override
  void removeBatchRecordingFinalizedListener(void Function(String) callback) {}
}

/// A short drop (`capture_recovery`, `cccd_timeout`) keeps the pendant's capture
/// ownership. If the Dart transport is released during it (Reconnect, or the
/// wedge monitor's retry), iOS drops capture authorization and the new
/// connection has no audio listener, so the reconnect has to set both up again.
void main() {
  final pendant = BtDevice(id: 'pendant-1', name: 'Omi', type: DeviceType.omi, rssi: -40);

  late Directory directory;
  late CaptureReplayWorld world;
  late _NativeIngress native;
  late bool pendantMuted;

  setUp(() async {
    directory = await Directory.systemTemp.createTemp('capture_short_drop_');
    native = _NativeIngress();
    CaptureReplayWorld.bleListenersForNextBoot = native;
    pendantMuted = false;
    world = await CaptureReplayWorld.boot(
      tempDir: directory,
      pendantCodec: BleAudioCodec.opus,
      deviceMuteReader: (_) async => pendantMuted,
      deviceMuteWriter: (_, muted) async => pendantMuted = muted,
    );
    world.deviceConnection = ScriptedDeviceConnection();
    await world.controller.streamDeviceRecording(device: pendant);
    await world.settle();
  });

  tearDown(() async {
    CaptureReplayWorld.bleListenersForNextBoot = null;
    await world.dispose();
    directory.deleteSync(recursive: true);
  });

  /// DeviceService.disconnectDevice: native `disconnectPeripheral` revokes capture,
  /// and the next connect builds a new connection.
  Future<ScriptedDeviceConnection> releaseTransport() async {
    final released = world.deviceConnection!;
    await native.setCaptureAuthorized(pendant.id, false);
    world.deviceConnection = null;
    return released;
  }

  /// DeviceProvider's connect sequence.
  Future<void> providerConnects() async {
    world.controller.updateRecordingDevice(pendant);
    await world.controller.streamDeviceRecording(device: pendant);
    world.controller.updateRecordingDevice(pendant);
    await world.settle();
  }

  test('a reconnect after a short drop that released the transport restores capture', () async {
    final sockets = world.socketCreates;
    final recordingId = world.controller.activeRecordingId;
    expect(sockets, greaterThan(0));
    expect(recordingId, isNotNull);
    world.controller.pendantLinkInterrupted();
    await releaseTransport();
    world.deviceConnection = ScriptedDeviceConnection();

    await providerConnects();

    expect(native.authorized, isTrue, reason: 'iOS keeps capture_denied until Dart authorizes again');
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
    final sent = world.socket!.sentBinary.length;
    world.deviceConnection!.emitAudio();
    await world.settle();
    expect(world.socket!.sentBinary.length, greaterThan(sent));
    // Restoring audio must not start a new recording or transcription socket.
    expect(world.socketCreates, sockets);
    expect(world.controller.activeRecordingId, recordingId);
  });

  test('a pendant paused across the drop stays off until Resume', () async {
    await world.controller.pauseDeviceRecording();
    await world.settle();
    world.controller.pendantLinkInterrupted();
    await releaseTransport();
    world.deviceConnection = ScriptedDeviceConnection();

    await providerConnects();

    expect(native.authorized, isFalse);
    expect(world.deviceConnection!.openAudioSubscriptions, 0);
    expect(SharedPreferencesUtil().getBool('nativeBleStreamingEnabled'), isFalse);

    await world.controller.resumeCapture();
    await world.settle();

    expect(native.authorized, isTrue);
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
  });

  test('a mute pressed during the drop sticks after the reconnect', () async {
    world.controller.pendantLinkInterrupted();
    await releaseTransport();
    await world.controller.pauseCapture();
    world.deviceConnection = ScriptedDeviceConnection();

    await providerConnects();

    expect(world.controller.isPaused, isTrue);
    expect(native.authorized, isFalse);
    expect(world.deviceConnection!.openAudioSubscriptions, 0);
  });

  test('a start that runs before the link is back leaves the restore for the next one', () async {
    world.controller.pendantLinkInterrupted();
    await releaseTransport();
    await providerConnects();
    expect(native.authorized, isFalse);

    world.deviceConnection = ScriptedDeviceConnection();
    await providerConnects();

    expect(native.authorized, isTrue);
    expect(world.deviceConnection!.openAudioSubscriptions, 1);
  });

  test('a restored pendant is not set up again by a repeated start', () async {
    world.controller.pendantLinkInterrupted();
    await releaseTransport();
    final replacement = ScriptedDeviceConnection();
    world.deviceConnection = replacement;
    await providerConnects();
    expect(native.authorized, isTrue);
    expect(replacement.openAudioSubscriptions, 1);

    await providerConnects();

    expect(native.authorized, isTrue);
    expect(replacement.openAudioSubscriptions, 1);
    expect(replacement.audioSubscriptionsOpened, 1, reason: 'the second start keeps the same listener');
  });

  test('a second drop while the restore runs is restored too', () async {
    world.controller.pendantLinkInterrupted();
    await releaseTransport();
    final second = ScriptedDeviceConnection();
    final third = ScriptedDeviceConnection();
    final reached = Completer<void>();
    final release = Completer<void>();
    var codecReads = 0;
    world.deviceConnection = second;
    world.audioCodecRead = (_) async {
      if (codecReads++ == 0) {
        reached.complete();
        await release.future;
      }
      return null;
    };
    world.controller.updateRecordingDevice(pendant);
    final restoring = world.controller.streamDeviceRecording(device: pendant);
    await reached.future;

    world.controller.pendantLinkInterrupted();
    release.complete();
    await restoring;
    await world.settle();
    await releaseTransport();
    world.deviceConnection = third;
    await providerConnects();

    expect(native.authorized, isTrue);
    expect(third.openAudioSubscriptions, 1);
  });

  test('a drop that kept the transport leaves working audio alone', () async {
    final connection = world.deviceConnection!;
    final recordingId = world.controller.activeRecordingId;
    expect(recordingId, isNotNull);
    native.writes.clear();
    final opened = connection.audioSubscriptionsOpened;
    // A setup step that fails ends the recording, so none may run here.
    native.failing = true;
    world.controller.pendantLinkInterrupted();

    Object? failure;
    try {
      await providerConnects();
    } catch (error) {
      failure = error;
    }
    await world.settle();
    native.failing = false;

    expect(failure, isNull);
    expect(world.controller.recordingState, RecordingState.deviceRecord);
    expect(world.controller.activeRecordingId, recordingId);
    expect(connection.openAudioSubscriptions, 1);
    expect(connection.audioSubscriptionsOpened, opened, reason: 'the live listener is left alone');
    expect(native.writes, isEmpty);
  });
}
