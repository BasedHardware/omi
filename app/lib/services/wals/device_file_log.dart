import 'dart:convert';
import 'dart:io';
import 'dart:math' as math;

import 'package:crypto/crypto.dart';
import 'package:flutter/foundation.dart' show visibleForTesting;

import 'package:omi/services/wals/wal_frame_encoder.dart';
import 'package:omi/utils/logger.dart';

/// What one account did with a recording that is still on a pendant: the parts it saved and the
/// reads that failed. However often the recording is read, a part is saved once, and one that keeps
/// failing is left alone. It lies beside the checkpoint of the recording, one entry in each line.
class DeviceFileLog {
  DeviceFileLog._(this._file, this._entries);

  final File _file;

  /// `[first frame, frames, digest]` of a saved part, `[size, frames reached, seconds]` of a failed read.
  final List<Object?> _entries;

  static const _tries = 3;
  static const _rest = Duration(days: 1);

  @visibleForTesting
  static DateTime Function() now = DateTime.now;

  static File _beside(File checkpoint) => File('${checkpoint.path}.log');

  static Future<DeviceFileLog> open(File checkpoint) async {
    final file = _beside(checkpoint), entries = <Object?>[];
    for (final line in await file.exists() ? await file.readAsLines() : const <String>[]) {
      try {
        entries.add(jsonDecode(line));
      } on FormatException {
        // Cut short when the app died: that part is saved again.
      }
    }
    return DeviceFileLog._(file, entries);
  }

  static Future<void> remove(File checkpoint) async {
    final file = _beside(checkpoint);
    if (await file.exists()) await file.delete();
  }

  bool get isEmpty => _entries.isEmpty;

  static String digestOf(Iterable<List<int>> frames) => sha256.convert(encodeWalFrames(frames)).toString();

  /// How many frames from [first] on are saved already. [read] gives the next frames of this read.
  int known(int first, int available, Iterable<List<int>> Function(int count) read) {
    for (final entry in _entries) {
      if (entry case [int start, int count, String digest]
          when start == first && count > 0 && count <= available && digestOf(read(count)) == digest) {
        return count;
      }
    }
    return 0;
  }

  /// Only for audio that is durable on the phone.
  Future<void> saved(int first, int count, String digest) => _add([first, count, digest]);

  Future<void> failed(int size) => _add([size, _reached, now().millisecondsSinceEpoch ~/ 1000]);

  int get _reached => [
        0,
        for (final entry in _entries)
          if (entry case [int start, int count, String _]) start + count
      ].reduce(math.max);

  /// Whether the app may read the recording by itself: three times, then once a day, until its size
  /// changes or a read gets further than all before it.
  bool mayRead(int size) {
    final reached = _reached;
    final failures = [
      for (final entry in _entries)
        if (entry case [int failedSize, int failedAt, int seconds] when failedSize == size && failedAt == reached)
          seconds
    ];
    if (failures.length < _tries) return true;
    final since = now().millisecondsSinceEpoch ~/ 1000 - failures.last;
    return since < 0 || since >= _rest.inSeconds;
  }

  Future<void> _add(List<Object> entry) async {
    _entries.add(entry);
    try {
      await _file.parent.create(recursive: true);
      await _file.writeAsString('\n${jsonEncode(entry)}', mode: FileMode.append, flush: true);
    } on FileSystemException catch (e) {
      Logger.debug('DeviceFileLog: could not note $entry: $e'); // At worst that part is saved twice.
    }
  }
}
