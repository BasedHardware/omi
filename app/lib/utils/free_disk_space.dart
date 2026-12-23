// Free disk space for capture, storage and export, so they share one answer instead of each asking iOS.
// A kept answer must never hide low space: near or below the cleanup floor, every call asks the volume again.
import 'dart:io';

import 'package:disk_space_2/disk_space_2.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/services.dart' show MethodChannel, MissingPluginException;

/// One volume query, never cached. On iOS the app's own channel reads the volume off the platform thread;
/// the disk_space_2 plugin reads it on that thread, so it serves Android and older iOS hosts only.
@visibleForTesting
Future<int?> freeDiskBytesForPath(String path, {required bool isIOS}) async {
  if (isIOS) {
    try {
      return await const MethodChannel('com.omi/disk_space')
          .invokeMethod<int>('getFreeDiskSpaceForPath', {'path': path});
    } on MissingPluginException {
      // Older iOS hosts only have the disk_space_2 plugin.
    }
  }
  final mb = await DiskSpace.getFreeDiskSpaceForPath(path);
  return mb == null || !mb.isFinite ? null : (mb * 1024 * 1024).round();
}

/// How background and storage code asks how much space the phone has left.
///
/// iOS answers by asking the CacheDelete daemon what it could purge. Three capture paths each asked every
/// ten seconds or so, all night, on phones with hundreds of gigabytes free. An answer is reused only for as
/// long as the space above [floor] would last at [_fillBytesPerSecond], at most [maxAge]: with plenty free
/// that is five minutes. At or below the floor nothing is kept, because each answer there can delete audio:
/// a sweep that acted on the reading from before the last one would delete twice for the same shortage.
/// An unknown answer is never kept.
class FreeDiskSpace {
  FreeDiskSpace({Future<int?> Function(String path)? query, DateTime Function()? now})
      : _query = query ?? ((path) => freeDiskBytesForPath(path, isIOS: Platform.isIOS)),
        _now = now ?? DateTime.now;

  static FreeDiskSpace instance = FreeDiskSpace();

  static const maxAge = Duration(minutes: 5);

  /// The highest point where a decision changes: low-storage cleanup (LocalAudioRetention.lowDiskFloorBytes).
  /// The low-storage warning and the reserve that refuses audio are lower.
  static const floor = 2 * 1024 * 1024 * 1024;

  /// Faster than anything here writes: capture is about 32 KB/s, and a download is bounded by the radio.
  static const _fillBytesPerSecond = 32 * 1024 * 1024;

  final Future<int?> Function(String path) _query;
  final DateTime Function() _now;
  final _known = <String, ({int bytes, DateTime at, Duration keep})>{};
  final _inFlight = <String, Future<int?>>{};

  /// Volume queries issued so far, for tests.
  @visibleForTesting
  int queries = 0;

  /// Bytes free on the volume holding [path], or null when the platform cannot say. [fresh] skips a kept
  /// answer, for one large write the user just asked for.
  Future<int?> bytes(String path, {bool fresh = false}) {
    final known = _known[path];
    if (known != null && !fresh) {
      final age = _now().difference(known.at);
      if (!age.isNegative && age < known.keep) return Future.value(known.bytes);
    }
    // The callback returns nothing: a returned future would be awaited, and this one is itself.
    return _inFlight[path] ??= _ask(path).whenComplete(() {
      _inFlight.remove(path);
    });
  }

  Future<int?> _ask(String path) async {
    queries++;
    _known.remove(path);
    final at = _now();
    final bytes = await _query(path);
    if (bytes != null) _known[path] = (bytes: bytes, at: at, keep: _keep(bytes));
    return bytes;
  }

  static Duration _keep(int bytes) {
    if (bytes <= floor) return Duration.zero;
    final seconds = (bytes - floor) ~/ _fillBytesPerSecond;
    return seconds >= maxAge.inSeconds ? maxAge : Duration(seconds: seconds);
  }
}
