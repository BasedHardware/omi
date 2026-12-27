// Reads creation time and object type together through the platform filesystem API.
// Unsupported timestamps leave ownership undecided until a later intake.
import 'dart:ffi';
import 'dart:io';
import 'dart:typed_data';

import 'package:ffi/ffi.dart';

typedef _Getattr = Int32 Function(Pointer<Utf8>, Pointer<Uint32>, Pointer<Uint8>, UintPtr, UnsignedLong);
typedef _Statx = Int32 Function(Int32, Pointer<Utf8>, Int32, Uint32, Pointer<Uint8>);

final _getattr = DynamicLibrary.process()
    .lookupFunction<_Getattr, int Function(Pointer<Utf8>, Pointer<Uint32>, Pointer<Uint8>, int, int)>('getattrlist');
final _statx = DynamicLibrary.process()
    .lookupFunction<_Statx, int Function(int, Pointer<Utf8>, int, int, Pointer<Uint8>)>('statx');

/// Filesystem birth time in epoch seconds. A copy or restore can change it, so it cannot prove ownership.
Future<int?> nativeFileCreatedAt(File file) => _createdAt(file.path, directory: false);

Future<int?> nativeDirectoryCreatedAt(Directory directory) => _createdAt(directory.path, directory: true);

Future<int?> _createdAt(String path, {required bool directory}) async {
  try {
    if (path.isEmpty || path.contains('\x00')) return null;
    final expected = directory ? FileSystemEntityType.directory : FileSystemEntityType.file;
    if (await FileSystemEntity.type(path, followLinks: false) != expected) return null;
    return using<int?>((arena) {
      final name = path.toNativeUtf8(allocator: arena);
      final buffer = arena<Uint8>(256);
      final data = ByteData.sublistView(buffer.asTypedList(256));
      final int seconds;
      final int nanos;
      // Request type and creation time together so a substituted link cannot supply its target's time.
      if (Platform.isIOS || Platform.isMacOS) {
        if (sizeOf<IntPtr>() != 8) return null;
        const mask = 0x08 | 0x200; // ATTR_CMN_OBJTYPE | ATTR_CMN_CRTIME
        final attrs = arena<Uint32>(6);
        attrs.cast<Uint16>().value = 5; // ATTR_BIT_MAP_COUNT
        attrs[1] = 0x80000000 | mask; // ATTR_CMN_RETURNED_ATTRS
        if (_getattr(name, attrs, buffer, 44, 1) != 0) return null; // FSOPT_NOFOLLOW
        // Packed length, attribute_set_t, vnode type (VDIR or VREG), then timespec.
        if (data.getUint32(0, Endian.host) != 44 ||
            data.getUint32(4, Endian.host) & mask != mask ||
            data.getUint32(24, Endian.host) != (directory ? 2 : 1)) {
          return null;
        }
        seconds = data.getInt64(28, Endian.host);
        nanos = data.getInt64(36, Endian.host);
      } else if (Platform.isAndroid || Platform.isLinux) {
        const mask = 0x01 | 0x800; // STATX_TYPE | STATX_BTIME
        if (_statx(-100, name, 0x100, mask, buffer) != 0) return null; // AT_FDCWD, AT_SYMLINK_NOFOLLOW
        final type = data.getUint16(28, Endian.host) & 0xf000;
        final expectedType = directory ? 0x4000 : 0x8000; // S_IFDIR or S_IFREG
        if (data.getUint32(0, Endian.host) & mask != mask || type != expectedType) return null;
        seconds = data.getInt64(80, Endian.host); // stx_btime
        nanos = data.getUint32(88, Endian.host);
      } else {
        return null;
      }
      return seconds > 0 && nanos >= 0 && nanos < 1000000000 ? seconds : null;
    });
  } catch (_) {
    // Older Android libc lacks statx. Never infer creation from a later metadata or content change.
    return null;
  }
}

/// Only a successful statx on a regular file can prove BTIME is unavailable.
/// A missing libc symbol, read error, link or incomplete mask is not evidence.
typedef AndroidRecordingTimes = ({int inode, int size, int changedNs, int modifiedNs});

AndroidRecordingTimes? androidTimesWithoutBirth(ByteData data) {
  const required = 0x01 | 0x40 | 0x80 | 0x100 | 0x200; // TYPE, MTIME, CTIME, INO, SIZE
  final mask = data.getUint32(0, Endian.host);
  if ((mask & required) != required || (mask & 0x800) != 0 || data.getUint16(28, Endian.host) & 0xf000 != 0x8000) {
    return null;
  }
  int? nanos(int offset) {
    final seconds = data.getInt64(offset, Endian.host);
    final fraction = data.getUint32(offset + 8, Endian.host);
    if (seconds <= 0 || seconds > 9223372035 || fraction >= 1000000000) return null;
    return seconds * 1000000000 + fraction;
  }

  final changed = nanos(96), modified = nanos(112);
  if (changed == null || modified == null) return null;
  return (
    inode: data.getUint64(32, Endian.host),
    size: data.getUint64(40, Endian.host),
    changedNs: changed,
    modifiedNs: modified
  );
}

AndroidRecordingTimes? readAndroidRecordingTimes(File file) {
  if (!Platform.isAndroid || file.path.contains('\x00')) return null;
  return using((arena) {
    final buffer = arena<Uint8>(256);
    if (_statx(-100, file.path.toNativeUtf8(allocator: arena), 0x100, 0xfff, buffer) != 0) return null;
    return androidTimesWithoutBirth(ByteData.sublistView(buffer.asTypedList(256)));
  });
}
