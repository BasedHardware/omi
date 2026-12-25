import 'dart:async';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/bridges/apple_watch_bridge.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/device_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/watch_transport.dart';
import 'package:omi/utils/logger.dart';

const String watchBatteryServiceUuid = 'watch-battery-service';
const String watchBatteryLevelCharacteristicUuid = 'watch-battery-level';
const String watchAudioServiceUuid = 'watch-audio-service';
const String watchAudioDataCharacteristicUuid = 'watch-audio-data';
const String watchRecordingControlCharacteristicUuid = 'watch-recording-control';
const String watchDeviceInfoServiceUuid = 'watch-device-info-service';
const String watchModelCharacteristicUuid = 'watch-model';
const String watchFirmwareCharacteristicUuid = 'watch-firmware';

class AppleWatchDeviceConnection extends DeviceConnection {
  AppleWatchDeviceConnection(super.device, super.transport);

  /// Returns true if the Watch was asked to record, false if permission is needed. Its answer comes later, in
  /// [AppleWatchFlutterBridge.recording].
  Future<bool> checkPermissionAndStartRecording() async {
    try {
      if (transport is WatchTransport) {
        final watchTransport = transport as WatchTransport;
        final bool hasPermission = await watchTransport.checkMainAppMicrophonePermission();
        Logger.debug('Apple Watch: Microphone permission status: $hasPermission');

        if (hasPermission) {
          // One that already records would not answer. It keeps what it recorded and sends it as a file.
          await watchTransport.stopRecording();
          AppleWatchFlutterBridge.recording.value = WatchRecording.unknown;
          await watchTransport.startRecording();
          return true;
        } else {
          Logger.debug('Apple Watch: Microphone permission not granted - need to request');
          return false;
        }
      }
      return false;
    } catch (e) {
      Logger.debug('Apple Watch: Error checking permission/starting recording: $e');
      return false;
    }
  }

  @override
  Future<bool> isConnected() async {
    return await transport.isConnected();
  }

  @override
  Future<void> disconnect() async {
    await transport.disconnect();
    connectionState = DeviceConnectionState.disconnected;
  }

  @override
  Future<int> performRetrieveBatteryLevel() async {
    try {
      final result = await transport.readCharacteristic(watchBatteryServiceUuid, watchBatteryLevelCharacteristicUuid);
      return result.isNotEmpty ? result[0] : -1;
    } catch (e) {
      Logger.debug('Apple Watch: Error getting battery level: $e');
      return -1;
    }
  }

  Future<Map<String, String>> getDeviceInfo() async {
    if (transport is WatchTransport) {
      final watchTransport = transport as WatchTransport;
      return await watchTransport.getWatchInfo();
    }
    return {};
  }

  @override
  Future<StreamSubscription<List<int>>?> performGetBleBatteryLevelListener({
    void Function(int p1)? onBatteryLevelChange,
  }) async {
    final stream = transport.getCharacteristicStream(watchBatteryServiceUuid, watchBatteryLevelCharacteristicUuid);

    final subscription = stream.listen((batteryData) {
      if (batteryData.isNotEmpty) {
        final batteryLevel = batteryData[0];
        onBatteryLevelChange?.call(batteryLevel);
      }
    });

    return subscription;
  }

  @override
  Future<StreamSubscription?> performGetBleAudioBytesListener({
    required void Function(List<int> p1) onAudioBytesReceived,
  }) async {
    final stream = transport.getCharacteristicStream(watchAudioServiceUuid, watchAudioDataCharacteristicUuid);

    final subscription = stream.listen((bytes) {
      onAudioBytesReceived(bytes);
    });

    return subscription;
  }

  @override
  Future<List<int>> performGetButtonState() async {
    return <int>[];
  }

  @override
  Future<StreamSubscription?> performGetBleButtonListener({
    required void Function(List<int> p1) onButtonReceived,
  }) async {
    return null;
  }

  @override
  Future<BleAudioCodec> performGetAudioCodec() async {
    return BleAudioCodec.pcm16;
  }

  @override
  Future<bool> performPlayToSpeakerHaptic(int mode) async {
    return false;
  }

  @override
  Future<List<int>> performGetStorageList() async {
    return <int>[];
  }

  @override
  Future<bool> performWriteToStorage(int numFile, int command, int offset) async {
    return false;
  }

  @override
  Future<StreamSubscription?> performGetBleStorageBytesListener({
    required void Function(List<int> p1) onStorageBytesReceived,
  }) async {
    return null;
  }

  @override
  Future cameraStartPhotoController() async {
    return null;
  }

  @override
  Future cameraStopPhotoController() async {
    return null;
  }

  @override
  Future<bool> performHasPhotoStreamingCharacteristic() async {
    return false;
  }

  @override
  Future<StreamSubscription<List<int>>?> performGetAccelListener({void Function(int p1)? onAccelChange}) async {
    return null;
  }

  @override
  Future<int> performGetFeatures() async {
    return 0;
  }

  @override
  Future<void> performSetLedDimRatio(int ratio) async {
    return;
  }

  @override
  Future<int?> performGetLedDimRatio() async {
    return null;
  }

  @override
  Future<void> performSetMicGain(int gain) async {
    return;
  }

  @override
  Future<int?> performGetMicGain() async {
    return null;
  }

  @override
  Future performCameraStartPhotoController() {
    throw UnimplementedError();
  }

  @override
  Future performCameraStopPhotoController() {
    throw UnimplementedError();
  }

  @override
  Future<StreamSubscription?> performGetImageListener({
    required void Function(OrientedImage orientedImage) onImageReceived,
  }) {
    throw UnimplementedError();
  }
}
