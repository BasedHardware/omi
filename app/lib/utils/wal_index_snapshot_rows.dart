// Reads the application's large v1 snapshot one JSON object at a time so it can
// be packed without retaining a decoded history. Other envelopes use the general reader.
import 'dart:convert';
import 'dart:math';
import 'dart:typed_data';

final _header = RegExp(r'^\s*\{\s*"version"\s*:\s*1\s*,\s*"timestamp"\s*:\s*-?\d+\s*,\s*"wals"\s*:\s*\[');

Map<String, dynamic> decodeWalWorkerSnapshot(Uint8List bytes,
    {required bool sliceRows, required Object Function(Map<String, dynamic>) pack}) {
  if (sliceRows) {
    final match = _header.firstMatch(latin1.decode(bytes.sublist(0, min(512, bytes.length))));
    if (match != null) {
      // Validate the envelope with the same decoder as legacy snapshots. The
      // scanner finds object boundaries only. The JSON decoder validates every row.
      final envelope =
          jsonDecode('${utf8.decode(Uint8List.sublistView(bytes, 0, match.end))}]}') as Map<String, dynamic>;
      final rows = <Object?>[];
      var i = match.end;
      void whitespace() {
        while (i < bytes.length && (bytes[i] == 32 || bytes[i] == 9 || bytes[i] == 10 || bytes[i] == 13)) {
          i++;
        }
      }

      whitespace();
      while (i < bytes.length && bytes[i] == 0x7b) {
        final start = i++;
        var depth = 1;
        while (i < bytes.length && depth != 0) {
          final c = bytes[i++];
          if (c == 0x22) {
            while (i < bytes.length) {
              final ch = bytes[i++];
              if (ch == 0x22) break;
              if (ch == 0x5c) i++;
            }
          } else if (c == 0x7b) {
            depth++;
          } else if (c == 0x7d) {
            depth--;
          }
        }
        if (depth != 0) throw const FormatException('Unterminated WAL row');
        final row = jsonDecode(utf8.decode(Uint8List.sublistView(bytes, start, i))) as Map<String, dynamic>;
        rows.add(pack(row));
        whitespace();
        if (i == bytes.length || bytes[i] != 0x2c) break;
        i++;
        whitespace();
        if (i == bytes.length || bytes[i] != 0x7b) throw const FormatException('Expected a WAL row');
      }
      if (i < bytes.length && bytes[i++] == 0x5d) {
        whitespace();
        if (i < bytes.length && bytes[i++] == 0x7d) {
          whitespace();
          if (i == bytes.length) return envelope..['wals'] = rows;
        }
      }
    }
  }
  return jsonDecode(utf8.decode(bytes)) as Map<String, dynamic>;
}
