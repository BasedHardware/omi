import 'dart:async';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/gen/pigeon_communicator.g.dart';
import 'package:omi/services/capture/capture_wedge_monitor.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/rayban_meta_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/transports/rayban_meta_transport.dart';

class _MockRayBanMetaTransport extends RayBanMetaTransport {
  _MockRayBanMetaTransport(super.deviceId, {required this.audioStream, this.shouldFailStart = false});

  final Stream<List<int>> audioStream;
  final bool shouldFailStart;
  bool startAudioCaptureCalled = false;

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) {
    if (serviceUuid == rayBanMetaAudioServiceUuid && characteristicUuid == rayBanMetaAudioDataCharacteristicUuid) {
      return audioStream;
    }
    return const Stream.empty();
  }

  @override
  Future<void> startAudioCapture() async {
    startAudioCaptureCalled = true;
    if (shouldFailStart) {
      throw StateError('Audio capture start failed: hardware busy');
    }
  }
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  group('RayBanMetaDeviceConnection audio capture start failure', () {
    test('native interruptions resume, terminal loss disconnects only the current listener', () async {
      final nativeCalls = <String>[];
      final messenger = TestDefaultBinaryMessengerBinding.instance.defaultBinaryMessenger;
      for (final method in ['stopAudioCapture', 'stopCamera', 'disconnect']) {
        final channel = 'dev.flutter.pigeon.omi_pigeon.RayBanMetaHostAPI.$method';
        messenger.setMockMessageHandler(channel, (_) async {
          nativeCalls.add(method);
          return RayBanMetaHostAPI.pigeonChannelCodec.encodeMessage([null]);
        });
        addTearDown(() => messenger.setMockMessageHandler(channel, null));
      }

      final frames = StreamController<List<int>>.broadcast();
      final transport = _MockRayBanMetaTransport('glasses', audioStream: frames.stream);
      addTearDown(transport.dispose);
      addTearDown(frames.close);
      final connection = RayBanMetaDeviceConnection(
        BtDevice(id: 'glasses', name: 'Meta', type: DeviceType.raybanMeta, rssi: -40, locator: DeviceLocator.metaDat()),
        transport,
      );
      Future<void> native(String method, List<String> args) async {
        await messenger.handlePlatformMessage(
          'dev.flutter.pigeon.omi_pigeon.RayBanMetaFlutterAPI.$method',
          RayBanMetaFlutterAPI.pigeonChannelCodec.encodeMessage(args),
          (_) {},
        );
        await pumpEventQueue();
      }

      final received = <List<int>>[];
      for (final code in ['audio_route_lost', 'audio_config_changed']) {
        nativeCalls.clear();
        await native('onConnectionStateChanged', ['glasses', 'connected']);
        await connection.performGetBleAudioBytesListener(onAudioBytesReceived: received.add);
        final stale = transport.onAudioCaptureLost!;
        await connection.performGetBleAudioBytesListener(onAudioBytesReceived: received.add);
        stale('audio_route_lost');
        await native('onError', ['audio_interrupted', 'call']);
        frames.add([1]);
        await native('onError', ['audio_convert', 'transient']);
        expect(received, [
          [1]
        ]);
        received.clear();
        expect(connection.status, DeviceConnectionState.connected);
        expect(nativeCalls, isEmpty);
        await native('onError', [code, 'lost']);
        expect(connection.status, DeviceConnectionState.disconnected);
        expect(nativeCalls, ['stopAudioCapture', 'stopCamera', 'disconnect']);
        expect(frames.hasListener, isFalse);
        expect(transport.onAudioCaptureLost, isNull);
      }
    });

    test('cancels subscription and rethrows when startAudioCapture fails', () async {
      final audioController = StreamController<List<int>>.broadcast();
      addTearDown(audioController.close);

      final transport = _MockRayBanMetaTransport('meta-1', audioStream: audioController.stream, shouldFailStart: true);
      final device = BtDevice(
        id: 'meta-1',
        name: 'Ray-Ban Meta',
        type: DeviceType.raybanMeta,
        rssi: -40,
        locator: DeviceLocator.metaDat(),
      );
      final connection = RayBanMetaDeviceConnection(device, transport);

      expect(audioController.hasListener, isFalse);

      await expectLater(
        connection.performGetBleAudioBytesListener(onAudioBytesReceived: (_) {}),
        throwsA(isA<StateError>().having((e) => e.message, 'message', contains('Audio capture start failed'))),
      );

      // Subscription should be cancelled after rethrow
      expect(audioController.hasListener, isFalse);
      expect(transport.startAudioCaptureCalled, isTrue);
    });

    test('returns active subscription when startAudioCapture succeeds', () async {
      final audioController = StreamController<List<int>>.broadcast();
      addTearDown(audioController.close);

      final transport = _MockRayBanMetaTransport('meta-1', audioStream: audioController.stream, shouldFailStart: false);
      final device = BtDevice(
        id: 'meta-1',
        name: 'Ray-Ban Meta',
        type: DeviceType.raybanMeta,
        rssi: -40,
        locator: DeviceLocator.metaDat(),
      );
      final connection = RayBanMetaDeviceConnection(device, transport);

      final subscription = await connection.performGetBleAudioBytesListener(onAudioBytesReceived: (_) {});

      expect(subscription, isNotNull);
      expect(audioController.hasListener, isTrue);
      expect(transport.startAudioCaptureCalled, isTrue);

      await subscription!.cancel();
      expect(audioController.hasListener, isFalse);
    });
  });

  group('CaptureWedgeMonitor rayban_meta scoping', () {
    test('isCaptureSourceInScope admits rayban_meta', () {
      expect(CaptureWedgeMonitor.isCaptureSourceInScope('rayban_meta'), isTrue);
      expect(CaptureWedgeMonitor.isCaptureSourceInScope('omi'), isTrue);
      expect(CaptureWedgeMonitor.isCaptureSourceInScope('friend_com'), isTrue);
      expect(CaptureWedgeMonitor.isCaptureSourceInScope('phone'), isFalse);
      expect(CaptureWedgeMonitor.isCaptureSourceInScope('openglass'), isFalse);
    });
  });
}
