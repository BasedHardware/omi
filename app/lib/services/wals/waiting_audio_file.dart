// The phone's lasting list of audio files that wait for a proven owner (wal_waiting_audio.dart asks it).
//
// One file name per line and nothing about an account. Only ever appended: it outlives the index and the settings,
// which an account deletion clears. Each write starts and ends with a line break, so one that was cut off cannot spoil
// another name.

import 'dart:convert';
import 'dart:io';

import 'package:path_provider/path_provider.dart';

abstract final class WaitingAudioFile {
  static const name = 'waiting_audio.txt';

  static Future<File> _file() async => File('${(await getApplicationDocumentsDirectory()).path}/$name');

  /// Empty when nothing has waited on this phone yet. Throws when the list is there and cannot be read.
  static Future<Iterable<String>> read() async {
    try {
      final text = utf8.decode(await (await _file()).readAsBytes(), allowMalformed: true);
      return text.split('\n').where((line) => line.isNotEmpty);
    } on PathNotFoundException {
      return const [];
    }
  }

  /// Throws when [names] are not on disk.
  static Future<void> append(Iterable<String> names) async {
    if (names.isEmpty) return;
    await (await _file()).writeAsString('\n${names.join('\n')}\n', mode: FileMode.append, flush: true);
  }
}
