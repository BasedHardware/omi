// How long the phone has been on, for ages that must hold when somebody changes the phone's date
// or the phone sleeps. DateTime.now() moves with the date; Stopwatch stands still in sleep.
import 'dart:ffi';
import 'dart:io';

import 'package:ffi/ffi.dart';

final class _Timespec extends Struct {
  @Long()
  external int seconds;
  @Long()
  external int nanoseconds;
}

/// Time since the phone started, with the time it slept. Changing the phone's date does not
/// move it. It starts again at zero with the phone, so never save it. Null when there is no
/// such clock here.
Duration? sinceBoot() => _read?.call();

final Duration Function()? _read = _lookup();

Duration Function()? _lookup() {
  try {
    final lib = DynamicLibrary.process();
    if (Platform.isIOS || Platform.isMacOS) {
      final clock =
          lib.lookupFunction<Uint64 Function(UnsignedInt), int Function(int)>('clock_gettime_nsec_np', isLeaf: true);
      // Darwin CLOCK_MONOTONIC_RAW includes time spent in device sleep.
      const monotonicRaw = 4;
      return () => Duration(microseconds: clock(monotonicRaw) ~/ 1000);
    }
    if (Platform.isAndroid || Platform.isLinux) {
      final clock = lib.lookupFunction<Int Function(Int, Pointer<_Timespec>), int Function(int, Pointer<_Timespec>)>(
          'clock_gettime',
          isLeaf: true);
      // Linux CLOCK_MONOTONIC, which Stopwatch reads, stands still in sleep. This one does not.
      const boottime = 7;
      final time = calloc<_Timespec>();
      if (clock(boottime, time) != 0) {
        calloc.free(time);
        return null;
      }
      return () {
        clock(boottime, time);
        return Duration(seconds: time.ref.seconds, microseconds: time.ref.nanoseconds ~/ 1000);
      };
    }
  } on ArgumentError catch (_) {
    // The symbol is missing.
  }
  return null;
}
