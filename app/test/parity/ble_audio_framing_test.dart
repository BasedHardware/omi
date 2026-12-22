import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';

import 'package:omi/services/audio_sources/ble_device_source.dart';
import 'package:omi/services/devices/connectors/fieldy_connection.dart';
import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/utils/audio/wal_wav_worker.dart' show readLengthPrefixedFrames, walMaxFrameBytes;

/// Flutter leg of the BLE audio framing contract (contracts/parity/ble_audio_framing.json).
/// The same vectors run through macOS `BlePacketReassembler` and the backend `wal_packets`.
/// Packet-framed cases (CV1 codec 21, DevKit codec 20) go through [BleDeviceSource], which
/// takes one Opus packet per notification; Fieldy goes through
/// [FieldyDeviceConnection.splitOpusFrames]. Every case's packets then round-trip the WAL
/// container this app writes ([encodeWalFrames]) and reads ([readLengthPrefixedFrames]).
void main() {
  final fixture = _fixture();
  final cases = (fixture['cases'] as List<dynamic>).cast<Map<String, dynamic>>();

  test('the WAL frame cap matches the shared contract', () {
    expect(walMaxFrameBytes, fixture['wal_max_frame_bytes']);
  });

  for (final c in cases) {
    final name = c['name'] as String;
    final buffers = (c['buffers'] as List<dynamic>).map((h) => _hex(h as String)).toList();
    final expected = (c['expected_packets'] as List<dynamic>).map((h) => _hex(h as String)).toList();

    switch (c['framing'] as String) {
      case 'packet':
        test('$name: one Opus packet per notification', () {
          final packets = <List<int>>[];
          for (final buffer in buffers) {
            // This app reads fragment 0 only: the firmware never splits a CV1/DevKit packet.
            expect(buffer[2], 0, reason: 'fragmented packets are not part of the shared contract');
            final frame = BleDeviceSource.frameFor(buffer);
            if (frame != null) packets.add(frame.payload);
          }
          expect(packets, expected);
        });
      case 'fixed':
        test('$name: fixed ${c['frame_size']}-byte frames', () {
          expect(c['frame_size'], FieldyDeviceConnection.opusFrameSize);
          final packets = [for (final buffer in buffers) ...FieldyDeviceConnection.splitOpusFrames(buffer)];
          expect(packets, expected);
        });
      case 'whole':
        // Plaud's 80-byte yields are a macOS connection step; this app's Plaud path takes the
        // device's own length-prefixed chunks. Only the WAL leg below applies here.
        break;
      default:
        fail('$name: unknown framing ${c['framing']}');
    }

    test('$name: WAL round trip', () async {
      final wal = encodeWalFrames(expected);
      final parsed = await readLengthPrefixedFrames(Stream.value(wal)).toList();
      expect(parsed, expected);
    });
  }

  for (final reject in (fixture['wal_rejects'] as List<dynamic>).cast<Map<String, dynamic>>()) {
    test('WAL reject ${reject['name']}: nothing is yielded', () async {
      final header = ByteData(4)..setUint32(0, reject['length_prefix'] as int, Endian.little);
      final good = encodeWalFrames([
        [0xb8, 1, 2, 3],
      ]);
      final stream = Stream<List<int>>.fromIterable([
        good,
        header.buffer.asUint8List(),
        Uint8List(reject['payload_bytes'] as int),
        good,
      ]);
      final parsed = await readLengthPrefixedFrames(stream).toList();
      // The frame before the bad length survives; nothing at or after it is yielded.
      expect(parsed, [
        [0xb8, 1, 2, 3],
      ]);
    });
  }

  test('a zero length is an empty frame, not the end of the stream', () async {
    final wal = encodeWalFrames([
      <int>[],
      [0xb8, 9, 9, 9],
    ]);
    final parsed = await readLengthPrefixedFrames(Stream.value(wal)).toList();
    expect(parsed, [
      <int>[],
      [0xb8, 9, 9, 9],
    ]);
  });
}

Map<String, dynamic> _fixture() {
  var dir = Directory.current.absolute;
  for (var i = 0; i < 6; i++) {
    final file = File(
      '${dir.path}${Platform.pathSeparator}contracts${Platform.pathSeparator}parity'
      '${Platform.pathSeparator}ble_audio_framing.json',
    );
    if (file.existsSync()) return jsonDecode(file.readAsStringSync()) as Map<String, dynamic>;
    dir = dir.parent;
  }
  throw StateError('contracts/parity/ble_audio_framing.json not found above ${Directory.current.path}');
}

Uint8List _hex(String hex) {
  final out = Uint8List(hex.length ~/ 2);
  for (var i = 0; i < out.length; i++) {
    out[i] = int.parse(hex.substring(i * 2, i * 2 + 2), radix: 16);
  }
  return out;
}
