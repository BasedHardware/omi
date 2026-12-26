// The files of recovered rows without a proven owner (Wal.ownerUnproven), read from the stored text of the index.
//
// The index readers skip, repair or drop a row they cannot decode. Its mark and its file name can still be there, so
// this looks for the mark itself, in every copy of the index the phone has, before any reader runs. It never needs a
// whole file or a whole row to be readable.

import 'dart:convert';
import 'dart:io';

import 'package:omi/utils/wal_index_journal.dart';
import 'package:omi/utils/wal_index_row.dart';

const _mark = '"recovered_orphan"';
final _marked = RegExp(r'\s*:(?!\s*(?:false|null)\b)');
final _filePath = RegExp(r'"file_path"\s*:\s*("(?:[^"\\]|\\.)*")');

/// One entry per row in [text] that waits: its file name, or null when the row names none that can be read.
/// [text] holds one byte per character (latin1), so damaged bytes never stop the search.
Iterable<String?> waitingFilesInText(String text) sync* {
  var from = 0;
  for (var at = text.indexOf(_mark); at >= 0;) {
    final after = at + _mark.length, next = text.indexOf(_mark, after);
    if (_marked.matchAsPrefix(text, after) != null) {
      final start = _rowStart(text, at, from), end = _rowEnd(text, after, next < 0 ? text.length : next);
      Object? row;
      if (start != null && end != null) row = _decode(text.substring(start, end));
      if (row is Map) {
        if (row['owner_proven'] != true) yield _name(row['file_path']);
      } else {
        // A damaged row: the name behind the mark, where every version writes it, or else the one before it.
        final other = text.indexOf('{"timer_start"', after);
        final limit = [end, if (other >= 0) other, if (next >= 0) next].whereType<int>().fold(text.length, _min);
        final path = _filePath.firstMatch(text.substring(after, limit)) ??
            _filePath.allMatches(text.substring(start ?? from, at)).lastOrNull;
        yield path == null ? null : _name(_decode(path[1]!));
      }
    }
    from = after;
    at = next;
  }
}

int _min(int a, int b) => a < b ? a : b;

String? _name(Object? path) => path is String && path.isNotEmpty ? path.split('/').last : null;

Object? _decode(String latin) {
  try {
    return jsonDecode(utf8.decode(latin1.encode(latin), allowMalformed: true));
  } on FormatException {
    return null;
  }
}

/// Where the object around [at] begins, read backwards from a place outside any string. Null when not after [limit].
int? _rowStart(String text, int at, int limit) {
  var depth = 0;
  for (var i = at - 1; i >= limit; i--) {
    switch (text[i]) {
      case '"':
        do {
          i = i > limit ? text.lastIndexOf('"', i - 1) : -1;
        } while (i >= limit && _escaped(text, i));
      case '}' || ']':
        depth++;
      case '{' || '[':
        if (depth-- == 0) return i;
    }
  }
  return null;
}

/// Behind the end of the object around [at]. Null when not before [limit].
int? _rowEnd(String text, int at, int limit) {
  var depth = 0;
  for (var i = at; i < limit; i++) {
    switch (text[i]) {
      case '"':
        do {
          i = text.indexOf('"', i + 1);
          if (i < 0) return null;
        } while (_escaped(text, i));
      case '{' || '[':
        depth++;
      case '}' || ']':
        if (depth-- == 0) return i + 1;
    }
  }
  return null;
}

bool _escaped(String text, int quote) {
  var slashes = 0;
  while (quote > slashes && text[quote - slashes - 1] == r'\') {
    slashes++;
  }
  return slashes.isOdd;
}

/// The names in every copy of the index in [documents]: wal_index.sqlite, which [inStore] reads, and the JSON files,
/// current, backup, journal, set aside as damaged or left half written. Throws when one is there and cannot be read.
/// Synchronous: only the SQLite worker calls it.
List<String> waitingFilesInIndexes(String documents, Iterable<String> Function(String path) inStore) {
  final names = <String>{};
  // omi-perf-allow: sync-file-io -- runs on the wal_sqlite worker isolate.
  for (final entry in Directory(documents).listSync(followLinks: false)) {
    if (entry is Directory) continue;
    final name = entry.path.split('/').last;
    if (name == 'wal_index.sqlite') names.addAll(inStore(entry.path));
    if (!_holdsIndexRows(name)) continue;
    try {
      // omi-perf-allow: sync-file-io -- runs on the wal_sqlite worker isolate.
      final text = latin1.decode(File(entry.path).readAsBytesSync());
      names.addAll(waitingFilesInText(text).nonNulls);
    } on PathNotFoundException {
      continue;
    }
  }
  return names.toList();
}

bool _holdsIndexRows(String name) => const ['wals.json', 'wals_backup.json', walIndexJournalName]
    .any((index) => name == index || name == '$index.tmp' || name.startsWith(walIndexQuarantinePrefix(index)));
