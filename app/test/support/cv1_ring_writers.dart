// The two CV1 storage writers, copied line by line from the firmware tags, and
// real encoder output to feed them. ring_after_update_test.dart checks the copies
// against records the firmware's own code wrote. Tests only.
import 'dart:io';
import 'dart:math' as math;
import 'dart:typed_data';

import 'package:omi/services/devices/ring_protocol.dart';

const _maxWriteSize = 440;

/// Opus frames from libopus with the pendant's encoder settings: 3 to 153
/// bytes, TOC 0xb8 (test/fixtures/cv1_ring_resync, see make_fixture.py).
final List<Uint8List> cv1EncoderFrames = () {
  final records = File('test/fixtures/cv1_ring_resync/records.bin').readAsBytesSync();
  return [
    for (var at = 0; at < records.length; at += RingProtocol.recordSize)
      for (final frame in RingProtocol.parseAudioPayload(records.sublist(at + 4, at + RingProtocol.recordSize)))
        Uint8List.fromList(frame)
  ];
}();

Uint8List _stamped(int seconds, List<int> block) =>
    Uint8List.fromList([...(ByteData(4)..setUint32(0, seconds, Endian.big)).buffer.asUint8List(), ...block]);

/// Omi_CV1_v3.0.20 and v3.0.21 (identical): transport.c `write_to_storage`,
/// with the timestamp sd_card.c `process_write_data_req` puts in front.
class Cv1LegacyWriter {
  Cv1LegacyWriter({required this.seconds});

  /// The pendant clock at the next frame; each frame moves it 20 ms.
  double seconds;
  Uint8List _storageTempData = Uint8List(_maxWriteSize);
  int _bufferOffset = 0;
  final records = <Uint8List>[];

  void _writeToFile() => records.add(_stamped(seconds.floor(), _storageTempData));

  void write(List<int> frame) {
    final txBufferSize = frame.length;
    final packetSize = txBufferSize + 1;
    if (_bufferOffset + packetSize > _maxWriteSize - 1) {
      _storageTempData[_bufferOffset] = txBufferSize;
      _writeToFile();
      _bufferOffset = packetSize;
      _storageTempData[0] = txBufferSize;
      _storageTempData.setAll(1, frame);
    } else if (_bufferOffset + packetSize == _maxWriteSize - 1) {
      _storageTempData[_bufferOffset] = txBufferSize;
      _storageTempData.setAll(_bufferOffset + 1, frame);
      _bufferOffset = 0;
      _writeToFile();
    } else {
      _storageTempData[_bufferOffset] = txBufferSize;
      _storageTempData.setAll(_bufferOffset + 1, frame);
      _bufferOffset += packetSize;
    }
    seconds += 0.02;
  }

  /// Power loss or reset: the block being filled is gone, the buffer is zero.
  void restart() {
    _storageTempData = Uint8List(_maxWriteSize);
    _bufferOffset = 0;
  }
}

/// Omi_CV1_v3.0.23 to v3.0.26 (identical): custody.c `omi_live_pack_frame`,
/// `pack_emit` and `omi_live_pack_flush`.
class Cv1CustodyWriter {
  Cv1CustodyWriter({required this.seconds});

  double seconds;

  /// Without a valid clock sd_card.c stamps the uptime, with bit 31 set.
  bool clockValid = true;
  final _buf = Uint8List(_maxWriteSize);
  int _offset = 0;
  final records = <Uint8List>[];

  void _emit() {
    final out = Uint8List(_maxWriteSize)..setRange(0, _offset, _buf);
    records.add(_stamped(clockValid ? seconds.floor() : 0x80000000 | seconds.floor(), out));
    _offset = 0;
  }

  void write(List<int> frame) {
    final entry = 1 + frame.length;
    const limit = _maxWriteSize - 1;
    var produced = false;
    if (_offset + entry > limit && _offset > 0) {
      _emit();
      produced = true;
    }
    _buf[_offset] = frame.length;
    _buf.setAll(_offset + 1, frame);
    _offset += entry;
    if (_offset == limit && !produced) _emit();
    seconds += 0.02;
  }

  void flush() {
    if (_offset > 0) _emit();
  }
}

/// [count] records of the old writer, on a pendant that has recorded [before]
/// frames since its last restart.
List<Uint8List> legacyRecords(int count, {required double seconds, int offset = 0, int before = 400}) {
  final writer = Cv1LegacyWriter(seconds: seconds);
  for (var i = offset - before; i < offset; i++) {
    writer.write(cv1EncoderFrames[i % cv1EncoderFrames.length]);
  }
  writer
    ..records.clear()
    ..seconds = seconds;
  for (var i = offset; writer.records.length < count; i++) {
    writer.write(cv1EncoderFrames[i % cv1EncoderFrames.length]);
  }
  return writer.records;
}

/// [count] records of the custody writer.
List<Uint8List> custodyRecords(int count, {required double seconds, int offset = 0}) {
  final writer = Cv1CustodyWriter(seconds: seconds);
  for (var i = offset; writer.records.length < count; i++) {
    writer.write(cv1EncoderFrames[i % cv1EncoderFrames.length]);
  }
  return writer.records;
}

/// Where the size without its frame stands that ends an old block; 443 when a
/// block is filled exactly.
int leftoverAt(Uint8List record) {
  var at = 4;
  while (at < 443 && record[at] != 0 && at + 1 + record[at] <= 443) {
    at += 1 + record[at];
  }
  return at;
}

/// Whether the last of [old] leaves the proof the reader asks for: a byte of
/// the block before it, behind a size that block announced.
bool lastIsProvable(List<Uint8List> old) =>
    old.last.sublist(math.min(leftoverAt(old.last) + 1, 443)).any((byte) => byte != 0) &&
    leftoverAt(old[old.length - 2]) < 443;

/// Every complete frame stored in [records], in order. Both writers' blocks
/// parse with the old rule; a size without its frame holds no audio.
List<List<int>> storedFrames(Iterable<Uint8List> records) =>
    [for (final record in records) ...RingProtocol.parseAudioPayload(record.sublist(RingProtocol.timestampBytes))];
