// Exercises the real snapshot reader with arbitrary nested JSON, escaped text,
// noncanonical layouts and damage beside otherwise valid rows.
import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/wal_index_snapshot_rows.dart';

void main() {
  Map<String, dynamic> read(String text) =>
      decodeWalWorkerSnapshot(utf8.encode(text), sliceRows: true, pack: (row) => row);

  test('sliced and legacy envelope layouts preserve every field', () {
    final rows = [
      {
        'path': '声😀\\\"}]',
        'text': '\r\n',
        'nested': [
          {'v': '[},]'},
          {}
        ]
      },
      {
        'map': {
          'inside': [
            true,
            null,
            {'empty': []}
          ]
        }
      },
    ];
    for (final doc in [
      {'version': 1, 'timestamp': 918, 'wals': rows},
      {'version': 1, 'timestamp': 918, 'wals': rows, 'future': true},
      {'wals': rows, 'version': 1},
      {'version': 1, 'timestamp': 918, 'wals': []},
    ]) {
      for (final encoded in [jsonEncode(doc), const JsonEncoder.withIndent('  ').convert(doc)]) {
        expect(read(encoded), doc);
      }
    }
  });

  test('malformed rows and envelopes never become a valid snapshot', () {
    for (final tail in ['[{},]}', '[{"x":}]}', '[{"x":"unterminated}]}', '[{} {}]}', '[{"x":[}}]}', '[]} extra']) {
      expect(() => read('{"version":1,"timestamp":0,"wals":$tail'), throwsFormatException);
    }
  });
}
