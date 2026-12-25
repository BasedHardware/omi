// Which copies on this phone hold the stretches of sound the server asks for. Pure, and run on a worker: it asks the
// file system about every candidate.
import 'dart:io';

import 'package:omi/backend/http/api/audio_resend.dart' show AudioResendWindow;

/// A copy on this phone: plain values, so it can cross to a worker.
typedef ResendFile = ({String walId, String path, int start, int seconds});

/// One stretch and the copies that touch it. [heldSeconds] is how much of it they cover.
typedef ResendStretch = ({AudioResendWindow window, List<ResendFile> files, int heldSeconds, int bytes});

/// Files start at whole seconds, and the server cuts sound on its own clock.
const _slack = 2;

/// Few reads of the history instead of one per stretch: neighbours share one, at most twelve hours long.
List<({int start, int end})> resendSpans(List<AudioResendWindow> windows) {
  final sorted = [...windows]..sort((a, b) => a.start.compareTo(b.start));
  final result = <({int start, int end})>[];
  for (final window in sorted) {
    final start = window.start.floor() - _slack, end = window.end.ceil() + _slack;
    final last = result.lastOrNull;
    if (last != null && start - last.end <= 3600 && end - last.start <= 12 * 3600) {
      result.last = (start: last.start, end: end > last.end ? end : last.end);
    } else {
      result.add((start: start, end: end));
    }
  }
  return result;
}

/// The stretches this phone has a tenth of or more, each with every copy that touches it: files are only sent whole.
List<ResendStretch> matchResend((List<AudioResendWindow>, List<ResendFile>) input) {
  final (windows, copies) = input;
  final sorted = [...copies]..sort((a, b) => a.start.compareTo(b.start));
  final longest = sorted.fold(0, (most, file) => file.seconds > most ? file.seconds : most);
  final sizes = <String, int>{};
  // omi-perf-allow: sync-file-io -- runs only inside compute(matchResend), never on the UI isolate
  int size(String path) => sizes[path] ??= switch (FileStat.statSync(path)) {
        FileStat(type: FileSystemEntityType.file, size: final bytes) => bytes,
        _ => 0,
      };
  final result = <ResendStretch>[];
  for (final window in windows) {
    final from = window.start.floor(), to = window.end.ceil();
    final files = <ResendFile>[];
    final names = <String>{};
    var bytes = 0, held = 0, covered = from;
    for (var i = _firstAt(sorted, from - _slack - longest); i < sorted.length; i++) {
      final file = sorted[i];
      final end = file.start + file.seconds;
      if (file.start >= to + _slack) break;
      // Gone from the disk, or a second row of the same file.
      if (end <= from - _slack || size(file.path) == 0 || !names.add(file.path)) continue;
      files.add(file);
      bytes += size(file.path);
      final first = file.start > covered ? file.start : covered, last = end < to ? end : to;
      if (last > first) {
        held += last - first;
        covered = last;
      }
    }
    // A second or two of a neighbour proves nothing and would cost the stretch one of its tries.
    if (held * 10 >= to - from) result.add((window: window, files: files, heldSeconds: held, bytes: bytes));
  }
  return result;
}

/// The first of [sorted] that starts at or after [start].
int _firstAt(List<ResendFile> sorted, int start) {
  var low = 0, high = sorted.length;
  while (low < high) {
    final middle = (low + high) >> 1;
    if (sorted[middle].start < start) {
      low = middle + 1;
    } else {
      high = middle;
    }
  }
  return low;
}
