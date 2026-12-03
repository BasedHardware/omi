// The manifest commits the exact coordinates and unmodified packet bytes.
// Wire format shared with backend/utils/batch_pipeline/pendant_journal_wire.py.
import 'dart:convert';
import 'dart:typed_data';

import 'package:crypto/crypto.dart';

typedef JournalKey = ({String owner, String device, String epoch, int generation});

Uint8List _unhex(String text) =>
    Uint8List.fromList([for (var i = 0; i < text.length; i += 2) int.parse(text.substring(i, i + 2), radix: 16)]);

Uint8List _identity(JournalKey key) => (BytesBuilder()
      ..add(utf8.encode('omi.pendant.opus16k.mono.leaf\x00\x01'))
      ..add(_unhex(key.device))
      ..add(_unhex(key.epoch)))
    .takeBytes();

Uint8List _coordinates(int start, int count) => (ByteData(9)
      ..setUint64(0, start)
      ..setUint8(8, count))
    .buffer
    .asUint8List();

/// Only the released, single-frame, mono 20 ms Opus profile is enrolled.
bool isPendantPacket(List<int> packet) {
  if (packet.isEmpty || packet.length > 1275 || packet.first & 7 != 0) return false;
  final config = packet.first >> 3;
  if (config >= 16) return config % 4 == 3;
  if (config >= 12) return config.isOdd;
  return config % 4 == 1;
}

class JournalLeaf {
  final JournalKey key;
  final int start;
  final int count;
  final Uint8List body;
  late final String digest = sha256.convert(body).toString();
  JournalLeaf._(this.key, this.start, this.count, this.body);

  factory JournalLeaf.seal(JournalKey key, int start, List<Uint8List> frames) {
    if (frames.isEmpty || frames.length > 50 || start < 0 || start ~/ 3000 != (start + frames.length - 1) ~/ 3000) {
      throw const FormatException('Invalid leaf geometry');
    }
    final bytes = BytesBuilder()
      ..add(_identity(key))
      ..add(_coordinates(start, frames.length));
    for (final frame in frames) {
      if (!isPendantPacket(frame)) throw const FormatException('Invalid Opus frame');
      bytes.add((ByteData(4)
            ..setUint16(0, 320)
            ..setUint16(2, frame.length))
          .buffer
          .asUint8List());
      bytes.add(frame);
    }
    return JournalLeaf._(key, start, frames.length, bytes.takeBytes());
  }

  Map<String, dynamic> wire(bool put) =>
      {'start': start, 'count': count, 'sha256': digest, if (put) 'body': base64Encode(body)};
}

Map<String, dynamic> envelope(List<JournalLeaf> leaves, {bool put = false}) {
  final key = leaves.first.key;
  final manifest = BytesBuilder()
    ..add(utf8.encode('omi.pendant.manifest\x00\x01'))
    ..add(_identity(key));
  for (final leaf in leaves) {
    manifest.add(_coordinates(leaf.start, leaf.count));
    manifest.add(_unhex(leaf.digest));
  }
  return {
    'version': 1,
    'operation': put ? 'put' : 'offer',
    'device': key.device,
    'epoch': key.epoch,
    'generation': key.generation,
    'manifest': sha256.convert(manifest.takeBytes()).toString(),
    'leaves': [for (final leaf in leaves) leaf.wire(put)],
  };
}

/// Validate the complete ordered response before applying even its first leaf.
List<String> receiptStates(List<JournalLeaf> leaves, Map request, dynamic reply) {
  if (reply is! Map ||
      reply['version'] is! int ||
      reply['generation'] is! int ||
      ['version', 'device', 'epoch', 'generation', 'manifest'].any((k) => reply[k] != request[k])) {
    throw const FormatException('Unbound receipt');
  }
  final rows = reply['leaves'];
  if (rows is! List || rows.length != leaves.length) throw const FormatException('Incomplete receipt');
  final states = <String>[];
  for (var i = 0; i < leaves.length; i++) {
    final row = rows[i];
    final leaf = leaves[i];
    if (row is! Map ||
        row['start'] is! int ||
        row['count'] is! int ||
        row['start'] != leaf.start ||
        row['count'] != leaf.count ||
        row['sha256'] != leaf.digest ||
        !{'stored', 'missing'}.contains(row['state'])) {
      throw const FormatException('Mismatched extent');
    }
    states.add(row['state'] as String);
  }
  return states;
}
