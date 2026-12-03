// Read-only process timing and filesystem allocation for the optional census report.
// Every probe fails soft to null; none of it can change custody or reclaim decisions.
import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';

typedef _Getattr = Int32 Function(Pointer<Utf8>, Pointer<Uint32>, Pointer<Uint8>, UintPtr, UnsignedLong);
typedef _Statx = Int32 Function(Int32, Pointer<Utf8>, Int32, Uint32, Pointer<Uint8>);

int? dryRunProcessCpuUs() {
  try {
    // Darwin and Bionic libc clock() report process CPU in millionths of a second.
    final value = DynamicLibrary.process().lookupFunction<Long Function(), int Function()>('clock')();
    return value < 0 ? null : value;
  } catch (_) {
    return null;
  }
}

typedef AllocationProbe = int? Function(String path);

/// Resolve the libc routine once per pass. Never substitute logical file size
/// for allocated storage (sparse files and APFS clones make that misleading).
T withAllocationProbe<T>(T Function(AllocationProbe) inspect) {
  final buffer = calloc<Uint8>(256);
  final attrs = calloc<Uint32>(6);
  try {
    int? Function(Pointer<Utf8>)? probe;
    if (Platform.isIOS || Platform.isMacOS) {
      final get = DynamicLibrary.process()
          .lookupFunction<_Getattr, int Function(Pointer<Utf8>, Pointer<Uint32>, Pointer<Uint8>, int, int)>(
              'getattrlist');
      attrs.cast<Uint16>().value = 5; // ATTR_BIT_MAP_COUNT
      attrs[4] = 4; // fileattr = ATTR_FILE_ALLOCSIZE
      probe = (name) {
        if (get(name, attrs, buffer, 12, 1) != 0) return null; // FSOPT_NOFOLLOW
        final data = ByteData.sublistView(buffer.asTypedList(12));
        return data.getUint32(0, Endian.host) == 12 ? data.getInt64(4, Endian.host) : null;
      };
    } else if (Platform.isAndroid || Platform.isLinux) {
      try {
        final statx = DynamicLibrary.process()
            .lookupFunction<_Statx, int Function(int, Pointer<Utf8>, int, int, Pointer<Uint8>)>('statx');
        probe = (name) {
          if (statx(-100, name, 0x100, 0x400, buffer) != 0) return null; // AT_SYMLINK_NOFOLLOW, STATX_BLOCKS
          final data = ByteData.sublistView(buffer.asTypedList(256));
          return data.getUint32(0, Endian.host) & 0x400 == 0 ? null : data.getUint64(48, Endian.host) * 512;
        };
      } on ArgumentError {
        // Older Android libc lacks statx.
      }
    }
    return inspect((path) {
      if (probe == null) return null;
      final name = path.toNativeUtf8();
      try {
        return probe(name);
      } finally {
        malloc.free(name);
      }
    });
  } finally {
    calloc.free(attrs);
    calloc.free(buffer);
  }
}
