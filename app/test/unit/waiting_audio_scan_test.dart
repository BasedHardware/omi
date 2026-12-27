import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/waiting_audio_scan.dart';

void main() {
  const start = 1766000000;
  String file(int i) => 'audio_pendant_opus_fs320_16000_1_fs320_${start + i}.bin';
  String row(int i, {Object? mark = 'absent', Map<String, Object?> more = const {}}) => jsonEncode({
        'timer_start': start + i,
        'codec': 'opus_fs320',
        'hold_for_user': false,
        if (mark != 'absent') 'recovered_orphan': mark,
        'on_device_conversation': {
          'text': 'He said "}]{[" and \\ then "file_path":"no.bin"',
          'parts': [1, {}]
        },
        'file_path': file(i),
        'seconds': 1,
        ...more,
      });
  String index(List<String> rows) => '{"version":1,"timestamp":1766000000000,"wals":[${rows.join(',')}]}';

  Set<int> waiting(void Function(WaitingAudioScan scan) search, {bool restored = true}) {
    final scan = WaitingAudioScan([for (var i = 0; i < 10; i++) file(i)], restored: restored);
    search(scan);
    return {for (final name in scan.waiting) int.parse(name.split('_').last.split('.').first) - start};
  }

  Set<int> copy(String text, {bool restored = true, bool unfinished = false, String? current, DateTime? writtenAt}) =>
      waiting((scan) => scan.copy(text, unfinished: unfinished, current: current, writtenAt: writtenAt),
          restored: restored);

  test('reads the mark, the proof and the name', () {
    expect(
        copy(index([
          row(0, mark: true, more: {'file_path': '/old/Documents/${file(0)}'}),
          row(1),
          row(2, mark: false),
          row(3, mark: null),
          row(4, mark: true, more: {'owner_proven': true}),
          row(5, mark: true, more: {'owner_proven': 'true'}),
          row(6, mark: 'true'),
          row(7, mark: 1),
          row(8, more: {'title': '"recovered_orphan":true'}),
        ])),
        {0, 5, 6, 7});
    expect(copy(index([row(0, mark: true), row(1)]).replaceAll('":', '" : ').replaceAll('},{', '} ,\n{')), {0});
    expect(copy('{"wals":[]}'), isEmpty);
    expect(copy(''), isEmpty);
  });

  test('a cut at every byte of a marked row, in every kind of copy', () {
    final before = row(1), marked = row(0, mark: true), text = index([before, marked, row(2)]);
    final from = text.indexOf(marked);
    for (var cut = from + 1; cut <= from + marked.length; cut++) {
      final names = copy(text.substring(0, cut));
      expect(names, contains(0), reason: '$cut');
      expect(names, isNot(contains(1)), reason: 'whole in this copy, $cut');
      // Once the row tells what it is about, no other recording waits.
      if (cut > from + '{"timer_start":$start'.length) expect(names, {0}, reason: '$cut');
      expect(copy(text.substring(0, cut), current: text), isEmpty, reason: 'the index itself says it all');
      final payload = marked.substring(0, cut - from);
      expect(waiting((scan) => scan.stored(file(0), start, payload)), {0}, reason: 'SQLite $cut');
      expect(waiting((scan) => scan.stored(null, start, payload)), {0}, reason: 'SQLite without a name $cut');
    }
    // Nothing of a row, nothing to go by.
    for (var cut = 0; cut <= from; cut++) {
      if (cut > text.indexOf(before) && cut < text.indexOf(before) + before.length) continue;
      expect(copy(text.substring(0, cut)), isEmpty, reason: '$cut');
    }
  });

  test('damage at every byte of a marked row, and what stays free', () {
    final marked = row(0, mark: true), text = index([row(1), marked, row(2)]);
    final from = text.indexOf(marked), readable = text.indexOf('"on_device_conversation"', from);
    for (final wrong in ['', '\u0000', '"', '{', '}', '[', r'\', ':', ',', 'x', '7']) {
      for (var at = from; at < from + marked.length; at++) {
        final broken = text.replaceRange(at, at + 1, wrong), names = copy(broken);
        expect(names, contains(0), reason: '$at "$wrong"');
        if (at < readable && !_reads(broken)) expect(names, isNot(contains(3)), reason: '$at "$wrong"');
        final payload = marked.replaceRange(at - from, at - from + 1, wrong);
        expect(waiting((scan) => scan.stored(file(0), start, payload)), contains(0), reason: 'SQLite $at "$wrong"');
      }
    }
  });

  test('a damaged name leads to no other recording of that phone, and a whole one to no neighbour', () {
    const neighbour = 'audio_other_opus_fs320_16000_1_fs320_$start.bin';
    Set<String> scanned(String text) =>
        (WaitingAudioScan([file(0), file(1), neighbour], restored: true)..copy(text)).waiting;
    expect(scanned(index([row(0, mark: true)])), {file(0)});
    // Which of the two it was, nobody can say.
    expect(
        scanned(index([
          row(0, mark: true, more: {'file_path': 'audio_pendanx_$start.bin'})
        ])),
        {file(0), neighbour});
    expect(
        scanned(index([
          row(0, mark: true, more: {'file_path': file(1)})
        ])),
        {file(0), file(1), neighbour});
    expect(
        scanned(index([
          row(0, mark: true, more: {'timer_start': 1})
        ])),
        {file(0), neighbour});
  });

  test('a row that tells nothing makes the recordings wait that its copy does not list and that are older', () {
    final text = '{"wals":[${row(1)},${row(2)},{"tim';
    expect(copy(text), {0, 3, 4, 5, 6, 7, 8, 9});
    expect(copy(text, writtenAt: DateTime.fromMillisecondsSinceEpoch((start + 4) * 1000)), {0, 3, 4});
    expect(copy('{"wals":[${row(1)}${'\u0000' * 40}'), {for (var i = 0; i < 10; i++) i});
    final scan = WaitingAudioScan(['audio_omibatch_opus_16000_1_fs160_$start.bin', 'audio_note.bin'], restored: true)
      ..copy(text);
    expect(scan.waiting, isEmpty, reason: 'no restore ever took these');
  });

  test('on a phone that never restored only a readable mark counts', () {
    for (final (text, names) in [
      ('{"wals":[${row(1)},{"tim', <int>{}),
      ('{"wals":[${row(1)},${row(0).substring(0, 60)}', <int>{}),
      ('{"wals":[${row(1)},${row(0, mark: true).replaceFirst('"codec"', 'codec')}]}', {0}),
    ]) {
      expect(copy(text, restored: false), names);
      expect(copy(text, unfinished: true), names, reason: 'a write that never ended restored nothing');
    }
  });

  test('the row changes beside the index', () {
    List<int> frame(int seq, List<String> rows) =>
        walJournalFrame(walJournalRecordBody(seq, {for (final (i, row) in rows.indexed) i: row}, const []));
    final bytes = [
      ...walJournalFrame(walJournalHeaderBody('1:2:3', null)),
      ...frame(1, [row(0, mark: true), row(1)]),
      ...frame(2, [row(2), row(3, mark: true)]),
    ];
    Set<int> journal(List<int> bytes, {Set<String> listed = const {}}) =>
        waiting((scan) => scan.journal(Uint8List.fromList(bytes), listed: listed));
    expect(journal(bytes), {0, 3});
    // Its last change was still being written.
    for (var cut = 1; cut < frame(2, [row(2), row(3, mark: true)]).length; cut++) {
      final names = journal(bytes.sublist(0, bytes.length - cut));
      expect(names, contains(0), reason: '$cut');
      expect(names.difference({0, 3}), isEmpty, reason: '$cut');
    }
    // Damaged in the middle: the changes behind it were made.
    final broken = [...bytes]..[bytes.length - frame(2, [row(2), row(3, mark: true)]).length - 40] = 0;
    expect(journal(broken, listed: {file(1), file(2)}), {0, 3, 4, 5, 6, 7, 8, 9},
        reason: 'which recordings the damaged part was about is unknown');
    expect(
        journal(broken, listed: {
          for (final i in [1, 2, 4, 5, 6, 7, 8, 9]) file(i)
        }),
        {0, 3},
        reason: 'the index lists the others');
  });

  test('ten thousand rows take no longer when none of them ends', () {
    final broken = index([for (var i = 0; i < 10000; i++) row(i, mark: true).replaceAll('}', '')]);
    final watch = Stopwatch()..start();
    expect(copy(broken).length, 10);
    expect(watch.elapsed, lessThan(const Duration(seconds: 5)));
  });
}

bool _reads(String text) {
  try {
    jsonDecode(text);
    return true;
  } on FormatException {
    return false;
  }
}
