import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/devices/connectors/omi_connection.dart';
import 'package:omi/services/devices/discovery/device_locator.dart';
import 'package:omi/services/devices/models.dart';
import 'package:omi/services/devices/transports/device_transport.dart';

BtDevice virtualPendant() => BtDevice(
      name: 'Omi Virtual Pendant',
      id: '02:00:00:00:00:76',
      type: DeviceType.omi,
      rssi: -48,
      locator: DeviceLocator.bluetooth(deviceId: '02:00:00:00:00:76'),
      modelNumber: 'Omi DevKit',
      firmwareRevision: '3.0.19',
    );

/// A connected legacy audio-only pendant. All work lives in the perf target.
class SimulatedPendantTransport extends DeviceTransport implements CaptureSubscriptionErrors {
  SimulatedPendantTransport(
    this.deviceId, {
    this.packetsPerSecond = 100,
    bool active = true,
    this.manual = false,
    this.pcm = false,
    Timer Function(Duration, void Function(Timer)) periodic = Timer.periodic,
  })  : _active = active,
        _periodic = periodic {
    if (packetsPerSecond < 1 || packetsPerSecond > 1000) {
      throw ArgumentError.value(packetsPerSecond, 'packetsPerSecond', 'must be between 1 and 1000');
    }
    _audio = StreamController<List<int>>.broadcast(sync: true, onListen: _updateTimer, onCancel: _updateTimer);
  }

  @override
  final String deviceId;
  final int packetsPerSecond;
  final bool manual;
  final bool pcm;
  final Timer Function(Duration, void Function(Timer)) _periodic;
  final _states = StreamController<DeviceTransportState>.broadcast(sync: true);
  late final StreamController<List<int>> _audio;
  bool _connected = false;
  bool _disposed = false;
  bool _active;
  Timer? _timer;
  int packetsDelivered = 0;
  int audioBytesDelivered = 0;

  bool get hasAudioListener => _audio.hasListener;

  void setActive(bool value) {
    _active = value;
    _updateTimer();
  }

  void _updateTimer() {
    if (_disposed || !_connected || !_active || !_audio.hasListener || manual) {
      _timer?.cancel();
      _timer = null;
      return;
    }
    if (_timer != null) return;
    var previousTick = 0;
    _timer = _periodic(Duration(microseconds: 1000000 ~/ packetsPerSecond), (timer) {
      // Dart coalesces expired Timer callbacks when the isolate is busy. BLE
      // notifications can already be queued at that point, so deliver the due
      // work in order, with a one-second bound on the virtual bridge backlog.
      final due = (timer.tick - previousTick).clamp(0, packetsPerSecond);
      previousTick = timer.tick;
      for (var i = 0; i < due; i++) {
        emitPacket();
      }
    });
  }

  /// Advance one virtual BLE notification in the headless benchmark.
  void emitPacket() {
    if (_disposed || !_connected || !_active || !_audio.hasListener) return;
    final packet = pendantPacket(packetsDelivered, packetsPerSecond: packetsPerSecond, pcm: pcm);
    packetsDelivered++;
    audioBytesDelivered += packet.length - 3;
    _audio.add(packet);
  }

  @override
  Stream<DeviceTransportState> get connectionStateStream => _states.stream;

  @override
  Stream<Object> get audioSubscriptionErrors => const Stream.empty();

  @override
  Future<void> connect() async {
    if (_disposed) throw StateError('Virtual pendant is disposed');
    if (_connected) return;
    _states.add(DeviceTransportState.connecting);
    _connected = true;
    _states.add(DeviceTransportState.connected);
    _updateTimer();
  }

  @override
  Future<void> disconnect() async {
    if (!_connected) return;
    _connected = false;
    _updateTimer();
    _states.add(DeviceTransportState.disconnecting);
    _states.add(DeviceTransportState.disconnected);
  }

  @override
  Future<bool> isConnected() async => _connected;

  @override
  Future<bool> ping() => isConnected();

  @override
  Stream<List<int>> getCharacteristicStream(String serviceUuid, String characteristicUuid) =>
      serviceUuid == omiServiceUuid && characteristicUuid == audioDataStreamCharacteristicUuid
          ? _audio.stream
          : const Stream.empty();

  @override
  Future<List<int>> readCharacteristic(String serviceUuid, String characteristicUuid) async {
    if (!_connected) throw StateError('Virtual pendant is disconnected');
    return switch ((serviceUuid, characteristicUuid)) {
      (omiServiceUuid, audioCodecCharacteristicUuid) => [20],
      (omiServiceUuid, imageDataStreamCharacteristicUuid) => throw UnsupportedError('A pendant has no camera'),
      (batteryServiceUuid, batteryLevelCharacteristicUuid) => [85],
      (deviceInformationServiceUuid, modelNumberCharacteristicUuid) => utf8.encode('Omi DevKit'),
      (deviceInformationServiceUuid, firmwareRevisionCharacteristicUuid) => utf8.encode('3.0.19'),
      (OmiDeviceConnection.settingsServiceUuid, OmiDeviceConnection.settingsChargingStatusCharacteristicUuid) => [0],
      (OmiDeviceConnection.featuresServiceUuid, OmiDeviceConnection.featuresCharacteristicUuid) => [0, 0, 0, 0],
      _ => const [],
    };
  }

  @override
  Future<void> writeCharacteristic(String serviceUuid, String characteristicUuid, List<int> data) async {
    if (!_connected) throw StateError('Virtual pendant is disconnected');
  }

  @override
  Future<void> dispose() async {
    if (_disposed) return;
    await disconnect();
    _disposed = true;
    await Future.wait([_audio.close(), _states.close()]);
  }
}

Uint8List pendantPacket(int sequence, {required int packetsPerSecond, bool pcm = false}) {
  final block = packetsPerSecond <= 50 ? _opus20ms : _opus10ms;
  final Uint8List payload;
  if (pcm) {
    payload = Uint8List(2 * (16000 ~/ packetsPerSecond));
    final samples = ByteData.sublistView(payload);
    for (var i = 0; i < payload.length ~/ 2; i++) {
      samples.setInt16(i * 2, ((sequence * 53 + i * 241) % 12000) - 6000, Endian.little);
    }
  } else {
    payload = block[sequence % block.length];
  }
  final packet = Uint8List(payload.length + 3);
  ByteData.sublistView(packet).setUint16(0, sequence & 0xffff, Endian.little);
  // Each notification carries a whole frame, so its fragment index is zero.
  packet.setRange(3, packet.length, payload);
  return packet;
}

// Four reproducible CBR mono Opus packets per duration, encoded by libopus
// from a synthetic, amplitude-modulated voice-band tone at 16 kHz.
final _opus10ms = [
  'QwGAcFDbV8f+dKUFMkv+r/YfjliB+hN+RzGmMzUeDWEISHEnAq/coRqhA8nrC2L+p73HdEzkSgAKgsgI',
  'QJr9H2/zujtPQ8CTXaDj2A3kS9dCGg86yu91M8OzAjuDWghmY/cQ400ckjLi0KqAbREu/3fed1bu7fbA',
  'QJy8ygRyUSI3A0vUSAxoknkzD9qFr0R6nPjjFy+Nj4+8xi0QPRtETOSa/FnDPQzaSvlVqASW5ifBSciA',
  'QwGbg7E6IviOH6i0TgoO+EaYx5Ug8ebDbFVo55DAaY2+nYsOxqYKsKTyEiGERV9mpXWgjm7IY/5HMvii',
].map(base64Decode).toList(growable: false);
final _opus20ms = [
  'S0EBglsDbEck6gHVNR168VMDQB0LA7AsIKV4E1vj0jTWiuRRvps0L4EM9DzkAzz6iIF3iKNdHF+myzoA',
  'S0EBo8vpsGePuMbFMJYfODc1eP803pNzsA3ZSHzNmfGKw5i0+tqp9efxMeJf0La7Dj9Kbn6WeB5ruu8A',
  'S0EFpRRJsGeJmXkeh50um1DYpQU8R5j/OevnHY1VTg7g2woRrQaN7ns1YTNsTUQuhnlfVQo6/AAAAAAA',
  'SwGfvRhyHLDHK6If3j9kuvKGdH+o8DCOxiVfVecYQPqjYxBmtYkRc6IuWCpm9csZSPE1cJF7OeCFhgKw',
].map(base64Decode).toList(growable: false);
