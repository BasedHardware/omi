import 'dart:typed_data';

import 'package:omi/backend/schema/bt_device/bt_device.dart';
import 'package:omi/services/audio_sources/audio_source.dart';

/// Audio source for Omi/OpenGlass BLE devices.
///
/// BLE devices prepend a 3-byte firmware header to each audio packet:
///   [packet_id_low, packet_id_high, packet_index]
///
/// This source strips the header to produce headerless audio payloads
/// and uses the header bytes as the sync key for WAL frame matching.
class BleDeviceSource implements AudioSource {
  static const int headerSize = 3;

  @override
  final BleAudioCodec codec;

  @override
  final String deviceId;

  @override
  final String deviceModel;

  BleDeviceSource({
    required this.codec,
    required this.deviceId,
    required this.deviceModel,
  });

  /// One compact copy of a producer buffer.
  ///
  /// BLE transports reuse the notification buffer. WAL, socket, and command
  /// audio must keep this copy; they must not alias [packet].
  static Uint8List ownPacket(List<int> packet) => Uint8List.fromList(packet);

  /// Headerless audio. A [Uint8List] is a view of [rawBytes] (no second copy).
  /// Any other [List] is copied so a reused producer buffer cannot rewrite it.
  /// Empty when the packet has no audio past the firmware header.
  static List<int> headerless(List<int> rawBytes) {
    if (rawBytes.length <= headerSize) return const [];
    if (rawBytes is Uint8List) return Uint8List.sublistView(rawBytes, headerSize);
    final audio = Uint8List(rawBytes.length - headerSize);
    for (var i = 0; i < audio.length; i++) {
      audio[i] = rawBytes[headerSize + i];
    }
    return audio;
  }

  /// One WAL frame for an already-owned packet, or null when it has no audio.
  ///
  /// Pass [ownPacket] first when the caller does not own [rawBytes]. A
  /// [Uint8List] payload views that buffer; do not mutate it afterwards.
  static WalFrame? frameFor(List<int> rawBytes) {
    if (rawBytes.length <= headerSize) return null;
    return WalFrame(
      payload: headerless(rawBytes),
      syncKey: FrameSyncKey.fromBleHeader(rawBytes),
    );
  }

  @override
  List<WalFrame> processBytes(List<int> rawBytes) {
    // Uint8List is the owned snapshot from capture. Anything else is copied
    // once so a reused producer buffer cannot alias the stored frame.
    final owned = rawBytes is Uint8List ? rawBytes : ownPacket(rawBytes);
    final frame = frameFor(owned);
    return frame == null ? const <WalFrame>[] : <WalFrame>[frame];
  }

  @override
  List<int> getSocketPayload(List<int> rawBytes) {
    if (rawBytes is Uint8List) return headerless(rawBytes);
    if (rawBytes.length <= headerSize) return const [];
    return headerless(ownPacket(rawBytes));
  }

  @override
  List<WalFrame> flush() => [];
}
