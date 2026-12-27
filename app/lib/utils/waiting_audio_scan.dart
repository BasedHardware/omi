// Finds the audio files of recovered rows without a proven owner (Wal.ownerUnproven) in the stored text of the index.
//
// Earlier versions restored without leaving a mark (waiting_audio_file.dart). The marks for their rows are made once,
// from what every copy of the index still says, before anything reads, repairs or rewrites one. The index readers skip
// or drop a row they cannot decode; here such a row is one without a proven owner.

import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:omi/services/wals/waiting_audio_file.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart';
import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_row.dart';

final _rowStart = RegExp(r'\{"(?:timer_start|file_path)"');
// The key that says a row was restored, also with one wrong or missing letter.
const _key = 'recovered_orphan';
final _markKey = '"(?:${[for (var i = 0; i < _key.length; i++) _key.replaceRange(i, i + 1, '.?')].join('|')})"';
final _marked = RegExp(_markKey), _mark = RegExp('$_markKey' r'\s*:\s*(?!(?:false|null)\b)');
final _filePath = RegExp(r'"file_path"\s*:\s*("(?:[^"\\]|\\.)*")');
final _time = RegExp(r'\d{10,}');
// What tells which recording a damaged row is about: its start time, or an audio file name with one.
final _subject = RegExp(r'"timer_start"\s*:\s*\d{10}|_\d{10}');
// Native recordings never go through the restore.
final _native = RegExp('^audio_omi(?:mobile)?(?:batch|locked)');

final _head = RegExp(r'^\s*(?:\{(?:"\w+"\s*:\s*\d+\s*,\s*)*"wals"\s*:\s*)?\[');
final _headOnly = RegExp(r'^\s*(?:\{[\w":,\s]*\}?)?$');
final _between = RegExp(r'^\s*,\s*$');
final _tail = RegExp(r'^\s*(?:,\s*|\].*)?$', dotAll: true);

/// Collects the [waiting] among the audio [files] in Documents. Unless this phone has [restored] recordings, a damaged
/// row is no sign of one: then only a mark that can still be read counts.
class WaitingAudioScan {
  WaitingAudioScan(Iterable<String> files, {required this.restored}) {
    for (final file in files) {
      _files[walStoredFileKey(file)] = file;
      for (final time in _timesIn(file)) {
        (_byTime[time] ??= {}).add(file);
      }
    }
  }

  final bool restored;
  final _files = <String, String>{}, _byTime = <String, Set<String>>{};
  final waiting = <String>{};

  static Iterable<String> _timesIn(String text) => _time.allMatches(text).map((time) => time[0]!.substring(0, 10));

  /// One copy of the JSON index. Returns the files it lists in whole rows, not marked. [current]: the index itself; a
  /// copy of it that was cut off says nothing more. [unfinished]: a write that never ended, so nothing in it was ever
  /// restored. A damaged row without a readable mark takes no file in [listed] along.
  Set<String> copy(String text,
      {String? current, bool unfinished = false, Set<String> listed = const {}, DateTime? writtenAt}) {
    final whole = {...listed};
    if (_headOnly.hasMatch(text) || (current != null && text.length < current.length && current.startsWith(text))) {
      return whole;
    }
    var at = _head.firstMatch(text)?.end ?? 0, row = at, unnamed = false;
    void damaged(String part) {
      final marked = _marked.hasMatch(part);
      if ((unfinished || !restored) && !marked) return;
      if (_subject.hasMatch(part)) {
        waiting.addAll(_aboutTimesIn(part).difference(marked ? const {} : listed));
      } else {
        unnamed = true;
      }
    }

    while (true) {
      final next = text.indexOf(_rowStart, at), gap = text.substring(at, next < 0 ? text.length : next);
      if (!(next < 0 ? _tail : (at == row ? RegExp(r'^\s*$') : _between)).hasMatch(gap)) {
        // Behind a whole row this can be the rest of it, or another row whose start is damaged.
        final rest = at > row && !gap.startsWith(RegExp(r'\s*,\s*\{'));
        if (rest) damaged(text.substring(row, at + gap.length));
        if (!rest || !gap.contains('":')) damaged(gap);
      }
      if (next < 0) break;
      var following = text.indexOf(_rowStart, next + 1);
      if (following < 0) following = text.length;
      final end = _rowEnd(text, next + 1, following);
      row = next;
      if (end != null && _row(text.substring(next, end), whole)) {
        at = end;
      } else {
        row = at = following;
        damaged(text.substring(next, at));
      }
    }
    if (unnamed) _allBut(whole, writtenAt);
    return whole;
  }

  /// The row changes beside the JSON index, which lists [listed]. A frame that holds has a checksum: its rows are whole.
  void journal(Uint8List bytes, {Set<String> listed = const {}, DateTime? writtenAt}) {
    final scan = scanWalJournal(bytes), whole = {...listed};
    for (final record in scan.records) {
      for (final row in record.changed.values) {
        _row(jsonEncode(row), whole);
      }
    }
    if (!scan.torn) return;
    final rest = Uint8List.sublistView(bytes, scan.validLength);
    copy(utf8.decode(rest, allowMalformed: true),
        unfinished: rest.length < 8 || ByteData.sublistView(rest).getUint32(0) + 8 >= rest.length,
        listed: whole,
        writtenAt: writtenAt);
  }

  /// One stored row of the SQLite index.
  void stored(String? filePath, int timerStart, String payload) {
    final columns = '"timer_start":$timerStart,"file_path":${jsonEncode(filePath ?? '')}';
    if (_row(payload, {}, columns) || !restored && !_marked.hasMatch(payload)) return;
    waiting.addAll(_aboutTimesIn('$columns $payload'));
  }

  /// False when [text] is no whole row.
  bool _row(String text, Set<String> listed, [String columns = '']) {
    final Object? row;
    try {
      row = jsonDecode(text);
      decodeWalIndexRow(row);
    } catch (_) {
      return false;
    }
    final paths = [
      for (final path in _filePath.allMatches('$text $columns')) '${jsonDecode(path[1]!)}'.split('/').last,
    ];
    final files = [
      for (final name in paths)
        if (_files[walStoredFileKey(name)] case final file?) file,
    ];
    final fields = row as Map;
    if (!_mark.hasMatch(text) || fields['owner_proven'] == true) {
      listed.addAll(files);
      return true;
    }
    waiting.addAll(files);
    // A damaged name leads nowhere or to another recording. The start times then still tell which one it was.
    final start = '${fields['timer_start']}';
    if (files.length < paths.length || !files.every((file) => _timesIn(file).contains(start))) {
      waiting.addAll(_aboutTimesIn([start, columns, ...paths].join(' ')));
    }
    return paths.isNotEmpty;
  }

  Set<String> _aboutTimesIn(String text) => {for (final time in _timesIn(text)) ...?_byTime[time]};

  /// A row that no longer tells what it is about can be about every recording that is older than its copy and that the
  /// copy does not list in a [whole] row.
  void _allBut(Set<String> whole, DateTime? writtenAt) {
    final until = (writtenAt ?? DateTime.now()).millisecondsSinceEpoch ~/ 1000;
    for (final file in _files.values) {
      final time = _timesIn(file).lastOrNull;
      if (time == null || int.parse(time) > until || _native.hasMatch(file) || whole.contains(file)) continue;
      waiting.add(file);
    }
  }
}

/// Behind the end of the object around [at], a place outside any string. Null when it has none before [limit].
int? _rowEnd(String text, int at, int limit) {
  var depth = 0;
  for (var i = at; i < limit; i++) {
    switch (text[i]) {
      case '"':
        for (i++; i < limit && text[i] != '"'; i++) {
          if (text[i] == r'\') i++;
        }
      case '{' || '[':
        depth++;
      case '}' || ']':
        if (depth-- == 0) return i + 1;
    }
  }
  return null;
}

/// The files that wait according to every copy of the index in [documents]: wal_index.sqlite, read by [stored], and the
/// JSON files, current, backup, journal, set aside as damaged or left half written. Throws when one is there and cannot
/// be read. Synchronous: only the SQLite worker calls it.
List<String> waitingFilesInIndexes(String documents, void Function(String path, WaitingAudioScan scan) stored) {
  const index = 'wals.json', copies = [index, 'wals_backup.json', walIndexJournalName];
  // omi-perf-allow: sync-file-io -- runs on the wal_sqlite worker isolate.
  final entries = Directory(documents).listSync(followLinks: false).where((entry) => entry is! Directory);
  final names = {for (final entry in entries) entry.path.split('/').last};
  final scan = WaitingAudioScan(names.where((name) => name.startsWith('audio_')),
      restored: names.contains(WaitingAudioFile.restoreBudgetName));
  if (names.contains(WalSqliteStore.fileName)) stored('$documents/${WalSqliteStore.fileName}', scan);
  String? current;
  var listed = const <String>{};
  for (final name in [if (names.remove(index)) index, ...names]) {
    final copyOf = copies
        .where((copy) => name == copy || name == '$copy.tmp' || name.startsWith(walIndexQuarantinePrefix(copy)))
        .firstOrNull;
    if (copyOf == null) continue;
    final file = File('$documents/$name');
    try {
      // omi-perf-allow: sync-file-io -- runs on the wal_sqlite worker isolate.
      final bytes = file.readAsBytesSync(), writtenAt = file.lastModifiedSync();
      if (copyOf == walIndexJournalName) {
        scan.journal(bytes, listed: listed, writtenAt: writtenAt);
        continue;
      }
      final text = utf8.decode(bytes, allowMalformed: true);
      final whole = scan.copy(text, current: current, unfinished: name.endsWith('.tmp'), writtenAt: writtenAt);
      if (name == index) (current, listed) = (text, whole);
    } on PathNotFoundException {
      continue;
    }
  }
  return scan.waiting.toList();
}
