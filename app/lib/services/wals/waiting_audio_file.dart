// The phone's lasting marks for audio files that wait for a proven owner (wal_waiting_audio.dart asks them).
//
// Documents/waiting_audio holds one empty file per recording, with the recording's own name and nothing about an
// account. That a mark is there is all it says, so no write can leave half of one. Both indexes can lose a row; a mark
// stays, also when an account deletion clears the index and the settings. Nothing here removes one: that needs an
// explicit release after the owner is proven, which does not exist yet.

import 'dart:io';

import 'package:flutter/foundation.dart' show listEquals;
import 'package:path_provider/path_provider.dart';

import 'package:omi/services/wals/live_wal_receipt.dart';
import 'package:omi/services/wals/wal_sqlite_store.dart' show walStoredFileKey;
import 'package:omi/utils/logger.dart';

abstract final class WaitingAudioFile {
  static const directoryName = 'waiting_audio';

  /// Written before the first restore ever on a phone, by every version that restores, and changed by each pass.
  static const restoreBudgetName = 'orphan_audio_recovery_budget.json';

  /// Holds the restore budget as it was when the indexes were last searched for restored rows without a mark.
  static const _searchedName = '.searched';

  static Future<Directory> _directory() async =>
      Directory('${(await getApplicationDocumentsDirectory()).path}/$directoryName');

  /// Whether the recording at [audioPath] waits, asked of the disk. Every upload, erasure, playback and export asks this
  /// last. Only a missing mark is a no: any other answer of the file system keeps the recording on the phone.
  static bool waits(String audioPath) {
    final name = audioPath.lastIndexOf('/') + 1;
    final mark = '${audioPath.substring(0, name)}$directoryName/${walStoredFileKey(audioPath.substring(name))}';
    try {
      // omi-perf-allow: sync-file-io -- one open right before a file is sent or erased, with no await in between.
      File(mark).openSync().closeSync();
      return true;
    } on PathNotFoundException {
      return false;
    } on FileSystemException {
      return true;
    }
  }

  /// All marks. Throws when they are there and cannot be read.
  static Future<Set<String>> read() async {
    try {
      final names =
          await (await _directory()).list(followLinks: false).map((entry) => entry.path.split('/').last).toSet();
      return names..remove(_searchedName);
    } on PathNotFoundException {
      return {};
    }
  }

  /// Throws when a mark for one of [names] is not on disk to stay.
  static Future<void> append(Iterable<String> names) async {
    if (names.isEmpty) return;
    final directory = await _directory();
    await directory.create();
    for (final name in names) {
      await File('${directory.path}/${walStoredFileKey(name)}').create();
    }
    await LiveWalReceipt.syncAudioParentDirectory(File('${directory.path}/$_searchedName'));
    await LiveWalReceipt.syncAudioParentDirectory(File(directory.path));
  }

  /// The restore budget when a version without marks can have restored since the last [setSearched], else null.
  static Future<List<int>?> unsearched() async {
    final directory = await _directory();
    final budget = await _bytes(File('${directory.parent.path}/$restoreBudgetName')) ?? const <int>[];
    return listEquals(await _bytes(File('${directory.path}/$_searchedName')), budget) ? null : budget;
  }

  /// Only saves the next start a search, so a full disk may refuse it.
  static Future<void> setSearched(List<int> budget) async {
    final directory = await _directory();
    try {
      await directory.create();
      await File('${directory.path}/$_searchedName').writeAsBytes(budget, flush: true);
    } on FileSystemException catch (error) {
      Logger.debug('Search for restored rows not noted: ${error.osError?.errorCode}');
    }
  }

  static Future<List<int>?> _bytes(File file) async {
    try {
      return await file.readAsBytes();
    } on PathNotFoundException {
      return null;
    }
  }
}
