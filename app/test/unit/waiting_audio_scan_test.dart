import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/waiting_audio_scan.dart';

void main() {
  String row(String name, {Object? mark = true, Map<String, Object?> more = const {}}) => jsonEncode({
        'timer_start': 1,
        if (mark != 'absent') 'recovered_orphan': mark,
        'on_device_conversation': {
          'text': 'He said "}]{[" and \\ then "file_path":"no.bin"',
          'parts': [1, {}]
        },
        'file_path': name,
        'seconds': 1,
        ...more,
      });
  String index(List<String> rows) => '{"version":1,"wals":[${rows.join(',')}]}';
  List<String?> waiting(String text) => waitingFilesInText(latin1.decode(utf8.encode(text))).toList();

  test('reads the mark, the proof and the name', () {
    expect(
        waiting(index([
          row('/old/Documents/a.bin'),
          row('b.bin', mark: 'absent'),
          row('c.bin', mark: false),
          row('d.bin', mark: null),
          row('e.bin', more: {'owner_proven': true}),
          row('f.bin', more: {'owner_proven': 'true'}),
          row('g.bin', mark: 'true'),
          row('h.bin', mark: 1),
          row('é.bin'),
        ])),
        ['a.bin', 'f.bin', 'g.bin', 'h.bin', 'é.bin']);
    expect(waiting(index([row('a.bin'), row('b.bin')]).replaceAll(':', ' : ').replaceAll(',', ' ,\n')),
        ['a.bin', 'b.bin']);
    expect(
        waiting('{"wals":[{"file_path":"a.bin","owner_proven":true,"recovered_orphan" : false},'
            '{"file_path":"b.bin","recovered_orphan":true},{"file_path":"c.bin"}]}'),
        ['b.bin']);
  });

  test('a text that only talks about the mark is none', () {
    expect(
        waiting(index([
          jsonEncode({'timer_start': 1, 'title': '"recovered_orphan":true', 'file_path': 'a.bin'})
        ])),
        isEmpty);
  });

  test('damage around a row costs neither its own name nor a neighbour its freedom', () {
    final a = row('a.bin'), b = row('b.bin', mark: 'absent'), c = row('c.bin');
    final whole = index([b, a, b, c, b]);
    for (var cut = 0; cut <= whole.length; cut++) {
      // Cut off here.
      final names = waiting(whole.substring(0, cut));
      expect(names, isNot(contains('b.bin')), reason: '$cut');
      if (cut > whole.indexOf('a.bin"') + 5) expect(names.first, 'a.bin', reason: '$cut');
    }
    final mark = whole.indexOf('"recovered_orphan"'), end = whole.indexOf('"seconds"', mark);
    for (var at = 0; at < whole.length; at++) {
      for (final wrong in ['', '\u0000', '"', '{', '}', r'\']) {
        final names = waiting(whole.replaceRange(at, at + 1, wrong));
        expect(names, isNot(contains('b.bin')), reason: '$at "$wrong"');
        if (at < mark || at > end) expect(names, contains('a.bin'), reason: '$at "$wrong"');
      }
    }
  });

  test('a row whose name is destroyed names nothing', () {
    expect(
        waiting(index([row('a.bin').replaceFirst('"file_path"', '"file_pat'), row('b.bin', mark: 'absent')])), [null]);
    expect(waiting('{"timer_start":1,"recovered_orphan":true,"file_path":null}'), [null]);
  });

  test('ten thousand rows take no longer when none of them ends', () {
    final broken = index([for (var i = 0; i < 10000; i++) row('$i.bin').replaceAll('}', '')]);
    final watch = Stopwatch()..start();
    expect(waiting(broken).length, 10000);
    expect(watch.elapsed, lessThan(const Duration(seconds: 5)));
  });
}
