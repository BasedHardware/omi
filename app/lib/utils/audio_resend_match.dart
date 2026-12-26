// Which copies on this phone hold the stretches of sound the server asks for. Pure, and run on a worker: it asks the
// file system about every candidate.
import 'dart:io';

import 'package:omi/backend/http/api/audio_resend.dart' show AudioResendWindow;

/// A copy on this phone: plain values, so it can cross to a worker.
typedef ResendFile = ({String walId, String path, int start, int seconds});

/// One stretch and the copies to send for it. [heldSeconds] is how much of it this phone has, [seconds] and [bytes] are
/// what the files hold together, and without [fits] the server would refuse them.
typedef ResendStretch = ({
  AudioResendWindow window,
  List<ResendFile> files,
  int heldSeconds,
  int seconds,
  int bytes,
  bool fits
});

/// The server's limits for one stretch, with some room: files, bytes with the form around them, and frames. A frame is
/// 10 ms or longer, so the seconds bound them. More is refused every time and costs the stretch a day, so it stays here.
const resendMaxFiles = 80;
const resendMaxBytes = 30 * 1000 * 1000;
const resendMaxSeconds = 1950;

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
/// Where that is too much for one upload, those that end where it starts, or start where it ends, stay behind.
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
    var held = 0, covered = from;
    for (var i = _firstAt(sorted, from - _slack - longest); i < sorted.length; i++) {
      final file = sorted[i];
      final end = file.start + file.seconds;
      if (file.start >= to + _slack) break;
      // Gone from the disk, or a second row of the same file.
      if (end <= from - _slack || size(file.path) == 0 || !names.add(file.path)) continue;
      files.add(file);
      final first = file.start > covered ? file.start : covered, last = end < to ? end : to;
      if (last > first) {
        held += last - first;
        covered = last;
      }
    }
    // A second or two of a neighbour proves nothing and would cost the stretch one of its tries.
    if (held * 10 < to - from) continue;
    ResendStretch stretch(List<ResendFile> files) {
      final seconds = files.fold(0, (sum, file) => sum + file.seconds);
      final bytes = files.fold(0, (sum, file) => sum + size(file.path));
      final fits = files.length <= resendMaxFiles && bytes <= resendMaxBytes && seconds <= resendMaxSeconds;
      return (window: window, files: files, heldSeconds: held, seconds: seconds, bytes: bytes, fits: fits);
    }

    final whole = stretch(files);
    result.add(whole.fits
        ? whole
        : stretch([
            for (final file in files)
              if (file.start < to && file.start + file.seconds > from) file
          ]));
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
