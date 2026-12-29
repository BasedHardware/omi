import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/foundation.dart';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices.dart';
import 'package:omi/services/devices/connectors/apple_watch_connection.dart';
import 'package:omi/services/devices/connectors/bee_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/connectors/fieldy_connection.dart';
import 'package:omi/services/devices/connectors/friend_pendant_connection.dart';
import 'package:omi/services/devices/connectors/limitless_connection.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/ring_protocol.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/connectors/omiglass_connection.dart';
import 'package:omi/services/devices/connectors/plaud_connection.dart';
import 'package:omi/services/devices/connectors/rayban_meta_connection.dart';
import 'package:omi/services/devices/transports/device_transport.dart';
import 'package:omi/services/devices/transports/native_ble_transport.dart';
import 'package:omi/services/devices/transports/rayban_meta_transport.dart';
import 'package:omi/services/devices/transports/watch_transport.dart';
import 'package:omi/utils/logger.dart';

enum OfflineStorageCapability { unverified, supported, unsupported }

/// Status of the device's offline storage (new multi-file firmware protocol).
class StorageStatus {
  final int totalUsedBytes;
  final int fileCount;
  final int freeBytes;
  final int statusFlags;

  StorageStatus({
    required this.totalUsedBytes,
    required this.fileCount,
    required this.freeBytes,
    required this.statusFlags,
  });

  @override
  String toString() => 'StorageStatus(files=$fileCount, used=$totalUsedBytes, free=$freeBytes, flags=$statusFlags)';
}

/// Info about a single audio file on the device's offline storage.
class StorageFileInfo {
  final int index;
  final int timestamp; // UTC epoch seconds (from device hex filename)
  final int sizeBytes;

  StorageFileInfo({required this.index, required this.timestamp, required this.sizeBytes});

  @override
  String toString() => 'StorageFileInfo(index=$index, ts=$timestamp, size=$sizeBytes)';
}

/// Status of the device's ring-buffer storage (firmware 3.0.20+).
/// Returned by a 16-byte read of the status characteristic — four uint32 LE fields.
class RingStatus {
  final int usedBytes;
  final int unreadPackets;
  final int freeBytes;
  final int rtcValid; // 0 = device RTC not yet synced (timestamps unreliable), 1 = synced

  RingStatus({required this.usedBytes, required this.unreadPackets, required this.freeBytes, required this.rtcValid});

  bool get isRtcValid => rtcValid != 0;

  @override
  String toString() => 'RingStatus(used=$usedBytes, unread=$unreadPackets, free=$freeBytes, rtcValid=$rtcValid)';
}

/// Ring-buffer info returned via NOTIFY_INFO (0x02) on the control characteristic.
class RingInfo {
  final int readSeq; // u64 BE — oldest unread packet
  final int writeSeq; // u64 BE — next sequence after newest committed packet
  final int capacityPackets; // u32 BE
  final int droppedPackets; // u64 BE — incremented when ring overwrites old data
  final int packetSize; // u16 BE — current packet_size (444 in fw 3.0.20)

  final int advertisedCaps;

  final int contractVersion;

  final int? ringId;

  final int infoBytes;

  RingInfo({
    required this.readSeq,
    required this.writeSeq,
    required this.capacityPackets,
    required this.droppedPackets,
    required this.packetSize,
    this.advertisedCaps = 0,
    this.contractVersion = 0,
    this.ringId,
    this.infoBytes = 31,
  });

  int get unreadPackets => writeSeq - readSeq;

  int get effectiveCaps => (infoBytes >= 41 && contractVersion == 1 && ringId != null && ringId != 0)
      ? advertisedCaps & RingProtocol.capMaskV1
      : 0;

  bool get capAppAckReclaim => effectiveCaps & RingProtocol.capAppAckReclaim != 0;
  bool get capLivePersist => effectiveCaps & RingProtocol.capLivePersist != 0;
  bool get capAdvanceIdempotent => effectiveCaps & RingProtocol.capAdvanceIdempotent != 0;
  bool get capRingId => effectiveCaps & RingProtocol.capRingId != 0;

  @override
  String toString() =>
      'RingInfo(read=$readSeq, write=$writeSeq, cap=$capacityPackets, dropped=$droppedPackets, pktSize=$packetSize, '
      'caps=0x${advertisedCaps.toRadixString(16)}, ver=$contractVersion, ring=${ringId ?? "none"}, eff=0x${effectiveCaps.toRadixString(16)})';
}

class RingCommandAck {
  final int status;

  final int? grantedCaps;

  const RingCommandAck({required this.status, this.grantedCaps});

  bool get isOk => status == RingProtocol.ackOk;
  bool get isInvalidCommand => status == RingProtocol.ackInvalidCommand;
  bool get isSeqOutOfRange => status == RingProtocol.ackSeqOutOfRange;
  bool get isRingIdMismatch => status == RingProtocol.ackRingIdMismatch;

  @override
  String toString() => 'RingCommandAck(status=$status, grantedCaps=$grantedCaps)';
}

class DeviceConnectionFactory {
  @visibleForTesting
  static DeviceTransport? Function(BtDevice)? debugTransportOverride;

  static DeviceType resolveDeviceType(BtDevice device) {
    // Some OmiGlass devices advertise as Omi.
    if (device.type == DeviceType.omi && device.name.toLowerCase().contains('glass')) {
      return DeviceType.openglass;
    }
    return device.type;
  }

  static DeviceConnection? create(BtDevice device) {
    DeviceTransport transport;

    // Create transport based on device locator
    final locator = device.locator;
    if (locator == null) return null;

    switch (locator.kind) {
      case TransportKind.bluetooth:
        final deviceId = locator.bluetoothId;
        if (deviceId == null || deviceId.trim().isEmpty) return null;
        final needsBond = device.type == DeviceType.limitless;
        transport = (kReleaseMode ? null : debugTransportOverride?.call(device)) ??
            NativeBleTransport(deviceId, requiresBond: needsBond);
        break;

      case TransportKind.watchConnectivity:
        transport = WatchTransport();
        break;

      case TransportKind.metaDat:
        transport = RayBanMetaTransport(device.id);
        break;
    }

    switch (resolveDeviceType(device)) {
      case DeviceType.omi:
        return OmiDeviceConnection(device, transport);
      case DeviceType.openglass:
        return OmiGlassConnection(device, transport);
      case DeviceType.bee:
        return BeeDeviceConnection(device, transport);
      case DeviceType.plaud:
        return PlaudDeviceConnection(device, transport);
      case DeviceType.appleWatch:
        return AppleWatchDeviceConnection(device, transport);
      case DeviceType.fieldy:
        return FieldyDeviceConnection(device, transport);
      case DeviceType.friendPendant:
        return FriendPendantDeviceConnection(device, transport);
      case DeviceType.limitless:
        return LimitlessDeviceConnection(device, transport);
      case DeviceType.raybanMeta:
        return RayBanMetaDeviceConnection(device, transport);
    }
  }
}

class DeviceConnectionException implements Exception {
  final String cause;
  final Object? error;

  DeviceConnectionException(this.cause, [this.error]);

  bool get isTimeout => this is DeviceConnectionTimeoutException || error is TimeoutException;
}

class DeviceConnectionTimeoutException extends DeviceConnectionException {
  DeviceConnectionTimeoutException(super.cause, [super.error]);
}

abstract class DeviceConnection {
  static const Duration _findDeviceBleOperationTimeout = Duration(seconds: 5);

  BtDevice device;
  DeviceTransport transport;
  DateTime? _pongAt;
  int? _features;

  DeviceConnectionState _connectionState = DeviceConnectionState.disconnected;

  DeviceConnectionState get status => _connectionState;

  DeviceConnectionState get connectionState => _connectionState;

  @protected
  set connectionState(DeviceConnectionState state) => _connectionState = state;

  Function(String deviceId, DeviceConnectionState state)? _connectionStateChangedCallback;

  DateTime? get pongAt => _pongAt;

  StreamSubscription<DeviceTransportState>? _transportStateSubscription;

  int _connectionEpoch = 0;
  int get connectionEpoch => _connectionEpoch;

  @protected
  void onPhysicalConnectionEstablished() {}

  @protected
  void onPhysicalConnectionLost() {}

  DeviceConnection(this.device, this.transport) {
    // Listen to transport state changes
    _transportStateSubscription = transport.connectionStateStream.listen((transportState) {
      final deviceState = _mapTransportStateToDeviceState(transportState);
      if (_connectionState != deviceState) {
        _connectionState = deviceState;
        _features = null;
        if (deviceState == DeviceConnectionState.connected) {
          _connectionEpoch++;
          onPhysicalConnectionEstablished();
        } else if (deviceState == DeviceConnectionState.disconnected) {
          onPhysicalConnectionLost();
        }
        _connectionStateChangedCallback?.call(device.id, _connectionState);
      }
    });
  }

  DeviceConnectionState _mapTransportStateToDeviceState(DeviceTransportState transportState) {
    switch (transportState) {
      case DeviceTransportState.connected:
        return DeviceConnectionState.connected;
      case DeviceTransportState.connecting:
        return DeviceConnectionState.connecting;
      case DeviceTransportState.disconnected:
      case DeviceTransportState.disconnecting:
        return DeviceConnectionState.disconnected;
    }
  }

  Future<void> connect({void Function(String deviceId, DeviceConnectionState state)? onConnectionStateChanged}) async {
    if (_connectionState == DeviceConnectionState.connected) {
      throw DeviceConnectionException("Connection already established, please disconnect before start new connection");
    }

    // Set callback for connection state changes
    _connectionStateChangedCallback = onConnectionStateChanged;

    try {
      // Use transport to connect
      await transport.connect();

      // Check connection
      await ping();

      // Update device info
      device = await device.getDeviceInfo(this);
    } catch (e) {
      if (e is TimeoutException || e is DeviceConnectionTimeoutException) {
        throw DeviceConnectionTimeoutException("Transport connection failed: ${e.toString()}", e);
      }
      throw DeviceConnectionException("Transport connection failed: ${e.toString()}", e);
    }
  }

  Future<void> disconnect() async {
    _connectionState = DeviceConnectionState.disconnected;
    onPhysicalConnectionLost();
    if (_connectionStateChangedCallback != null) {
      _connectionStateChangedCallback!(device.id, _connectionState);
      _connectionStateChangedCallback = null;
    }

    await transport.disconnect();
    await _transportStateSubscription?.cancel();
    _transportStateSubscription = null;
  }

  Future<void> unpair() async {}

  Future<bool> ping() async {
    try {
      final result = await transport.ping();
      if (result) {
        _pongAt = DateTime.now();
      }
      return result;
    } catch (e) {
      Logger.debug('Transport ping failed: $e');
      return false;
    }
  }

  void read() {}

  void write() {}

  Future<bool> isConnected() async {
    return await transport.isConnected();
  }

  Future<int> retrieveBatteryLevel() async {
    if (await isConnected()) {
      return await performRetrieveBatteryLevel();
    }
    return -1;
  }

  Future<int> performRetrieveBatteryLevel();

  Future<StreamSubscription<List<int>>?> getBleBatteryLevelListener({void Function(int)? onBatteryLevelChange}) async {
    if (await isConnected()) {
      return await performGetBleBatteryLevelListener(onBatteryLevelChange: onBatteryLevelChange);
    }
    return null;
  }

  Future<StreamSubscription<List<int>>?> performGetBleBatteryLevelListener({
    void Function(int)? onBatteryLevelChange,
  }) async {
    final stream = transport.getCharacteristicStream(batteryServiceUuid, batteryLevelCharacteristicUuid);
    return stream.listen((value) {
      if (value.isNotEmpty && onBatteryLevelChange != null) {
        onBatteryLevelChange(value[0]);
      }
    });
  }

  Future<StreamSubscription?> getBleAudioBytesListener({required void Function(List<int>) onAudioBytesReceived}) async {
    if (await isConnected()) {
      return await performGetBleAudioBytesListener(onAudioBytesReceived: onAudioBytesReceived);
    }
    return null;
  }

  Future<List<int>> getBleButtonState() async {
    if (await isConnected()) {
      Logger.debug('button state called');
      return await performGetButtonState();
    }
    Logger.debug('button state error');
    return Future.value(<int>[]);
  }

  Future<List<int>> performGetButtonState();

  Future<StreamSubscription?> getBleButtonListener({required void Function(List<int>) onButtonReceived}) async {
    if (await isConnected()) {
      return await performGetBleButtonListener(onButtonReceived: onButtonReceived);
    }
    return null;
  }

  /// Progressive tap sequence notifications (`23ba7926`). Null when unsupported.
  bool get supportsButtonTaps => false;

  Future<StreamSubscription?> getBleButtonTapsListener({required void Function(List<int>) onTapsReceived}) async {
    if (await isConnected()) {
      return await performGetBleButtonTapsListener(onTapsReceived: onTapsReceived);
    }
    return null;
  }

  Future<StreamSubscription?> performGetBleAudioBytesListener({
    required void Function(List<int>) onAudioBytesReceived,
  }) async {
    final stream = transport.getCharacteristicStream(omiServiceUuid, audioDataStreamCharacteristicUuid);
    return stream.listen(onAudioBytesReceived);
  }

  Future<StreamSubscription?> performGetBleButtonListener({required void Function(List<int>) onButtonReceived}) async {
    final stream = transport.getCharacteristicStream(buttonServiceUuid, buttonTriggerCharacteristicUuid);
    return stream.listen(onButtonReceived);
  }

  Future<StreamSubscription?> performGetBleButtonTapsListener({
    required void Function(List<int>) onTapsReceived,
  }) async {
    return null;
  }

  Future<BleAudioCodec> getAudioCodec() async {
    if (await isConnected()) {
      return await performGetAudioCodec();
    }
    return BleAudioCodec.pcm8;
  }

  Future<BleAudioCodec> performGetAudioCodec() async {
    final data = await transport.readCharacteristic(omiServiceUuid, audioCodecCharacteristicUuid);
    if (data.isNotEmpty) {
      final codecId = data[0];
      switch (codecId) {
        case 1:
          return BleAudioCodec.pcm8;
        case 20:
          return BleAudioCodec.opus;
        case 21:
          return BleAudioCodec.opusFS320;
        default:
          return BleAudioCodec.pcm8;
      }
    }
    return BleAudioCodec.pcm8;
  }

  /// Plays a distinctive three-pulse pattern so a nearby Omi can be located.
  ///
  /// Haptic level 3 maps to a 500 ms vibration in the pendant firmware. The
  /// gap leaves enough silence between writes for each pulse to be distinct.
  Future<bool> playFindDevicePattern() async {
    try {
      if (!await isConnected().timeout(_findDeviceBleOperationTimeout)) return false;

      for (var pulse = 0; pulse < 3; pulse++) {
        if (!await performPlayToSpeakerHaptic(3).timeout(_findDeviceBleOperationTimeout)) return false;
        if (pulse < 2) {
          await Future<void>.delayed(const Duration(milliseconds: 750));
        }
      }
      return true;
    } on TimeoutException catch (e) {
      Logger.debug('Timed out while playing find-device pattern: $e');
      return false;
    }
  }

  Future<bool> performPlayToSpeakerHaptic(int mode) async {
    try {
      await transport.writeCharacteristic(speakerDataStreamServiceUuid, speakerDataStreamCharacteristicUuid, [
        mode & 0xFF,
      ]);
      return true;
    } catch (e) {
      Logger.debug('Failed to play haptic: $e');
      return false;
    }
  }

  /// Whether this link exposes the DevKit 2 PCM speaker write characteristic.
  bool get supportsPcmSpeakerPlayback => false;

  /// Stream mono PCM16LE @ 8 kHz to the wearable speaker.
  ///
  /// Default no-op. [OmiDeviceConnection] implements the DevKit 2 BLE protocol.
  Future<bool> performPlayPcmToSpeaker(Uint8List pcm16leMono8k) async => false;

  // storage here

  // --- New multi-file storage protocol (firmware with LittleFS) ---

  Future<StorageStatus?> getStorageFileStats() async {
    if (await isConnected()) {
      return await performGetStorageFileStats();
    }
    return null;
  }

  Future<StorageStatus?> performGetStorageFileStats() async {
    return null;
  }

  Future<List<StorageFileInfo>> listStorageFiles() async {
    if (await isConnected()) {
      return await performListStorageFiles();
    }
    return [];
  }

  Future<List<StorageFileInfo>> performListStorageFiles() async {
    return [];
  }

  Future<bool> deleteStorageFile(int fileIndex) async {
    if (await isConnected()) {
      return await performDeleteStorageFile(fileIndex);
    }
    return false;
  }

  Future<bool> performDeleteStorageFile(int fileIndex) async {
    return false;
  }

  Future<bool> stopStorageSync() async {
    if (await isConnected()) {
      return await performStopStorageSync();
    }
    return false;
  }

  Future<bool> performStopStorageSync() async {
    return false;
  }

  // --- Ring-buffer storage protocol (firmware 3.0.20+) ---
  //
  // Same service UUID 30295780 and same characteristics as the multi-file protocol.
  // Control char (30295781) carries both commands (Write) and protocol notifications (Notify).
  // Status char (30295782) returns a 16-byte cached snapshot via Read.
  //
  // Records are 444 bytes each: [timestamp:4 BE][audio_payload:440].
  // The 440-byte payload uses the same packed [size:1][frame:size]... framing
  // as the multi-file protocol, so the audio parser is reused unchanged.

  Future<RingStatus?> getRingStatus() async {
    if (await isConnected()) {
      return await performGetRingStatus();
    }
    return null;
  }

  Future<RingStatus?> performGetRingStatus() async {
    return null;
  }

  Future<RingInfo?> getRingInfo() async {
    if (await isConnected()) {
      return await performGetRingInfo();
    }
    return null;
  }

  Future<RingInfo?> performGetRingInfo() async {
    return null;
  }

  /// Send CMD_RING_READ. If [packetCount] is null or 0, firmware streams everything from [startSeq].
  Future<bool> readRingFromSeq(int startSeq, {int? packetCount, bool Function()? canStart}) async {
    if (await isConnected() && (canStart?.call() ?? true)) {
      return await performReadRingFromSeq(startSeq, packetCount: packetCount);
    }
    return false;
  }

  Future<bool> performReadRingFromSeq(int startSeq, {int? packetCount}) async {
    return false;
  }

  /// Send CMD_RING_ADVANCE — durably commits consumer progress.
  /// Only call this AFTER the corresponding chunk has been safely persisted on the phone.
  Future<bool> advanceRing(int newReadSeq) async {
    if (await isConnected()) {
      return await performAdvanceRing(newReadSeq);
    }
    return false;
  }

  Future<bool> performAdvanceRing(int newReadSeq) async {
    return false;
  }

  int get ringCustodyEpoch => connectionEpoch;

  Future<void> get ringCustodyReady => Future.value();

  Future<RingCommandAck?> advanceRingCustody(
    int newReadSeq, {
    required int expectedEpoch,
    required int? expectedRingId,
  }) async {
    if (await isConnected()) {
      return await performAdvanceRingCustody(newReadSeq, expectedEpoch: expectedEpoch, expectedRingId: expectedRingId);
    }
    return null;
  }

  Future<RingCommandAck?> performAdvanceRingCustody(
    int newReadSeq, {
    required int expectedEpoch,
    required int? expectedRingId,
  }) async {
    return null;
  }

  Future<RingCommandAck?> enableRingCustody(int requestedCaps) async {
    if (await isConnected()) {
      return await performEnableRingCustody(requestedCaps);
    }
    return null;
  }

  Future<RingCommandAck?> performEnableRingCustody(int requestedCaps) async {
    return null;
  }

  RingInfo? get lastRingInfo => null;

  /// Whether the pendant's RTC was valid when this physical connection was
  /// established, captured before time sync updates the device clock.
  /// `null` when unknown, unsupported, or not yet probed.
  bool? get rtcValidAtConnect => null;

  /// Whether this device was already locally paired on this phone before this
  /// connection ran `_markDevicePaired`. `null` when unknown.
  bool? get wasLocallyPairedBeforeConnect => null;

  int get ringEffectiveCaps => lastRingInfo?.effectiveCaps ?? 0;

  bool get ringLivePersistEnabled => false;

  Future<bool> clearRing() async {
    if (await isConnected()) {
      return await performClearRing();
    }
    return false;
  }

  Future<bool> performClearRing() async {
    return false;
  }

  /// A readable status confirms support. Only known transport capabilities or
  /// completed GATT discovery can prove that this connection lacks storage.
  Future<OfflineStorageCapability> probeOfflineStorageCapability() async {
    if (!await isConnected()) return OfflineStorageCapability.unverified;
    final link = transport;
    if (link is WatchTransport || link is RayBanMetaTransport) {
      return OfflineStorageCapability.unsupported;
    }
    if (link is NativeBleTransport &&
        link.servicesDiscovered &&
        !link.hasCharacteristic(storageDataStreamServiceUuid, storageReadControlCharacteristicUuid)) {
      return OfflineStorageCapability.unsupported;
    }
    final storage = await performGetStorageList();
    return storage.isNotEmpty ? OfflineStorageCapability.supported : OfflineStorageCapability.unverified;
  }

  // --- Legacy storage protocol ---

  Future<List<int>> getStorageList() async {
    if (await isConnected()) {
      return await performGetStorageList();
    }
    return Future.value(<int>[]);
  }

  Future<List<int>> performGetStorageList() async {
    return await transport.readCharacteristic(storageDataStreamServiceUuid, storageReadControlCharacteristicUuid);
  }

  Future<bool> performWriteToStorage(int numFile, int command, int offset) async {
    try {
      final offsetBytes = [(offset >> 24) & 0xFF, (offset >> 16) & 0xFF, (offset >> 8) & 0xFF, offset & 0xFF];
      await transport.writeCharacteristic(storageDataStreamServiceUuid, storageDataStreamCharacteristicUuid, [
        command & 0xFF,
        numFile & 0xFF,
        offsetBytes[0],
        offsetBytes[1],
        offsetBytes[2],
        offsetBytes[3],
      ]);
      return true;
    } catch (e) {
      Logger.debug('Failed to write to storage: $e');
      return false;
    }
  }

  Future<bool> writeToStorage(int numFile, int command, int offset) async {
    if (await isConnected()) {
      return await performWriteToStorage(numFile, command, offset);
    }
    return Future.value(false);
  }

  Future<StreamSubscription?> getBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  }) async {
    if (await isConnected()) {
      return await performGetBleStorageBytesListener(onStorageBytesReceived: onStorageBytesReceived);
    }
    return null;
  }

  Future<StreamSubscription?> performGetBleStorageBytesListener({
    required void Function(List<int>) onStorageBytesReceived,
  });

  Future cameraStartPhotoController() async {
    if (await isConnected()) {
      return await performCameraStartPhotoController();
    }
    return null;
  }

  Future performCameraStartPhotoController();

  Future cameraStopPhotoController() async {
    if (await isConnected()) {
      return await performCameraStopPhotoController();
    }
    return null;
  }

  Future performCameraStopPhotoController();

  Future<bool> hasPhotoStreamingCharacteristic() async {
    if (await isConnected()) {
      return await performHasPhotoStreamingCharacteristic();
    }
    return false;
  }

  Future<bool> performHasPhotoStreamingCharacteristic();

  Future<StreamSubscription?> getImageListener({
    required void Function(OrientedImage orientedImage) onImageReceived,
  }) async {
    if (await isConnected()) {
      return await performGetImageListener(onImageReceived: onImageReceived);
    }
    return null;
  }

  Future<StreamSubscription?> performGetImageListener({
    required void Function(OrientedImage orientedImage) onImageReceived,
  });

  Future<StreamSubscription<List<int>>?> getAccelListener({void Function(int)? onAccelChange}) async {
    if (await isConnected()) {
      return await performGetAccelListener(onAccelChange: onAccelChange);
    }
    return null;
  }

  Future<StreamSubscription<List<int>>?> performGetAccelListener({void Function(int)? onAccelChange});

  Future<int> getFeatures() async {
    if (_features case final features?) return features;
    if (!await isConnected()) return 0;
    final epoch = _connectionEpoch;
    final features = await performGetFeatures();
    // 0 is also what a failed or empty read returns, so it is never kept.
    if (features != 0 && epoch == _connectionEpoch) _features = features;
    return features;
  }

  Future<int> performGetFeatures();

  /// Whether this device implements hardware capture mute (`OmiFeatures.captureMute`).
  /// Defaults to true so unknown or non-Omi devices never drop ring audio.
  Future<bool> supportsCaptureMute() async => true;

  Future<void> setLedDimRatio(int ratio) async {
    if (await isConnected()) {
      return await performSetLedDimRatio(ratio);
    }
  }

  Future<void> performSetLedDimRatio(int ratio);

  Future<int?> getLedDimRatio() async {
    if (await isConnected()) {
      return await performGetLedDimRatio();
    }
    return null;
  }

  Future<int?> performGetLedDimRatio();

  Future<void> setMicGain(int gain) async {
    if (await isConnected()) {
      return await performSetMicGain(gain);
    }
  }

  Future<void> performSetMicGain(int gain);

  Future<int?> getMicGain() async {
    if (await isConnected()) {
      return await performGetMicGain();
    }
    return null;
  }

  Future<int?> performGetMicGain();

  /// Called when the server transcription WebSocket reconnects after a
  /// network-only outage (BLE stayed connected throughout). Override to
  /// re-initialize device streaming if the device may have stopped sending
  /// audio while the socket was dead.
  Future<void> onNetworkSocketReconnected() async {}
}
